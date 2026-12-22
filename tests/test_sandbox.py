"""Windows Sandbox repair self-test: refuses outside the sandbox, scenarios are coherent, .wsb file is valid."""
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from aicd import sandbox
from aicd.modules import CHECKS
from aicd.nlp.classifier import SymptomClassifier


class SandboxTests(unittest.TestCase):
    def test_refuses_on_a_real_computer(self):
        r = mock.Mock()
        with mock.patch.dict(os.environ, {"USERNAME": "testuser"}):
            with self.assertRaises(PermissionError):
                sandbox.run_selftest(Path(tempfile.mkdtemp()), runner=r)
        r.run.assert_not_called()

    def test_not_sandbox_on_other_systems_even_with_that_user_name(self):
        with mock.patch.dict(os.environ, {"USERNAME": "WDAGUtilityAccount"}), mock.patch.object(sandbox.sys, "platform", "linux"):
            self.assertFalse(sandbox.in_sandbox())
        with mock.patch.dict(os.environ, {"USERNAME": "WDAGUtilityAccount"}), mock.patch.object(sandbox.sys, "platform", "win32"):
            self.assertTrue(sandbox.in_sandbox())

    def test_each_complaint_reaches_the_check_that_finds_it(self):
        from aicd.modules import checks_for
        cls = SymptomClassifier()
        owner = {"service.disabled": "printer", "net.broken_proxy": "network", "camera.privacy_blocked": "camera",
                 "browser.hijack_policies": "browser"}
        for sc in sandbox.SCENARIOS:
            c = cls.classify(sc.complaint)
            cats = {x for x, s in c.categories if s >= 0.5}
            self.assertIn(owner[sc.expect], cats, sc.complaint)

    def test_selftest_runs_scenarios_inside_sandbox(self):
        from aicd.core.models import OUTCOME_RESOLVED, Finding, ProblemReport
        broke = []

        class Runner:
            admin = True
            def run(self, script, params=None, timeout=60, **kw):
                broke.append(script)
                return mock.Mock(ok=True, data={"done": True}, error="")

        class FakeEngine:
            def __init__(self, *a):
                pass
            def diagnose_and_repair(self, text, ui):
                sc = next(s for s in sandbox.SCENARIOS if s.complaint == text)
                f = Finding(sc.expect, "t", "d", "x")
                return mock.Mock(problems=[ProblemReport(f, OUTCOME_RESOLVED, [], "fixed")])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sandbox, "in_sandbox", return_value=True):
            out = sandbox.run_selftest(Path(d), runner=Runner(), engine_factory=FakeEngine)
            self.assertTrue((Path(d) / "selftest.json").exists())
        self.assertEqual(out["passed"], len(sandbox.SCENARIOS))
        self.assertEqual(len(broke), len(sandbox.SCENARIOS))
        self.assertIn("passed", sandbox.summary_text(out))

    def test_wsb_file_maps_build_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            wsb = sandbox.make_wsb(Path(d) / "build & co", Path(d) / "res", Path(d) / "t.wsb")
            root = ET.fromstring(wsb.read_text(encoding="utf-8"))
            maps = root.findall("./MappedFolders/MappedFolder")
            self.assertEqual([m.find("ReadOnly").text for m in maps], ["true", "false"])
            self.assertIn("build & co", maps[0].find("HostFolder").text)
            self.assertIn("--sandbox-selftest", root.find("./LogonCommand/Command").text)


if __name__ == "__main__":
    unittest.main()
