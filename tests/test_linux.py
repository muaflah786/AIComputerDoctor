"""Linux support: the bash runner (real bash), the Linux analysers, and engine runs with AICD_PLATFORM=linux."""
import copy
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aicd.config import Settings
from aicd.core.history import History
from aicd.core.shell import ShellRunner, Sh, parse_sections
from aicd.engine.engine import CONFIRM_YES, NET_ALLOW, NETWORK_TEST_QUESTION, Engine, SilentUI


class ConfirmingUI(SilentUI):
    """The person answers yes when asked whether the problem is gone."""

    def ask(self, question, options):
        if question == NETWORK_TEST_QUESTION:
            return NET_ALLOW
        return CONFIRM_YES if question.startswith("Is this problem gone now?") else None
from aicd.modules import CHECKS, REPAIRS
from tests.fakes import FakeRunner, healthy_state

BASH = shutil.which("bash")


def analyze(cid, data):
    from aicd.core.models import CheckContext
    return CHECKS[cid].analyze(data, CheckContext())


@unittest.skipUnless(BASH and os.name != "nt", "needs Linux with bash")
class ShellRunnerTests(unittest.TestCase):
    def setUp(self):
        self.r = ShellRunner()

    def test_sections_and_params_are_never_executed(self):
        evil = "x; touch /tmp/aicd_pwned_$$; $(id) `id`"
        res = self.r.run(Sh('section a\necho "$AICD_P_NAME"\nsection b\necho "$AICD_P_ON-$AICD_P_OFF"\nsection c\nprintf %s "$AICD_BACKUP"'),
                         {"name": evil, "on": True, "off": False}, backup={"k": 1})
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data["a"], evil)
        self.assertEqual(res.data["b"], "1-")
        self.assertEqual(res.data["c"], '{"k": 1}')

    def test_fail_and_errors(self):
        res = self.r.run(Sh("echo partial\nfail 'it broke'"))
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "it broke")
        self.assertTrue(self.r.run(Sh("false")).ok, "only fail/exit stops a script; a failing command alone does not")
        res = self.r.run(Sh("sleep 5"), timeout=1)
        self.assertTrue(res.timed_out)

    def test_elevation_without_pkexec_is_refused(self):
        with mock.patch("shutil.which", return_value=None), mock.patch.object(ShellRunner, "admin", False):
            res = self.r.run(Sh("echo hi"), elevate=True)
        self.assertFalse(res.ok)
        self.assertIn("pkexec", res.error)

    def test_dispatch_from_main_runner(self):
        from aicd.core.executor import PowerShellRunner
        res = PowerShellRunner().run(Sh("section x\necho 7"))
        self.assertEqual(res.data, {"x": "7"})

    def test_parse_sections(self):
        self.assertEqual(parse_sections("pre\n@@AICD@@a\n1\n2\n@@AICD@@b\n"), {"_": "pre", "a": "1\n2", "b": ""})

    def test_all_linux_scripts_are_valid_bash(self):
        from aicd.core.shell import PRELUDE
        scripts = [c.script for c in CHECKS.values() if isinstance(c.script, Sh)]
        for r in REPAIRS.values():
            scripts += [s for s in (r.script, r.backup_script, r.rollback_script) if isinstance(s, Sh)]
        self.assertGreaterEqual(len(scripts), 15)
        for s in scripts:
            proc = subprocess.run([BASH, "-n"], input=(PRELUDE + s).encode(), capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode() + s[:200])

    def test_real_readonly_run_here(self):
        """The checks run for real on this (Linux) machine. A missing tool must be a clear "could not run"."""
        for cid in ("lx.net", "lx.storage", "lx.audio"):
            res = self.r.run(CHECKS[cid].script, timeout=60)
            if res.ok:
                analyze(cid, res.data)
            else:
                self.assertIn("missing", res.error, f"{cid}: {res.error}")


class AnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.st = healthy_state()

    def test_healthy(self):
        for cid in ("lx.net", "lx.storage", "lx.audio"):
            self.assertEqual([f.id for f in analyze(cid, self.st[cid]) if f.severity != "info"], [], cid)

    def test_wifi_blocks(self):
        d = self.st["lx.net"]
        d["rfkill"] = "0: phy0: Wireless LAN\n\tSoft blocked: yes\n\tHard blocked: no\n1: hci0: Bluetooth\n\tSoft blocked: no\n\tHard blocked: yes"
        d["addr"], d["links"] = "", d["links"].replace(",UP,LOWER_UP", "")
        self.assertEqual([f.id for f in analyze("lx.net", d)], ["lx.net.wifi_blocked"])
        d["rfkill"] = "0: phy0: Wireless LAN\n\tSoft blocked: no\n\tHard blocked: yes"
        f = analyze("lx.net", d)
        self.assertEqual([x.id for x in f], ["lx.net.wifi_hard_blocked"])
        self.assertFalse(f[0].repairs, "software cannot flip a hardware switch")
        d["rfkill"] = "absent"
        d["nm"] = "running:disconnected:none:enabled:disabled"
        self.assertEqual([x.id for x in analyze("lx.net", d)], ["lx.net.wifi_off"])

    def test_network_layers(self):
        d = copy.deepcopy(self.st["lx.net"])
        d["nm"] = "not running"
        self.assertIn("lx.net.nm_stopped", [f.id for f in analyze("lx.net", d)])
        d = copy.deepcopy(self.st["lx.net"])
        d["addr"] = "2: wlp2s0    inet 169.254.3.4/16 scope link wlp2s0"
        self.assertEqual([f.id for f in analyze("lx.net", d)], ["lx.net.no_address"])
        d = copy.deepcopy(self.st["lx.net"])
        d["route"] = ""
        self.assertEqual([f.id for f in analyze("lx.net", d)], ["lx.net.no_route"])
        d = copy.deepcopy(self.st["lx.net"])
        d["resolve"] = "fail"
        f = analyze("lx.net", d)
        self.assertEqual(f[0].id, "lx.net.dns")
        self.assertEqual(f[0].repairs[0], "lx.net.restart_resolved")
        d["ping"] = "fail"
        self.assertEqual([x.id for x in analyze("lx.net", d)], ["lx.net.no_internet"])
        d = copy.deepcopy(self.st["lx.net"])
        d["ping"], d["resolve"] = "none", "none"        # tools missing: unknown is not a problem
        self.assertEqual(analyze("lx.net", d), [])
        d["links"] = "1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536\n2: docker0: <UP,LOWER_UP> mtu 1500"
        self.assertEqual(analyze("lx.net", d), [], "virtual adapters only: nothing to judge")

    def test_disk_full_and_readonly(self):
        d = self.st["lx.storage"]
        d["df"] = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
                   "/dev/sda2 100000000 99000000 400000 100% /\n/dev/sda1 523248 520000 3248 99% /boot/efi")
        d["thumbs"], d["journal"], d["trash"] = "204800", "Archived and active journals take up 1.5G in the file system.", "3145728"
        f = analyze("lx.storage", d)
        full = [x for x in f if x.id == "lx.disk_full"]
        self.assertEqual({x.params["mount"] for x in full}, {"/", "/boot/efi"})
        root = next(x for x in full if x.params["mount"] == "/")
        self.assertEqual(root.severity, "critical")
        self.assertEqual(root.repairs, ["lx.storage.clean_thumbnails", "lx.storage.vacuum_journal"])
        self.assertIn("Trash", root.advice)
        self.assertNotIn("trash", " ".join(root.repairs), "the Trash is personal and never emptied automatically")
        d["mounts"] = "/ ro,relatime,errors=remount-ro"
        self.assertIn("lx.readonly", [x.id for x in analyze("lx.storage", d)])
        d["inodes"] = "Filesystem Inodes IUsed IFree IUse% Mounted on\n/dev/sda2 1000 990 10 99% /"
        self.assertIn("lx.inodes_full", [x.id for x in analyze("lx.storage", d)])

    def test_audio(self):
        d = copy.deepcopy(self.st["lx.audio"])
        d["mute"], d["volume"] = "Mute: yes", "Volume: front-left: 0 /   0% / -inf dB"
        self.assertEqual([f.id for f in analyze("lx.audio", d)], ["lx.audio.muted", "lx.audio.volume_low"])
        d["server"] = "not running"
        self.assertEqual([f.id for f in analyze("lx.audio", d)], ["lx.audio.server_down"])
        d = copy.deepcopy(self.st["lx.audio"])
        d["server"] = d["server"].replace("alsa_output.pci-0000_00_1f.3.analog-stereo", "auto_null")
        self.assertEqual([f.id for f in analyze("lx.audio", d)], ["lx.audio.no_output"])
        d["cards"] = "--- no soundcards ---"
        f = analyze("lx.audio", d)
        self.assertEqual(f[0].id, "lx.audio.no_card")
        self.assertTrue(f[0].hardware)


