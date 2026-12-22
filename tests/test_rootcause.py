"""Root cause across findings, and the crash-safe repair journal (simulated Windows)."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.core.models import Finding  # noqa: E402
from aicd.engine import rootcause  # noqa: E402
from aicd.engine.engine import Engine  # noqa: E402
from tests.fakes import FakeRunner, _svc_effect, healthy_state  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402

DEAD_PID = 999_999_999


def F(fid, **params):
    f = Finding(id=fid, title=fid, detail="", category=fid.split(".")[0], params=params)
    f.key = f.make_key()
    return f


class CorrelateTests(unittest.TestCase):
    def test_failing_disk_explains_and_blocks_risky_repairs(self):
        slow, fs, disk = F("perf.disk_saturated"), F("storage.fs_errors"), F("storage.disk_failing")
        order = rootcause.correlate([slow, fs, disk])
        self.assertEqual(order[0], disk, "the cause comes first even if it ranked lower")
        self.assertEqual(set(disk.explains), {slow.key, fs.key})
        self.assertTrue(fs.block_repair, "chkdsk on a dying disk must wait")
        self.assertFalse(slow.block_repair)
        self.assertIn("failing disk", fs.cause_note)

    def test_service_rule_needs_the_right_service(self):
        dhcp, apipa = F("service.stopped", name="Dhcp"), F("net.apipa")
        rootcause.correlate([apipa, dhcp])
        self.assertEqual(apipa.explained_by, dhcp.key)
        spooler, apipa2 = F("service.stopped", name="Spooler"), F("net.apipa")
        rootcause.correlate([apipa2, spooler])
        self.assertEqual(apipa2.explained_by, "", "the print spooler does not explain a missing IP address")

    def test_network_layers_chain_and_groups_stay_together(self):
        other, dns, apipa, link = F("audio.muted"), F("net.dns_failure"), F("net.apipa"), F("net.cable_unplugged")
        order = rootcause.correlate([other, dns, apipa, link])
        self.assertEqual(apipa.explained_by, link.key)
        self.assertEqual(dns.explained_by, link.key, "the lowest broken layer is the cause")
        self.assertEqual(order[0], other)
        self.assertLess(order.index(link), order.index(apipa))
        self.assertLess(order.index(link), order.index(dns))

    def test_unrelated_findings_unchanged(self):
        a, b = F("audio.muted"), F("printer.paused")
        self.assertEqual(rootcause.correlate([a, b]), [a, b])
        self.assertFalse(a.explains or a.explained_by or b.explains or b.explained_by)

    def test_rules_name_only_real_findings(self):
        import re
        src = "".join(p.read_text(encoding="utf-8") for p in Path("aicd/modules").glob("*.py"))
        real = set(re.findall(r'id=f?"([a-z_]+\.[a-z_]+)"', src))
        for r in rootcause.RULES:
            for fid in r.causes + r.explains + r.block:
                self.assertIn(fid, real, f"rule '{r.name}' names unknown finding {fid}")
            self.assertTrue(set(r.block) <= set(r.explains))


class EngineRootCauseTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.history = History(Path(self.dir) / "h.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def engine(self, runner):
        return Engine(runner, self.history, Settings(Path(self.dir) / "s.json"))

    def test_fixing_dhcp_service_clears_the_address_problem_without_repairing_it(self):
        st = healthy_state()
        next(s for s in st["net.services"]["services"] if s["name"] == "Dhcp")["state"] = "Stopped"
        st["net.ipconfig"]["configs"][0].update(ipv4=["169.254.7.9"], gateway=[])
        st["net.connectivity"].update(gateway=None, gateway_ok=None, internet_ip_ok=False, dns_ok=False, http_ok=False)

        def start_dhcp(state, params):
            out = _svc_effect(state, params)
            state["net.ipconfig"]["configs"][0].update(ipv4=["192.168.1.20"], gateway=["192.168.1.1"])
            state["net.connectivity"].update(gateway="192.168.1.1", gateway_ok=True, internet_ip_ok=True, dns_ok=True, http_ok=True)
            return out
        r = FakeRunner(st, effects={"service.start": start_dhcp})
        s = self.engine(r).diagnose_and_repair("no internet", RecordingUI(fixed_answer=None))
        first = s.problems[0]
        self.assertEqual(first.finding.id, "service.stopped", "the cause is handled first")
        self.assertEqual(first.outcome, "resolved")
        apipa = next(p for p in s.problems if p.finding.id == "net.apipa")
        self.assertEqual(apipa.outcome, "resolved")
        self.assertIn("Gone after its cause was repaired", apipa.summary)
        self.assertEqual(apipa.attempts, [], "no separate repair for a symptom that disappeared")
        self.assertNotIn(("repair", "net.renew_ip"), [c[:2] for c in r.calls])
        self.assertIn("Root cause of", self.history.get_session(1)["problems"][0]["cause"])

    def test_failing_disk_blocks_chkdsk(self):
        st = healthy_state()
        st["storage.health"]["disks"][0]["health"] = "Unhealthy"
        st["storage.health"]["dirty"] = "Volume - C: is Dirty"
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("disk errors and my pc is very slow", RecordingUI(fixed_answer=None))
        fs = next(p for p in s.problems if p.finding.id == "storage.fs_errors")
        self.assertEqual(fs.outcome, "manual")
        self.assertIn("Not repaired on purpose", fs.summary)
        ran = [c[1] for c in r.calls if c[0] == "repair"]
        self.assertFalse({"storage.scan_volume", "storage.fix_volume"} & set(ran), ran)

    def test_symptom_still_present_after_cause_fix_is_repaired_itself(self):
        st = healthy_state()
        next(s for s in st["net.services"]["services"] if s["name"] == "Dnscache")["state"] = "Stopped"
        st["net.connectivity"].update(dns_ok=False, http_ok=False)
        effects = {"net.flush_dns": lambda s, p: s["net.connectivity"].update(dns_ok=True, http_ok=True) or {"code": 0}}
        r = FakeRunner(st, effects=effects)       # starting the service alone does not bring DNS back
        s = self.engine(r).diagnose_and_repair("dns error", RecordingUI(fixed_answer=None))
        dns = next(p for p in s.problems if p.finding.id == "net.dns_failure")
        self.assertTrue(dns.attempts, "the symptom gets its own repair when it outlives its cause")


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.history = History(Path(self.dir) / "h.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def engine(self, runner):
        return Engine(runner, self.history, Settings(Path(self.dir) / "s.json"))

    def _kill(self, entry_id, stage, backup='{"snapshot": "x"}'):
        with sqlite3.connect(str(Path(self.dir) / "h.db")) as c:
            c.execute("UPDATE journal SET pid=?, stage=?, backup=? WHERE id=?", (DEAD_PID, stage, backup, entry_id))

    def test_completed_repairs_leave_no_open_entries(self):
        st = healthy_state()
        st["net.proxy"].update(enabled=1, server="127.0.0.1:9", reachable=False)
        st["net.connectivity"]["http_ok"] = False
        effects = {"net.disable_proxy": lambda s, p: s["net.proxy"].update(enabled=0) or s["net.connectivity"].update(http_ok=True) or {"ok": True}}
        self.engine(FakeRunner(st, effects=effects)).diagnose_and_repair("internet not working", RecordingUI())
        with sqlite3.connect(str(Path(self.dir) / "h.db")) as c:
            rows = c.execute("SELECT stage, closed, note FROM journal").fetchall()
        self.assertTrue(rows)
        self.assertTrue(all(r[1] == 1 for r in rows), rows)
        self.assertEqual(self.history.journal_open_entries(), [])

    def test_interrupted_repair_can_be_undone(self):
        f = F("net.broken_proxy")
        eid = self.history.journal_open(1, "net.disable_proxy", f, {"x": 1}, False)
        self._kill(eid, "ran")
        r = FakeRunner()
        eng = self.engine(r)
        entries = eng.interrupted()
        self.assertEqual([e["id"] for e in entries], [eid])
        q, options = eng.describe_interrupted(entries[0])
        self.assertIn(eng.RECOVER_UNDO, options)
        note = eng.recover(entries[0], eng.RECOVER_UNDO)
        self.assertIn("undone", note)
        self.assertIn(("rollback", "net.disable_proxy"), [c[:2] for c in r.calls])
        self.assertEqual(eng.interrupted(), [])
        self.assertEqual(self.history.recent_failures(f.key, "net.disable_proxy"), 1, "recorded as an interrupted attempt")

    def test_interrupted_before_change_needs_no_undo(self):
        eid = self.history.journal_open(1, "net.disable_proxy", F("net.broken_proxy"), {}, False)
        self._kill(eid, "backed_up")
        r = FakeRunner()
        eng = self.engine(r)
        q, options = eng.describe_interrupted(eng.interrupted()[0])
        self.assertEqual(options, [eng.RECOVER_OK])
        self.assertIn("before anything was changed", q)
        eng.recover(eng.interrupted()[0], eng.RECOVER_OK)
        self.assertFalse(any(c[0] == "rollback" for c in r.calls))

    def test_no_answer_keeps_the_entry_for_next_time(self):
        eid = self.history.journal_open(1, "net.disable_proxy", F("net.broken_proxy"), {}, False)
        self._kill(eid, "ran")
        eng = self.engine(FakeRunner())
        eng.recover(eng.interrupted()[0], None)
        self.assertEqual(len(eng.interrupted()), 1)

    def test_repair_of_a_running_process_is_not_interrupted(self):
        self.history.journal_open(1, "net.disable_proxy", F("net.broken_proxy"), {}, False)   # this process: alive
        self.assertEqual(self.engine(FakeRunner()).interrupted(), [])

    def test_internal_error_closes_the_entry(self):
        st = healthy_state()
        st["audio.services"]["services"][0]["state"] = "Stopped"

        def boom(state, params):
            raise RuntimeError("bug")
        eng = self.engine(FakeRunner(st))
        eng._run_repair = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bug"))
        with self.assertRaises(RuntimeError):
            eng.diagnose_and_repair("no sound", RecordingUI())
        self.assertEqual(self.history.journal_open_entries(), [])

    def test_stale_lock_from_dead_process_is_cleared(self):
        from aicd.core import executor
        lock = executor.OperationLock()
        lock._path = Path(self.dir) / "repair.lock"
        lock._path.write_text(str(DEAD_PID))
        self.assertTrue(lock.acquire())
        lock.release()
        lock._path.write_text(str(os.getpid()))
        other = executor.OperationLock()
        other._path = lock._path
        self.assertFalse(other.acquire(), "a lock held by a live process is respected")


if __name__ == "__main__":
    unittest.main()
