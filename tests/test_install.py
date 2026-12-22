"""Install, uninstall, USB update and portable mode (temporary folders, fake PowerShell)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aicd import install as inst
from aicd import config
from tests.fakes import FakeRunner


def make_build(folder: Path, version: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / inst.EXE).write_bytes(b"MZ")
    (folder / "version.txt").write_text(version + "\n")
    (folder / "_internal").mkdir(exist_ok=True)
    (folder / "_internal" / "lib.dll").write_bytes(b"x" * 10)
    (folder / "portable.txt").write_text("")
    (folder / "data").mkdir(exist_ok=True)
    (folder / "data" / "history.db").write_text("private")
    return folder


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.runner = FakeRunner()
        self.reg = mock.patch.object(inst, "_registry", return_value=True)
        self.reg_mock = self.reg.start()

    def tearDown(self):
        self.reg.stop()
        self.tmp.cleanup()

    def test_versions(self):
        self.assertGreater(inst.parse_version("1.10.0"), inst.parse_version("1.9.3"))
        self.assertEqual(inst.parse_version("v2.0 beta"), (2, 0))
        self.assertIsNone(inst.build_version(self.root / "missing"))

    def test_install_copies_program_but_not_portable_data(self):
        src = make_build(self.root / "usb" / "AIComputerDoctor", "1.6.0")
        dest = self.root / "Programs" / "AIComputerDoctor"
        ok, msg = inst.install(self.runner, source=src, dest=dest)
        self.assertTrue(ok, msg)
        self.assertTrue((dest / inst.EXE).exists())
        self.assertTrue((dest / "_internal" / "lib.dll").exists())
        self.assertFalse((dest / "portable.txt").exists())
        self.assertFalse((dest / "data").exists())
        values = self.reg_mock.call_args[0][0]
        self.assertEqual(values["DisplayVersion"], "1.6.0")
        self.assertIn("--uninstall", values["UninstallString"])

    def test_install_needs_a_build(self):
        ok, msg = inst.install(self.runner, source=self.root, dest=self.root / "d")
        self.assertFalse(ok)
        self.assertIn("build_exe.bat", msg)

    def test_uninstall_keeps_history_unless_asked(self):
        dest = make_build(self.root / "Programs" / "AIComputerDoctor", "1.6.0")
        data = self.root / "appdata"
        data.mkdir()
        with mock.patch.object(inst, "_detached") as det, mock.patch.object(inst, "_remove_run_entry"), \
                mock.patch("aicd.config.data_dir", return_value=data):
            ok, msg = inst.uninstall(self.runner, delete_data=False, dest=dest)
            self.assertTrue(ok)
            self.assertTrue(data.exists())
            self.assertIn("kept", msg)
            self.assertIn("rmdir", det.call_args[0][0])
            inst.uninstall(self.runner, delete_data=True, dest=dest)
            self.assertFalse(data.exists())
        self.reg_mock.assert_called_with(delete=True)

    def test_find_usb_builds(self):
        make_build(self.root / "E" / "AIComputerDoctor", "2.0.0")
        (self.root / "F" / "AIComputerDoctor").mkdir(parents=True)      # no program inside
        found = inst.find_usb_builds([str(self.root / "E"), str(self.root / "F"), str(self.root / "G")])
        self.assertEqual([(v) for _, v in found], ["2.0.0"])

    def test_update_only_to_a_newer_version(self):
        src = make_build(self.root / "usb", "1.5.0")
        calls = []
        ok, msg = inst.update_from(src, dest=self.root / "inst", current="1.5.0", launch=calls.append)
        self.assertFalse(ok)
        self.assertIn("Nothing to update", msg)
        ok, msg = inst.update_from(self.root / "nothing", dest=self.root / "inst", current="1.5.0", launch=calls.append)
        self.assertFalse(ok)
        self.assertEqual(calls, [])
        (src / "version.txt").write_text("1.6.0")
        ok, msg = inst.update_from(src, dest=self.root / "inst", current="1.5.0", launch=calls.append)
        self.assertTrue(ok, msg)
        self.assertEqual(len(calls), 1)
        self.assertIn("robocopy", calls[0])
        self.assertIn("/XD data", calls[0])
        self.assertIn(str(os.getpid()), calls[0])


class PortableTests(unittest.TestCase):
    def test_portable_mode_keeps_data_beside_program(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "portable.txt").write_text("")
            env = {k: v for k, v in os.environ.items() if k != "AICD_DATA_DIR"}
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(config, "portable_root", return_value=root):
                self.assertEqual(config.data_dir(), root / "data")
            with mock.patch.dict(os.environ, {"AICD_DATA_DIR": str(root / "x")}):
                self.assertEqual(config.data_dir(), root / "x")

    def test_source_checkout_is_not_portable(self):
        self.assertIsNone(config.portable_root())


if __name__ == "__main__":
    unittest.main()
