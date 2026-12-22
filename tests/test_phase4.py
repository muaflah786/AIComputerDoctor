"""Phase 4: monitoring off by default with pause/stop, named start-up delays, change timeline."""
import copy
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.engine import rootcause  # noqa: E402
from aicd.engine.engine import Engine  # noqa: E402
from aicd.modules import CHECKS  # noqa: E402
from aicd.modules.performance import boot_culprits  # noqa: E402
from aicd.monitor import control  # noqa: E402
from aicd.monitor.health import HealthMonitor  # noqa: E402
from aicd.monitor.watch import Watcher, background_step  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402
from tests.test_analyzers import ids, run  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402

PWSH = os.environ.get("AICD_PWSH")


class TempDir(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class MonitoringControlTests(TempDir):
    def test_off_by_default(self):
        s = Settings(self.dir / "s.json")
        self.assertEqual(control.state(s), control.OFF)
        self.assertIn("Off", control.describe(s))

    def test_old_settings_file_migrates_to_off(self):
        p = self.dir / "s.json"
        p.write_text(json.dumps({"monitor_enabled": True, "start_with_windows": False}))
        self.assertEqual(control.state(Settings(p)), control.OFF, "old default 'on' was not a choice")
        p.write_text(json.dumps({"monitor_enabled": True, "start_with_windows": True}))
        self.assertEqual(control.state(Settings(p)), control.ON, "they had chosen to keep watching")

    def test_pause_resume_stop(self):
        s = Settings(self.dir / "s.json")
        control.turn_on(s)
        self.assertEqual(control.state(s), control.ON)
        control.pause(s, 1, now=1000.0)
        self.assertEqual(control.state(s, now=1000.0 + 1800), control.PAUSED)
        self.assertEqual(control.state(s, now=1000.0 + 3601), control.ON, "a timed pause ends by itself")
        control.pause(s, None)
        self.assertEqual(control.state(s, now=10 ** 12), control.PAUSED, "paused until resumed")
        control.resume(s)
        self.assertEqual(control.state(s), control.ON)
        s.set("start_with_windows", True)
        control.turn_off(s)
        self.assertEqual(control.state(s), control.OFF)
        self.assertFalse(s.get("start_with_windows"), "stop also ends watching after sign-in")
        self.assertEqual(control.state(Settings(self.dir / "s.json")), control.OFF, "choice is saved")

    def test_what_is_monitored_matches_snapshot(self):
        from aicd.monitor.health import SNAPSHOT_SCRIPT
        for word in ("FreeSpace", "HealthStatus", "Id = 1000", "ConfigManagerErrorCode", "Win32_Service",
                     "Get-MpComputerStatus", "LoadPercentage"):
            self.assertIn(word, SNAPSHOT_SCRIPT)
        self.assertEqual(len(control.WHAT_IS_MONITORED), 7)
        self.assertNotIn("Invoke-WebRequest", SNAPSHOT_SCRIPT, "monitoring sends nothing over the internet")

    def test_background_watcher_respects_choice(self):
        s = Settings(self.dir / "s.json")
        r = FakeRunner(healthy_state())
        from aicd.monitor.watch import WatchStore
        w = Watcher(r, s, store=WatchStore(self.dir / "w.db"))
        calls = []
        w.round = lambda: calls.append(1)
        self.assertEqual(background_step(w, s), "stop")
        control.turn_on(s)
        self.assertEqual(background_step(w, s), "ran")
        control.pause(s, 24)
        self.assertEqual(background_step(w, s), "paused")
        self.assertEqual(len(calls), 1)

    def test_in_window_monitor_skips_rounds_while_paused(self):
        r = FakeRunner(healthy_state())
        m = HealthMonitor(r, 5)
        m.interval = 0.01
        reports = []
        m.on_report = reports.append
        m.gate = lambda: False
        m.start()
        threading.Event().wait(0.15)
        m.stop()
        self.assertEqual(reports, [], "paused: no snapshot taken")


def culprit(kid, name, delay, friendly="", time="2026-12-01T08:00:00"):
    return {"id": kid, "name": name, "friendly": friendly, "degradation": delay, "total": delay * 2, "time": time}


class BootCulpritTests(unittest.TestCase):
    def data(self, culprits, items=None, boot=(95000, 100000)):
        d = copy.deepcopy(healthy_state()["perf.startup"])
        d["culprits"] = culprits
        d["boot_ms"] = list(boot)
        if items is not None:
            d["items"] = items
        return d

    def test_groups_and_ranks(self):
        g = boot_culprits({"culprits": [culprit(101, "C:\\a\\Updater.exe", 4000), culprit(101, "C:\\a\\Updater.exe", 6000),
                                         culprit(102, "badnet.sys", 3000, "Bad Network Driver"), culprit(101, "x.exe", 0)]})
        self.assertEqual([x["name"] for x in g], ["C:\\a\\Updater.exe", "badnet.sys"])
        self.assertEqual(g[0]["count"], 2)
        self.assertEqual(g[0]["avg_ms"], 5000)
        self.assertEqual(g[1]["kind"], "driver")

    def test_names_culprit_and_offers_its_startup_item(self):
        items = [{"name": "Updater", "command": "\"C:\\a\\Updater.exe\" /bg", "hive": "HKCU", "sub": "Run", "enabled": True},
                 {"name": "OneDrive", "command": "onedrive.exe", "hive": "HKCU", "sub": "Run", "enabled": True}]
        fs = run("perf.startup", self.data([culprit(101, "C:\\a\\Updater.exe", 8000), culprit(102, "badnet.sys", 3000, "Bad Network Driver")], items),
                 {"slow_startup"})
        f = next(f for f in fs if f.id == "perf.boot_culprits")
        self.assertIn("Updater.exe", f.title)
        self.assertIn("Bad Network Driver", f.title)
        self.assertIn("8 s extra", f.detail)
        self.assertEqual(f.repairs, ["perf.disable_startup"])
        self.assertEqual([c["value"] for c in f.params["_choices"]["items"]], ["HKCU|Run|Updater"], "only the measured culprit")
        self.assertIn("driver", f.advice)

    def test_driver_only_gives_advice_not_repair(self):
        fs = run("perf.startup", self.data([culprit(102, "badnet.sys", 5000, "Bad Network Driver")]), {"slow_startup"})
        f = next(f for f in fs if f.id == "perf.boot_culprits")
        self.assertEqual(f.repairs, [])
        self.assertIn("Windows Update", f.advice)

    def test_small_delays_or_unrelated_complaint_ignored(self):
        fs = run("perf.startup", self.data([culprit(101, "x.exe", 900)]), {"slow_startup"})
        self.assertNotIn("perf.boot_culprits", ids(fs), "under 1.5 s is normal")
        fs = run("perf.startup", self.data([culprit(101, "x.exe", 5000)], boot=(30000,)), {"no_sound"})
        self.assertNotIn("perf.boot_culprits", ids(fs), "fast start-up and another complaint")

    def test_root_cause_orders_culprits_first(self):
        items = [{"name": f"App{i}", "command": f"app{i}.exe", "hive": "HKCU", "sub": "Run", "enabled": True} for i in range(9)]
        fs = run("perf.startup", self.data([culprit(101, "app3.exe", 7000)], items), {"slow_startup"})
        order = rootcause.correlate(fs)
        self.assertEqual(order[0].id, "perf.boot_culprits")
        load = next(f for f in order if f.id == "perf.startup_load")
        self.assertEqual(load.explained_by, order[0].key)


def change(t, kind, name):
    return {"time": t, "kind": kind, "name": name}


def problem(t, kind="bluescreen", name=""):
    return {"time": t, "kind": kind, "name": name}


class TimelineTests(unittest.TestCase):
    def data(self, changes, problems):
        return {"days": 30, "now": "2026-12-20T12:00:00", "changes": changes, "problems": problems}

    def test_timeline_lists_changes(self):
        fs = run("sys.timeline", copy.deepcopy(healthy_state()["sys.timeline"]), {"bsod"})
        self.assertEqual(ids(fs), ["sys.change_timeline"])
        self.assertIn("KB5099999", fs[0].detail)
        self.assertIn("VLC", fs[0].detail)
        self.assertEqual(fs[0].severity, "info")

    def test_problems_right_after_driver_install(self):
        d = self.data([change("2026-12-10T09:00:00", "program_day", "VLC"),
                       change("2026-12-14T18:00:00", "driver", "Contoso Wi-Fi Adapter"),
                       change("2026-12-14T19:00:00", "update", "KB5099999")],
                      [problem("2026-12-15T10:00:00"), problem("2026-12-17T21:00:00", "unexpected_shutdown")])
        fs = run("sys.timeline", d, {"bsod"})
        f = next(f for f in fs if f.id == "sys.changed_before_problem")
        self.assertTrue(f.title.endswith("Contoso Wi-Fi Adapter, KB5099999"), f.title)   # driver ranked first
        self.assertNotIn("VLC", f.title, "more than 3 days before")
        self.assertIn("not proof", f.detail)
        self.assertIn("Roll Back Driver", f.advice)
        self.assertEqual(f.repairs, [], "nothing is changed automatically")

    def test_no_link_when_problems_start_with_the_record(self):
        d = self.data([change("2026-11-21T09:00:00", "driver", "X")],
                      [problem("2026-11-21T12:00:00"), problem("2026-11-25T12:00:00")])
        self.assertNotIn("sys.changed_before_problem", ids(run("sys.timeline", d, {"bsod"})))

    def test_no_link_for_single_problem_or_no_recent_change(self):
        d = self.data([change("2026-12-14T18:00:00", "driver", "X")], [problem("2026-12-15T10:00:00")])
        self.assertNotIn("sys.changed_before_problem", ids(run("sys.timeline", d, {"bsod"})))
        d = self.data([change("2026-12-01T18:00:00", "driver", "X")],
                      [problem("2026-12-15T10:00:00"), problem("2026-12-16T10:00:00")])
        self.assertNotIn("sys.changed_before_problem", ids(run("sys.timeline", d, {"bsod"})))

    def test_program_crashes_after_update_but_not_many_programs(self):
        crashes = [problem(f"2026-12-1{i}T10:00:00", "app_crash", "photos.exe") for i in (5, 6, 7)]
        d = self.data([change("2026-12-14T08:00:00", "update", "Photos 2026.12")], crashes)
        f = next(f for f in run("sys.timeline", d, {"app_crash"}) if f.id == "sys.changed_before_problem")
        self.assertIn("program crashes", f.title)
        many = [problem(f"2026-12-15T1{i}:00:00", "app_crash", f"app{i}.exe") for i in range(5)]
        d = self.data([change("2026-12-14T08:00:00", "update", "U")], many)
        self.assertNotIn("sys.changed_before_problem", ids(run("sys.timeline", d, {"app_crash"})))

    def test_duplicate_program_entries_merged(self):
        d = self.data([change("2026-12-12T15:00:00", "program", "VLC"), change("2026-12-12T00:00:00", "program_day", "VLC")], [])
        f = run("sys.timeline", d, {"bsod"})[0]
        self.assertEqual(f.detail.count("VLC"), 1)

    def test_engine_runs_timeline_for_blue_screens(self):
        d = tempfile.mkdtemp()
        try:
            st = healthy_state()
            st["sys.timeline"] = self.data([change("2026-12-14T18:00:00", "driver", "Contoso Wi-Fi Adapter")],
                                           [problem("2026-12-15T10:00:00"), problem("2026-12-16T10:00:00")])
            e = Engine(FakeRunner(st), History(Path(d) / "h.db"), Settings(Path(d) / "s.json"))
            s = e.diagnose("my computer keeps getting blue screens", RecordingUI())
            self.assertIn("sys.timeline", [c.check_id for c in s.check_runs])
            self.assertIn("sys.changed_before_problem", [f.id for f in s.findings])
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "PowerShell 7 not available")
class Phase4ScriptRuntimeTests(unittest.TestCase):
    """The real scripts run in PowerShell 7 on Linux: Windows event logs are absent, so they must still return data."""

    def run_script(self, cid):
        from aicd.core.executor import PowerShellRunner
        return PowerShellRunner().run(CHECKS[cid].script, timeout=120)

    def test_timeline_script_runs(self):
        res = self.run_script("sys.timeline")
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data["days"], 30)
        self.assertIn("now", res.data)
        run("sys.timeline", res.data, {"bsod"})

    def test_startup_script_runs(self):
        res = self.run_script("perf.startup")
        self.assertTrue(res.ok, res.error)
        self.assertIn("culprits", res.data)
        run("perf.startup", res.data, {"slow_startup"})


if __name__ == "__main__":
    unittest.main()
