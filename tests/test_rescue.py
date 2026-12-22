"""USB Recovery Doctor on a simulated broken Windows (temporary folders, Microsoft's tools faked)."""
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aicd.rescue import offline
from aicd.rescue.menu import Menu
from aicd.rescue.offline import Issue, RescueDoctor
from tests.test_crashdump import DRIVERS, K, make_dump

KEY = "-".join(["123456"] * 8)


class FakeTools(offline.Commands):
    """Simulates bcdedit, bcdboot, dism, chkdsk, sfc, manage-bde, reg, robocopy on a temporary 'C:'."""

    def __init__(self, t):
        self.t = t
        self.calls = []
        self.locked = []
        self.chkdsk_errors = False
        self.bcd_entry = "C:"
        self.sfc_bad = False
        self.drivers = ["oem3.inf", "oem7.inf"]

    def run(self, args, timeout=600):
        self.calls.append(args)
        tool = args[0].lower()
        if tool == "manage-bde":
            if args[1] == "-unlock" and args[-1] == KEY:
                self.locked.remove(args[2])
            return 0, "".join(f"Volume {v} [Data]\n    Lock Status:          Locked\n" for v in self.locked)
        if tool == "reg":
            if args[1] == "query" and "PEFirmwareType" in args:
                return 0, "PEFirmwareType    REG_DWORD    0x2"
            if args[1] == "query":
                return 0, "    ProductName    REG_SZ    Windows 10 Pro\n    CurrentBuild    REG_SZ    26100\n"
            return 0, ""
        if tool == "powershell":
            return 0, "False"
        if tool == "mountvol":
            return 1, ""
        if tool == "bcdedit":
            if "/export" in args:
                Path(args[-1]).write_bytes(b"bcd")
                return 0, ""
            return 0, (f"Windows Boot Loader\n-------------------\nidentifier {{current}}\ndevice partition={self.bcd_entry}\n"
                       f"osdevice                partition={self.bcd_entry}\n")
        if tool == "bcdboot":
            self.bcd_entry = "C:"          # bcdboot <C:\\Windows> points the boot entry at C:
            (self.t.esp / "EFI" / "Microsoft" / "Boot").mkdir(parents=True, exist_ok=True)
            (self.t.esp / "EFI" / "Microsoft" / "Boot" / "BCD").write_bytes(b"bcd")
            return 0, "Boot files successfully created."
        if tool == "chkdsk":
            if "/f" in args:
                self.chkdsk_errors = False
                return 0, "Windows has made corrections to the file system."
            return (3, "Windows found problems with the file system.") if self.chkdsk_errors else (0, "no problems")
        if tool == "sfc":
            if "/verifyonly" in args:
                return 0, ("Windows Resource Protection found integrity violations." if self.sfc_bad
                           else "Windows Resource Protection did not find any integrity violations.")
            return 0, "Windows Resource Protection found corrupt files and successfully repaired them."
        if tool == "dism":
            op = args[2].lower()
            if op == "/cleanup-image":
                (self.t.windir / "WinSxS" / "pending.xml").unlink()
                return 0, "The operation completed successfully."
            if op == "/export-driver":
                dest = Path(args[3].split(":", 1)[1])
                for d in self.drivers:
                    (dest / d).mkdir(parents=True, exist_ok=True)
                return 0, "ok"
            if op == "/remove-driver":
                self.drivers.remove(args[3].split(":", 1)[1])
                return 0, "ok"
            if op == "/add-driver":
                return 0, "ok"
            if op == "/get-drivers":
                rows = "\n".join(f"{d} | nvlddmkm.inf | No | Display | NVIDIA | 1/1/2026 | 32.0" for d in self.drivers)
                return 0, "Published Name | Original File Name | Inbox | Class Name | Provider Name | Date | Version\n" + rows
        if tool == "robocopy":
            return (1, "") if Path(args[1]).exists() else (16, "source missing")
        if tool == "wpeutil":
            return 0, ""
        return 1, f"unexpected {args}"


