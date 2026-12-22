"""Step 5: restore point before big repairs, undo of a whole session, technician report, history upgrade."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from aicd.config import Settings
from aicd.core.history import History
from aicd.core.models import OUTCOME_DECLINED, CheckContext, Finding
from aicd.core.report import certainty, make_redactor, save_technician_report, technician_report
from aicd.engine.engine import SNAPSHOT_CONTINUE, SNAPSHOT_STOP, Engine
from aicd.modules import REPAIRS
from tests.fakes import FakeRunner
from tests.test_engine import RecordingUI


def finding(rid="net.reset_stack", cat="network", **kw):
    f = Finding("test.problem", "Test problem", "Something is wrong.", cat, repairs=[rid], **kw)
    f.key = f.make_key()
    return f


class SafetyBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / "h.db")
        self.settings = Settings(Path(self.tmp.name) / "s.json")

    def tearDown(self):
        self.tmp.cleanup()

    def attempt(self, runner, rid="net.reset_stack", ui=None):
        eng = Engine(runner, self.history, self.settings)
        sid = self.history.start_session("test", [])
        ui = ui or RecordingUI()
        att, _ = eng.attempt_repair(sid, finding(rid), REPAIRS[rid], CheckContext(is_admin=runner.admin), ui)
        return att, sid, ui


class SnapshotTests(SafetyBase):
    def test_big_repair_gets_restore_point_first(self):
        r = FakeRunner(admin=False)
        att, sid, _ = self.attempt(r)
        kinds = [(k, i) for k, i, _ in r.calls]
        self.assertIn(("snapshot", "restore_point"), kinds)
        self.assertLess(kinds.index(("snapshot", "restore_point")), kinds.index(("repair", "net.reset_stack")))
        snaps = self.history.list_snapshots(session_id=sid)
        self.assertTrue(snaps and snaps[0]["ok"])

    def test_no_restore_point_asks_and_stop_means_no_repair(self):
        r = FakeRunner()
        r.snapshot_result = {"created": False, "recent": False, "error": "System Protection is off"}
        att, sid, ui = self.attempt(r, ui=RecordingUI(answers=[SNAPSHOT_STOP]))
        self.assertEqual(att.outcome, OUTCOME_DECLINED)
        self.assertFalse(any(k == "repair" for k, _, _ in r.calls), "the big repair must not run")
        self.assertIn("System Protection is off", ui.questions[0])
        self.assertFalse(self.history.list_snapshots(session_id=sid)[0]["ok"])

    def test_no_restore_point_continue_runs_repair(self):
        r = FakeRunner()
        r.snapshot_result = {"created": False, "error": "off"}
        self.attempt(r, ui=RecordingUI(answers=[SNAPSHOT_CONTINUE]))
        self.assertTrue(any(c[:2] == ("repair", "net.reset_stack") for c in r.calls))

    def test_recent_point_is_enough_and_only_one_per_session(self):
        r = FakeRunner()
        r.snapshot_result = {"created": False, "recent": True, "when": "2026-12-18 08:00"}
        eng = Engine(r, self.history, self.settings)
        sid = self.history.start_session("t", [])
        for _ in range(2):
            eng.attempt_repair(sid, finding(), REPAIRS["net.reset_stack"], CheckContext(True), RecordingUI())
        self.assertEqual(sum(k == "snapshot" for k, _, _ in r.calls), 1)
        self.assertIn("08:00", self.history.list_snapshots(session_id=sid)[0]["note"])

    def test_declined_permission_stops(self):
        r = FakeRunner(admin=False, decline_elevation=True)
        att, _, _ = self.attempt(r)
        self.assertEqual(att.outcome, OUTCOME_DECLINED)
        self.assertFalse(any(k == "repair" for k, _, _ in r.calls))

    def test_small_change_without_admin_gets_no_extra_prompt(self):
        moderate = next(rid for rid, rp in REPAIRS.items() if rp.risk == "moderate" and rp.admin and not rp.choice)
        r = FakeRunner(admin=False)
        self.attempt(r, moderate)
        self.assertFalse(any(k == "snapshot" for k, _, _ in r.calls))


class UndoAndReportTests(SafetyBase):
    def test_undo_whole_session_newest_first(self):
        r = FakeRunner()
        eng = Engine(r, self.history, self.settings)
        sid = self.history.start_session("t", [])
        other = self.history.start_session("u", [])
        a = self.history.save_backup("printer.set_default", "k1", {"name": "A"}, {"x": 1}, sid)
        b = self.history.save_backup("camera.allow", "k2", {}, {"y": 2}, sid)
        c = self.history.save_backup("camera.allow", "k3", {}, {"y": 3}, other)
        done, msgs = eng.undo_session(sid)
        self.assertEqual(done, 2, msgs)
        state = {x["id"]: x["restored"] for x in self.history.list_backups()}
        self.assertEqual((state[a], state[b], state[c]), (1, 1, 0))
        rollbacks = [i for k, i, _ in r.calls if k == "rollback"]
        self.assertEqual(rollbacks, ["camera.allow", "printer.set_default"])
        self.assertEqual(eng.undo_session(sid)[0], 0)

    def _session(self):
        sid = self.history.start_session("My sound <b>stopped</b> on PC-TESTUSER", ["audio"])
        f = Finding("audio.service", "Audio service stopped", "Windows Audio was not running.", "audio",
                    confidence=0.95, evidence={"service": "Audiosrv", "path": r"C:\Users\testuser\x"})
        f.key = f.make_key()
        self.history.record_problem(sid, f, "resolved", "Re-check shows sound works.")
        hw = Finding("audio.no_device", "No speaker found", "No audio device is detected.", "audio",
                     hardware=True, advice="Check the cable.")
        hw.key = hw.make_key()
        self.history.record_problem(sid, hw, "manual", "Needs hardware check.")
        self.history.save_backup("camera.allow", "k", {}, {}, sid)
        self.history.record_snapshot(sid, "net.reset_stack", True, "Restore point created")
        self.history.finish_session(sid, "resolved", "Fixed.", [{"id": "audio.endpoints", "title": "Sound devices",
                                                                 "ok": True, "found": 1}])
        return sid

    def test_report_has_all_parts_and_hides_names(self):
        sid = self._session()
        page = technician_report(self.history, sid, {"os": "Windows 11", "disks": [{"letter": "C:", "free": 5e10,
                                                                                    "size": 2.5e11}]},
                                 words=[(r"C:\Users\testuser", "%USERPROFILE%"), ("PC-TESTUSER", "[computer]"), ("testuser", "[user]")])
        for part in ("What the person said", "Checks performed", "Sound devices", "Confirmed cause (95%)",
                     "Hardware inspection recommended", "Check the cable.", "Repaired and independently confirmed",
                     "Remaining risks", "Restore point created", "can be undone", "Windows 11"):
            self.assertIn(part, page)
        self.assertNotIn("testuser", page.lower().replace("[user]", ""))
        self.assertNotIn("<b>stopped</b>", page)
        self.assertIn("[computer]", page)

    def test_report_saved_to_file(self):
        sid = self._session()
        path = save_technician_report(self.history, sid, folder=Path(self.tmp.name))
        self.assertTrue(path.exists() and path.read_text(encoding="utf-8").startswith("<!DOCTYPE html>"))

    def test_certainty_words(self):
        self.assertTrue(certainty(0.95, False).startswith("Confirmed"))
        self.assertTrue(certainty(0.75, False).startswith("Probable"))
        self.assertTrue(certainty(0.5, False).startswith("Possible"))
        self.assertEqual(certainty(0.1, False), "Not enough evidence to be sure")
        self.assertEqual(certainty(0.99, True), "Hardware inspection recommended")

    def test_redactor_ignores_case_and_off_switch(self):
        self.assertEqual(make_redactor(True, [("Testuser", "[user]")])("user TESTUSER here"), "user [user] here")
        self.assertEqual(make_redactor(False, [("Testuser", "[user]")])("TESTUSER"), "TESTUSER")

    def test_search(self):
        self._session()
        self.history.start_session("printer offline", ["printer"])
        self.assertEqual(len(self.history.search_sessions("speaker")), 1)
        self.assertEqual(len(self.history.search_sessions("PRINTER")), 1)
        self.assertEqual(len(self.history.search_sessions("")), 2)


class UpgradeTests(unittest.TestCase):
    def test_old_database_gets_new_columns(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            con = sqlite3.connect(path)
            con.executescript("""CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, finished REAL,
                complaint TEXT, categories TEXT, overall TEXT, summary TEXT);
                CREATE TABLE problems (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, finding_id TEXT,
                finding_key TEXT, title TEXT, category TEXT, severity TEXT, outcome TEXT, summary TEXT);
                CREATE TABLE backups (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, repair_id TEXT, finding_key TEXT,
                params TEXT, data TEXT, restored INTEGER DEFAULT 0);
                INSERT INTO sessions(started, complaint, categories) VALUES (1, 'old', '[]');""")
            con.commit()
            con.close()
            h = History(path)
            self.assertEqual(h.get_session(1)["complaint"], "old")
            sid = h.start_session("new", [])
            h.finish_session(sid, "healthy", "ok", [{"id": "x"}])
            self.assertEqual(json.loads(h.get_session(sid)["checks"]), [{"id": "x"}])
            h.save_backup("camera.allow", "k", {}, {}, sid)
            self.assertEqual(h.list_backups()[0]["session_id"], sid)



class PdfTests(unittest.TestCase):
    def test_pdf_made_by_headless_browser_with_private_profile(self):
        import os
        import stat
        from aicd.core.report import export_pdf
        with tempfile.TemporaryDirectory() as d:
            import sys
            log = Path(d) / "args.txt"
            script = Path(d) / "fakebrowser.py"      # stands in for Edge/Chrome on any operating system
            script.write_text("import sys\nopen(%r, 'w').write(' '.join(sys.argv[1:]))\n"
                              "for a in sys.argv[1:]:\n"
                              "    if a.startswith('--print-to-pdf='):\n"
                              "        open(a.split('=', 1)[1], 'w').write('%%PDF-1.7 test')\n" % str(log))
            if os.name == "nt":
                fake = Path(d) / "fakebrowser.bat"
                fake.write_text('@"%s" "%s" %%*\n' % (sys.executable, script))
            else:
                fake = Path(d) / "fakebrowser"
                fake.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, script))
                fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            html = Path(d) / "r.html"
            html.write_text("<!DOCTYPE html><p>x</p>")
            os.environ["AICD_PDF_BROWSER"] = str(fake)
            try:
                pdf, why = export_pdf(html)
            finally:
                del os.environ["AICD_PDF_BROWSER"]
            self.assertEqual(pdf, html.with_suffix(".pdf"), why)
            args = log.read_text()
            self.assertIn("--headless", args)
            self.assertIn("--user-data-dir=", args)

    def test_no_browser_gives_honest_reason(self):
        import os
        from aicd.core.report import export_pdf
        os.environ["AICD_PDF_BROWSER"] = "/nonexistent/browser"
        try:
            pdf, why = export_pdf(Path("/tmp/none.html"))
        finally:
            del os.environ["AICD_PDF_BROWSER"]
        self.assertIsNone(pdf)
        self.assertIn("not found", why)



class PlatformTests(unittest.TestCase):
    def test_checks_follow_the_platform(self):
        from aicd.modules import CHECKS, checks_for
        from aicd.core.shell import Sh
        for c in CHECKS.values():
            self.assertEqual(isinstance(c.script, Sh), "linux" in c.platforms, c.id)
        linux = checks_for([], set(), broad=True, platform="linux")
        self.assertEqual({c.id for c in linux}, {"lx.net", "lx.storage", "lx.audio"}, "no Windows script on Linux")
        self.assertFalse(any(c.id.startswith("lx.") for c in checks_for([], set(), broad=True, platform="windows")))


class BootHelpTests(unittest.TestCase):
    def test_wont_start_points_to_recovery_doctor(self):
        from aicd.core.models import CheckContext
        from aicd.modules import CHECKS
        from tests.fakes import healthy_state
        data = healthy_state()["sys.integrity"]
        f = CHECKS["sys.integrity"].analyze(data, CheckContext(symptoms={"boot_problem"}))
        self.assertIn("sys.boot_help", [x.id for x in f])
        self.assertEqual(next(x for x in f if x.id == "sys.boot_help").severity, "info")
        self.assertNotIn("sys.boot_help", [x.id for x in CHECKS["sys.integrity"].analyze(data, CheckContext(symptoms={"slow_pc"}))])


if __name__ == "__main__":
    unittest.main()
