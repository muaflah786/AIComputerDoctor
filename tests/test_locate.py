"""Network fault locator: layer-by-layer measurements, blame, permission (simulated + real PowerShell)."""
import copy
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.core.models import CheckContext  # noqa: E402
from aicd.engine import rootcause  # noqa: E402
from aicd.engine.engine import NET_SKIP, Engine  # noqa: E402
from aicd.modules import CHECKS  # noqa: E402
from aicd.modules.network import link_stats  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402

PWSH = os.environ.get("AICD_PWSH")


def series(rtt, lost=0, address="x"):
    return {"address": address, "rtt": list(rtt), "lost": lost}


class LocatorAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.data = copy.deepcopy(healthy_state()["net.locate"])

    def analyze(self):
        fs = CHECKS["net.locate"].analyze(self.data, CheckContext(True, {"slow_internet"}, ""))
        return {f.id: f for f in fs}

    def test_link_stats(self):
        st = link_stats(series([10, 20, 10, 20], lost=1))
        self.assertEqual((st["sent"], st["loss"], st["avg"], st["jitter"]), (5, 20.0, 15.0, 10.0))
        self.assertIsNone(link_stats({"rtt": [], "lost": 0})["loss"])
        self.assertEqual(link_stats(series([], lost=4))["loss"], 100.0)

    def test_healthy_path_only_summarises(self):
        fs = self.analyze()
        self.assertEqual(set(fs), {"net.path_summary"})
        ladder = fs["net.path_summary"].detail
        self.assertEqual(fs["net.path_summary"].severity, "info")
        for word in ("Wi-Fi to the router", "Internet provider", "Name lookup", "Secure web page"):
            self.assertIn(word, ladder)
        self.assertNotIn("✖", ladder)

    def test_wifi_loss_is_blamed_on_this_side(self):
        self.data["series"]["router"] = series([3] * 16, lost=4)
        self.data["series"]["internet_a"] = series([20] * 16, lost=4)
        self.data["signal"] = 31
        fs = self.analyze()
        f = fs["net.local_loss"]
        self.assertEqual(f.severity, "critical")
        self.assertIn("20%", f.title)
        self.assertIn("signal 31%", f.detail)
        self.assertEqual(f.repairs, ["net.restart_adapter"])
        self.assertEqual(f.params["name"], "Wi-Fi")
        self.assertNotIn("net.upstream_loss", fs, "the internet loss is explained by the local loss")

    def test_loss_after_router_is_blamed_on_provider_side_not_pc(self):
        self.data["series"]["internet_a"] = series([25] * 14, lost=6)
        self.data["series"]["internet_b"] = series([25] * 14, lost=6)
        fs = self.analyze()
        f = fs["net.upstream_loss"]
        self.assertTrue(f.hardware, "nothing on this PC can fix it")
        self.assertIn("after your router", f.title)
        self.assertNotIn("net.local_loss", fs)

    def test_loss_starting_at_provider(self):
        for k in ("provider", "internet_a", "internet_b"):
            self.data["series"][k] = series([25] * 15, lost=5)
        self.assertIn("internet provider", self.analyze()["net.upstream_loss"].title)

    def test_router_that_ignores_ping_is_not_a_fault(self):
        self.data["series"]["router"] = series([], lost=20)
        fs = self.analyze()
        self.assertEqual(set(fs), {"net.path_summary"})
        self.assertIn("some routers do not answer", fs["net.path_summary"].detail)

    def test_blocked_ping_with_working_web_is_not_loss(self):
        self.data["series"]["internet_a"] = series([], lost=20)
        self.data["series"]["internet_b"] = series([], lost=20)
        fs = self.analyze()
        self.assertNotIn("net.upstream_loss", fs)
        self.assertIn("ping is blocked", fs["net.path_summary"].detail)

    def test_slow_and_uneven_internet(self):
        self.data["series"]["internet_a"] = series([180, 240, 200, 260, 190, 230])
        self.data["series"]["internet_b"] = series([210, 250, 220, 270, 200, 240])
        f = self.analyze()["net.upstream_slow"]
        self.assertTrue(f.hardware)

    def test_jittery_router_on_wifi(self):
        self.data["series"]["router"] = series([3, 90, 4, 120, 5, 140, 3, 110])
        self.assertIn("net.local_lag", self.analyze())

    def test_slow_dns_offers_public_dns(self):
        self.data["dns"]["system"]["times"] = [420, 380, 500]
        f = self.analyze()["net.dns_slow"]
        self.assertEqual(f.repairs, ["net.set_public_dns"])

    def test_slow_dns_server_compared_with_slow_public_is_not_blamed(self):
        self.data["dns"]["system"]["times"] = [420, 380, 500]
        self.data["dns"]["public"]["times"] = [390, 400, 410]
        self.assertNotIn("net.dns_slow", self.analyze())

    def test_root_cause_rules(self):
        weak, local, up = (self._f("net.wifi_weak"), self._f("net.local_loss"), self._f("net.upstream_loss"))
        rootcause.correlate([up, local, weak])
        self.assertEqual(local.explained_by, weak.key)
        self.assertEqual(up.explained_by, local.key)

    @staticmethod
    def _f(fid):
        from aicd.core.models import Finding
        f = Finding(id=fid, title=fid, detail="", category="network")
        f.key = f.make_key()
        return f


class LocatorEngineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def engine(self, runner):
        return Engine(runner, History(Path(self.dir) / "h.db"), Settings(Path(self.dir) / "s.json"))

    def test_permission_asked_once_and_refusal_sends_nothing(self):
        r = FakeRunner(healthy_state())
        ui = RecordingUI(network=NET_SKIP)
        s = self.engine(r).diagnose_and_repair("internet is very slow", ui)
        self.assertEqual(ui.network_questions, 1)
        ran = {i for k, i, _ in r.calls if k == "check"}
        self.assertFalse({"net.locate", "net.connectivity"} & ran)
        skipped = {c.check_id for c in s.check_runs if c.skipped}
        self.assertTrue({"net.locate", "net.connectivity"} <= skipped)

    def test_locator_runs_with_permission_and_passes_rounds(self):
        r = FakeRunner(healthy_state())
        s = self.engine(r).diagnose_and_repair("internet is very slow", RecordingUI())
        call = next(c for c in r.calls if c[:2] == ("check", "net.locate"))
        self.assertEqual(call[2], {"rounds": 20})
        self.assertTrue(any(f.id == "net.path_summary" for f in s.findings))

    def test_slow_dns_repaired_and_confirmed(self):
        st = healthy_state()
        st["net.locate"]["dns"]["system"]["times"] = [450, 400, 480]

        def use_public(state, params):
            state["net.locate"]["dns"]["system"]["times"] = [22, 20, 25]
            return {"interfaces": [5]}
        r = FakeRunner(st, effects={"net.set_public_dns": use_public})
        s = self.engine(r).diagnose_and_repair("internet is slow, websites load slowly", RecordingUI(fixed_answer=None))
        p = next(p for p in s.problems if p.finding.id == "net.dns_slow")
        self.assertEqual(p.outcome, "resolved")
        self.assertEqual(p.attempts[0].verified_by, "probe_passed")
        self.assertIn(("backup", "net.set_public_dns"), [c[:2] for c in r.calls], "old DNS saved for undo")

    def test_provider_problem_is_not_repaired_on_this_pc(self):
        st = healthy_state()
        for k in ("internet_a", "internet_b"):
            st["net.locate"]["series"][k] = {"address": k, "rtt": [30] * 12, "lost": 8}
        r = FakeRunner(st)
        s = self.engine(r).diagnose_and_repair("internet keeps dropping", RecordingUI())
        p = next(p for p in s.problems if p.finding.id == "net.upstream_loss")
        self.assertEqual(p.attempts, [])
        self.assertIn(p.outcome, ("manual", "skipped"))


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "set AICD_PWSH to a PowerShell binary to run this test")
class LocatorScriptRuntimeTests(unittest.TestCase):
    """Runs the real locator script under PowerShell 7 with Windows-only cmdlets stubbed. Pings and the web
    request are real; in a sandbox without ICMP they simply count as lost, which the shape must survive."""

    STUBS = r"""
function Get-NetRoute { [pscustomobject]@{ NextHop = '192.0.2.1'; ifIndex = 7; RouteMetric = 0 } }
function Get-NetAdapter { [pscustomobject]@{ Name = 'Wi-Fi'; InterfaceDescription = 'Test Wi-Fi'; LinkSpeed = '400 Mbps'; NdisPhysicalMedium = 9; PhysicalMediaType = 'Native 802.11' } }
function Get-DnsClientServerAddress { [pscustomobject]@{ ServerAddresses = @('192.0.2.1') } }
function Resolve-DnsName { param($Name, $Server, [switch]$DnsOnly, [switch]$QuickTimeout, $Type)
    if ($Server -eq '192.0.2.1') { Start-Sleep -Milliseconds 300 } ; [pscustomobject]@{ Name = $Name } }
function Get-AicdNative([string]$File, [string[]]$Arguments) { @{ code = 0; output = "    Signal                 : 42%`n    Channel                : 6`n    Radio type             : 802.11n" } }
"""

    def test_script_runs_and_analyses(self):
        from aicd.core.executor import PowerShellRunner
        check = CHECKS["net.locate"]
        res = PowerShellRunner().run(self.STUBS + check.script, {"rounds": 2}, timeout=120)
        self.assertTrue(res.ok, res.error)
        d = res.data
        self.assertEqual((d["signal"], d["channel"], d["alias"]), (42, 6, "Wi-Fi"))
        self.assertIn("router", d["series"])
        self.assertEqual(len(d["series"]["router"]["rtt"]) + d["series"]["router"]["lost"], 2)
        self.assertGreaterEqual(min(d["dns"]["system"]["times"]), 300)
        findings = {f.id for f in check.analyze(d, CheckContext(True, set(), ""))}
        self.assertIn("net.path_summary", findings)
        self.assertIn("net.dns_slow", findings, "300 ms local DNS vs instant public DNS")


if __name__ == "__main__":
    unittest.main()
