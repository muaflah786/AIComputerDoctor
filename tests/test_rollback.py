"""Phase 5: driver rollback — explicit confirmation, restore point, recorded previous state, independent check."""
import copy
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.core.models import RISK_DISRUPTIVE  # noqa: E402
from aicd.engine.engine import Engine, SilentUI  # noqa: E402
from aicd.engine.explain import repair_card  # noqa: E402
from aicd.modules import CHECKS, REPAIRS  # noqa: E402
from aicd.modules.drivers import _valid_rollback, older_packages  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402
from tests.test_analyzers import ids, run  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402

PWSH = os.environ.get("AICD_PWSH")
ID = "PCI\\VEN_8086&DEV_2723\\4&1"


def pkg(inf, version, date="01/10/2026", signer="Microsoft Windows Hardware Compatibility Publisher", provider="Intel"):
    return {"Driver Name": inf, "Original Name": "netwtw.inf", "Provider Name": provider, "Class Name": "Net",
            "Driver Version": f"{date} {version}", "Signer Name": signer}


def device(code=10, installed="", version="23.40.0.4", inf="oem42.inf", packages=None):
    return {"instance_id": ID, "id": ID, "name": "Intel Wi-Fi 6 AX200", "cls": "Net", "code": code, "installed": installed,
            "hardware_ids": ["PCI\\VEN_8086&DEV_2723&SUBSYS_00848086", "PCI\\VEN_8086&DEV_2723"],
            "inf": inf, "version": version, "provider": "Intel", "date": "2026-12-01",
            "packages": packages if packages is not None else
            [pkg("oem42.inf", "23.40.0.4", "12/01/2026"), pkg("oem17.inf", "22.250.1.2", "06/15/2026"),
             pkg("oem9.inf", "21.0.0.1", "01/01/2025")]}


class OlderPackageTests(unittest.TestCase):
    def test_lists_older_signed_store_packages_newest_first(self):
        d = device(packages=[pkg("oem42.inf", "23.40.0.4"), pkg("oem9.inf", "21.0.0.1"), pkg("oem17.inf", "22.250.1.2"),
                             pkg("oem50.inf", "24.0.0.0"), pkg("oem3.inf", "20.0.0.0", signer=""),
                             pkg("netwtw.inf", "19.0.0.0"), {"Driver Name": "oem7.inf", "Driver Version": "garbage"}])
        self.assertEqual([o["inf"] for o in older_packages(d)], ["oem17.inf", "oem9.inf"],
                         "current, newer, unsigned, non-store and unreadable packages are left out")

    def test_validation(self):
        good = {"inf": "oem17.inf", "hardware_id": "PCI\\X", "instance_id": ID, "current_inf": "oem42.inf"}
        self.assertTrue(_valid_rollback(good))
        for bad in ({"inf": "..\\evil.inf"}, {"inf": "C:\\x\\oem1.inf"}, {"hardware_id": ""}, {"current_inf": "oem17.inf"}):
            self.assertFalse(_valid_rollback({**good, **bad}), bad)


class RollbackAnalysisTests(unittest.TestCase):
    def test_device_with_problem_gets_rollback(self):
        fs = run("drv.rollback", {"devices": [device()]}, {"wifi_problem"})
        self.assertEqual(ids(fs), ["driver.rollback_available"])
        p = fs[0].params
        self.assertEqual((p["inf"], p["version"], p["current_version"], p["code"]), ("oem17.inf", "22.250.1.2", "23.40.0.4", 10))
        self.assertEqual(p["hardware_id"], "PCI\\VEN_8086&DEV_2723&SUBSYS_00848086")
        self.assertIn("22.250.1.2", fs[0].detail)

    def test_recent_change_only_when_complaint_matches(self):
        from datetime import datetime, timedelta
        recent = (datetime.now().astimezone() - timedelta(days=3)).isoformat()
        self.assertEqual(ids(run("drv.rollback", {"devices": [device(code=0, installed=recent)]}, {"wifi_problem"})),
                         ["driver.rollback_available"])
        self.assertEqual(ids(run("drv.rollback", {"devices": [device(code=0, installed=recent)]}, {"no_sound"})), [],
                         "a Wi-Fi driver is not rolled back for a sound complaint")
        old = (datetime.now().astimezone() - timedelta(days=60)).isoformat()
        self.assertEqual(ids(run("drv.rollback", {"devices": [device(code=0, installed=old)]}, {"wifi_problem"})), [])

    def test_nothing_without_an_older_package(self):
        self.assertEqual(ids(run("drv.rollback", {"devices": [device(packages=[pkg("oem42.inf", "23.40.0.4")])]},
                                 {"wifi_problem"})), [])

    def test_repair_is_disruptive_admin_and_card_explains_recovery(self):
        r = REPAIRS["driver.rollback"]
        self.assertEqual(r.risk, RISK_DISRUPTIVE)
        self.assertTrue(r.admin and r.backup_script and r.rollback_script and r.verify)
        f = run("drv.rollback", {"devices": [device()]}, {"wifi_problem"})[0]
        card = repair_card(f, r, {k: v for k, v in f.params.items() if not k.startswith("_")}, True)
        self.assertIn("23.40.0.4", card.recovery)
        self.assertIn("System Restore point", card.recovery)
        self.assertIn("device api", card.verification.lower())
        self.assertIn("nothing is downloaded", card.change)


class RollbackEngineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.state = healthy_state()
        self.state["drv.rollback"] = {"devices": [device()], "pnputil": True}

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def engine(self, r):
        return Engine(r, History(Path(self.dir) / "h.db"), Settings(Path(self.dir) / "s.json"))

    @staticmethod
    def roll_back(state, params):
        d = state["drv.rollback"]["devices"][0]
        d.update(inf=params["inf"], version=params["version"], code=0)
        for dev in state.get("drv.problems", {}).get("problems", []) or []:
            dev["code"] = 0
        return {"reboot": False, "inf": params["inf"], "version": params["version"]}

    def repair(self, r, ui):
        e = self.engine(r)
        s = e.diagnose("my wifi stopped working after a driver update", ui)
        f = next(f for f in s.findings if f.id == "driver.rollback_available")
        return e, e.attempt_repair(1, f, REPAIRS["driver.rollback"], e_ctx(), ui)[0]

    def test_rollback_confirmed_restore_point_backup_verified(self):
        r = FakeRunner(self.state, effects={"driver.rollback": self.roll_back})
        ui = RecordingUI()
        e, att = self.repair(r, ui)
        self.assertEqual(att.outcome, "resolved", att.message)
        self.assertEqual(att.verified_by, "probe_passed")
        kinds = [c[:2] for c in r.calls]
        self.assertIn(("snapshot", "restore_point"), kinds, "restore point first")
        self.assertLess(kinds.index(("snapshot", "restore_point")), kinds.index(("backup", "driver.rollback")))
        self.assertLess(kinds.index(("backup", "driver.rollback")), kinds.index(("repair", "driver.rollback")))
        self.assertIn("driver.rollback", [c[1] for c in ui.confirms], "asked before")
        self.assertIn("22.250.1.2", att.message)

    def test_never_without_explicit_yes(self):
        r = FakeRunner(self.state, effects={"driver.rollback": self.roll_back})
        e = self.engine(r)
        e.settings.set("auto_repair_safe", True)
        att = self.repair(r, SilentUI())[1]
        self.assertEqual(att.outcome, "declined")
        self.assertNotIn(("repair", "driver.rollback"), [c[:2] for c in r.calls])

    def test_driver_did_not_change_is_failure_and_undone(self):
        r = FakeRunner(self.state, effects={"driver.rollback": lambda st, p: {"reboot": False}})
        att = self.repair(r, RecordingUI())[1]
        self.assertEqual(att.outcome, "failed")
        self.assertIn("did not take effect", att.message)
        self.assertTrue(att.rolled_back)
        self.assertIn(("rollback", "driver.rollback"), [c[:2] for c in r.calls])

    def test_changed_but_device_still_broken_is_partial(self):
        def half(state, params):
            state["drv.rollback"]["devices"][0].update(inf=params["inf"], version=params["version"])
            return {"reboot": False}
        r = FakeRunner(self.state, effects={"driver.rollback": half})
        att = self.repair(r, RecordingUI())[1]
        self.assertNotEqual(att.outcome, "resolved")
        self.assertIn("still reports problem code 10", att.message)

    def test_restart_needed(self):
        r = FakeRunner(self.state, effects={"driver.rollback": lambda st, p: {"reboot": True}})
        att = self.repair(r, RecordingUI())[1]
        self.assertEqual(att.outcome, "reboot_required")


def e_ctx():
    from aicd.core.models import CheckContext
    return CheckContext(is_admin=True, symptoms={"wifi_problem", "driver_problem"}, text="")


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "PowerShell 7 not available")
class RollbackScriptRuntimeTests(unittest.TestCase):
    def test_scan_runs_without_windows(self):
        from aicd.core.executor import PowerShellRunner
        res = PowerShellRunner().run(CHECKS["drv.rollback"].script, timeout=120)
        self.assertTrue(res.ok, res.error)
        self.assertIn("devices", res.data)

    def test_repair_refuses_non_store_inf_before_touching_anything(self):
        from aicd.core.executor import PowerShellRunner
        stub = ("function Get-CimInstance { [pscustomobject]@{ InfName = 'oem42.inf'; DriverVersion = '1' } }\n")
        res = PowerShellRunner().run(stub + REPAIRS["driver.rollback"].script,
                                     {"instance_id": ID, "hardware_id": "PCI\\X", "inf": "..\\evil.inf",
                                      "current_inf": "oem42.inf"}, timeout=60)
        self.assertFalse(res.ok)
        self.assertIn("Not a driver store package", res.error)

    def test_repair_refuses_when_driver_changed_since_check(self):
        from aicd.core.executor import PowerShellRunner
        stub = ("function Get-CimInstance { [pscustomobject]@{ InfName = 'oem99.inf'; DriverVersion = '1' } }\n")
        res = PowerShellRunner().run(stub + REPAIRS["driver.rollback"].script,
                                     {"instance_id": ID, "hardware_id": "PCI\\X", "inf": "oem17.inf",
                                      "current_inf": "oem42.inf"}, timeout=60)
        self.assertFalse(res.ok)
        self.assertIn("changed since the check", res.error)


if __name__ == "__main__":
    unittest.main()
