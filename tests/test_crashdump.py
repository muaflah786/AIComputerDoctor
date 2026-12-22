"""Blue-screen dump reader, on synthetic dumps built to the documented 64-bit header layout."""
import base64
import struct
import tempfile
import unittest
from pathlib import Path

from aicd.core import crashdump as cd
from aicd.modules.system import crash_dump_findings, read_dumps

K = 0xFFFFF80000000000


def make_dump(code, params, drivers, stack=(), dump_type=4, entry_stride=0xA0, relative_to_triage=False):
    """Small memory dump: header, triage block at 0x2000, driver list, string pool, stack."""
    b = bytearray(0x6000)
    b[0:8] = b"PAGEDU64"
    struct.pack_into("<I", b, 0x38, code)
    for i, p in enumerate(params):
        struct.pack_into("<Q", b, 0x40 + 8 * i, p)
    struct.pack_into("<I", b, 0xF98, dump_type)
    struct.pack_into("<Q", b, 0xFA8, 133_900_000_000_000_000)      # a FILETIME in 2025
    t = 0x2000
    base = t if relative_to_triage else 0
    list_off, pool, stack_off = 0x3000, 0x4800, 0x5800
    struct.pack_into("<II", b, t + 0x30, list_off - base, len(drivers))
    struct.pack_into("<II", b, t + 0x28, stack_off - base, 8 * len(stack))
    pos = pool
    for i, (name, start, size) in enumerate(drivers):
        e = list_off + i * entry_stride
        struct.pack_into("<I", b, e, pos - base)
        struct.pack_into("<Q", b, e + 0x38, start)
        struct.pack_into("<I", b, e + 0x48, size)
        enc = name.encode("utf-16-le")
        struct.pack_into("<I", b, pos, len(name))
        b[pos + 4: pos + 4 + len(enc)] = enc
        pos += 4 + len(enc) + 2
    for i, a in enumerate(stack):
        struct.pack_into("<Q", b, stack_off + 8 * i, a)
    return bytes(b)


DRIVERS = [("ntoskrnl.exe", K, 0x1000000), ("hal.dll", K + 0x2000000, 0x100000),
           ("nvlddmkm.sys", K + 0x4000000, 0x2000000), ("rtwlane.sys", K + 0x7000000, 0x400000)]


class ParseTests(unittest.TestCase):
    def test_header_and_driver_at_crash_address(self):
        d = make_dump(0xD1, [0x10, 2, 0, K + 0x4001234], DRIVERS, stack=[K + 0x10, K + 0x7000100, 0x1234])
        s = cd.parse(d, "a.dmp")
        self.assertTrue(s.ok, s.error)
        self.assertEqual(s.code_hex, "0x000000d1")
        self.assertEqual(len(s.drivers), 4)
        self.assertEqual(s.culprit, "nvlddmkm.sys")
        self.assertEqual(s.on_stack, ["rtwlane.sys"])        # the kernel on the stack is not listed
        self.assertTrue(s.when.startswith("2025"))
        self.assertEqual(cd.describe_driver("nvlddmkm.sys"), "NVIDIA graphics driver")

    def test_other_layouts_are_found(self):
        d = make_dump(0x3B, [0xC0000005, K + 0x7000010, 0, 0], DRIVERS, entry_stride=0xC8, relative_to_triage=True)
        self.assertEqual(cd.parse(d).culprit, "rtwlane.sys")

    def test_code_without_address_names_nobody(self):
        s = cd.parse(make_dump(0x9F, [3, K + 0x4000000, K, K], DRIVERS))
        self.assertTrue(s.ok)
        self.assertIsNone(s.culprit)

    def test_garbage_driver_list_is_not_guessed(self):
        d = bytearray(make_dump(0xD1, [0, 2, 0, K + 0x4001234], DRIVERS))
        d[0x4800:0x5800] = b"\xff" * 0x1000                      # destroy the names
        s = cd.parse(bytes(d))
        self.assertTrue(s.ok)
        self.assertEqual(s.drivers, [])
        self.assertIsNone(s.culprit)
        self.assertIn("could not be read safely", s.error)

    def test_other_files(self):
        self.assertIn("app crash", cd.parse(b"MDMP" + bytes(0x3000)).error)
        self.assertIn("unknown format", cd.parse(bytes(0x3000)).error)
        self.assertIn("too small", cd.parse(b"PAGEDU64").error)
        s = cd.parse(make_dump(0x1A, [0x41790, 0, 0, 0], DRIVERS, dump_type=5))
        self.assertTrue(s.ok)
        self.assertEqual(s.drivers, [])
        self.assertIn("small memory dumps", s.error)

    def test_folder_and_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "1.dmp").write_bytes(make_dump(0xD1, [0, 2, 0, K + 0x4000010], DRIVERS))
            Path(tmp, "x.txt").write_text("no")
            files = cd.find_dumps(Path(tmp))
            self.assertEqual(len(files), 1)
            text = cd.text_summary([cd.parse_file(f) for f in files], {"0x000000d1": {"name": "DRIVER_IRQL_NOT_LESS_OR_EQUAL"}})
        self.assertIn("DRIVER_IRQL_NOT_LESS_OR_EQUAL", text)
        self.assertIn("nvlddmkm.sys", text)
        self.assertIn("WinDbg", text)


class FindingTests(unittest.TestCase):
    def _data(self, *dumps):
        return {"dumps": [{"name": f"{i}.dmp", "time": "2026-12-01T10:00:00", "data": base64.b64encode(d).decode()}
                          for i, d in enumerate(dumps)]}

    def test_third_party_driver_finding(self):
        d1 = make_dump(0xD1, [0, 2, 0, K + 0x4000010], DRIVERS)
        d2 = make_dump(0x116, [K, K + 0x4100000, 0, 0], DRIVERS)
        f = crash_dump_findings(read_dumps(self._data(d1, d2)))
        self.assertEqual([x.id for x in f], ["sys.crash_driver"])
        self.assertIn("NVIDIA", f[0].title)
        self.assertGreaterEqual(f[0].confidence, 0.85)
        self.assertIn("driver.update_all", f[0].repairs)
        self.assertIn("summary", f[0].evidence)

    def test_core_and_unknown(self):
        core = crash_dump_findings(read_dumps(self._data(make_dump(0x3B, [0, K + 0x100, 0, 0], DRIVERS))))
        self.assertEqual(core[0].id, "sys.crash_core")
        self.assertLessEqual(core[0].confidence, 0.5)
        unk = crash_dump_findings(read_dumps(self._data(make_dump(0x9F, [3, 0, 0, 0], DRIVERS))))
        self.assertEqual(unk[0].id, "sys.crash_unknown")
        self.assertEqual(crash_dump_findings(read_dumps({"dumps": []})), [])
        self.assertEqual(crash_dump_findings(read_dumps({"dumps": [{"name": "big.dmp", "data": ""}]})), [])


if __name__ == "__main__":
    unittest.main()