class Rig:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.c, self.esp, self.usb, self.ext = base / "C", base / "ESP", base / "USB", base / "EXT"
        for p in (self.c, self.esp, self.usb, self.ext):
            p.mkdir()
        self.windir = self.c / "Windows"
        cfg = self.windir / "System32" / "config"
        cfg.mkdir(parents=True)
        for h in ("SYSTEM", "SOFTWARE"):
            (cfg / h).write_bytes(b"r" * 20000)
        (self.windir / "WinSxS").mkdir()
        (self.windir / "INF").mkdir()
        (self.windir / "INF" / "oem7.inf").write_text("[Files]\nnvlddmkm.sys\n")
        (self.windir / "INF" / "oem3.inf").write_text("[Files]\nrtwlane.sys\n")
        docs = self.c / "Users" / "Sara" / "Documents"
        docs.mkdir(parents=True)
        (docs / "thesis.docx").write_text("important")
        (self.c / "Users" / "Public").mkdir()
        (self.esp / "EFI" / "Microsoft" / "Boot").mkdir(parents=True)
        (self.esp / "EFI" / "Microsoft" / "Boot" / "BCD").write_bytes(b"bcd")
        self.tools = FakeTools(self)
        # drive letters on the fake computer: the temporary folders stand in for C:, the ESP, the USB stick
        self.doctor = RescueDoctor(self.tools, roots=[self.c, self.esp, self.ext], usb=self.usb,
                                   firmware="uefi", allow_live=True)
        self.doctor.disks_api = FakeDisks(None, {})         # never the disks of the computer the tests run on

    def win(self):
        w = self.doctor.find_windows()[0]
        w.root = self.c
        return w


def letterless(win_root):
    """Map the temporary 'C' folder to the letter C: in commands."""
    return mock.patch.object(offline.WindowsInstall, "letter", property(lambda self: "C:"))


