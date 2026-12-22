"""Real complaints from 2015 on (Super User, Microsoft's known-issue lists, repair-shop reports) and the tools for them.

real_problems.json was used while improving the app; real_problems_unseen.json was labelled first and only measured.
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.core.models import RISK_SAFE  # noqa: E402
from aicd.engine.engine import Engine  # noqa: E402
from aicd.modules import CHECKS, REPAIRS, checks_for, everyday  # noqa: E402
from aicd.nlp.classifier import SymptomClassifier  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402
from tests.test_analyzers import ids, run  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402

DATA = Path(__file__).parent / "data"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class UnderstandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = SymptomClassifier()

    def score(self, rows):
        first = top3 = 0
        for r in rows:
            got = self.c.classify(r["text"]).symptom_ids()
            first += bool(got) and got[0] in r["expect"]
            top3 += bool(set(got[:3]) & set(r["expect"]))
        return first / len(rows), top3 / len(rows)

    def test_real_complaints(self):
        first, top3 = self.score(load("real_problems.json"))
        self.assertGreaterEqual(first, 0.93)
        self.assertGreaterEqual(top3, 0.98)

    def test_unseen_complaints(self):
        first, top3 = self.score(load("real_problems_unseen.json"))
        self.assertGreaterEqual(first, 0.78)
        self.assertGreaterEqual(top3, 0.90)

    def test_every_year_is_covered_and_every_row_has_a_source(self):
        rows = load("real_problems.json") + load("real_problems_unseen.json")
        self.assertEqual(set(range(2015, 2027)) - {r["year"] for r in rows}, set())
        self.assertTrue(all(r["source"].startswith("https://") for r in rows))

    def test_every_expected_symptom_has_a_check(self):
        known = {s["id"]: s["category"] for s in self.c.symptoms}
        for r in load("real_problems.json") + load("real_problems_unseen.json"):
            for e in r["expect"]:
                self.assertIn(e, known)
                self.assertTrue(checks_for([known[e]], {e}, platform="windows"), e)

    def test_spelling_correction_does_not_invent_crashes(self):
        self.assertNotIn("app_crash", self.c.classify("CompatTelRunner is causing 100% CPU usage").symptom_ids()[:1])
        self.assertEqual(self.c.classify("mobile hotspot not working").symptom_ids()[0], "hotspot_problem")
        self.assertEqual(self.c.classify("no sound after windows update").symptom_ids()[0], "no_sound")


def broken(cid, **kw):
    d = healthy_state()[cid] or {}
    d.update(kw)
    return d


class EverydayAnalysisTests(unittest.TestCase):
    def one(self, cid, data, sym, fid):
        fs = run(cid, data, sym)
        self.assertIn(fid, ids(fs), (cid, ids(fs)))
        return next(f for f in fs if f.id == fid)

    def test_signin(self):
        f = self.one("signin.state", broken("signin.state", temp_profile=True), set(), "signin.temp_profile")
        self.assertEqual(f.repairs, [])
        for sym, fid in (("pin_problem", "signin.pin_help"), ("forgot_password", "signin.password_help"), ("bitlocker_key", "signin.bitlocker_help")):
            f = self.one("signin.state", broken("signin.state"), {sym}, fid)
            self.assertEqual(f.repairs, [], "passwords and keys are never bypassed")
        self.one("signin.state", broken("signin.state", bitlocker=1), {"bitlocker_key"}, "signin.bitlocker_on")

    def test_sleep_and_shutdown(self):
        self.one("power.sleep", broken("power.sleep", fast_startup=1), {"shutdown_problem"}, "power.fast_startup")
        self.assertEqual(run("power.sleep", broken("power.sleep", fast_startup=1), {"no_sound"}), [], "normal setting: only relevant to this complaint")
        self.one("power.sleep", broken("power.sleep", sleep={"ac": 0, "dc": 900}), {"wont_sleep"}, "power.never_sleeps")
        self.one("power.sleep", broken("power.sleep", sleep={"ac": 60, "dc": 900}), {"sleeps_too_soon"}, "power.sleeps_soon")
        d = broken("power.sleep", armed=["HID-compliant mouse"], wakes=[{"time": "2026-12-20 03:00", "source": "HID-compliant mouse"}], wake_timers={"ac": 1, "dc": 0})
        self.assertEqual(self.one("power.sleep", d, {"wakes_itself"}, "power.wake_device").params["device"], "HID-compliant mouse")
        self.one("power.sleep", d, {"wakes_itself"}, "power.wake_timers")

    def usb(self, **part):
        d = broken("usb.drives")
        d["disks"][0]["parts"][0].update(part)
        return d

    def test_usb_drives(self):
        self.one("usb.drives", self.usb(letter=""), {"usb_drive_problem"}, "usb.no_letter")
        f = self.one("usb.drives", self.usb(fs="Unknown", letter="E"), {"usb_drive_problem"}, "usb.unreadable")
        self.assertEqual(f.repairs, [], "a damaged drive is never formatted")
        self.assertIn("Do NOT format", f.advice)
        self.assertEqual(run("usb.drives", self.usb(letter="", type="Recovery"), {"usb_drive_problem"}), [], "system partitions stay hidden")
        d = broken("usb.drives", write_protect=1, usbstor=4)
        self.assertEqual({f.id: f.repairs for f in run("usb.drives", d, set())},
                         {"usb.policy_readonly": ["usb.allow_write"], "usb.storage_disabled": ["usb.enable_storage"]})
        d["managed"] = True
        self.assertTrue(all(f.repairs == [] for f in run("usb.drives", d, set())), "company settings are left alone")
        self.one("usb.drives", broken("usb.drives", disks=[]), {"usb_drive_problem"}, "usb.not_seen")
        self.one("usb.drives", broken("usb.drives", phones=[]), {"phone_not_detected"}, "usb.phone_not_seen")

    def test_desktop(self):
        for kw, sym, fid in (({"hide_icons": 1}, set(), "desktop.icons_hidden"), ({"icons_only": 1}, {"desktop_icons"}, "desktop.no_thumbnails"),
                             ({"cache_files": 5, "cache_mb": 300}, {"explorer_slow"}, "desktop.icon_cache"), ({"font_smoothing": "0"}, set(), "desktop.font_smoothing"),
                             ({}, {"blurry_text"}, "desktop.blurry_help"), ({"wallpaper_ok": False}, {"desktop_background"}, "desktop.wallpaper_missing"),
                             ({}, {"default_apps"}, "desktop.default_apps"), ({"desktop_in_onedrive": True}, {"files_lost"}, "desktop.in_onedrive")):
            self.one("desktop.state", broken("desktop.state", **kw), sym, fid)

    def test_activation_games_onedrive_sharing_files(self):
        self.one("system.activation", {"found": True, "status": 5, "reason": "0xC004F034"}, set(), "system.not_activated")
        g = broken("game.settings", background_recording=1, game_mode=0, gpus=[{"name": "GeForce", "hz": 60, "max_hz": 165}, {"name": "Intel UHD", "hz": 0, "max_hz": 0}])
        self.assertEqual(set(ids(run("game.settings", g, {"game_performance"}))), {"game.background_recording", "game.mode_off", "game.low_refresh", "game.two_gpus"})
        for kw, fid in (({"installed": False}, "cloud.not_installed"), ({"signed_in": False}, "cloud.signed_out"), ({"running": False}, "cloud.not_running"), ({}, "cloud.sync_stuck")):
            self.one("cloud.onedrive", broken("cloud.onedrive", **kw), {"onedrive_problem"}, fid)
        d = broken("net.sharing", profiles=[{"name": "Home", "index": 5, "category": "Public"}])
        self.one("net.sharing", d, {"file_sharing"}, "net.public_profile")
        self.assertEqual(run("net.sharing", d, {"no_internet"}), [], "a public network is the safe default and not a fault")
        self.one("net.sharing", d, {"vpn_problem"}, "net.vpn_help")
        self.one("net.sharing", d, {"hotspot_problem"}, "net.hotspot_help")
        self.one("files.locked", {"explorer": 1}, {"file_locked"}, "files.in_use")


class EverydaySafetyTests(unittest.TestCase):
    def test_every_setting_change_can_be_undone(self):
        no_undo = {"usb.assign_letter", "desktop.rebuild_icon_cache", "system.retry_activation", "cloud.start_onedrive", "cloud.reset_onedrive"}
        for r in everyday.REPAIRS:
            if r.id not in no_undo:
                self.assertTrue(r.backup_script and r.rollback_script, r.id)
            if r.admin:
                self.assertNotEqual(r.risk, RISK_SAFE, f"{r.id}: administrator changes always ask first")

    def test_nothing_destructive(self):
        for r in everyday.REPAIRS:
            for bad in ("Format-Volume", "Clear-Disk", "Remove-Partition", "Initialize-Disk", "net user", "slmgr", "/ipk", "Set-MpPreference"):
                self.assertNotIn(bad, r.script, r.id)

    def test_usb_repairs_refuse_other_disks_and_bad_parameters(self):
        for rid in ("usb.assign_letter", "usb.set_online"):
            self.assertIn("This is not a USB drive", REPAIRS[rid].script)
            self.assertFalse(REPAIRS[rid].validate({"disk": "0; Clear-Disk", "partition": 1}))
        self.assertFalse(REPAIRS["power.stop_device_wake"].validate({"device": 'x" & calc'}))


class EverydayEngineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def fix(self, complaint, state, effects, fid):
        r = FakeRunner(state, effects=effects)
        e = Engine(r, History(Path(self.dir) / "h.db"), Settings(Path(self.dir) / "s.json"))
        s = e.diagnose_and_repair(complaint, RecordingUI())
        return r, next((p for p in s.problems if p.finding.id == fid), None)

    def test_real_complaints_end_to_end(self):
        def upd(cid, **kw):
            return lambda st, p: st[cid].update(kw) or {"done": True}
        usb = broken("usb.drives")
        usb["disks"][0]["parts"][0]["letter"] = ""
        cases = [
            ("Windows 10 doesn't shut down properly", "power.sleep", broken("power.sleep", fast_startup=1), "power.fast_startup",
             "power.disable_fast_startup", upd("power.sleep", fast_startup=0)),
            ("my pendrive is not showing", "usb.drives", usb, "usb.no_letter", "usb.assign_letter",
             lambda st, p: st["usb.drives"]["disks"][0]["parts"][0].update(letter="F") or {"letter": "F"}),
            ("desktop icons disappeared", "desktop.state", broken("desktop.state", hide_icons=1), "desktop.icons_hidden", "desktop.show_icons", upd("desktop.state", hide_icons=0)),
            ("low fps in games", "game.settings", broken("game.settings", background_recording=1), "game.background_recording",
             "game.stop_background_recording", upd("game.settings", background_recording=0)),
            ("onedrive not syncing", "cloud.onedrive", broken("cloud.onedrive", running=False), "cloud.not_running", "cloud.start_onedrive", upd("cloud.onedrive", running=True)),
        ]
        for text, cid, state, fid, rid, effect in cases:
            with self.subTest(text):
                st = healthy_state()
                st[cid] = json.loads(json.dumps(state))
                r, p = self.fix(text, st, {rid: effect}, fid)
                self.assertIsNotNone(p, "found")
                self.assertEqual(p.attempts[0].repair_id, rid)
                self.assertEqual(p.outcome, "resolved", p.summary)
                st = healthy_state()
                st[cid] = json.loads(json.dumps(state))
                _, p = self.fix(text, st, {}, fid)
                self.assertNotEqual(p.outcome, "resolved", "a repair that changes nothing is never called a success")


class CheckRegistrationTests(unittest.TestCase):
    def test_all_repairs_named_by_checks_exist(self):
        src = Path(everyday.__file__).read_text(encoding="utf-8")
        for r in everyday.REPAIRS:
            self.assertIn(f'"{r.id}"', src)
        self.assertEqual(len([c for c in CHECKS if c in {x.id for x in everyday.CHECKS}]), len(everyday.CHECKS))


PWSH = os.environ.get("AICD_PWSH")
POWERCFG = """Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)
    Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (Sleep after)
      Minimum Possible Setting: 0x00000000
      Maximum Possible Setting: 0xffffffff
      Possible Settings increment: 0x00000001
      Possible Settings units: Seconds
    Current AC Power Setting Index: 0x00000000
    Current DC Power Setting Index: 0x00000384"""


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "PowerShell 7 not available")
class ScriptRuntimeTests(unittest.TestCase):
    """The real scripts in PowerShell 7 on Linux, with only the Windows commands replaced by realistic answers."""

    def ps(self, script, stubs="", params=None):
        from aicd.core.executor import PowerShellRunner
        return PowerShellRunner().run(stubs + script, params, timeout=60)

    def native(self, text, code=0):
        return "function Get-AicdNative($f, $a) { $global:n += ,($a -join ' '); @{ code = %d; output = @'\n%s\n'@ } }\n" % (code, text)

    def test_sleep_values_are_read(self):
        r = self.ps(CHECKS["power.sleep"].script, self.native(POWERCFG))
        self.assertTrue(r.ok, r.error)
        self.assertEqual((r.data["sleep"]["ac"], r.data["sleep"]["dc"]), (0, 900))
        self.assertIn("power.never_sleeps", ids(run("power.sleep", r.data, {"wont_sleep"})))
        b = self.ps(REPAIRS["power.set_sleep"].backup_script, self.native(POWERCFG))
        self.assertEqual((b.data["ac"], b.data["dc"]), (0, 900), "the old values are saved for undo")

    def test_sleep_change_reports_failure(self):
        self.assertTrue(self.ps(REPAIRS["power.set_sleep"].script, self.native("")).ok)
        r = self.ps(REPAIRS["power.set_sleep"].script, self.native("Access denied", 1))
        self.assertFalse(r.ok)
        self.assertIn("Access denied", r.error)

    USB = """
