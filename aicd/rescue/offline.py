"""USB Recovery Doctor: examine and repair a Windows that does not start, from Windows PE on a USB stick.

Everything here works on an *offline* Windows (its files on a drive letter such as C:), never on the
Windows that is running. Commands are run as argument lists (no shell), only Microsoft's own tools are
used (bcdedit, bcdboot, chkdsk, sfc, dism, manage-bde, robocopy, reg) and every repair:
asks first -> saves what it changes to the USB stick -> runs -> re-checks -> reports what is true.

Never done here: formatting, deleting personal files, resetting Windows, turning off security,
or editing the offline registry. Hardware faults are reported, not "repaired".
"""
from __future__ import annotations

import os
import re
import string
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .extras import ExtrasMixin

SKIP_USERS = {"public", "default", "default user", "all users", "defaultapppool", "wdagutilityaccount"}
RESCUE_FOLDERS = ("Desktop", "Documents", "Pictures", "Videos", "Music", "Downloads", "Favorites",
                  "OneDrive", "Contacts", "Saved Games")
RECOVERY_KEY = re.compile(r"^\d{6}(-\d{6}){7}$")
MAX_ATTEMPTS = 2


# ------------------------------------------------------------------------------------------- commands
class Commands:
    """Runs Microsoft tools. Tests replace it with a fake."""

    def run(self, args: list[str], timeout: int = 600) -> tuple[int, str]:
        try:
            proc = subprocess.run(args, capture_output=True, timeout=timeout,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return -1, f"{args[0]} did not finish within {timeout} seconds"
        except OSError as exc:
            return -2, f"{args[0]} could not be started: {exc}"
        return proc.returncode, decode(proc.stdout) + decode(proc.stderr)

    def start(self, args: list[str]) -> bool:
        """Start a program with its own window (Windows Setup) without waiting for it."""
        try:
            subprocess.Popen(args)
            return True
        except OSError:
            return False


def decode(raw: bytes) -> str:
    """Some tools (sfc) print UTF-16; others print the OEM code page."""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or (len(raw) > 4 and raw[1:2] == b"\x00" and raw[3:4] == b"\x00"):
        return raw.decode("utf-16-le", errors="replace").replace("\x00", "")
    for enc in ("utf-8", "cp437"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def in_windows_pe() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\MiniNT"))
        return True
    except OSError:
        return os.environ.get("SystemDrive", "").upper() == "X:"


def default_store() -> Path:
    """Where reports and backups go: next to the built program (on the USB stick), else the data folder."""
    import sys
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    from ..config import data_dir
    return data_dir()


def drive_roots() -> list[Path]:
    if os.name != "nt":
        return []
    return [Path(f"{c}:\\") for c in string.ascii_uppercase if c not in "AX" and present(Path(f"{c}:\\"))]


def present(p: Path) -> bool:
    """True if the path exists. A file we may not open (a live Windows's locked registry
    file, Access denied) still exists; any other error means we cannot see it."""
    try:
        return p.exists()
    except PermissionError:
        return True
    except OSError:
        return False


def size_of(p: Path) -> int:
    """File size; -1 if missing; a large number if it exists but may not be read (so it is not called damaged)."""
    try:
        return p.stat().st_size
    except FileNotFoundError:
        return -1
    except PermissionError:
        return 1 << 30
    except OSError:
        return -1


def drive_letters() -> dict:
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    used, out = k.GetLogicalDrives(), {}
    for n, c in enumerate(string.ascii_uppercase):
        if not used >> n & 1:
            continue
        h = k.CreateFileW(f"\\\\.\\{c}:", 0, 3, None, 3, 0, None)        # no read or write access is requested
        if h in (None, wintypes.HANDLE(-1).value):
            continue
        try:
            number, size = (wintypes.DWORD * 3)(), wintypes.DWORD()
            if k.DeviceIoControl(h, 0x2D1080, None, 0, number, ctypes.sizeof(number), ctypes.byref(size), None):   # IOCTL_STORAGE_GET_DEVICE_NUMBER
                if number[0] == 7:                                         # FILE_DEVICE_DISK
                    out.setdefault((number[1], number[2]), c)
        finally:
            k.CloseHandle(h)
    return out


# ------------------------------------------------------------------------------------------- model
@dataclass
class WindowsInstall:
    root: Path                 # e.g. C:\
    name: str = "Windows"
    build: str = ""
    users: list[str] = field(default_factory=list)

    @property
    def letter(self) -> str:
        return str(self.root)[:2]

    @property
    def windir(self) -> Path:
        return self.root / "Windows"


@dataclass
class Issue:
    id: str
    title: str
    detail: str
    severity: str = "critical"       # critical | warning | info
    certainty: str = "probable"      # confirmed | probable | possible | hardware
    fix: Optional[str] = None        # repair id, or None (advice only)
    params: dict = field(default_factory=dict)
    advice: str = ""
    evidence: str = ""


@dataclass
class RepairResult:
    repair: str
    outcome: str                     # fixed | not_fixed | partial | declined | failed | skipped
    message: str
    backup: str = ""


# ------------------------------------------------------------------------------------------- doctor
class RescueDoctor(ExtrasMixin):
    def __init__(self, cmd: Optional[Commands] = None, roots: Optional[list[Path]] = None,
                 usb: Optional[Path] = None, firmware: Optional[str] = None, allow_live: bool = False):
        self.cmd = cmd or Commands()
        self._roots = roots
        self.usb = Path(usb) if usb else default_store()
        self._firmware = firmware
        self.allow_live = allow_live or in_windows_pe()
        self.attempts: dict[str, int] = {}
        self.log: list[str] = []

    # ---- helpers
    def roots(self) -> list[Path]:
        return list(self._roots) if self._roots is not None else drive_roots()

    def note(self, text: str):
        self.log.append(time.strftime("%H:%M:%S ") + text)

    def firmware(self) -> str:
        """'uefi' or 'bios' (as Windows PE was started)."""
        if self._firmware:
            return self._firmware
        code, out = self.cmd.run(["reg", "query", r"HKLM\System\CurrentControlSet\Control", "/v", "PEFirmwareType"], 30)
        self._firmware = "bios" if re.search(r"PEFirmwareType\s+REG_DWORD\s+0x1\b", out) else "uefi"
        return self._firmware

    def backup_dir(self, name: str) -> Path:
        d = self.usb / "recovery-backups" / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _guard(self, win: WindowsInstall):
        """Never service the Windows that is running."""
        running = os.environ.get("SystemDrive", "").upper()
        if not self.allow_live:
            raise PermissionError("Repairs run only from the USB Recovery Doctor (Windows PE), not inside a running Windows.")
        if running and win.letter.upper() == running and running != "X:":
            raise PermissionError("This is the Windows that is running now; it cannot be repaired from inside itself.")

    # ---- BitLocker
    def locked_volumes(self) -> list[str]:
        code, out = self.cmd.run(["manage-bde", "-status"], 60)
        locked, current = [], None
        for line in out.splitlines():
            m = re.match(r"\s*Volume\s+([A-Z]:)", line)
            if m:
                current = m.group(1)
            elif current and re.search(r"Lock Status:\s*Locked", line):
                locked.append(current)
        return locked

    def unlock(self, letter: str, key: str) -> RepairResult:
        key = key.strip()
        if not RECOVERY_KEY.match(key):
            return RepairResult("unlock", "failed", "A BitLocker recovery key is 48 digits in 8 groups of 6, like "
                                                    "123456-123456-…. It is in your Microsoft account (aka.ms/myrecoverykey).")
        code, out = self.cmd.run(["manage-bde", "-unlock", letter, "-RecoveryPassword", key], 120)
        if letter in self.locked_volumes():
            return RepairResult("unlock", "failed", f"{letter} is still locked: the key was not accepted.")
        return RepairResult("unlock", "fixed", f"{letter} is unlocked. Nothing on it was changed.")

    # ---- finding Windows
    def find_windows(self) -> list[WindowsInstall]:
        found = []
        for root in self.roots():
            if not present(root / "Windows" / "System32" / "config" / "SYSTEM"):
                continue
            w = WindowsInstall(root=root)
            users = root / "Users"
            try:
                w.users = sorted(p.name for p in users.iterdir() if p.is_dir() and p.name.lower() not in SKIP_USERS)
            except OSError:
                pass
            w.name, w.build = self._product(root)
            found.append(w)
        return found

    def _product(self, root: Path) -> tuple[str, str]:
        """Read the product name from the offline registry (loaded read-only for a moment, then unloaded)."""
        hive = root / "Windows" / "System32" / "config" / "SOFTWARE"
        key = r"HKLM\AICD_OFFLINE_SOFTWARE"
        code, _ = self.cmd.run(["reg", "load", key, str(hive)], 60)
        if code != 0:
            return "Windows", ""
        try:
            _, out = self.cmd.run(["reg", "query", key + r"\Microsoft\Windows NT\CurrentVersion"], 60)
        finally:
            self.cmd.run(["reg", "unload", key], 60)
        name = re.search(r"ProductName\s+REG_SZ\s+(.+)", out)
        build = re.search(r"CurrentBuild(?:Number)?\s+REG_SZ\s+(\d+)", out)
        product = name.group(1).strip() if name else "Windows"
        if build and int(build.group(1)) >= 22000:
            product = product.replace("Windows 10", "Windows 11")   # Windows 11 still says "Windows 10" here
        return product, build.group(1) if build else ""

    # ---- diagnosis
    def diagnose(self, win: WindowsInstall, progress: Callable[[str], None] = lambda s: None) -> list[Issue]:
        issues: list[Issue] = []
        for title, step in (("Disk health", self._disk_health), ("Boot files", self._boot),
                            ("Unfinished updates", self._pending), ("Startup Repair log", self._srt_log),
                            ("Blue-screen dumps", self._crashes), ("Registry files", self._hives),
                            ("File system", self._filesystem)):
            progress(f"Checking: {title}…")
            try:
                issues += step(win)
            except Exception as exc:     # one failing step must not hide the others
                issues.append(Issue(f"step_error.{title}", f"{title} could not be checked", str(exc), "info", "possible"))
        order = {"hardware": 0, "confirmed": 1, "probable": 2, "possible": 3}
        issues.sort(key=lambda i: ({"critical": 0, "warning": 1, "info": 2}[i.severity], order.get(i.certainty, 4)))
        self.note(f"Diagnosed {win.letter}: " + (", ".join(i.id for i in issues) or "no problems found"))
        return issues

    def _disk_health(self, win: WindowsInstall) -> list[Issue]:
        code, out = self.cmd.run(["powershell", "-NoProfile", "-Command",
                                  "Get-CimInstance -Namespace root\\wmi -ClassName MSStorageDriver_FailurePredictStatus "
                                  "| ForEach-Object { $_.PredictFailure }"], 90)
        if code == 0 and re.search(r"\bTrue\b", out):
            return [Issue("disk_failing", "The disk reports that it is about to fail (SMART warning)",
                          "The drive's own self-monitoring predicts a failure.", "critical", "hardware",
                          advice="Copy your files to another drive NOW (menu: Rescue files), before trying any repair. "
                                 "Then replace the disk. Software cannot repair a failing disk.")]
        return []

    def _bcd_path(self) -> tuple[Optional[Path], Optional[str]]:
        """The boot configuration store and the letter of the partition the computer starts from."""
        inside = ("EFI", "Microsoft", "Boot", "BCD") if self.firmware() == "uefi" else ("Boot", "BCD")
        letter = self._start_partition()
        if letter:
            bcd = Path(letter + "\\").joinpath(*inside)
            return (bcd if present(bcd) else None), letter
        for root in self.roots():           # the disk tools gave no answer: look on the lettered drives
            if self._is_boot_media(root):
                continue
            bcd = root.joinpath(*inside)
            if present(bcd) and (inside[0] == "EFI" or present(root / "bootmgr")):
                return bcd, str(root)[:2]
        return None, None

    @staticmethod
    def _is_boot_media(root: Path) -> bool:
        """This recovery stick, or a Windows installation stick or DVD: they have boot files of their own."""
        return present(root / "sources" / "boot.wim")

    def _start_partition(self) -> Optional[str]:
        """Letter of the partition the computer starts from, found by its type, even when it is empty or has no letter.
        (The disk tools do not report the letter of such a partition, so each letter is asked for its partition.)

        Only the disk Windows is on counts. Another disk is used only if it is the single candidate; with several, writing
        boot files could change the wrong system. USB drives, this stick too, are never used."""
        uefi = self.firmware() == "uefi"
        win = next((str(r)[0] for r in self.roots() if present(r / "Windows" / "System32" / "config" / "SYSTEM")), "")
        kind = "$_.GptType -eq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'" if uefi else "$_.IsActive"
        try:
            rows = self.ps_json(
                f"$w = @(Get-Partition -DriveLetter '{win}' -ErrorAction SilentlyContinue)[0].DiskNumber; "
                "$inside = @(Get-Disk | Where-Object { $_.BusType -ne 'USB' } | ForEach-Object { $_.Number }); "
                f"@(Get-Partition | Where-Object {{ ({kind}) -and $inside -contains $_.DiskNumber }} | ForEach-Object {{ @{{ disk = $_.DiskNumber; "
                "part = $_.PartitionNumber; same = ($_.DiskNumber -eq $w) } })")
        except Exception as exc:
            self.note(f"Start-up partition not found: {exc}")
            return None
        rows = rows if isinstance(rows, list) else ([rows] if rows else [])
        own = [r for r in rows if r.get("same")]
        if not own and len(rows) != 1:
            self.note(f"No start-up partition on the Windows disk and {len(rows)} on other disks: none is used.")
            return None
        part = (own or rows)[0]
        place = (int(part["disk"]), int(part["part"]))
        has = self.letters().get(place)
        if has:
            return f"{has}:"
        free = next((c for c in "STUVRQ" if not present(Path(f"{c}:\\"))), None)
        if not free:
            return None
        code, out = self.cmd.run(["powershell", "-NoProfile", "-Command",
                                  f"Add-PartitionAccessPath -DiskNumber {place[0]} -PartitionNumber {place[1]} "
                                  f"-AccessPath '{free}:\\' -ErrorAction Stop"], 60)
        return f"{self.letters().get(place, free)}:" if code == 0 else None

    def letters(self) -> dict:
        """{(disk number, partition number): drive letter}, asked from Windows for every letter in use."""
        return drive_letters()

    def _boot(self, win: WindowsInstall) -> list[Issue]:
        bcd, system = self._bcd_path()
        fix = {"system": system or "", "windows": win.letter}
        if bcd is None:
            return [Issue("boot_missing", "The boot files are missing",
                          "No boot configuration (BCD) was found on the start-up partition, so the computer cannot find Windows.",
                          "critical", "confirmed", "rebuild_boot", fix)]
        code, out = self.cmd.run(["bcdedit", "/store", str(bcd), "/enum", "osloader", "/v"], 60)
        if code != 0:
            return [Issue("boot_damaged", "The boot configuration is damaged",
                          f"The boot configuration could not be read: {out.strip()[:200]}", "critical", "confirmed",
                          "rebuild_boot", fix, evidence=out[:2000])]
        devices = re.findall(r"osdevice\s+partition=([A-Z]:)", out)
        if win.letter not in devices:
            return [Issue("boot_no_entry", "The boot menu has no entry for this Windows",
                          f"The boot configuration points to {', '.join(devices) or 'no Windows at all'}, not to {win.letter}.",
                          "critical", "probable", "rebuild_boot", fix, evidence=out[:2000])]
        return []

    def _pending(self, win: WindowsInstall) -> list[Issue]:
        pending = win.windir / "WinSxS" / "pending.xml"
        if present(pending):
            return [Issue("pending_update", "An update was left half-installed",
                          "Windows has unfinished update actions (pending.xml). This often causes a loop of "
                          "'Undoing changes' or a computer that stops at start-up after an update.",
                          "critical", "probable", "revert_pending", {"windows": win.letter})]
        return []

    def _srt_log(self, win: WindowsInstall) -> list[Issue]:
        log = win.windir / "System32" / "LogFiles" / "Srt" / "SrtTrail.txt"
        try:
            text = decode(log.read_bytes())
        except OSError:
            return []
        causes = [m.strip() for m in re.findall(r"Root cause found:\s*-+\s*(.+?)(?:\r?\n\s*\r?\n|Repair action)", text, re.S)]
        causes = [c for c in causes if c and "no root cause" not in c.lower()]
        if not causes:
            return []
        cause = re.sub(r"\s+", " ", causes[-1])[:400]
        fix, params = None, {"windows": win.letter}
        low = cause.lower()
        if "corrupt" in low or "missing" in low:
            fix = "sfc_offline"
        if "update" in low or "pending" in low:
            fix = "revert_pending"
        if "bcd" in low or "boot configuration" in low or "boot manager" in low:
            fix = "rebuild_boot"
            params["system"] = self._bcd_path()[1] or ""
        if "disk" in low and "error" in low:
            fix = "chkdsk_fix"
        return [Issue("srt_cause", "Windows' own Startup Repair recorded a cause",
                      f"Last Startup Repair log: {cause}", "warning", "probable", fix, params, evidence=cause)]

    def _crashes(self, win: WindowsInstall) -> list[Issue]:
        from ..core.crashdump import blame, describe_driver, find_dumps, parse_file
        dumps = [parse_file(p) for p in find_dumps(win.windir / "Minidump", 5)]
        readable = [d for d in dumps if d.ok]
        top = [g for g in blame(readable) if g["strong"] and not g["core"]]
        if not top:
            return []
        g = top[0]
        infs = self.driver_packages_for(win, g["driver"])
        return [Issue("crash_driver", f"Blue screens point to {g['driver']} ({describe_driver(g['driver'])})",
                      f"In {g['strong']} of {len(readable)} crash dump(s) the crash address was inside {g['driver']}. "
                      "If Windows restarts in a loop with a blue screen, removing this driver often lets it start again.",
                      "critical", "probable", "remove_driver" if infs else None,
                      {"windows": win.letter, "driver": infs[0] if infs else "", "file": g["driver"]},
                      advice="" if infs else "This driver is not a separately installed package, so it cannot be removed here. "
                                             "Start Windows in Safe Mode and update or uninstall the program it belongs to.")]

    def _hives(self, win: WindowsInstall) -> list[Issue]:
        cfg = win.windir / "System32" / "config"
        bad = [h for h in ("SYSTEM", "SOFTWARE") if size_of(cfg / h) < 8192]
        if not bad:
            return []
        return [Issue("hive_damaged", "Windows' registry files are damaged",
                      f"{', '.join(bad)} is missing or empty. Windows cannot start without it.", "critical", "confirmed",
                      advice="Rescue your files first. Then use 'System Restore' from the Windows recovery screen "
                             "(Advanced options) to go back to a restore point. The registry is not edited here.")]

    def _filesystem(self, win: WindowsInstall) -> list[Issue]:
        code, out = self.cmd.run(["chkdsk", win.letter], 3600)    # without /f nothing is changed
        if code == 0:
            return []
        if code in (1, 2) and not re.search(r"found problems|errors found|corrupt", out, re.I):
            return []
        return [Issue("fs_errors", "The disk's file system has errors",
                      "chkdsk found errors in the file system. They can stop Windows from starting and damage files.",
                      "critical", "confirmed", "chkdsk_fix", {"windows": win.letter}, evidence=out[-2000:],
                      advice="Rescue important files first: fixing can move damaged pieces of files to a 'found' folder.")]

    # ---- drivers
    def drivers(self, win: WindowsInstall) -> list[dict]:
        code, out = self.cmd.run(["dism", f"/image:{win.root}", "/get-drivers", "/format:table"], 300)
        rows = []
        for line in out.splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 6 and parts[0].lower().startswith("oem") and parts[0].lower().endswith(".inf"):
                rows.append({"inf": parts[0], "original": parts[1], "inbox": parts[2], "class": parts[3],
                             "provider": parts[4], "date": parts[5], "version": parts[6] if len(parts) > 6 else ""})
        return rows

    def driver_packages_for(self, win: WindowsInstall, sys_file: str) -> list[str]:
        """Third-party driver packages (oemNN.inf) that install a given .sys file."""
        found = []
        try:
            infs = sorted((win.windir / "INF").glob("oem*.inf"))
        except OSError:
            return []
        needle = sys_file.lower().encode()
        for inf in infs:
            try:
                raw = inf.read_bytes()
            except OSError:
                continue
            text = decode(raw).lower().encode() if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.lower()
            if needle in text:
                found.append(inf.name)
        return found

    # ---- repairs
    def repair(self, issue: Issue, win: WindowsInstall, confirm: Callable[[str], bool]) -> RepairResult:
        rid = issue.fix
        if not rid:
            return RepairResult("none", "skipped", issue.advice or "There is no safe automatic repair for this.")
        self._guard(win)
        if self.attempts.get(rid, 0) >= MAX_ATTEMPTS:
            return RepairResult(rid, "skipped", "This repair was already tried twice and did not help; it is not tried again.")
        info = REPAIRS[rid]
        if not confirm(f"{info['title']}\n{info['what']}"):
            return RepairResult(rid, "declined", "Nothing was changed.")
        self.attempts[rid] = self.attempts.get(rid, 0) + 1
        self.note(f"Repair {rid} on {win.letter} started")
        result = getattr(self, "_fix_" + rid)(issue, win)
        self.note(f"Repair {rid}: {result.outcome} - {result.message}")
        return result

    def _still(self, win: WindowsInstall, check: Callable[[WindowsInstall], list[Issue]], ids: tuple) -> bool:
        return any(i.id in ids for i in check(win))

    def _fix_rebuild_boot(self, issue: Issue, win: WindowsInstall) -> RepairResult:
        system = issue.params.get("system") or self._bcd_path()[1]
        if not system:
            return RepairResult("rebuild_boot", "failed", "The start-up partition could not be found, so the boot files "
                                                          "cannot be written. The disk layout may be damaged.")
        bcd, _ = self._bcd_path()
        backup = self.save_bcd(bcd) if bcd is not None else ""
        note = " The old start-up configuration could not be read, so there is no saved copy of it." if bcd is not None and not backup else ""
        fw = "UEFI" if self.firmware() == "uefi" else "BIOS"
        code, out = self.cmd.run(["bcdboot", str(win.windir), "/s", system, "/f", fw], 300)
        if code != 0:
            return RepairResult("rebuild_boot", "failed", f"bcdboot reported an error: {out.strip()[:300]}", backup)
        if self._still(win, self._boot, ("boot_missing", "boot_damaged", "boot_no_entry")):
            return RepairResult("rebuild_boot", "not_fixed", "The boot files were written, but the check still finds a problem.", backup)
        return RepairResult("rebuild_boot", "fixed", "The boot files were rebuilt and now point to this Windows. "
                                                     "Restart without the USB stick to confirm." + note, backup)

    def save_bcd(self, bcd: Path) -> str:
        """Copy the start-up configuration to the USB stick and compare it. '' if that failed.
        (bcdedit /export works only for the running computer's own configuration.)"""
        dest = self.backup_dir("bcd") / "BCD.backup"
        try:
            data = bcd.read_bytes()
            dest.write_bytes(data)
            return str(dest) if data and dest.read_bytes() == data else ""
        except OSError as exc:
            self.note(f"The start-up configuration could not be saved: {exc}")
            return ""

    def _fix_revert_pending(self, issue: Issue, win: WindowsInstall) -> RepairResult:
        src = win.windir / "WinSxS" / "pending.xml"
        backup = ""
        try:
            dest = self.backup_dir("pending") / "pending.xml"
            dest.write_bytes(src.read_bytes())
            backup = str(dest)
        except OSError:
            pass
        code, out = self.cmd.run(["dism", f"/image:{win.root}", "/cleanup-image", "/revertpendingactions"], 3600)
        if code not in (0, 3010):
            return RepairResult("revert_pending", "failed", f"DISM could not undo the update: {out.strip()[-300:]}", backup)
        if src.exists():
            return RepairResult("revert_pending", "not_fixed", "DISM finished, but the unfinished update is still there.", backup)
        return RepairResult("revert_pending", "fixed", "The half-installed update was undone. Restart to confirm; "
                                                       "Windows Update will offer it again later.", backup)

    def _fix_chkdsk_fix(self, issue: Issue, win: WindowsInstall) -> RepairResult:
        code, out = self.cmd.run(["chkdsk", win.letter, "/f", "/x"], 4 * 3600)
        if code == 3 or code < 0:
            return RepairResult("chkdsk_fix", "failed", "chkdsk could not fix the errors: " + out.strip()[-300:])
        if self._still(win, self._filesystem, ("fs_errors",)):
            return RepairResult("chkdsk_fix", "partial", "Some errors were fixed, but a new check still finds problems. "
                                                         "This can mean the disk is failing.")
        return RepairResult("chkdsk_fix", "fixed", "The file system errors were fixed; a new check finds none.")

    def _fix_sfc_offline(self, issue: Issue, win: WindowsInstall) -> RepairResult:
        args = ["sfc", "/scannow", f"/offbootdir={win.root}", f"/offwindir={win.windir}"]
        code, out = self.cmd.run(args, 3 * 3600)
        low = out.lower()
        if "unable to fix" in low or "could not perform" in low:
            return RepairResult("sfc_offline", "not_fixed", "System File Checker found damaged files it could not repair.")
        code, out = self.cmd.run(["sfc", "/verifyonly", f"/offbootdir={win.root}", f"/offwindir={win.windir}"], 3 * 3600)
        if "did not find any integrity violations" in out.lower():
            return RepairResult("sfc_offline", "fixed", "Windows system files were checked and are intact now.")
        return RepairResult("sfc_offline", "not_fixed", "The re-check still reports damaged system files.")

    def _fix_remove_driver(self, issue: Issue, win: WindowsInstall) -> RepairResult:
        inf = issue.params.get("driver", "")
        if not re.fullmatch(r"oem\d+\.inf", inf, re.I):
            return RepairResult("remove_driver", "failed", "Only separately installed drivers (oemNN.inf) are removed.")
        dest = self.backup_dir("drivers")
        code, out = self.cmd.run(["dism", f"/image:{win.root}", "/export-driver", f"/destination:{dest}"], 1800)
        if code != 0 or not any(dest.iterdir()):
            return RepairResult("remove_driver", "failed", "The drivers could not be saved first, so nothing was removed.")
        code, out = self.cmd.run(["dism", f"/image:{win.root}", "/remove-driver", f"/driver:{inf}"], 900)
        if code not in (0, 3010):
            return RepairResult("remove_driver", "failed", f"DISM could not remove the driver: {out.strip()[-300:]}", str(dest))
        if any(d["inf"].lower() == inf.lower() for d in self.drivers(win)):
            return RepairResult("remove_driver", "not_fixed", "The driver is still installed.", str(dest))
        return RepairResult("remove_driver", "fixed",
                            f"{issue.params.get('file') or inf} was removed. A saved copy of all drivers is on the USB stick "
                            f"({dest}); 'Put a removed driver back' restores it. Windows uses a basic driver until you "
                            "install an updated one.", str(dest))

    def restore_drivers(self, win: WindowsInstall, folder: Path) -> RepairResult:
        self._guard(win)
        code, out = self.cmd.run(["dism", f"/image:{win.root}", "/add-driver", f"/driver:{folder}", "/recurse"], 1800)
        ok = code in (0, 3010)
        return RepairResult("restore_drivers", "fixed" if ok else "failed",
                            "The saved drivers were put back." if ok else f"DISM could not add the drivers: {out.strip()[-300:]}")

    # ---- rescue files (copy only; the source is never changed)
    def rescue_targets(self, win: WindowsInstall) -> list[tuple[str, int]]:
        """Drives a rescue can be copied to: not the Windows drive, with their free space in bytes."""
        import shutil as _sh
        out = []
        for r in self.roots():
            if str(r)[:2].upper() == win.letter.upper():
                continue
            try:
                out.append((str(r)[:2], _sh.disk_usage(str(r)).free))
            except OSError:
                pass
        return out

    def folder_size(self, path: Path, limit: int = 10 ** 13) -> int:
        total = 0
        for dirpath, _, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(dirpath, f))
                except OSError:
                    pass
            if total > limit:
                break
        return total

    def rescue_files(self, win: WindowsInstall, user: str, target: str,
                     progress: Callable[[str], None] = lambda s: None) -> RepairResult:
        if user not in win.users:
            return RepairResult("rescue", "failed", "Unknown user folder.")
        if target[:2].upper() == win.letter.upper():
            return RepairResult("rescue", "failed", "Choose another drive than the broken Windows drive.")
        src_home = win.root / "Users" / user
        dest_home = Path(target[:2] + "\\") / "Rescued files" / f"{user} {time.strftime('%Y-%m-%d %H%M')}"
        copied_any, failed = False, []
        for folder in RESCUE_FOLDERS:
            src = src_home / folder
            if not src.is_dir():
                continue
            progress(f"Copying {folder}…")
            code, out = self.cmd.run(["robocopy", str(src), str(dest_home / folder), "/E", "/COPY:DAT", "/DCOPY:T",
                                      "/R:1", "/W:1", "/XJ", "/NP", "/NFL", "/NDL"], 24 * 3600)
            if code >= 8 or code < 0:            # robocopy: 0-7 success, 8+ some files failed
                failed.append(folder)
            else:
                copied_any = True
        if not copied_any and not failed:
            return RepairResult("rescue", "skipped", "No personal folders with files were found for this user.")
        where = str(dest_home)
        if failed:
            return RepairResult("rescue", "partial", f"Copied to {where}, but some files in {', '.join(failed)} could not be "
                                                     "read (possibly damaged disk areas).")
        return RepairResult("rescue", "fixed", f"Copied to {where}. The original files were not changed.")

    # ---- report
    def save_report(self, win: Optional[WindowsInstall], issues: list[Issue], results: list[RepairResult]) -> Path:
        d = self.usb / "recovery-reports"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"recovery-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        lines = ["AI Computer Doctor - USB Recovery report", time.strftime("%Y-%m-%d %H:%M"), ""]
        if win:
            lines += [f"Windows: {win.name} (build {win.build or '?'}) on {win.letter}", ""]
        lines.append("Problems found:")
        for i in issues or []:
            lines.append(f"- [{i.severity}, {i.certainty}] {i.title}: {i.detail}")
            if i.advice:
                lines.append(f"  What to do: {i.advice}")
        if not issues:
            lines.append("- none found by these checks (this does not prove the computer will start)")
        lines += ["", "Repairs:"]
        for r in results or []:
            lines.append(f"- {r.repair}: {r.outcome} - {r.message}" + (f" (saved copy: {r.backup})" if r.backup else ""))
        if not results:
            lines.append("- none")
        lines += ["", "Log:"] + self.log
        path.write_text("\r\n".join(lines), encoding="utf-8")
        return path


REPAIRS = {
    "rebuild_boot": {"title": "Rebuild the boot files",
                     "what": "Writes fresh start-up files for this Windows with Microsoft's bcdboot. The old boot "
                             "configuration is saved to the USB stick first. Your files are not touched."},
    "revert_pending": {"title": "Undo the half-installed update",
                       "what": "Asks DISM to undo the unfinished update actions. The update can be installed again later."},
    "chkdsk_fix": {"title": "Fix file system errors (chkdsk /f)",
                   "what": "Repairs the file system. It can take a long time. Damaged pieces of files may be moved to a "
                           "'found' folder. Rescue important files first if you have not."},
    "sfc_offline": {"title": "Repair Windows system files",
                    "what": "System File Checker compares Windows' own files with their originals and replaces damaged ones. "
                            "Your files are not touched. It can take 15-60 minutes."},
    "remove_driver": {"title": "Remove the driver that crashes Windows",
                      "what": "All installed drivers are first saved to the USB stick, then this one driver is removed from "
                              "the broken Windows. It can be put back from the menu."},
}