def _set(cid, key, value):
    def effect(state, params):
        state[cid][key] = value
        return {"done": "1"}
    return effect


class LinuxEngineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = mock.patch.dict(os.environ, {"AICD_PLATFORM": "linux"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def engine(self, runner):
        return Engine(runner, History(Path(self.dir) / "h.db"), Settings(Path(self.dir) / "s.json"))

    def test_no_sound_unmuted_and_verified_without_windows_scripts(self):
        st = healthy_state()
        st["lx.audio"]["mute"] = "Mute: yes"
        r = FakeRunner(st, effects={"lx.audio.unmute": _set("lx.audio", "mute", "Mute: no")})
        s = self.engine(r).diagnose_and_repair("no sound from my speakers", ConfirmingUI(False))
        p = next(p for p in s.problems if p.finding.id == "lx.audio.muted")
        self.assertEqual(p.outcome, "resolved")
        self.assertTrue(all(i.startswith("lx.") for k, i, _ in r.calls), r.calls)

    def test_dns_repair_needs_permission_and_no_restore_point(self):
        st = healthy_state()
        st["lx.net"]["resolve"] = "fail"
        r = FakeRunner(st, admin=False, effects={"lx.net.restart_resolved": _set("lx.net", "resolve", "ok")})
        s = self.engine(r).diagnose_and_repair("websites do not open, dns error", ConfirmingUI(True))
        p = next(p for p in s.problems if p.finding.id == "lx.net.dns")
        self.assertEqual(p.outcome, "resolved")
        self.assertNotIn(("snapshot", "restore_point"), [c[:2] for c in r.calls], "no System Restore on Linux")

    def test_nothing_checkable_is_not_called_healthy(self):
        from aicd.core.executor import PSResult

        class NoTools(FakeRunner):
            def run(self, body, params=None, timeout=60, elevate=False, backup=None):
                return PSResult(False, error="The 'ip' command is missing")
        s = self.engine(NoTools(healthy_state())).diagnose_and_repair("no internet", SilentUI(False))
        self.assertEqual(s.overall, "not_checked")
        self.assertIn("cannot say", s.explanation)

    def test_full_checkup_runs_only_linux_checks(self):
        r = FakeRunner(healthy_state())
        self.engine(r).diagnose_and_repair("full check up", ConfirmingUI(False))
        ran = {i for k, i, _ in r.calls if k == "check"}
        self.assertEqual(ran, {"lx.net", "lx.storage", "lx.audio"})

    def test_network_check_needs_permission(self):
        r = FakeRunner(healthy_state())
        s = self.engine(r).diagnose_and_repair("full check up", SilentUI(False))      # nobody allowed it
        ran = {i for k, i, _ in r.calls if k == "check"}
        self.assertEqual(ran, {"lx.storage", "lx.audio"})
        self.assertTrue(any(c.check_id == "lx.net" and c.skipped for c in s.check_runs))


if __name__ == "__main__":
    unittest.main()