function Get-Disk { param($Number) [pscustomobject]@{ Number = 1; FriendlyName = 'SanDisk'; BusType = '%s'; Size = 32GB; IsBoot = $false; IsSystem = $false; IsOffline = $false; IsReadOnly = $false; HealthStatus = 'Healthy' } }
function Get-Partition { param($DiskNumber, $PartitionNumber) [pscustomobject]@{ PartitionNumber = 1; DriveLetter = [char]0; Type = 'Basic'; IsHidden = $false; Size = 32GB } }
function Get-Volume { [pscustomobject]@{ FileSystemType = 'FAT32' } }
function Get-CimInstance { [pscustomobject]@{ PartOfDomain = $false; Name = 'x' } }
function Add-PartitionAccessPath { $global:touched = $true }
"""

    def test_usb_without_letter_is_found(self):
        r = self.ps(CHECKS["usb.drives"].script, self.USB % "USB")
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.data["disks"][0]["parts"][0]["letter"] if isinstance(r.data["disks"], list) else r.data["disks"]["parts"][0]["letter"], "")
        self.assertIn("usb.no_letter", ids(run("usb.drives", r.data, {"usb_drive_problem"})))

    def test_usb_repair_refuses_an_internal_disk(self):
        r = self.ps(REPAIRS["usb.assign_letter"].script, self.USB % "NVMe", {"disk": 1, "partition": 1})
        self.assertFalse(r.ok)
        self.assertIn("not a USB drive", r.error)

    def test_other_checks_do_not_crash_without_windows(self):
        for cid in ("signin.state", "desktop.state", "game.settings", "cloud.onedrive", "files.locked"):
            r = self.ps(CHECKS[cid].script, "$env:LOCALAPPDATA = '/tmp'; $env:ProgramFiles = '/tmp'\nfunction Get-CimInstance { }\n")
            self.assertTrue(r.ok, f"{cid}: {r.error}")

    def test_sharing_script_returns_services_and_networks(self):
        r = self.ps(CHECKS["net.sharing"].script, "function Get-CimInstance { }\nfunction Get-NetConnectionProfile { "
                    "[pscustomobject]@{ Name = 'Home'; InterfaceIndex = 5; NetworkCategory = 'Public' } }\n")
        self.assertTrue(r.ok, r.error)
        self.assertIn("net.public_profile", ids(run("net.sharing", r.data, {"file_sharing"})))
        self.assertIn("services", r.data)


class TimeLimitTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "uses sh")
    def test_limit_holds_when_a_helper_keeps_the_output_open(self):
        import subprocess
        import time
        from aicd.core.executor import run_limited
        self.assertEqual(run_limited(["sh", "-c", "echo hi"], 10).stdout, b"hi\n")
        t = time.time()
        with self.assertRaises(subprocess.TimeoutExpired):
            run_limited(["sh", "-c", "sleep 12 & sleep 12"], 1)
        self.assertLess(time.time() - t, 8)


class WindowsSevenTests(unittest.TestCase):
    def test_newer_commands_are_skipped_not_misread(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {"AICD_WINDOWS_VERSION": "6.1"}):
            r = FakeRunner(healthy_state())
            d = tempfile.mkdtemp()
            try:
                e = Engine(r, History(Path(d) / "h.db"), Settings(Path(d) / "s.json"))
                from aicd.core.models import CheckContext
                runs = {c.id: e.run_check(c, CheckContext(True, set(), "")) for c in CHECKS.values() if "windows" in c.platforms}
            finally:
                shutil.rmtree(d, ignore_errors=True)
            skipped = {i for i, x in runs.items() if x.skipped}
            self.assertTrue({"usb.drives", "net.adapters", "security.defender"} <= skipped)
            self.assertFalse({"sys.crashes", "perf.cpu", "audio.services", "storage.volumes", "printer.spooler"} & skipped)
            self.assertLess(len(skipped), 25, sorted(skipped))
        from aicd.platform import too_new_for_this_windows
        self.assertFalse(too_new_for_this_windows(CHECKS["usb.drives"].script), "Windows 10 and 11 skip nothing")


class FoundOnRealWindowsTests(unittest.TestCase):
    """Faults that only a real Windows showed (GitHub-hosted machine, 1.18.0)."""

    def test_unused_enrollment_entries_do_not_mean_a_company_computer(self):
        self.assertIn("$e.UPN", CHECKS["browser.policies"].script)
        self.assertIn("EnrollmentState -eq 1", CHECKS["browser.policies"].script)

    def test_never_scanned_value_fits(self):
        from aicd.monitor.health import SNAPSHOT_SCRIPT
        for script in (CHECKS["security.defender"].script, SNAPSHOT_SCRIPT):
            self.assertNotRegex(script, r"\[int\]\$\w+\.(AntivirusSignatureAge|QuickScanAge)")
        fs = run("security.defender", {**healthy_state()["security.defender"], "quick_age": 4294967295, "full_age": 4294967295}, {"virus_suspected"})
        self.assertFalse(any("4294967295" in f.detail for f in fs))

    def test_desktop_icons_change_through_the_desktop_itself(self):
        r = REPAIRS["desktop.show_icons"]
        self.assertIn("0x7402", r.script)
        self.assertNotIn("Stop-Process", r.script, "no Explorer restart needed")
        self.assertTrue(r.rollback_script.endswith("Set-AicdDesktopIcons 0"))


if __name__ == "__main__":
    unittest.main()
