"""Independent repair verification and the explanation shown before every repair (simulated Windows)."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.executor import PSResult  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.engine import verifier  # noqa: E402
from aicd.engine.engine import CONFIRM_NO, CONFIRM_UNSURE, CONFIRM_YES, Engine  # noqa: E402
from aicd.engine.explain import repair_card  # noqa: E402
from aicd.modules import REPAIRS  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.history = History(Path(self.dir) / "h.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def engine(self, runner):
        return Engine(runner, self.history, Settings(Path(self.dir) / "s.json"))

    @staticmethod
    def outcome(s, fid):
        return next(p for p in s.problems if p.finding.id == fid)

    # ---- functional probes
    def test_network_fix_confirmed_by_web_page_probe_without_question(self):
        st = healthy_state()
        st["net.connectivity"].update(dns_ok=False, http_ok=False)
        r = FakeRunner(st, effects={"net.flush_dns": lambda s, p: s["net.connectivity"].update(dns_ok=True, http_ok=True) or {"code": 0}})
        ui = RecordingUI(fixed_answer=None)
        s = self.engine(r).diagnose_and_repair("dns error, websites do not open", ui)
        p = self.outcome(s, "net.dns_failure")
        self.assertEqual(p.outcome, "resolved")
        self.assertEqual(p.attempts[0].verified_by, "probe_passed")
        self.assertIn("secure web page", p.attempts[0].message)
        self.assertEqual(ui.fixed_questions, [], "a passing probe needs no question")
        self.assertIn(("probe", "network"), [c[:2] for c in r.calls])

    def test_check_passes_but_probe_fails_is_not_fixed_and_next_repair_runs(self):
        st = healthy_state()
        st["net.connectivity"]["dns_ok"] = False
        effects = {"net.flush_dns": lambda s, p: s["net.connectivity"].update(dns_ok=True) or {"code": 0},
                   "net.set_public_dns": lambda s, p: {"interfaces": [5]}}
        r = FakeRunner(st, effects=effects)
        calls = {"n": 0}

        def web(state, params):          # web page fails the first time, works after the second repair
            calls["n"] += 1
            return {"dns": True, "https": calls["n"] > 1, "detail": "Secure web request failed: timeout"}
        r.probes["network"] = web
        s = self.engine(r).diagnose_and_repair("dns error", RecordingUI(fixed_answer=None))
        p = self.outcome(s, "net.dns_failure")
        self.assertEqual(p.attempts[0].outcome, "partial")
        self.assertEqual(p.attempts[0].verified_by, "probe_failed")
        self.assertIn("still fails", p.attempts[0].message)
        self.assertGreaterEqual(len(p.attempts), 2, "the next repair is tried")

    def test_service_must_stay_running(self):
        st = healthy_state()
        st["audio.services"]["services"][0]["state"] = "Stopped"
        r = FakeRunner(st)
        r.probes["service"] = {"samples": ["Running", "Stopped"]}       # crashes again a few seconds later
        s = self.engine(r).diagnose_and_repair("no sound", RecordingUI(fixed_answer=None))
        a = self.outcome(s, "service.stopped").attempts[0]
        self.assertEqual(a.outcome, "partial")
        self.assertIn("did not stay running", a.message)

    def test_unmute_confirmed_by_test_tone(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("no sound from my speakers", RecordingUI(allow_all=False, fixed_answer=None))
        a = self.outcome(s, "audio.muted").attempts[0]
        self.assertEqual((a.outcome, a.verified_by), ("resolved", "probe_passed"))
        self.assertIn("test tone", a.message)

    def test_silent_speaker_after_unmute_is_not_fixed(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        r = FakeRunner(st)
        r.probes["audio"] = {"endpoint": "{spk}", "before": 0.0, "during": 0.0, "muted": False}
        s = self.engine(r).diagnose_and_repair("no sound from my speakers", RecordingUI(allow_all=False, fixed_answer=None))
        self.assertNotEqual(self.outcome(s, "audio.muted").outcome, "resolved")

    def test_probe_that_cannot_run_falls_back_to_the_person(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        r = FakeRunner(st)
        r.probes["audio"] = PSResult(False, error="Add-Type failed")
        ui = RecordingUI(allow_all=False, fixed_answer=CONFIRM_YES)
        s = self.engine(r).diagnose_and_repair("no sound from my speakers", ui)
        a = self.outcome(s, "audio.muted").attempts[0]
        self.assertEqual((a.outcome, a.verified_by), ("resolved", "user_yes"))
        self.assertIn("could not decide", a.message)
        self.assertEqual(len(ui.fixed_questions), 1)

    # ---- no probe: the person decides
    def test_nobody_confirms_means_unverified_not_fixed(self):
        st = healthy_state()
        st["input.accessibility"]["filter_flags"] = 59
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("keyboard keys do not respond unless held", RecordingUI(fixed_answer=None))
        p = next(p for p in s.problems if p.attempts and p.attempts[0].repair_id == "input.disable_filter_keys")
        self.assertEqual(p.outcome, "unverified")
        self.assertEqual(p.attempts[0].verified_by, "none")
        self.assertEqual(s.overall, "unverified")
        self.assertEqual(self.history.repair_stats(p.finding.id, "input.disable_filter_keys")[0], 0,
                         "unverified never counts as a success")

    def test_person_says_still_broken_rolls_back(self):
        st = healthy_state()
        st["input.accessibility"]["filter_flags"] = 59
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("keyboard keys do not respond unless held", RecordingUI(fixed_answer=CONFIRM_NO))
        p = next(p for p in s.problems if p.attempts and p.attempts[0].repair_id == "input.disable_filter_keys")
        a = p.attempts[0]
        self.assertEqual((a.outcome, a.verified_by), ("failed", "user_no"))
        self.assertTrue(a.rolled_back)
        self.assertIn(("rollback", "input.disable_filter_keys"), [c[:2] for c in r.calls])

    def test_cannot_tell_is_unverified(self):
        st = healthy_state()
        st["input.accessibility"]["filter_flags"] = 59
        s = self.engine(FakeRunner(st)).diagnose_and_repair("keyboard keys do not respond unless held",
                                                            RecordingUI(fixed_answer=CONFIRM_UNSURE))
        p = next(p for p in s.problems if p.attempts and p.attempts[0].repair_id == "input.disable_filter_keys")
        self.assertEqual(p.outcome, "unverified")

    def test_self_verifying_repair_asks_nothing(self):
        st = healthy_state()
        st["storage.volumes"]["volumes"][0]["free"] = 2 * 1024 ** 3
        free = lambda s, p: s["storage.volumes"]["volumes"][0].update(free=60 * 1024 ** 3) or {"freed": 58 * 1024 ** 3}
        ui = RecordingUI(fixed_answer=None)
        s = self.engine(FakeRunner(st, effects={"storage.clean_temp": free})).diagnose_and_repair("disk full", ui)
        a = self.outcome(s, "storage.low_space").attempts[-1]
        self.assertEqual((a.repair_id, a.outcome, a.verified_by), ("storage.clean_temp", "resolved", "self"))
        self.assertEqual(ui.fixed_questions, [], "measured free space is independent evidence; no question")

    def test_probe_judges(self):
        self.assertFalse(verifier._judge_network({"dns": True, "https": False, "status": 403,
                                                  "detail": "The web page answered with error 403."}, {})[0])
        self.assertTrue(verifier._judge_network({"dns": True, "https": True, "status": 200}, {})[0])
        self.assertIsNone(verifier._judge_audio({"endpoint": "{other}", "during": 0.5}, {"endpoint_id": "{spk}"})[0])
        self.assertFalse(verifier._judge_audio({"endpoint": "{spk}", "during": 0.5, "muted": True}, {})[0])
        self.assertFalse(verifier._judge_device({"code": 22, "status": "Error"}, {})[0])
        self.assertIsNone(verifier._judge_service({"samples": []}, {"name": "Dhcp"})[0])

    # ---- catalogue rules
    def test_every_probe_targets_a_real_repair(self):
        for rid in verifier.PROBES:
            self.assertIn(rid, REPAIRS)
        for rid in verifier.SELF_VERIFYING:
            self.assertIn(rid, REPAIRS)
            self.assertIsNotNone(REPAIRS[rid].verify, f"{rid} is listed as self-verifying but has no verify function")


class RepairCardTests(unittest.TestCase):
    def test_every_repair_has_a_complete_card(self):
        from aicd.core.models import Finding
        f = Finding(id="x", title="Something is wrong", detail="Evidence here.", category="network",
                    params={"instance_id": "PCI\\1", "code": 22, "name": "Dhcp"})
        for r in REPAIRS.values():
            card = repair_card(f, r, dict(f.params), needs_admin=r.admin)
            for label, value in card.lines():
                self.assertTrue(value.strip(), f"{r.id}: '{label}' is empty")
            self.assertIn("Something is wrong", card.cause)

    def test_card_is_honest_about_undo(self):
        from aicd.core.models import Finding
        f = Finding(id="x", title="Bin", detail="", category="storage")
        card = repair_card(f, REPAIRS["storage.empty_recycle_bin"], {}, True)
        self.assertIn("no automatic undo", card.recovery)
        self.assertIn("cannot be brought back", card.recovery)
        card = repair_card(f, REPAIRS["net.set_public_dns"], {}, True)
        self.assertIn("put back automatically", card.recovery)

    def test_card_is_shown_before_the_repair_runs(self):
        st = healthy_state()
        st["audio.services"]["services"][0]["state"] = "Stopped"
        d = tempfile.mkdtemp()
        try:
            ui = RecordingUI()
            r = FakeRunner(st)
            Engine(r, History(Path(d) / "h.db"), Settings(Path(d) / "s.json")).diagnose_and_repair("no sound", ui)
            card = next(i for i, m in enumerate(ui.messages) if m.startswith("About to repair: Start the Windows service"))
            ran = next(i for i, m in enumerate(ui.messages) if m.startswith("Repairing: Start the Windows service"))
            self.assertLess(card, ran)
            for label in ("Suspected cause", "What will change", "Risk", "If something goes wrong", "How the result is checked"):
                self.assertIn(label, ui.messages[card])
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
