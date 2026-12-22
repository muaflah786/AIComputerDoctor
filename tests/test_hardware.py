"""Hardware doctor: honest findings from hardware inventory, WHEA errors and memory test results."""
import copy
import unittest

from aicd.core.models import CheckContext
from aicd.modules import CHECKS
from aicd.modules.hardware import component_summary
from tests.fakes import healthy_state

GB = 1024 ** 3


def run(cid, data, symptoms=("hardware_problem",)):
    return CHECKS[cid].analyze(data, CheckContext(symptoms=set(symptoms)))


class HardwareTests(unittest.TestCase):
    def setUp(self):
        self.st = healthy_state()

    def test_healthy_hardware_has_no_problems(self):
        self.assertEqual(run("hw.inventory", self.st["hw.inventory"]), [])
        found = run("hw.errors", self.st["hw.errors"], ("bsod",))
        self.assertEqual([f.id for f in found], ["hw.memory_untested"], "only a suggestion to test the memory")
        self.assertEqual(found[0].severity, "info")

    def test_fatal_whea_error_is_suspected_hardware_fault(self):
        d = {"whea": [{"id": 18, "level": 2, "time": "2026-12-10 10:00",
                       "text": "A fatal hardware error has occurred. Component: Memory"}], "memory_tests": []}
        f = next(x for x in run("hw.errors", d) if x.id == "hw.fatal_errors")
        self.assertTrue(f.hardware)
        self.assertEqual(f.repairs, [], "software must not pretend to repair hardware")
        self.assertIn("memory", f.detail)
        self.assertIn("Suspected", f.detail)

    def test_few_corrected_errors_are_ignored_many_are_reported(self):
        one = {"id": 19, "level": 3, "time": "t", "text": "A corrected hardware error has occurred. Component: Processor Core"}
        self.assertEqual([x.id for x in run("hw.errors", {"whea": [one] * 3, "memory_tests": [{"id": 1201, "time": "t",
                          "text": "The Windows Memory Diagnostic tested the computer's memory and detected no errors"}]})],
                         ["hw.memory_ok"])
        found = run("hw.errors", {"whea": [one] * 8, "memory_tests": []})
        self.assertIn("hw.corrected_errors", [x.id for x in found])

    def test_memory_test_errors_are_confirmed(self):
        d = {"whea": [], "memory_tests": [{"id": 1202, "time": "2026-12-01 09:00",
             "text": "The Windows Memory Diagnostic tested the computer's memory and detected hardware errors."}]}
        f = run("hw.errors", d)[0]
        self.assertEqual((f.id, f.severity), ("hw.memory_faulty", "critical"))
        self.assertGreaterEqual(f.confidence, 0.9)
        self.assertIn("Confirmed", f.detail)

    def test_little_memory_and_slowed_processor_and_gpu_error(self):
        d = copy.deepcopy(self.st["hw.inventory"])
        d["ram_total"] = 3 * GB
        d["cpus"][0].update(max_mhz=2400, current_mhz=800, load=95)
        d["gpus"][0]["code"] = 43
        ids = {f.id: f for f in run("hw.inventory", d)}
        self.assertTrue(ids["hw.little_memory"].hardware)
        self.assertIn("Possible cause", ids["hw.cpu_slowed"].advice)
        self.assertIn("43", ids["hw.gpu_error"].detail)

    def test_fans_reported_or_unknown(self):
        inv = copy.deepcopy(self.st["hw.inventory"])
        fan = lambda rows: next(r for r in rows if r["part"] == "Fans")
        self.assertEqual(fan(component_summary(inv, None))["status"], "Unknown", "no fan data: never guessed")
        inv["fans"] = [{"name": "CPU fan", "status": "OK"}, {"name": "Case fan", "status": "Degraded"}]
        row = fan(component_summary(inv, None))
        self.assertEqual(row["status"], "Problem reported")
        self.assertIn("Case fan", row["info"])
        inv["fans"] = {"name": "CPU fan", "status": "OK"}          # PowerShell sends one item as an object
        self.assertEqual(fan(component_summary(inv, None))["status"], "No errors reported")

    def test_summary_shows_unknown_instead_of_inventing(self):
        self.assertEqual(component_summary(None, None)[0]["status"], "Unknown")
        rows = component_summary(self.st["hw.inventory"], {"whea": [], "memory_tests": []})
        parts = [r["part"] for r in rows]
        for p in ("Computer", "Processor", "Memory (RAM)", "Graphics", "Firmware (BIOS/UEFI)", "Motherboard"):
            self.assertIn(p, parts)
        mem = next(r for r in rows if r["part"] == "Memory (RAM)")
        self.assertIn("16.0 GB in 2 module(s) of 2 slots", mem["info"])
        inv = copy.deepcopy(self.st["hw.inventory"])
        inv["secure_boot"] = None
        fw = next(r for r in component_summary(inv, None) if r["part"].startswith("Firmware"))
        self.assertEqual(fw["status"], "Secure Boot unknown")

    def test_hardware_words_reach_the_hardware_checks(self):
        from aicd.nlp.classifier import SymptomClassifier
        from aicd.modules import checks_for
        cls = SymptomClassifier().classify("is my ram faulty")
        ids = {c.id for c in checks_for([c for c, _ in cls.categories], {s for s, _ in cls.symptoms})}
        self.assertTrue({"hw.inventory", "hw.errors"} <= ids)
        self.assertFalse(any(i.startswith(("printer.", "browser.", "camera.")) for i in ids), "targeted, not everything")



class OverviewTests(unittest.TestCase):
    def test_overview_runs_only_hardware_checks_and_is_honest(self):
        from aicd.modules.hardware import OVERVIEW_CHECKS, hardware_overview
        from tests.fakes import FakeRunner
        r = FakeRunner()
        rows, findings = hardware_overview(r)
        self.assertEqual({i for _, i, _ in r.calls}, set(OVERVIEW_CHECKS))
        self.assertFalse(any(k == "repair" for k, _, _ in r.calls), "read-only")
        parts = {x["part"]: x for x in rows}
        self.assertIn("Disk (SSD)", parts)
        self.assertEqual(parts["Battery"]["status"], "Info")
        self.assertIn("48", parts["Temperature"]["info"])
        self.assertEqual(findings, [])

    def test_missing_readings_show_unknown(self):
        from aicd.modules.hardware import hardware_overview
        from tests.fakes import FakeRunner
        r = FakeRunner(fail_checks=("storage.health", "power.thermal", "hw.inventory"))
        rows, _ = hardware_overview(r)
        statuses = {x["part"]: x["status"] for x in rows}
        self.assertEqual(statuses["Disks"], "Unknown")
        self.assertEqual(statuses["Temperature"], "Unknown")
        self.assertEqual(statuses["Hardware details"], "Unknown")


if __name__ == "__main__":
    unittest.main()
