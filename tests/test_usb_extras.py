"""USB recovery batch: fix everything, Windows install only without Windows, disk split, start-up menu entry,
Windows.old copy-back, pendrive START files (simulated computer, Microsoft's tools faked)."""
import json
import re
import shutil
import unittest
from pathlib import Path
from unittest import mock

from aicd.rescue.menu import Menu
from aicd.rescue.offline import Issue
from tests.test_rescue import FakeTools, Rig, letterless

GB = 1024 ** 3
REPO = Path(__file__).resolve().parents[1]


class MoreTools(FakeTools):
    def __init__(self, t):
        super().__init__(t)
        self.bitlocker = False
        self.vol_size, self.vol_free = 500 * GB, 400 * GB
        self.size_min = 60 * GB
        self.style, self.parts = "GPT", 4
        self.new_data = None            # size of the 'Data' volume once made
        self.entries = {}               # bcd id -> description
        self.started = []
        self.fail_new_partition = False
        self.n = 0

    def start(self, args):
        self.started.append(args)
        return True

    def run(self, args, timeout=600):
        tool = args[0].lower()
        if tool == "manage-bde" and args[1] == "-status" and len(args) > 2:
            self.calls.append(args)
            return 0, ("    Conversion Status:    Fully Encrypted\n    Protection Status:    Protection On\n" if self.bitlocker
                       else "    Conversion Status:    Fully Decrypted\n    Protection Status:    Protection Off\n")
        if tool == "powershell" and "ConvertTo-Json" in args[-1] or (tool == "powershell" and "Resize-Partition" in args[-1]):
            self.calls.append(args)
            return self.ps(args[-1])
        if tool == "robocopy":
            self.calls.append(args)
            src, dst = Path(args[1]), Path(args[2])
            if not src.exists():
                return 16, "source missing"
            names = [a for a in args[3:] if not a.startswith("/") and a not in ("data", "recovery-backups", "recovery-reports")]
            dst.mkdir(parents=True, exist_ok=True)
            for p in src.rglob("*"):
                if names and p.name not in names:
                    continue
                rel = dst / p.relative_to(src)
                if p.is_dir():
                    rel.mkdir(parents=True, exist_ok=True)
                elif not rel.exists():            # never overwrite (as /XC /XN /XO)
                    rel.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, rel)
            return 1, ""
        if tool == "bcdedit" and ("/create" in args or "/set" in args or "/delete" in args or "/displayorder" in args
                                  or "/timeout" in args or ("/enum" in args and "/v" not in args)):
            self.calls.append(args)
            if "/create" in args:
                self.n += 1
                gid = "{%08d-0000-0000-0000-000000000000}" % self.n
                self.entries[gid] = args[args.index("/d") + 1] + (" device" if "/device" in args else "")
                return 0, f"The entry {gid} was successfully created."
            if "/delete" in args:
                self.entries.pop(args[args.index("/delete") + 1], None)
                return 0, ""
            if "/enum" in args:
                return 0, "\n\n".join((f"Device options\n--------------\nidentifier {k}\ndescription {v[:-7]}"
                                       if v.endswith(" device") else
                                       f"Windows Boot Loader\n-------------------\nidentifier {k}\ndescription {v}")
                                      for k, v in self.entries.items())
            return 0, ""
        return super().run(args, timeout)

    def ps(self, script):
        def ok(obj):
            return 0, json.dumps(obj)
        if "Resize-Partition" in script:
            new = int(re.search(r"-Size (\d+)", script).group(1))
            self.vol_free -= self.vol_size - new
            self.vol_size = new
            return 0, ""
        if "New-Partition" in script:
            if self.fail_new_partition:
                return 1, "Not enough available capacity"
            self.new_data = 500 * GB - self.vol_size
            return ok({"DriveLetter": "E", "Size": self.new_data})
        if "FileSystemLabel -eq 'Data'" in script:
            return ok([{"DriveLetter": "E", "Size": self.new_data, "FileSystem": "NTFS"}] if self.new_data else [])
        if "Get-Volume -DriveLetter" in script:
            return ok({"Size": self.vol_size, "SizeRemaining": self.vol_free, "FileSystem": "NTFS"})
        if "Get-PartitionSupportedSize" in script:
            return ok({"SizeMin": self.size_min, "SizeMax": self.vol_size})
        if "Get-Partition -DriveLetter" in script:
            return ok({"DiskNumber": 0, "PartitionNumber": 3, "Size": self.vol_size})
        if "Get-Partition -DiskNumber" in script:
            return ok([{"PartitionNumber": 1, "Size": 100 * 1024 ** 2}, {"PartitionNumber": 3, "Size": self.vol_size}])
        if "Get-Disk -Number" in script:
            return ok({"PartitionStyle": self.style, "NumberOfPartitions": self.parts, "Size": 512 * GB,
                       "FriendlyName": "Samsung SSD"})
        if script.startswith("$ErrorActionPreference='Stop'; Get-Disk"):
            return ok([{"Number": 0, "FriendlyName": "Samsung SSD", "BusType": "NVMe", "Size": 512 * GB,
                        "PartitionStyle": "GPT", "NumberOfPartitions": 4},
                       {"Number": 1, "FriendlyName": "SanDisk", "BusType": "USB", "Size": 32 * GB,
                        "PartitionStyle": "MBR", "NumberOfPartitions": 1}])
        return 1, "unknown query"


