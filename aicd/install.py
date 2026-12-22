"""Installing, uninstalling and updating the built program - for the current user only, no administrator.

* install: copy the portable build to %LOCALAPPDATA%\\Programs\\AIComputerDoctor, add Start menu and desktop
  shortcuts and an entry in Settings > Apps (so it can be uninstalled normally).
* uninstall: remove shortcuts, the Apps entry, the start-with-Windows entry and the program folder. The
  person's history and reports are kept unless they ask to delete them.
* update from a USB stick (or any folder): a newer build (version.txt) replaces the installed one after the
  program closes.
* portable mode: a file named portable.txt next to the program keeps all data in a "data" folder beside it
  (for running from a USB stick).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from . import APP_NAME, __version__

EXE = "AIComputerDoctor.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AIComputerDoctor"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

SHORTCUT_SCRIPT = r"""
$shell = New-Object -ComObject WScript.Shell
$made = @()
foreach ($dir in @([Environment]::GetFolderPath('Programs'), $(if ($P.desktop) { [Environment]::GetFolderPath('Desktop') }))) {
    if (-not $dir) { continue }
    $path = $dir + '\AI Computer Doctor.lnk'
    if ($P.remove) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue; continue }
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = [string]$P.exe
    $s.WorkingDirectory = [string]$P.folder
    $s.IconLocation = [string]$P.exe + ',0'
    $s.Description = 'Find and fix computer problems'
    $s.Save()
    $made += $path
}
@{ shortcuts = $made }
"""


def install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / "AIComputerDoctor"


def program_folder() -> Optional[Path]:
    """Folder of the running built program (None when running from source)."""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else None


def is_installed_copy() -> bool:
    here = program_folder()
    return bool(here and here.resolve() == install_dir().resolve())


def parse_version(text: str) -> tuple[int, ...]:
    parts = []
    for p in (text or "").strip().split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def build_version(folder: Path) -> Optional[str]:
    try:
        return (Path(folder) / "version.txt").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _registry(set_values: Optional[dict] = None, delete: bool = False) -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        if delete:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
            return True
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            for name, value in (set_values or {}).items():
                kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
                winreg.SetValueEx(k, name, 0, kind, value)
        return True
    except OSError:
        return False


def _remove_run_entry():
    if sys.platform != "win32":
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "AIComputerDoctor")
    except OSError:
        pass


def _folder_size_kb(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) // 1024


def install(runner, source: Optional[Path] = None, dest: Optional[Path] = None, desktop: bool = True) -> tuple[bool, str]:
    source = Path(source or program_folder() or "")
    dest = Path(dest or install_dir())
    if not (source / EXE).exists():
        return False, "Install works from the built program (AIComputerDoctor.exe); build it first with build_exe.bat."
    try:
        if source.resolve() != dest.resolve():
            shutil.copytree(source, dest, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("data", "portable.txt", "*.wsb"))
    except OSError as exc:
        return False, f"The program could not be copied: {exc}"
    exe = dest / EXE
    res = runner.run(SHORTCUT_SCRIPT, {"exe": str(exe), "folder": str(dest), "desktop": desktop, "remove": False}, timeout=60)
    _registry({"DisplayName": APP_NAME, "DisplayVersion": build_version(dest) or __version__,
               "Publisher": "AI Computer Doctor", "DisplayIcon": f"{exe},0", "InstallLocation": str(dest),
               "UninstallString": f'"{exe}" --uninstall', "NoModify": 1, "NoRepair": 1,
               "EstimatedSize": _folder_size_kb(dest)})
    note = "" if res.ok else f" (shortcuts could not be made: {res.error})"
    return True, f"Installed in {dest}. Start it from the Start menu{' or the desktop' if desktop else ''}.{note}"


def uninstall(runner, delete_data: bool = False, dest: Optional[Path] = None) -> tuple[bool, str]:
    dest = Path(dest or install_dir())
    runner.run(SHORTCUT_SCRIPT, {"exe": "", "folder": "", "desktop": True, "remove": True}, timeout=60)
    _registry(delete=True)
    _remove_run_entry()
    if delete_data:
        from .config import data_dir
        shutil.rmtree(data_dir(), ignore_errors=True)
    if dest.exists():
        # the running program cannot delete itself: a small command waits until it has closed
        _detached(f'ping 127.0.0.1 -n 4 >nul & rmdir /s /q "{dest}"')
    kept = "" if delete_data else " Your history and reports were kept."
    return True, f"{APP_NAME} was removed.{kept}"


def find_usb_builds(drives: Optional[list[str]] = None) -> list[tuple[Path, str]]:
    """Builds on removable drives: <drive>\\AIComputerDoctor\\AIComputerDoctor.exe with a version.txt."""
    if drives is None:
        drives = _removable_drives()
    found = []
    for d in drives:
        folder = Path(d) / "AIComputerDoctor"
        ver = build_version(folder)
        if ver and (folder / EXE).exists():
            found.append((folder, ver))
    return found


def _removable_drives() -> list[str]:
    if sys.platform != "win32":
        return []
    import ctypes
    import string
    k32 = ctypes.windll.kernel32
    mask = k32.GetLogicalDrives()
    return [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase)
            if mask >> i & 1 and k32.GetDriveTypeW(f"{c}:\\") == 2]   # 2 = DRIVE_REMOVABLE


def update_from(source: Path, dest: Optional[Path] = None, current: str = __version__,
                restart: bool = True, launch=None) -> tuple[bool, str]:
    """Replace the installed program with a newer build from `source` once this program has closed."""
    source, dest = Path(source), Path(dest or program_folder() or install_dir())
    new = build_version(source)
    if not new or not (source / EXE).exists():
        return False, f"No {APP_NAME} build with a version.txt was found in {source}."
    if parse_version(new) <= parse_version(current):
        return False, f"The build in {source} is version {new}; this program is already {current}. Nothing to update."
    pid = os.getpid()
    cmd = (f'(for /l %i in (1,1,60) do (tasklist /fi "PID eq {pid}" | find "{pid}" >nul && ping 127.0.0.1 -n 2 >nul)) '
           f'& robocopy "{source}" "{dest}" /E /XD data /XF portable.txt /R:2 /W:1 >nul'
           + (f' & start "" "{dest / EXE}"' if restart else ""))
    try:
        (launch or _detached)(cmd)
    except OSError as exc:
        return False, f"The update could not be started: {exc}"
    return True, f"Version {new} will be installed when {APP_NAME} closes (it then starts again)."


def _detached(command: str):
    if sys.platform != "win32":
        raise OSError("Only on Windows")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(f'cmd.exe /c {command}', creationflags=flags, close_fds=True)