class RescueTests(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.p = letterless(self.rig.c)
        self.p.start()
        self.env = mock.patch.dict("os.environ", {"SystemDrive": "X:"})     # as in Windows PE
        self.env.start()
        self.addCleanup(self.env.stop)
        self.d, self.t = self.rig.doctor, self.rig.tools

    def tearDown(self):
        self.p.stop()
        self.rig.tmp.cleanup()

    def test_finds_windows_and_users(self):
        w = self.rig.win()
        self.assertEqual(w.users, ["Sara"])
        self.assertEqual(w.name, "Windows 11 Pro")
        self.assertEqual(w.build, "26100")
        self.assertTrue(any(c[:2] == ["reg", "unload"] for c in self.t.calls), "offline registry is unloaded again")

    def test_healthy_offline_windows(self):
        self.assertEqual(self.d.diagnose(self.rig.win()), [])

    def test_boot_entry_missing_is_rebuilt_with_backup(self):
        self.t.bcd_entry = "D:"
        w = self.rig.win()
        issues = self.d.diagnose(w)
        self.assertEqual([i.id for i in issues], ["boot_no_entry"])
        r = self.d.repair(issues[0], w, confirm=lambda text: True)
        self.assertEqual(r.outcome, "fixed", r.message)
        self.assertTrue(Path(r.backup).exists(), "old boot configuration saved to the USB stick")
        self.assertIn(["bcdboot", str(w.windir), "/s", str(self.rig.esp)[:2], "/f", "UEFI"], self.t.calls)

    def test_pending_update_reverted_and_saved(self):
        (self.rig.windir / "WinSxS" / "pending.xml").write_text("<pending/>")
        w = self.rig.win()
        issue = next(i for i in self.d.diagnose(w) if i.id == "pending_update")
        r = self.d.repair(issue, w, confirm=lambda text: True)
        self.assertEqual(r.outcome, "fixed")
        self.assertEqual(Path(r.backup).read_text(), "<pending/>")

    def test_declined_changes_nothing(self):
        (self.rig.windir / "WinSxS" / "pending.xml").write_text("<pending/>")
        w = self.rig.win()
        issue = next(i for i in self.d.diagnose(w) if i.id == "pending_update")
        before = len(self.t.calls)
        r = self.d.repair(issue, w, confirm=lambda text: False)
        self.assertEqual(r.outcome, "declined")
        self.assertEqual(len(self.t.calls), before)
        self.assertTrue((self.rig.windir / "WinSxS" / "pending.xml").exists())

    def test_chkdsk_and_loop_guard(self):
        self.t.chkdsk_errors = True
        w = self.rig.win()
        issue = next(i for i in self.d.diagnose(w) if i.id == "fs_errors")
        self.assertIn("Rescue", issue.advice)
        self.assertEqual(self.d.repair(issue, w, lambda t: True).outcome, "fixed")
        self.d.repair(issue, w, lambda t: True)
        self.assertEqual(self.d.repair(issue, w, lambda t: True).outcome, "skipped", "never an endless repair loop")

    def test_crash_driver_removed_only_after_saving_all_drivers(self):
        md = self.rig.windir / "Minidump"
        md.mkdir()
        (md / "1.dmp").write_bytes(make_dump(0xD1, [0, 2, 0, K + 0x4000010], DRIVERS))
        w = self.rig.win()
        issue = next(i for i in self.d.diagnose(w) if i.id == "crash_driver")
        self.assertEqual(issue.params["driver"], "oem7.inf")
        self.assertIn("NVIDIA", issue.title)
        r = self.d.repair(issue, w, lambda t: True)
        self.assertEqual(r.outcome, "fixed", r.message)
        ops = [c[2].lower() for c in self.t.calls if c[0] == "dism"]
        self.assertLess(ops.index("/export-driver"), ops.index("/remove-driver"))
        self.assertTrue((Path(r.backup) / "oem7.inf").exists())
        self.assertEqual(self.d.restore_drivers(w, Path(r.backup)).outcome, "fixed")

    def test_sfc_result_is_verified(self):
        w = self.rig.win()
        issue = Issue("srt_cause", "x", "y", fix="sfc_offline")
        self.assertEqual(self.d.repair(issue, w, lambda t: True).outcome, "fixed")
        self.t.sfc_bad = True
        self.assertEqual(self.d.repair(issue, w, lambda t: True).outcome, "not_fixed",
                         "a command that ran is not a repair until the re-check agrees")

    def test_startup_repair_log_and_hives(self):
        srt = self.rig.windir / "System32" / "LogFiles" / "Srt"
        srt.mkdir(parents=True)
        (srt / "SrtTrail.txt").write_text("Root cause found:\n---------------------------\n"
                                          "Boot critical file c:\\windows\\system32\\drivers\\x.sys is corrupt.\n\n"
                                          "Repair action: File repair\n")
        (self.rig.windir / "System32" / "config" / "SOFTWARE").write_bytes(b"")
        issues = {i.id: i for i in self.d.diagnose(self.rig.win())}
        self.assertEqual(issues["srt_cause"].fix, "sfc_offline")
        self.assertIsNone(issues["hive_damaged"].fix, "the registry is never edited here")

    def test_smart_failure_is_hardware_advice_only(self):
        orig = self.t.run
        self.t.run = lambda a, timeout=600: (0, "True") if a[0] == "powershell" else orig(a, timeout)
        i = self.d.diagnose(self.rig.win())[0]
        self.assertEqual((i.id, i.certainty, i.fix), ("disk_failing", "hardware", None))

    def test_bitlocker_unlock(self):
        self.t.locked = ["C:"]
        self.assertEqual(self.d.locked_volumes(), ["C:"])
        self.assertEqual(self.d.unlock("C:", "12345").outcome, "failed")
        self.assertEqual(self.d.unlock("C:", KEY).outcome, "fixed")

    def test_rescue_copies_only(self):
        w = self.rig.win()
        # the temporary folders may themselves be on C: (Windows), so the broken Windows gets another letter here
        letter = mock.patch.object(offline.WindowsInstall, "letter", property(lambda self: "Q:"))
        letter.start()
        self.addCleanup(letter.stop)
        r = self.d.rescue_files(w, "Sara", str(self.rig.ext))
        self.assertEqual(r.outcome, "fixed", r.message)
        robo = [c for c in self.t.calls if c[0] == "robocopy"]
        self.assertEqual(len(robo), 1)
        self.assertNotIn("/MOV", robo[0])
        self.assertNotIn("/MIR", robo[0])
        self.assertEqual(self.d.rescue_files(w, "Sara", "Q:").outcome, "failed")
        self.assertEqual(self.d.rescue_files(w, "Nobody", str(self.rig.ext)).outcome, "failed")

    def test_refuses_running_windows(self):
        self.d.allow_live = False
        w = self.rig.win()
        with self.assertRaises(PermissionError):
            self.d.repair(Issue("x", "x", "x", fix="revert_pending"), w, lambda t: True)

    def test_menu_flow_and_report(self):
        self.t.bcd_entry = "D:"
        answers = iter(["1", "2", "YES", "9", "11"])   # 1 diagnose, 2 repair (YES), 9 report, 11 exit
        said = []
        Menu(self.d, ask=lambda q: next(answers), say=said.append).run()
        text = "\n".join(said)
        self.assertIn("The boot menu has no entry for this Windows", text)
        self.assertIn("Result: FIXED", text)
        self.assertIn("No serious problem is left", text)
        reports = list((self.rig.usb / "recovery-reports").glob("*.txt"))
        self.assertTrue(reports)
        self.assertIn("rebuild_boot: fixed", reports[0].read_text())




class FakeDisks:
    """Start-up partitions by firmware kind, and letters: {(disk, partition): letter}."""

    def __init__(self, places, letters):
        self.places, self.has, self.given, self.asked = places, dict(letters), [], []

    def start_partitions(self, uefi):
        self.asked.append(uefi)
        return self.places

    def letters(self):
        return self.has

    def give_letter(self, place, letter):
        self.given.append((place, letter))
        self.has[place] = letter
        return True


class StartPartitionTests(unittest.TestCase):
    """Found on real disks and in the real recovery system: missing boot files, several disks, boot files on the stick itself."""

    def setUp(self):
        self.rig = Rig()
        self.addCleanup(self.rig.tmp.cleanup)
        self.d, self.t = self.rig.doctor, self.rig.tools
        self.d._roots = [self.rig.c]
        self.win = str(self.rig.c)[0].upper()          # stands for the letter of the Windows partition
        free = mock.patch.object(offline, "present", lambda p, real=offline.present:
                                 False if str(p)[:1] in "STUVRQ" and str(p)[1:2] == ":" else real(p))
        free.start()                                  # letters S to V count as free, whatever this computer uses
        self.addCleanup(free.stop)

    def disks(self, places, letters=()):
        self.d.disks_api = FakeDisks(places, letters)
        return self.d.disks_api

    def test_partition_without_a_letter_gets_one(self):
        api = self.disks([(0, 1)], {(0, 3): self.win})
        self.assertEqual(self.d._bcd_path(), (None, "S:"))
        self.assertEqual(self.d._bcd_path(), (None, "S:"))
        self.assertEqual(api.given, [((0, 1), "S")], "only once")
        self.assertFalse(any(a[0] == "powershell" for a in self.t.calls), "Windows PE may have no disk commands for PowerShell")

    def test_running_windows_gets_no_letter(self):
        self.d.allow_live = False
        api = self.disks([(0, 1)], {(0, 3): self.win})
        self.assertEqual([i.id for i in self.d._boot(self.rig.win())], ["boot_unseen"])
        self.assertEqual(api.given, [])

    def test_simulated_computer_never_reaches_real_disks(self):
        from aicd.rescue.disks import Disks
        self.assertNotIsInstance(Rig().doctor.disks_api, Disks)

    def test_the_disk_windows_is_on_wins(self):
        api = self.disks([(0, 1), (1, 1)], {(1, 3): self.win, (0, 1): "T", (1, 1): "V"})
        self.assertEqual(self.d._bcd_path()[1], "V:")
        self.assertEqual(api.given, [])

    def test_never_guesses_between_other_disks(self):
        self.disks([(1, 1), (2, 1)], {(0, 3): self.win, (1, 1): "T", (2, 1): "V"})
        self.assertEqual(self.d._bcd_path(), (None, None))
        self.disks([(1, 1)], {(0, 3): self.win, (1, 1): "T"})
        self.assertEqual(self.d._bcd_path()[1], "T:")

    def test_disk_layout_is_read_correctly(self):
        from aicd.rescue.disks import EFI_SYSTEM, parse_layout

        def entry(number, kind=b"", active=0):
            e = bytearray(144)
            struct.pack_into("<I", e, 24, number)
            e[32:32 + len(kind)] = kind
            e[33] = active if len(kind) < 2 else e[33]
            return bytes(e)
        head = lambda style, count: struct.pack("<II", style, count) + bytes(40)       # noqa: E731
        gpt = head(1, 3) + entry(1, EFI_SYSTEM.bytes_le) + entry(2, bytes(16)) + entry(3, b"\x11" * 16)
        self.assertEqual(parse_layout(gpt), [(1, True, False), (2, False, False), (3, False, False)])
        mbr = head(0, 4) + entry(1, b"\x07", 1) + entry(2, b"\x07") + entry(0) + entry(0)
        self.assertEqual(parse_layout(mbr), [(1, False, True), (2, False, False)])
        self.assertEqual(parse_layout(b""), [])

    def test_recovery_stick_is_not_the_computer(self):
        stick = self.rig.ext
        (stick / "EFI" / "Microsoft" / "Boot").mkdir(parents=True)
        (stick / "EFI" / "Microsoft" / "Boot" / "BCD").write_bytes(b"stick")
        (stick / "sources").mkdir()
        (stick / "sources" / "boot.wim").write_bytes(b"w")
        self.d._roots = [self.rig.c, stick]
        self.assertEqual(self.d._bcd_path(), (None, None))

    def test_old_configuration_is_really_saved_or_the_doctor_says_so(self):
        bcd = self.rig.esp / "EFI" / "Microsoft" / "Boot" / "BCD"
        saved = self.d.save_bcd(bcd)
        self.assertEqual(Path(saved).read_bytes(), bcd.read_bytes())
        self.assertFalse(any("/export" in a for a in self.t.calls), "bcdedit cannot export another computer's configuration")
        self.assertEqual(self.d.save_bcd(self.rig.c / "missing"), "")

    def test_old_computers_ask_for_the_active_partition(self):
        self.d._firmware = "bios"
        api = self.disks([(0, 1)])
        self.assertEqual(self.d._bcd_path()[1], "S:")
        self.assertEqual(api.asked, [False])


class BuilderScriptTests(unittest.TestCase):
    def test_builder_parses_and_protects_internal_disks(self):
        import os
        import subprocess
        src = Path(__file__).resolve().parents[1] / "tools" / "make_recovery_usb.ps1"
        text = src.read_text()
        self.assertIn("BusType -ne 'USB'", text)
        self.assertIn("IsBoot -or $disk.IsSystem", text)
        self.assertIn("Type the drive letter again", text)
        pwsh = os.environ.get("AICD_PWSH")
        if not (pwsh and Path(pwsh).exists()):
            self.skipTest("set AICD_PWSH to parse the script")
        cmd = ("$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$null,[ref]$e);"
               "$e.Count" % src)
        out = subprocess.run([pwsh, "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()
        self.assertEqual(out, "0")




class StoreTests(unittest.TestCase):
    def test_reports_go_next_to_the_built_program(self):
        import sys
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "executable", "/stick/AIComputerDoctor/AIComputerDoctorPE.exe"):
            self.assertEqual(offline.default_store(), Path("/stick/AIComputerDoctor"))


if __name__ == "__main__":
    unittest.main()


class LockedFileTests(unittest.TestCase):
    """A running Windows denies access to its own registry files: that must not crash the menu."""

    def test_permission_denied_counts_as_present(self):
        from unittest import mock
        from pathlib import Path
        from aicd.rescue import offline
        with mock.patch.object(Path, "exists", side_effect=PermissionError(13, "Access is denied")), \
             mock.patch.object(Path, "stat", side_effect=PermissionError(13, "Access is denied")):
            self.assertTrue(offline.present(Path("C:/Windows/System32/config/SYSTEM")))
            self.assertGreater(offline.size_of(Path("C:/Windows/System32/config/SYSTEM")), 8192)
        with mock.patch.object(Path, "exists", side_effect=OSError(21, "not ready")):
            self.assertFalse(offline.present(Path("E:/")))
        self.assertEqual(offline.size_of(Path("/no/such/file/here")), -1)
