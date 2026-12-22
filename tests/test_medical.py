"""Doctor areas, computer medical history (repeated problems), exports and report list."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from aicd.config import Settings
from aicd.core.history import History
from aicd.core.models import Finding
from aicd.core.report import export_medical_record, list_reports, medical_record
from aicd.engine.engine import Engine
from tests.fakes import FakeRunner, healthy_state
from tests.test_engine import RecordingUI


class MedicalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / "h.db")
        self.settings = Settings(Path(self.tmp.name) / "s.json")

    def tearDown(self):
        self.tmp.cleanup()

    def muted(self):
        st = healthy_state()
        st["audio.endpoints"]["endpoints"][0]["muted"] = True
        return st

    def test_area_doctor_runs_only_its_areas(self):
        r = FakeRunner()
        s = Engine(r, self.history, self.settings).diagnose_and_repair("Security Doctor", RecordingUI(),
                                                                       areas=["security", "browser"])
        ran = {i for k, i, _ in r.calls if k == "check"}
        self.assertTrue(ran)
        self.assertTrue(all(i.startswith(("security.", "browser.")) for i in ran), ran)
        self.assertEqual(s.overall, "healthy")

    def test_area_doctor_finds_and_fixes_in_its_area(self):
        r = FakeRunner(self.muted())
        s = Engine(r, self.history, self.settings).diagnose_and_repair("Sound & Screen", RecordingUI(),
                                                                       areas=["audio", "display", "camera"])
        self.assertIn(("repair", "audio.unmute"), [c[:2] for c in r.calls])
        self.assertEqual(s.overall, "resolved")

    def test_problem_that_comes_back_is_recognised(self):
        summaries = []
        for _ in range(3):
            s = Engine(FakeRunner(self.muted()), self.history, self.settings).diagnose_and_repair("no sound", RecordingUI())
            summaries.append(next(p for p in s.problems if p.finding.id == "audio.muted").summary)
            time.sleep(0.01)
        self.assertNotIn("time(s) before", summaries[0])
        self.assertIn("found 1 time(s) before", summaries[1])
        self.assertIn("Unmute", summaries[1])
        self.assertIn("found 2 time(s) before", summaries[2])
        self.assertIn("keeps coming back", summaries[2])
        rec = self.history.recurring()
        self.assertEqual((rec[0]["finding_id"], rec[0]["n"]), ("audio.muted", 3))

    def test_medical_record_export_and_report_list(self):
        Engine(FakeRunner(self.muted()), self.history, self.settings).diagnose_and_repair("no sound", RecordingUI())
        page = medical_record(self.history, words=[("Speakers", "[x]")])
        self.assertIn("All sessions", page)
        self.assertIn("no sound", page)
        folder = Path(self.tmp.name) / "reports"
        html, raw = export_medical_record(self.history, folder)
        data = json.loads(raw.read_text(encoding="utf-8"))
        self.assertEqual(len(data["sessions"]), 1)
        kinds = [r["kind"] for r in list_reports(folder)]
        self.assertEqual(sorted(kinds), ["Medical history", "Medical history"])
        self.assertEqual(list_reports(Path(self.tmp.name) / "missing"), [])

    def test_delete_everything_or_keep_undo(self):
        sid = self.history.start_session("x", [])
        self.history.save_backup("camera.allow", "k", {}, {}, sid)
        self.history.clear()
        self.assertEqual(self.history.list_sessions(), [])
        self.assertEqual(len(self.history.list_backups()), 1, "undo backups kept by default")
        self.history.clear(everything=True)
        self.assertEqual(self.history.list_backups(), [])


if __name__ == "__main__":
    unittest.main()
