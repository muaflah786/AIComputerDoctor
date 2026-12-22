"""Disks, partitions and drive letters, asked directly from Windows.

The recovery system (Windows PE) may lack PowerShell's disk commands or need minutes for them, so nothing here uses PowerShell.
Everything only reads, except give_letter().
"""
from __future__ import annotations

import os
import string
import struct
import uuid
from typing import Optional

EFI_SYSTEM = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
REMOVABLE_BUSES = (7, 12, 13)                 # USB, SD, MMC
GET_DEVICE_NUMBER, QUERY_PROPERTY, GET_LAYOUT = 0x2D1080, 0x2D1400, 0x70050


def parse_layout(raw: bytes) -> list:
    """[(partition number, is it a start-up partition for UEFI, for BIOS)] from DRIVE_LAYOUT_INFORMATION_EX."""
    if len(raw) < 48:
        return []
    style, count = struct.unpack_from("<II", raw)
    out = []
    for n in range(count):
        at = 48 + n * 144
        if at + 144 > len(raw):
            break
        number = struct.unpack_from("<I", raw, at + 24)[0]
        if not number:
            continue                          # an empty line of an MBR table
        if style == 1:
            out.append((number, uuid.UUID(bytes_le=raw[at + 32:at + 48]) == EFI_SYSTEM, False))
        elif style == 0:
            out.append((number, raw[at + 32] == 0xEF, bool(raw[at + 33])))
    return out


class Disks:
    """Replaced by a fake in the tests. A place is (disk number, partition number)."""

    def start_partitions(self, uefi: bool) -> Optional[list]:
        """Places of all partitions a computer can start from, without USB sticks and memory cards. None = Windows gave no answer."""
        if os.name != "nt":
            return None
        found, answered = [], False
        for disk in range(32):
            path = f"\\\\.\\PhysicalDrive{disk}"
            raw = _ask(path, GET_LAYOUT, b"", 48 + 144 * 128)
            if raw is None:
                continue
            answered = True
            about = _ask(path, QUERY_PROPERTY, bytes(12), 1024) or b""
            if len(about) >= 32 and struct.unpack_from("<I", about, 28)[0] in REMOVABLE_BUSES:
                continue
            found += [(disk, number) for number, efi, active in parse_layout(raw) if (efi if uefi else active)]
        return found if answered else None

    def letters(self) -> dict:
        """{place: drive letter} for every letter in use."""
        if os.name != "nt":
            return {}
        used, out = _kernel().GetLogicalDrives(), {}
        for n, c in enumerate(string.ascii_uppercase):
            place = _place(f"\\\\.\\{c}:") if used >> n & 1 else None
            if place:
                out.setdefault(place, c)
        return out

    def give_letter(self, place: tuple, letter: str) -> bool:
        """Give a partition a drive letter until the next restart of the recovery system. Its files are not changed."""
        for volume in _volumes():
            if _place(volume.rstrip("\\")) == place:
                return bool(_kernel().SetVolumeMountPointW(f"{letter}:\\", volume))
        return False


# ------------------------------------------------------------------ Windows calls
def _kernel():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = k.FindFirstVolumeW.restype = w.HANDLE
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    k.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
    k.CloseHandle.argtypes = k.FindVolumeClose.argtypes = [w.HANDLE]
    k.FindFirstVolumeW.argtypes = [w.LPWSTR, w.DWORD]
    k.FindNextVolumeW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD]
    k.SetVolumeMountPointW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    return k


def _ask(path: str, code: int, question: bytes, size: int) -> Optional[bytes]:
    import ctypes
    from ctypes import wintypes as w
    k = _kernel()
    h = k.CreateFileW(path, 0, 3, None, 3, 0, None)            # neither read nor write access is requested
    if h in (None, w.HANDLE(-1).value):
        return None
    try:
        q, out, got = ctypes.create_string_buffer(question, max(1, len(question))), ctypes.create_string_buffer(size), w.DWORD()
        ok = k.DeviceIoControl(h, code, q if question else None, len(question), out, size, ctypes.byref(got), None)
        return out.raw[:got.value] if ok else None
    finally:
        k.CloseHandle(h)


def _place(path: str) -> Optional[tuple]:
    raw = _ask(path, GET_DEVICE_NUMBER, b"", 12)
    if not raw or len(raw) < 12:
        return None
    kind, disk, part = struct.unpack("<III", raw)
    return (disk, part) if kind == 7 else None                  # 7 = disk (not a DVD drive)


def _volumes() -> list:
    import ctypes
    from ctypes import wintypes as w
    k, name, out = _kernel(), ctypes.create_unicode_buffer(260), []
    h = k.FindFirstVolumeW(name, 260)
    if h in (None, w.HANDLE(-1).value):
        return out
    try:
        while True:
            out.append(name.value)
            if not k.FindNextVolumeW(h, name, 260):
                return out
    finally:
        k.FindVolumeClose(h)
