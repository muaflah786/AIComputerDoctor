"""End-to-end engine scenarios on a simulated Windows system."""
import os
import shutil
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="aicd_engine_")
os.environ["AICD_DATA_DIR"] = _TMP

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.engine.engine import (CONFIRM_NO, CONFIRM_UNSURE, CONFIRM_YES, NET_ALLOW, NETWORK_TEST_QUESTION,  # noqa: E402
                               USER_AGAIN, USER_NO, USER_YES, Engine, SilentUI)
from tests.fakes import FakeRunner, healthy_state  # noqa: E402


class RecordingUI(SilentUI):
    def __init__(self, allow_all=True, choose_value=None, answers=None, fixed_answer=CONFIRM_YES, network=NET_ALLOW):
        super().__init__(allow_all)
        self.network = network                # the person's answer to the network-test question
        self.network_questions = 0
        self.fixed_answer = fixed_answer      # the person's reply to "Is this problem gone now?"
        self.fixed_questions = []
        self.confirms = []
        self.choices = []
        self.questions = []
        self.choose_value = choose_value
        self.answers = list(answers or [])

    def ask(self, question, options):
        if question == NETWORK_TEST_QUESTION:
            self.network_questions += 1
            return self.network
        if question.startswith("Is this problem gone now?"):
            self.fixed_questions.append(question)
            return self.fixed_answer
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else None

    def confirm(self, finding, repair, needs_admin):
        self.confirms.append((finding.id, repair.id, needs_admin))
        return self.allow_all

    def choose(self, finding, repair, options, multiple):
        self.choices.append((repair.id, options))
        if self.choose_value is not None:
            return self.choose_value
        return super().choose(finding, repair, options, multiple)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=_TMP)
        from pathlib import Path
        self.history = History(Path(self.dir) / "h.db")
        self.settings = Settings(Path(self.dir) / "s.json")

    def engine(self, runner):
        return Engine(runner, self.history, self.settings)

    def outcome(self, session, finding_id):
        return next(p for p in session.problems if p.finding.id == finding_id)

    def test_healthy_system_no_sound_complaint(self):
        r = FakeRunner()
        s = self.engine(r).diagnose_and_repair("My computer has no sound", RecordingUI())
        self.assertEqual([f for f in s.findings if f.severity != "info"], [])
        self.assertEqual(s.overall, "healthy")
        self.assertFalse(any(k == "repair" for k, _, _ in r.calls), "no repair may run on a healthy system")

    def test_muted_speakers_fixed_automatically_and_verified(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        r = FakeRunner(st)
        ui = RecordingUI(allow_all=False)          # user would decline anything that asks
        s = self.engine(r).diagnose_and_repair("no sound from my speakers", ui)
        p = self.outcome(s, "audio.muted")
        self.assertEqual(p.outcome, "resolved")
        self.assertEqual(ui.confirms, [], "unmuting is safe and runs without a prompt")
        self.assertFalse(st["audio.endpoints"]["endpoints"][0]["muted"])
        # verification re-ran the endpoint check after the repair
        idx = [i for i, c in enumerate(r.calls) if c[:2] == ("repair", "audio.unmute")][0]
        self.assertIn(("check", "audio.endpoints"), [c[:2] for c in r.calls[idx + 1:]])
        self.assertEqual(s.overall, "resolved")

    def test_stopped_service_requires_permission(self):
        st = healthy_state()
        st["audio.services"]["services"][0]["state"] = "Stopped"
        r = FakeRunner(st, admin=False)
        ui = RecordingUI(allow_all=True)
        s = self.engine(r).diagnose_and_repair("no sound", ui)
        self.assertEqual(ui.confirms[0][1], "service.start")
        self.assertTrue(ui.confirms[0][2], "standard user is told elevation is needed")
        self.assertEqual(self.outcome(s, "service.stopped").outcome, "resolved")

    def test_declined_repair_changes_nothing(self):
        st = healthy_state()
        st["audio.services"]["services"][0]["state"] = "Stopped"
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("no sound", RecordingUI(allow_all=False))
        self.assertEqual(self.outcome(s, "service.stopped").outcome, "declined")
        self.assertFalse(any(k == "repair" for k, _, _ in r.calls))
        self.assertEqual(st["audio.services"]["services"][0]["state"], "Stopped")

    def test_uac_declined(self):
        st = healthy_state()
        st["audio.services"]["services"][0]["state"] = "Stopped"
        r = FakeRunner(st, admin=False, decline_elevation=True)
        s = self.engine(r).diagnose_and_repair("no sound", RecordingUI(allow_all=True))
        self.assertEqual(self.outcome(s, "service.stopped").outcome, "declined")

    def test_failed_repair_falls_back_and_rolls_back(self):
        st = healthy_state()
        st["net.connectivity"]["dns_ok"] = False
        effects = {"net.flush_dns": lambda s, p: {"code": 0},                     # does not help
                   "net.set_public_dns": lambda s, p: s["net.connectivity"].update(dns_ok=True) or {"interfaces": [5]}}
        r = FakeRunner(st, effects=effects)
        s = self.engine(r).diagnose_and_repair("websites say DNS server not responding", RecordingUI(allow_all=True))
        p = self.outcome(s, "net.dns_failure")
        self.assertEqual([a.repair_id for a in p.attempts], ["net.flush_dns", "net.set_public_dns"])
        self.assertEqual([a.outcome for a in p.attempts], ["failed", "resolved"])
        self.assertEqual(p.outcome, "resolved")
        self.assertIn(("backup", "net.set_public_dns"), [c[:2] for c in r.calls], "settings backed up first")
        self.assertTrue(any(b["repair_id"] == "net.set_public_dns" for b in self.history.list_backups()))

    def test_failure_with_rollback(self):
        st = healthy_state()
        st["net.connectivity"]["dns_ok"] = False
        effects = {"net.flush_dns": lambda s, p: {"code": 0}, "net.set_public_dns": lambda s, p: {"interfaces": [5]},
                   "net.reset_stack": lambda s, p: {"winsock": 0}}
        r = FakeRunner(st, effects=effects)
        s = self.engine(r).diagnose_and_repair("dns error", RecordingUI(allow_all=True))
        p = self.outcome(s, "net.dns_failure")
        dns_attempt = next(a for a in p.attempts if a.repair_id == "net.set_public_dns")
        self.assertEqual(dns_attempt.outcome, "failed")
        self.assertTrue(dns_attempt.rolled_back)
        self.assertIn(("rollback", "net.set_public_dns"), [c[:2] for c in r.calls])
        # winsock reset needs a reboot: reported as such, never as plain success
        self.assertEqual(p.attempts[-1].outcome, "reboot_required")
        self.assertNotEqual(p.outcome, "resolved")

    def test_never_reports_success_without_verification(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        effects = {"audio.unmute": lambda s, p: {"done": True}}  # command "works" but nothing changes
        r = FakeRunner(st, effects=effects)
        s = self.engine(r).diagnose_and_repair("no sound", RecordingUI())
        self.assertEqual(self.outcome(s, "audio.muted").outcome, "failed")

    def test_unverifiable_is_not_success(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        r = FakeRunner(st)
        eng = self.engine(r)
        session = eng.diagnose("no sound", RecordingUI())
        r.fail_checks = {"audio.endpoints"}           # verification cannot run
        s = eng.repair(session, RecordingUI())
        self.assertEqual(self.outcome(s, "audio.muted").outcome, "failed")

    def test_loop_guard(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        effects = {"audio.unmute": lambda s, p: {"done": True}}
        for _ in range(3):
            r = FakeRunner({**healthy_state(), "audio.endpoints": st["audio.endpoints"]}, effects=effects)
            s = self.engine(r).diagnose_and_repair("no sound", RecordingUI())
        p = self.outcome(s, "audio.muted")
        self.assertEqual(p.attempts[0].outcome, "skipped")
        self.assertIn("already failed twice", p.attempts[0].message)
        self.assertFalse(any(c[:2] == ("repair", "audio.unmute") for c in r.calls))

    def test_unclear_complaint_never_scans_everything_unasked(self):
        r = FakeRunner()
        s = self.engine(r).diagnose_and_repair("it is acting weird", RecordingUI())
        self.assertFalse(s.broad_scan)
        self.assertEqual(s.check_runs, [])
        self.assertEqual(s.overall, "unclear")
        self.assertIn("Full check-up", s.explanation)

    def test_full_checkup_only_when_asked(self):
        for text in ("", "full check up please"):
            s = self.engine(FakeRunner()).diagnose(text, RecordingUI())
            self.assertTrue(s.broad_scan, text)
            checked = {c.check_id for c in s.check_runs}
            self.assertTrue({"audio.endpoints", "net.connectivity", "storage.health", "security.defender"} <= checked)

    def test_focused_scan_is_focused(self):
        r = FakeRunner()
        s = self.engine(r).diagnose("no sound", RecordingUI())
        checked = {c.check_id for c in s.check_runs}
        self.assertIn("audio.endpoints", checked)
        self.assertNotIn("security.processes", checked)
        self.assertNotIn("net.connectivity", checked)

    def test_hardware_problem_reported_not_repaired(self):
        st = healthy_state()
        st["storage.health"]["disks"][0].update(health="Unhealthy", read_errors=50)
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("my disk is making clicking noise and files are corrupt", RecordingUI())
        p = self.outcome(s, "storage.disk_failing")
        self.assertEqual(p.outcome, "manual")
        self.assertIn("BACK UP", p.summary)

    def test_choice_repair_disable_startup(self):
        st = healthy_state()
        st["perf.startup"]["items"] = [{"name": f"App{i}", "command": "x.exe", "hive": "HKCU", "sub": "Run", "enabled": True}
                                       for i in range(9)]

        def disable(s, p):
            for it in s["perf.startup"]["items"]:
                if f"{it['hive']}|{it['sub']}|{it['name']}" in p["items"]:
                    it["enabled"] = False
            return {"disabled": p["items"]}
        r = FakeRunner(st, effects={"perf.disable_startup": disable})
        chosen = [f"HKCU|Run|App{i}" for i in range(6)]
        ui = RecordingUI(choose_value=chosen)
        s = self.engine(r).diagnose_and_repair("my computer takes too long to start", ui)
        p = self.outcome(s, "perf.startup_load")
        self.assertEqual(ui.choices[0][0], "perf.disable_startup")
        self.assertEqual(p.outcome, "resolved")
        params = next(c[2] for c in r.calls if c[:2] == ("repair", "perf.disable_startup"))
        self.assertEqual(params["items"], chosen)

    def test_protected_process_rejected(self):
        st = healthy_state()
        st["perf.cpu"]["top"] = [{"name": "notepad", "pid": 77, "cpu": 90.0, "start": "x"}]
        r = FakeRunner(st, effects={"perf.end_process": lambda s, p: s["perf.cpu"].update(top=[]) or {"closed": "notepad"}})
        s = self.engine(r).diagnose_and_repair("pc is very slow, cpu 100", RecordingUI())
        self.assertEqual(self.outcome(s, "perf.runaway_process").outcome, "resolved")

    def test_custom_verification_sfc(self):
        st = healthy_state()
        st["sys.integrity"].update(image_health=None)
        r = FakeRunner(st, effects={"sys.sfc": lambda s, p: {"repaired": 3, "unrepaired": 0, "clean": False}})
        s = self.engine(r).diagnose_and_repair("windows system files are corrupt", RecordingUI())
        p = self.outcome(s, "sys.integrity_unverified")
        self.assertEqual(p.attempts[0].repair_id, "sys.sfc")
        self.assertEqual(p.outcome, "reboot_required")

    def test_update_reset_verified_by_functional_search(self):
        st = healthy_state()
        st["update.search"] = {"ok": False, "error": "0x80070002"}
        st["update.history"]["history"] = [{"title": "KB9", "result": 4, "hresult": "0x80070002"}]

        def reset(s, p):
            s["update.search"] = {"ok": True, "error": "", "available": 2}
            return {"renamed": [{"from": "a", "to": "b"}]}
        r = FakeRunner(st, effects={"update.reset_components": reset})
        eng = self.engine(r)
        s = eng.diagnose_and_repair("windows update error 0x80070002", RecordingUI())
        p = self.outcome(s, "update.failures")
        self.assertEqual(p.attempts[0].repair_id, "update.reset_components")
        self.assertEqual(p.outcome, "resolved")
        backup = next(b for b in self.history.list_backups() if b["repair_id"] == "update.reset_components")
        self.assertEqual(backup["data"]["renamed"][0]["to"], "b", "repair output kept for undo")
        ok, msg = eng.undo(backup["id"])
        self.assertTrue(ok, msg)
        self.assertFalse(eng.undo(backup["id"])[0], "cannot undo twice")

    def test_history_recorded(self):
        st = healthy_state()
        st["input.accessibility"]["filter_flags"] = 3
        r = FakeRunner(st)
        self.engine(r).diagnose_and_repair("keyboard keys don't respond", RecordingUI())
        sessions = self.history.list_sessions()
        self.assertEqual(sessions[0]["overall"], "resolved")
        self.assertEqual(sessions[0]["problems"][0]["finding_id"], "input.filter_keys")
        self.assertEqual(sessions[0]["attempts"][0]["outcome"], "resolved")

    def test_concurrent_repairs_blocked(self):
        eng = self.engine(FakeRunner())
        self.assertTrue(eng.lock.acquire())
        try:
            s = eng.repair(eng.diagnose("no sound", RecordingUI()), RecordingUI())
            self.assertEqual(s.overall, "busy")
        finally:
            eng.lock.release()

    def test_new_evidence_followed_up(self):
        st = healthy_state()
        st["net.adapters"]["adapters"][0].update(status="Disabled", admin="Down")
        st["net.connectivity"].update(gateway=None, gateway_ok=None, internet_ip_ok=False)

        def enable(s, p):
            s["net.adapters"]["adapters"][0].update(status="Up", admin="Up")
            s["net.ipconfig"]["configs"][0]["ipv4"] = ["169.254.9.9"]       # new problem appears
            return {"status": "Up"}

        def renew(s, p):
            s["net.ipconfig"]["configs"][0]["ipv4"] = ["192.168.1.20"]
            s["net.connectivity"].update(gateway="192.168.1.1", gateway_ok=True, internet_ip_ok=True)
            return {"renew": 0}
        r = FakeRunner(st, effects={"net.enable_adapter": enable, "net.renew_ip": renew})
        s = self.engine(r).diagnose_and_repair("wifi not working, no internet", RecordingUI())
        self.assertEqual(self.outcome(s, "net.adapter_disabled").outcome, "resolved")
        self.assertEqual(self.outcome(s, "net.apipa").outcome, "resolved")

    def test_analyser_exception_does_not_crash(self):
        st = healthy_state()
        st["audio.endpoints"] = {"endpoints": "garbage"}
        s = self.engine(FakeRunner(st)).diagnose("no sound", RecordingUI())
        run = next(r for r in s.check_runs if r.check_id == "audio.endpoints")
        self.assertFalse(run.ok)
        self.assertIn("Analysis error", run.error)
        self.assertTrue(any(r.ok for r in s.check_runs), "other checks still ran")


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class NewFeatureScenarios(unittest.TestCase):
    setUp = EngineTests.setUp
    engine = EngineTests.engine
    outcome = EngineTests.outcome

    def test_brightness_stuck_is_set_and_verified(self):
        st = healthy_state()
        r = FakeRunner(st)
        ui = RecordingUI(allow_all=False, choose_value=75, answers=[USER_YES])
        s = self.engine(r).diagnose_and_repair("my screen brightness is stuck, it will not dim or brighten", ui)
        p = self.outcome(s, "display.brightness_control")
        self.assertEqual(p.outcome, "resolved", [a.message for a in p.attempts])
        self.assertIn("You confirmed", p.attempts[0].message)
        self.assertEqual(len(ui.questions), 1, "the person was asked to look at the screen")
        idx = [i for i, c in enumerate(r.calls) if c[:2] == ("repair", "display.set_brightness")][0]
        self.assertTrue(any(c[0] == "other" for c in r.calls[idx + 1:]), "the dim/brighten test ran after the repair")
        self.assertEqual(st["display.brightness"]["panels"][0]["current"], 75)
        self.assertEqual(ui.choices[0][0], "display.set_brightness")
        self.assertIn(("backup", "display.set_brightness"), [c[:2] for c in r.calls], "previous level saved first")

    def test_brightness_ignored_by_driver_is_not_reported_fixed(self):
        st = healthy_state()
        r = FakeRunner(st, effects={"display.set_brightness": lambda s, p: {"requested": p["level"], "now": [40]}})
        ui = RecordingUI(allow_all=False, choose_value=100)
        s = self.engine(r).diagnose_and_repair("brightness not working", ui)
        p = self.outcome(s, "display.brightness_control")
        self.assertNotEqual(p.outcome, "resolved")
        self.assertIn("ignored", p.attempts[0].message)
        self.assertEqual(ui.questions, [], "no point asking when Windows itself reports no change")
        # the next strategy (reinstall the monitor device) was offered and asked permission; declining stops there
        self.assertEqual([c[1] for c in ui.confirms], ["display.reinstall_monitor"])

    def test_level_changes_but_screen_does_not(self):
        """The user's own words: the level moves but the screen brightness does not change."""
        st = healthy_state()
        r = FakeRunner(st)
        ui = RecordingUI(allow_all=True, answers=[USER_NO, USER_AGAIN, USER_YES])
        s = self.engine(r).diagnose_and_repair("we adjust the level but it not change the brightness", ui)
        p = self.outcome(s, "display.brightness_control")
        self.assertEqual([(a.repair_id, a.outcome) for a in p.attempts],
                         [("display.reinstall_monitor", "failed"), ("display.reset_graphics", "resolved")])
        self.assertIn("no change", p.attempts[0].message)
        self.assertEqual(p.outcome, "resolved")
        self.assertEqual(len(ui.questions), 3, "'Show me again' repeated the screen test")
        self.assertNotIn("display.set_brightness", [a.repair_id for a in p.attempts])

    def test_screen_change_not_confirmed_is_not_fixed(self):
        st = healthy_state()
        r = FakeRunner(st)
        ui = RecordingUI(allow_all=False, choose_value=50)       # nobody answers the screen question
        s = self.engine(r).diagnose_and_repair("brightness is stuck", ui)
        p = self.outcome(s, "display.brightness_control")
        self.assertEqual(p.outcome, "partial")
        self.assertIn("not reported as fixed", p.attempts[0].message)

    def test_deleted_files_restored_from_recycle_bin(self):
        st = healthy_state()
        info = "C:\\$Recycle.Bin\\S-1-5-21-1-2-3-1001\\$IAB12CD.docx"
        st["recovery.recycle_bin"] = {"count": 1, "items": [
            {"info": info, "original": "C:\\Users\\Sam\\Documents\\Thesis.docx", "size": 52000,
             "deleted": "2026-12-16T10:00:00", "folder": False}]}
        r = FakeRunner(st)
        ui = RecordingUI(allow_all=False, choose_value=[info])
        s = self.engine(r).diagnose_and_repair("I accidentally deleted my files, please recover my data", ui)
        p = self.outcome(s, "recovery.recycle_bin")
        self.assertEqual(p.outcome, "resolved", [a.message for a in p.attempts])
        self.assertIn("Thesis.docx", p.attempts[0].message)
        self.assertEqual(st["recovery.recycle_bin"]["items"], [])
        # restoring from snapshots needs administrator rights and the user's consent
        self.assertIn("recovery.copy_previous_versions", [c[1] for c in ui.confirms])

    def test_virus_full_scan_then_offline_scan(self):
        st = healthy_state()
        st["security.defender"]["full_age"] = 4294967295
        r = FakeRunner(st, effects={"security.full_scan": lambda s, p: {"completed": True, "found": 2, "active": 1},
                                    "security.offline_scan": lambda s, p: {"started": True, "reboot": True}})
        ui = RecordingUI(allow_all=True)
        s = self.engine(r).diagnose_and_repair("can you clear all the virus attacks on my computer", ui)
        p = self.outcome(s, "security.scan_needed")
        self.assertEqual([a.repair_id for a in p.attempts], ["security.full_scan", "security.offline_scan"])
        self.assertEqual(p.attempts[0].outcome, "failed")
        self.assertEqual(p.outcome, "reboot_required")
        self.assertIn(("security.scan_needed", "security.offline_scan", False), ui.confirms, "restart asks first")

    def test_system_restore_needs_choice_and_permission(self):
        st = healthy_state()
        r = FakeRunner(st, effects={"recovery.system_restore": lambda s, p: {"scheduled": True, "reboot": True}})
        ui = RecordingUI(allow_all=False, choose_value=12)
        s = self.engine(r).diagnose_and_repair("problems since the update, go back to a restore point", ui)
        p = self.outcome(s, "recovery.restore_point")
        self.assertEqual(p.outcome, "declined")
        self.assertFalse(any(c[:2] == ("repair", "recovery.system_restore") for c in r.calls), "never without consent")


class EverydayAreaScenarios(unittest.TestCase):
    """Printer, webcam, clock, keyboard layout and browser hijack: break it in the fake system, then fix it."""
    setUp = EngineTests.setUp
    engine = EngineTests.engine
    outcome = EngineTests.outcome

    def test_stuck_print_queue_is_cleared(self):
        st = healthy_state()
        st["printer.printers"]["printers"][0].update(jobs=3, error_jobs=1, oldest_min=40)
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("documents stuck in print queue", RecordingUI(allow_all=True))
        self.assertEqual(self.outcome(s, "printer.stuck_queue").outcome, "resolved")
        self.assertEqual(st["printer.printers"]["printers"][0]["jobs"], 0)

    def test_offline_printer_is_put_online(self):
        st = healthy_state()
        st["printer.printers"]["printers"][0]["offline"] = True
        s = self.engine(FakeRunner(st)).diagnose_and_repair("my printer is offline", RecordingUI(allow_all=True))
        self.assertEqual(self.outcome(s, "printer.offline").outcome, "resolved")

    def test_healthy_printer_reports_nothing(self):
        s = self.engine(FakeRunner(healthy_state())).diagnose_and_repair("printer not working", RecordingUI(allow_all=True))
        self.assertEqual([f.id for f in s.findings if f.category == "printer"], [])

    def test_camera_blocked_for_desktop_apps(self):
        st = healthy_state()
        st["camera.privacy"]["desktop_apps"] = "Deny"
        s = self.engine(FakeRunner(st)).diagnose_and_repair("camera not working in zoom", RecordingUI(allow_all=True))
        self.assertEqual(self.outcome(s, "camera.privacy_desktop").outcome, "resolved")
        self.assertEqual(st["camera.privacy"]["desktop_apps"], "Allow")

    def test_wrong_clock_is_synced(self):
        st = healthy_state()
        st["time.clock"]["skew"] = 7200
        s = self.engine(FakeRunner(st)).diagnose_and_repair("the time is wrong on my computer", RecordingUI(allow_all=True))
        f = [x for x in s.findings if x.id == "time.wrong"][0]
        self.assertIn("2.0 hours fast", f.title)
        self.assertEqual(self.outcome(s, "time.wrong").outcome, "resolved")

    def test_keyboard_layout_switching(self):
        st = healthy_state()
        st["keyboard.layouts"]["languages"].append({"tag": "en-US", "name": "English (United States)", "tips": ["0409:00000409"]})
        ui = RecordingUI(allow_all=True, choose_value="0809:00000809")
        s = self.engine(FakeRunner(st)).diagnose_and_repair("keyboard typing wrong letters, @ and \" swapped", ui)
        self.assertEqual(self.outcome(s, "keyboard.many_layouts").outcome, "resolved")
        self.assertEqual(st["keyboard.layouts"]["override"], "0809:00000809")

    def test_browser_hijack_policies_removed_on_home_pc_only(self):
        item = {"hive": "HKLM", "browser": "Chrome", "key": "SOFTWARE\\Policies\\Google\\Chrome", "name": "HomepageLocation",
                "kind": "value", "data": "http://search.adware.example"}
        st = healthy_state()
        st["browser.policies"]["policies"] = [item]
        s = self.engine(FakeRunner(st)).diagnose_and_repair("my chrome homepage changed", RecordingUI(allow_all=True))
        self.assertEqual(self.outcome(s, "browser.hijack_policies").outcome, "resolved")
        st = healthy_state()
        st["browser.policies"].update(policies=[item], domain=True)
        s = self.engine(FakeRunner(st)).diagnose_and_repair("my chrome homepage changed", RecordingUI(allow_all=True))
        self.assertEqual([f.id for f in s.findings if f.category == "browser"], ["browser.managed_policies"])

    def test_policy_removal_refuses_other_keys(self):
        from aicd.modules import REPAIRS
        bad = {"items": [{"hive": "HKLM", "key": "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run", "name": "x", "kind": "value"}]}
        self.assertFalse(REPAIRS["browser.remove_hijack_policies"].validate(bad))

    def test_spam_notifications_listed(self):
        st = healthy_state()
        st["browser.shortcuts"]["notifications"].append({"browser": "Chrome", "profile": "Default", "site": "https://win-prize-now.example:443"})
        s = self.engine(FakeRunner(st)).diagnose("lots of pop ups saying virus", RecordingUI())
        f = [x for x in s.findings if x.id == "browser.spam_notifications"]
        self.assertTrue(f and "win-prize-now.example" in f[0].detail and "google" not in f[0].detail)


class FollowUpQuestionTests(unittest.TestCase):
    setUp = EngineTests.setUp
    engine = EngineTests.engine

    def test_unclear_text_asks_and_narrows_down(self):
        ui = RecordingUI(answers=["Screen", "Brightness"])
        s = self.engine(FakeRunner(healthy_state())).diagnose("my computer has a problem", ui)
        self.assertEqual(len(ui.questions), 2)
        self.assertFalse(s.broad_scan)
        self.assertIn("brightness_stuck", s.symptoms)

    def test_one_step_answer(self):
        ui = RecordingUI(answers=["Printer"])
        s = self.engine(FakeRunner(healthy_state())).diagnose("something wrong", ui)
        self.assertEqual(len(ui.questions), 1)
        self.assertIn("printer_problem", s.symptoms)

    def test_check_everything_runs_full_checkup_but_no_answer_does_not(self):
        ui = RecordingUI(answers=["Check everything"])
        s = self.engine(FakeRunner(healthy_state())).diagnose("help me", ui)
        self.assertTrue(s.broad_scan)
        s = self.engine(FakeRunner(healthy_state())).diagnose("help me", RecordingUI(answers=[]))
        self.assertFalse(s.broad_scan)
        self.assertEqual(s.check_runs, [])

    def test_clear_text_and_checkup_requests_ask_nothing(self):
        for text in ("no sound", "full check up"):
            ui = RecordingUI()
            self.engine(FakeRunner(healthy_state())).diagnose(text, ui)
            self.assertEqual(ui.questions, [], text)
