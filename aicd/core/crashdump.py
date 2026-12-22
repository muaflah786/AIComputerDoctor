"""Reads Windows small memory dumps (C:\\Windows\\Minidump\\*.dmp) without any external tool.

What is read, and how sure it is:
- The stop code and its four parameters come from the fixed dump header ("PAGEDU64"). Reliable.
- The list of loaded drivers comes from the triage data of a small memory dump. Its layout is not
  officially documented, so the reader finds it by checking every entry (a file name ending in .sys/.dll/.exe,
  a kernel address and a sane size). If the checks fail, no driver is named: nothing is guessed.
- The driver "at the crash address" is found only for stop codes whose documented parameters hold a
  code address (for example 0xD1 parameter 4, 0x3B parameter 2, 0x116 parameter 2). This is strong evidence.
- Drivers whose code addresses appear on the crashed thread's stack are weaker evidence ("also involved").
Full analysis needs Microsoft's WinDbg with symbols; this summary says so.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

HEADER_SIZE_64 = 0x2000
DUMP_TYPE_TRIAGE = 4
DUMP_TYPE_FULL = 1
DUMP_TYPE_KERNEL_OR_AUTOMATIC = (2, 5)
KERNEL_SPACE = 0xFFFF800000000000

# stop code -> (1-based parameter that holds the faulting code address, what it means)
ADDRESS_PARAM = {
    0x0A: 4, 0xD1: 4, 0x1E: 2, 0x8E: 2, 0x1000008E: 2, 0x7E: 2, 0x1000007E: 2, 0x3B: 2, 0x50: 3,
    0xD5: 3, 0xD6: 3, 0x116: 2, 0x117: 2, 0xC5: 4,
}

# Windows' own core files: a crash "in" them usually means bad data from elsewhere (driver, RAM, disk)
CORE_WINDOWS = {
    "ntoskrnl.exe", "ntkrnlmp.exe", "ntkrnlpa.exe", "ntkrpamp.exe", "hal.dll", "ci.dll", "cng.sys", "fltmgr.sys",
    "ntfs.sys", "tcpip.sys", "ndis.sys", "netio.sys", "fwpkclnt.sys", "win32k.sys", "win32kbase.sys", "win32kfull.sys",
    "dxgkrnl.sys", "dxgmms2.sys", "dxgmms1.sys", "storport.sys", "stornvme.sys", "storahci.sys", "classpnp.sys",
    "disk.sys", "volmgr.sys", "volsnap.sys", "partmgr.sys", "acpi.sys", "pci.sys", "wdf01000.sys", "ksecdd.sys",
    "msrpc.sys", "clfs.sys", "tm.sys", "fileinfo.sys", "wof.sys", "usbxhci.sys", "ucx01000.sys", "usbhub3.sys",
    "hidclass.sys", "ks.sys", "portcls.sys", "hdaudbus.sys", "bthport.sys", "mrxsmb.sys", "afd.sys", "rdbss.sys",
    "werkernel.sys", "pshed.dll", "kd.dll", "intelppm.sys", "amdppm.sys", "wdfilter.sys", "wdboot.sys", "wdnisdrv.sys",
}

# what a driver file belongs to, so the person sees words, not file names
KNOWN = [
    (("nvlddmkm", "nvhda", "nvvad"), "NVIDIA graphics driver"),
    (("atikmdag", "atikmpag", "amdkmdag", "amdkmpfd", "amdwddmg"), "AMD graphics driver"),
    (("igdkmd", "igdkmdn", "igdkmdnd"), "Intel graphics driver"),
    (("netwtw", "netwbw", "netwlv"), "Intel Wi-Fi driver"),
    (("rt640x64", "rtux64w10", "rt68cx21", "rtcx21", "rtwlane", "rtkvhd", "rtwlanu"), "Realtek network or sound driver"),
    (("athw", "athr", "qcamain", "qcwlan"), "Qualcomm/Atheros Wi-Fi driver"),
    (("bcmwl", "bcmpcie"), "Broadcom Wi-Fi driver"),
    (("e1d", "e1i", "e1r", "e1c"), "Intel network driver"),
    (("iastor", "iastora", "iastorac", "iastorvd", "rstmwdm"), "Intel storage (RST) driver"),
    (("amdsata", "amdxata", "amdsbs", "amdpsp"), "AMD chipset or storage driver"),
    (("tcpip", "netio", "ndis", "fwpkclnt", "afd"), "Windows networking (often triggered by a VPN, firewall or antivirus filter)"),
    (("ntfs", "fltmgr", "volsnap", "storport", "stornvme", "storahci", "classpnp", "disk"), "Windows disk and file system"),
    (("dxgkrnl", "dxgmms1", "dxgmms2", "win32k", "win32kbase", "win32kfull", "cdd"), "Windows graphics system (usually the graphics driver underneath)"),
    (("usbxhci", "ucx01000", "usbhub3", "usbport", "usbccgp"), "Windows USB system (often a USB device or its driver)"),
    (("ks", "portcls", "hdaudbus", "hdaudio"), "Windows sound system"),
    (("bthport", "bthusb", "bthmini"), "Windows Bluetooth system"),
    (("ntoskrnl", "ntkrnlmp", "hal"), "the Windows kernel (the real cause is usually a driver, memory or the disk)"),
    (("wdfilter", "wdboot", "wdnisdrv"), "Microsoft Defender"),
    (("vgk",), "Riot Vanguard anti-cheat"),
    (("easyanticheat", "eaanticheat", "beclient", "bedaisy"), "game anti-cheat software"),
    (("aswsp", "aswsnx", "aswmonflt", "aswarpot", "aswvmm"), "Avast/AVG antivirus"),
    (("klif", "kl1", "klhk", "kneps"), "Kaspersky antivirus"),
    (("mfehidk", "mfefirek", "mfencbdc", "mfewfpk"), "McAfee antivirus"),
    (("bdselfpr", "gzflt", "avc3", "trufos"), "Bitdefender antivirus"),
    (("epfwwfp", "eamonm", "ehdrv"), "ESET antivirus"),
    (("vboxdrv", "vboxnetflt", "vboxusbmon"), "VirtualBox"),
    (("vmci", "vmx86", "vmnetadapter", "hcmon"), "VMware"),
    (("tap0901", "wintun", "ovpn-dco", "nordlwf", "expressvpn"), "a VPN driver"),
    (("rzudd", "rzendpoint", "lgbusenum", "lghub"), "gaming mouse/keyboard software (Razer/Logitech)"),
    (("asio", "asusgio", "atkwmiacpi", "aisuite"), "ASUS utility driver"),
    (("gdrv", "rtcore64", "winring0", "msio64", "iqvw64e", "cpuz"), "a hardware tuning or monitoring tool (RGB, overclocking, fan control)"),
]


@dataclass
class Driver:
    name: str
    base: int
    size: int

    def contains(self, address: int) -> bool:
        return self.base <= address < self.base + self.size


@dataclass
class DumpSummary:
    file: str = ""
    ok: bool = False
    error: str = ""
    dump_type: str = ""
    code: int = 0
    params: list[int] = field(default_factory=list)
    when: str = ""
    drivers: list[Driver] = field(default_factory=list)
    culprit: Optional[str] = None          # driver at the documented crash address (strong evidence)
    culprit_address: Optional[int] = None
    on_stack: list[str] = field(default_factory=list)    # other non-core drivers on the crashed stack (weak)

    @property
    def code_hex(self) -> str:
        return "0x" + format(self.code, "x").rjust(8, "0")

    def as_dict(self) -> dict:
        return {"file": self.file, "ok": self.ok, "error": self.error, "type": self.dump_type, "code": self.code_hex,
                "params": ["0x" + format(p, "x") for p in self.params], "when": self.when, "driver_count": len(self.drivers),
                "culprit": self.culprit, "culprit_address": hex(self.culprit_address) if self.culprit_address else None,
                "on_stack": self.on_stack}


def describe_driver(name: str) -> str:
    stem = name.lower().rsplit(".", 1)[0]
    for keys, what in KNOWN:
        if any(stem == k or (len(k) >= 4 and stem.startswith(k)) for k in keys):
            return what
    return "a third-party driver"


def is_core(name: str) -> bool:
    return name.lower() in CORE_WINDOWS


def _u32(b: bytes, off: int) -> int:
    return struct.unpack_from("<I", b, off)[0] if 0 <= off and off + 4 <= len(b) else 0


def _u64(b: bytes, off: int) -> int:
    return struct.unpack_from("<Q", b, off)[0] if 0 <= off and off + 8 <= len(b) else 0


def _dump_string(b: bytes, off: int) -> Optional[str]:
    """DUMP_STRING: ULONG length in characters, then UTF-16 text."""
    n = _u32(b, off)
    if not 1 <= n <= 260 or off + 4 + 2 * n > len(b):
        return None
    try:
        s = b[off + 4: off + 4 + 2 * n].decode("utf-16-le")
    except UnicodeDecodeError:
        return None
    s = s.rstrip("\x00")
    if not s or any(ord(c) < 32 for c in s):
        return None
    return s


def _plausible_name(s: Optional[str]) -> bool:
    return bool(s) and s.lower().endswith((".sys", ".dll", ".exe")) and len(s) <= 64 and "\\" not in s


def _driver_list(b: bytes, triage: int) -> list[Driver]:
    list_off, count = _u32(b, triage + 0x30), _u32(b, triage + 0x34)
    if not 1 <= count <= 2000:
        return []
    # offsets may count from the file start or from the triage block; the layout of one entry differs
    # between Windows versions: try each and keep the one where every entry checks out
    for base in (0, triage):
        start = base + list_off
        for stride in range(0x68, 0x200, 8):
            for addr_off, size_off in ((0x38, 0x48), (0x30, 0x40)):
                drivers = []
                for i in range(count):
                    e = start + i * stride
                    name = _dump_string(b, base + _u32(b, e))
                    dll_base, size = _u64(b, e + addr_off), _u32(b, e + size_off)
                    if not (_plausible_name(name) and dll_base >= KERNEL_SPACE and 0x1000 <= size <= 0x10000000):
                        break
                    drivers.append(Driver(name, dll_base, size))
                if len(drivers) == count:
                    return drivers
    return []


def _stack_addresses(b: bytes, triage: int) -> list[int]:
    off, size = _u32(b, triage + 0x28), _u32(b, triage + 0x2C)
    for base in (0, triage):
        start = base + off
        if size and 0 < start and start + size <= len(b) and size <= 0x10000:
            return [_u64(b, start + i) for i in range(0, size - 7, 8)]
    return []


def parse(data: bytes, name: str = "") -> DumpSummary:
    s = DumpSummary(file=name)
    if len(data) < HEADER_SIZE_64:
        s.error = "The file is too small to be a crash dump."
        return s
    if data[:4] == b"MDMP":
        s.error = "This is an app crash dump, not a blue-screen dump."
        return s
    if data[:8] == b"PAGEDUMP":
        s.error = "32-bit Windows dump: only 64-bit Windows dumps are read."
        return s
    if data[:8] != b"PAGEDU64":
        s.error = "Not a Windows crash dump (unknown format)."
        return s
    s.code = _u32(data, 0x38)
    s.params = [_u64(data, 0x40 + 8 * i) for i in range(4)]
    dtype = _u32(data, 0xF98)
    s.dump_type = {DUMP_TYPE_TRIAGE: "small memory dump", DUMP_TYPE_FULL: "complete memory dump"}.get(
        dtype, "kernel memory dump" if dtype in DUMP_TYPE_KERNEL_OR_AUTOMATIC else f"type {dtype}")
    ft = _u64(data, 0xFA8)
    if ft:
        import datetime
        try:
            s.when = (datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=ft // 10)).isoformat(timespec="seconds") + "Z"
        except OverflowError:
            pass
    s.ok = True
    if dtype != DUMP_TYPE_TRIAGE:
        s.error = "Only the stop code was read: the driver list is read from small memory dumps only."
        return s
    triage = HEADER_SIZE_64
    s.drivers = _driver_list(data, triage)
    if not s.drivers:
        s.error = "The driver list in this dump could not be read safely, so no driver is named."
        return s
    pidx = ADDRESS_PARAM.get(s.code, 0)
    if pidx:
        addr = s.params[pidx - 1]
        hit = next((d for d in s.drivers if d.contains(addr)), None)
        if hit:
            s.culprit, s.culprit_address = hit.name, addr
    seen = []
    for a in _stack_addresses(data, triage):
        if a < KERNEL_SPACE:
            continue
        d = next((d for d in s.drivers if d.contains(a)), None)
        if d and not is_core(d.name) and d.name != s.culprit and d.name not in seen:
            seen.append(d.name)
    s.on_stack = seen[:5]
    return s


def parse_file(path: Path) -> DumpSummary:
    try:
        with open(path, "rb") as fh:
            data = fh.read(64 * 1024 * 1024)
    except OSError as exc:
        return DumpSummary(file=str(path), error=f"Could not read the file: {exc}")
    return parse(data, str(path))


def find_dumps(folder: Path, limit: int = 10) -> list[Path]:
    try:
        files = [p for p in Path(folder).glob("*.dmp") if p.is_file()]
    except OSError:
        return []
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]


def blame(summaries: list[DumpSummary]) -> list[dict]:
    """Group the named drivers over several dumps: [{driver, what, core, dumps, strong, codes}] most frequent first."""
    groups: dict[str, dict] = {}
    for s in summaries:
        names = ([(s.culprit, True)] if s.culprit else []) + [(n, False) for n in s.on_stack]
        for n, strong in names:
            g = groups.setdefault(n.lower(), {"driver": n, "what": describe_driver(n), "core": is_core(n),
                                              "dumps": 0, "strong": 0, "codes": []})
            g["dumps"] += 1
            g["strong"] += int(strong)
            if s.code_hex not in g["codes"]:
                g["codes"].append(s.code_hex)
    return sorted(groups.values(), key=lambda g: (-g["strong"], g["core"], -g["dumps"]))


def text_summary(summaries: list[DumpSummary], kb_bugchecks: Optional[dict] = None) -> str:
    kb_bugchecks = kb_bugchecks or {}
    if not summaries:
        return "No crash dump files were found."
    lines = []
    for s in summaries:
        name = Path(s.file).name or "dump"
        if not s.ok:
            lines.append(f"{name}: {s.error}")
            continue
        stop = kb_bugchecks.get(s.code_hex, {}).get("name", "stop code")
        line = f"{name} ({s.when or 'time unknown'}): {stop} {s.code_hex}"
        if s.culprit:
            line += f". Crash address is inside {s.culprit} ({describe_driver(s.culprit)})"
        elif s.drivers:
            line += ". No driver could be tied to the crash address"
        if s.on_stack:
            line += f". Also on the crashed thread: {', '.join(s.on_stack)}"
        if s.error:
            line += f". {s.error}"
        lines.append(line + ".")
    top = [g for g in blame(summaries) if g["strong"]]
    if top:
        g = top[0]
        lines.append("")
        lines.append(f"Most likely involved: {g['driver']} — {g['what']} (crash address in {g['strong']} of {len(summaries)} dump(s)).")
    lines.append("This is a quick reading of the dump files. A full analysis needs Microsoft WinDbg with symbols.")
    return "\n".join(lines)