class Base(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.rig.tools = self.t = MoreTools(self.rig)
        self.rig.doctor.cmd = self.t
        self.d = self.rig.doctor
        self.p = letterless(self.rig.c)
        self.p.start()
        self.env = mock.patch.dict("os.environ", {"SystemDrive": "X:"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.p.stop()
        self.rig.tmp.cleanup()


class FixEverythingTests(Base):
    def test_plan_order_and_one_yes(self):
        w = self.rig.win()
        (self.rig.windir / "WinSxS" / "pending.xml").write_text("x")
        self.t.chkdsk_errors = True
        self.t.bcd_entry = "D:"
        issues = self.d.diagnose(w)
        plan, _ = self.d.fix_plan(issues)
        self.assertEqual([i.fix for i in plan], ["chkdsk_fix", "revert_pending", "rebuild_boot"])
        results = self.d.fix_everything(w, issues)
        self.assertEqual([r.outcome for r in results], ["fixed", "fixed", "fixed"])
        self.assertTrue(list((self.rig.usb / "recovery-backups").glob("*-bcd")), "boot configuration saved first")
        self.assertEqual(self.d.diagnose(w), [], "independent re-check finds nothing")

    def test_refused_on_failing_disk(self):
        plan, why = self.d.fix_plan([Issue("disk_failing", "t", "d", certainty="hardware"),
                                     Issue("fs_errors", "t", "d", fix="chkdsk_fix")])
        self.assertEqual(plan, [])
        self.assertIn("rescue your files first", why)

    def test_menu_needs_yes(self):
        self.t.bcd_entry = "D:"
        said = []
        answers = iter(["3", "no", "11"])
        Menu(self.d, ask=lambda q: next(answers), say=said.append).run()
        self.assertIn("Nothing was changed.", said)
        self.assertFalse(any(a[0] == "bcdboot" for a in self.t.calls))


class InstallTests(Base):
    def make_installer(self):
        (self.rig.ext / "sources").mkdir()
        (self.rig.ext / "sources" / "install.wim").write_bytes(b"w")
        (self.rig.ext / "setup.exe").write_bytes(b"s")

    def test_never_offered_when_windows_exists(self):
        self.make_installer()
        self.assertTrue(self.d.install_blockers())
        r = self.d.start_windows_setup(self.rig.ext)
        self.assertEqual(r.outcome, "skipped")
        self.assertEqual(self.t.started, [])
        m = Menu(self.d, say=lambda s: None)
        m.win = self.rig.win()
        self.assertFalse(any("Install Windows" in o[0] for o in m.options()))

    def test_no_windows_rescue_first_then_setup_after_yes(self):
        shutil.rmtree(self.rig.windir)                 # Windows gone, the user's files still there
        self.make_installer()
        self.assertEqual(self.d.find_windows(), [])
        self.assertEqual(self.d.install_blockers(), [])
        data = self.d.data_on_drives()
        self.assertTrue(any(p.name == "Sara" for p, _ in data))
        said, order = [], []
        from aicd.rescue.offline import RepairResult
        answers = iter(["1", "YES", "1", "1", "YES", "YES", "6"])   # install, rescue? YES, folder 1, drive 1, YES, setup YES, exit
        rescue = mock.Mock(side_effect=lambda *a, **k: order.append("rescue") or RepairResult("rescue", "fixed", "ok"))
        start = self.t.start
        self.t.start = lambda args: order.append("setup") or start(args)
        with mock.patch.object(self.d, "rescue_targets_all", return_value=[("Q:", 100 * GB)]), \
                mock.patch.object(self.d, "rescue_folder", rescue):
            Menu(self.d, ask=lambda q: next(answers), say=said.append).run()
        text = "\n".join(said)
        self.assertIn("Disk 0: Samsung SSD (NVMe), 512 GB", text)
        self.assertIn("everything on that part of the disk is erased", text)
        self.assertEqual(order, ["rescue", "setup"], "files rescued before setup")
        self.assertEqual(rescue.call_args[0][1], "Q:")
        self.assertEqual(len(self.t.started), 1)
        self.assertTrue(self.t.started[0][0].endswith("setup.exe"))

    def test_bitlocker_locked_drive_blocks_install(self):
        shutil.rmtree(self.rig.windir)
        self.t.locked = ["D:"]
        self.assertIn("BitLocker", " ".join(self.d.install_blockers()))

    def test_setup_not_started_without_yes(self):
        shutil.rmtree(self.rig.windir)
        self.make_installer()
        answers = iter(["1", "no", "no", "6"])
        Menu(self.d, ask=lambda q: next(answers), say=lambda s: None).run()
        self.assertEqual(self.t.started, [])


class SplitTests(Base):
    def test_split_shrinks_and_makes_empty_data_drive(self):
        w = self.rig.win()
        info = self.d.split_info(w)
        self.assertAlmostEqual(info["max_d"] / GB, 500 - 130, delta=1)      # used 100 + 30 free kept
        r = self.d.split_disk(w, 200)
        self.assertEqual(r.outcome, "fixed", r.message)
        self.assertEqual(self.t.vol_size, 300 * GB)
        self.assertIn("'Data' has 200 GB", r.message)
        self.assertTrue(Path(r.backup).exists(), "layout recorded first")
        scripts = " ".join(a[-1] for a in self.t.calls if a[0] == "powershell")
        self.assertNotIn("Clear-Disk", scripts)
        self.assertNotIn("Remove-Partition", scripts)
        self.assertEqual(scripts.count("Format-Volume"), 1, "only the new partition is formatted")
        self.assertIn("New-Partition", scripts.split("Format-Volume")[0].rsplit(";", 1)[-1], "piped from New-Partition")

    def test_limits_and_refusals(self):
        w = self.rig.win()
        self.assertEqual(self.d.split_disk(w, 400).outcome, "skipped", "Windows must keep free space")
        self.assertEqual(self.d.split_disk(w, 5).outcome, "skipped")
        self.t.bitlocker = True
        with self.assertRaises(ValueError):
            self.d.split_info(w)
        self.t.bitlocker, self.t.style, self.t.parts = False, "MBR", 4
        with self.assertRaises(ValueError):
            self.d.split_info(w)
        self.t.style, self.t.vol_free = "GPT", 20 * GB
        with self.assertRaises(ValueError):
            self.d.split_info(w)
        self.assertFalse(any("Resize-Partition" in a[-1] for a in self.t.calls if a[0] == "powershell"))

    def test_new_partition_failure_is_partial_not_fixed(self):
        self.t.fail_new_partition = True
        r = self.d.split_disk(self.rig.win(), 100)
        self.assertEqual(r.outcome, "partial")
        self.assertIn("freed space is empty", r.message)

    def test_refuses_running_windows(self):
        self.d.allow_live = False
        with self.assertRaises(PermissionError):
            self.d.split_disk(self.rig.win(), 100)


class BootEntryTests(Base):
    def setUp(self):
        super().setUp()
        media = self.rig.usb
        (media / "sources").mkdir()
        (media / "sources" / "boot.wim").write_bytes(b"w" * 1000)
        (media / "boot").mkdir()
        (media / "boot" / "boot.sdi").write_bytes(b"s")
        (media / "AIComputerDoctor").mkdir()
        (media / "AIComputerDoctor" / "AIComputerDoctorPE.exe").write_bytes(b"e")
        self.d.usb = media

    def test_add_verify_and_remove(self):
        w = self.rig.win()
        r = self.d.add_boot_entry(w)
        self.assertEqual(r.outcome, "fixed", r.message)
        self.assertTrue((self.rig.c / "AICD-Recovery" / "sources" / "boot.wim").exists())
        self.assertTrue((self.rig.c / "AICD-Recovery" / "AIComputerDoctor" / "AIComputerDoctorPE.exe").exists())
        sets = [a for a in self.t.calls if a[0] == "bcdedit" and "/set" in a]
        self.assertTrue(any("winpe" in a for a in sets))
        self.assertTrue(any(v.startswith("ramdisk=[C:]\\AICD-Recovery\\sources\\boot.wim") for a in sets for v in a))
        self.assertFalse(any("/default" in a for a in self.t.calls if a[0] == "bcdedit"), "Windows stays the default")
        self.assertTrue(Path(r.backup).exists())
        self.assertEqual(self.d.add_boot_entry(w).outcome, "skipped", "not added twice")
        r = self.d.remove_boot_entry(w)
        self.assertEqual(r.outcome, "fixed")
        self.assertFalse((self.rig.c / "AICD-Recovery").exists())
        self.assertEqual(self.t.entries, {}, "both the entry and its ramdisk options are gone")

    def test_refused_on_bitlocker(self):
        self.t.bitlocker = True
        r = self.d.add_boot_entry(self.rig.win())
        self.assertEqual(r.outcome, "skipped")
        self.assertIn("recovery key", r.message)
        self.assertFalse(any(a[0] == "bcdedit" and "/create" in a for a in self.t.calls))


class WindowsOldTests(Base):
    def setUp(self):
        super().setUp()
        old = self.rig.c / "Windows.old" / "Users" / "Sara" / "Documents"
        old.mkdir(parents=True)
        (old / "old-letter.docx").write_text("old")
        (old / "thesis.docx").write_text("OLD VERSION")

    def test_copy_back_into_separate_folder_without_overwriting(self):
        w = self.rig.win()
        self.assertEqual(self.d.windows_old_users(w), ["Sara"])
        r = self.d.copy_back_windows_old(w, "Sara", "Sara")
        self.assertEqual(r.outcome, "fixed", r.message)
        dest = self.rig.c / "Users" / "Sara" / "Recovered from Windows.old (Sara)" / "Documents"
        self.assertEqual((dest / "old-letter.docx").read_text(), "old")
        self.assertEqual((self.rig.c / "Users" / "Sara" / "Documents" / "thesis.docx").read_text(), "important",
                         "the current file is untouched")
        self.assertTrue((self.rig.c / "Windows.old" / "Users" / "Sara" / "Documents" / "old-letter.docx").exists())
        robo = [a for a in self.t.calls if a[0] == "robocopy"][0]
        for flag in ("/XC", "/XN", "/XO"):
            self.assertIn(flag, robo)
        self.assertNotIn("/MOV", robo)

    def test_menu_shows_option_only_with_windows_old(self):
        m = Menu(self.d, say=lambda s: None)
        m.win = self.rig.win()
        self.assertTrue(any("Windows.old" in o[0] for o in m.options()))
        shutil.rmtree(self.rig.c / "Windows.old")
        self.assertFalse(any("Windows.old" in o[0] for o in m.options()))


class EasyStickTests(unittest.TestCase):
    """MAKE USB STICK.cmd: no installation, never an internal disk, erased only after two answers."""

    def setUp(self):
        self.ps = (REPO / "tools" / "make_usb_easy.ps1").read_text()

    def test_only_usb_sticks_and_confirmed(self):
        self.assertIn("($d.BusType -eq 'USB') -or $test", self.ps)
        self.assertIn("-not $d.IsBoot -and -not $d.IsSystem", self.ps)
        self.assertIn("$env:RUNNER_ENVIRONMENT -eq 'github-hosted'", self.ps, "the test switch works nowhere else")
        self.assertLess(self.ps.index("-cne 'ERASE'"), self.ps.index("'clean'"), "erased only after the word ERASE")
        self.assertLess(self.ps.index("$again = Get-Disk"), self.ps.index("'clean'"), "checked again right before erasing")

    def test_nothing_is_installed_or_downloaded(self):
        for bad in ("winget", "choco", "Invoke-WebRequest", "http://", "https://", "adksetup", "bcdboot.exe'", "/setactive"):
            self.assertNotIn(bad + " " if bad == "winget" else bad, self.ps.replace("'bcdboot.exe'", ""))
        for line in self.ps.splitlines():
            if "bcdedit.exe'" in line and "Native" in line:
                self.assertRegex(line, "/store|/createstore", "never this computer's own start-up configuration")

    def test_shipped_with_the_program(self):
        for f in ("build_exe.bat", ".github/workflows/build.yml"):
            text = (REPO / f).read_text()
            for name in ("make_usb_easy.ps1", "start-doctor.cmd", "MAKE USB STICK.cmd"):
                self.assertIn(name, text, f)

    def test_menu_without_powershell_hides_split(self):
        rig = Rig()
        self.addCleanup(rig.tmp.cleanup)
        with letterless(rig.c):
            m = Menu(rig.doctor, say=lambda s: None)
            m.win = rig.win()
            self.assertTrue(any("split C:" in o[0] for o in m.options()))
            rig.doctor.has_powershell = lambda: False
            self.assertFalse(any("split C:" in o[0] for o in m.options()))


class PendriveFilesTests(unittest.TestCase):
    def test_start_files_exist_and_are_simple(self):
        usb = REPO / "tools" / "usb"
        start = (usb / "START.cmd").read_text()
        guide = (usb / "START-HERE.txt").read_text()
        self.assertIn("AIComputerDoctor.exe", start)
        self.assertNotRegex(start.lower(), r"\b(format|diskpart|del |rd |rmdir|bcdedit)\b", "the helper changes nothing")
        for word in ("F12", "boot menu", "Windows does not start", "YES"):
            self.assertIn(word, guide)
        self.assertTrue(all(ord(c) < 128 for c in start + guide), "plain text works on every PC")

    def test_builder_copies_start_files_and_searches_both_places(self):
        ps = (REPO / "tools" / "make_recovery_usb.ps1").read_text()
        self.assertIn("START-HERE.txt", ps)
        self.assertIn("AICD-Recovery", ps)
        bat = (REPO / "build_exe.bat").read_text()
        self.assertIn("tools\\usb", bat)


if __name__ == "__main__":
    unittest.main()
