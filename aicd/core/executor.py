"""Safe PowerShell execution.

Only scripts that ship with the application are executed. Parameters are never
string-interpolated into script text: they are JSON-encoded, base64-wrapped and
decoded inside PowerShell into the $P variable, so no user or evidence data can
change the meaning of a script.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from ..config import IS_WINDOWS, data_dir
from .logger import get_logger

log = get_logger("executor")

MARKER = "<<<AICD_JSON>>>"


@dataclass
class PSResult:
    ok: bool
    data: Any = None
    error: str = ""
    stdout: str = ""
    stderr: str = ""
    returncode: int = 0
    timed_out: bool = False
    duration: float = 0.0
    declined: bool = False   # user refused the administrator prompt


def is_admin() -> bool:
    if not IS_WINDOWS:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # pragma: no cover - windows only
        return False


def _b64_params(params: Optional[dict]) -> str:
    raw = json.dumps(params or {}, default=str)
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def build_script(body: str, params: Optional[dict] = None, backup: Any = None, out_file: Optional[str] = None) -> str:
    """Wrap a module script in the standard envelope (error capture + JSON output)."""
    p64 = _b64_params(params)
    b64 = _b64_params({"v": backup})
    emit = (
        f"[IO.File]::WriteAllText('{out_file}', $__json, (New-Object System.Text.UTF8Encoding($false)))"
        if out_file else
        f"[Console]::Out.Write('{MARKER}' + $__json)"
    )
    return f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
try {{ [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 }} catch {{ }}
$P = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{p64}')) | ConvertFrom-Json
$B = ([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')) | ConvertFrom-Json).v
function Get-AicdNative([string]$File, [string[]]$Arguments) {{
    $out = & $File @Arguments 2>&1 | Out-String
    return @{{ code = $LASTEXITCODE; output = $out.Trim() }}
}}
$__o = $null
try {{
    $__all = @(& {{
{body}
    }})
    $__r = $null
    if ($__all.Count -gt 0) {{ $__r = $__all[$__all.Count - 1] }}
    $__o = @{{ ok = $true; data = $__r }}
}} catch {{
    $__o = @{{ ok = $false; error = $_.Exception.Message; line = $_.InvocationInfo.ScriptLineNumber }}
}}
try {{
    $__json = $__o | ConvertTo-Json -Depth 8 -Compress
}} catch {{
    $__json = '{{"ok":false,"error":"Result could not be serialised"}}'
}}
{emit}
"""


def _parse_envelope(text: str) -> tuple[bool, Any, str]:
    try:
        env = json.loads(text)
    except ValueError as exc:
        return False, None, f"Unreadable diagnostic output ({exc})"
    if not isinstance(env, dict):
        return False, None, "Unexpected diagnostic output"
    if env.get("ok"):
        return True, env.get("data"), ""
    return False, None, str(env.get("error") or "Unknown error")


def run_limited(args: list, timeout: float, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run with a time limit that always holds. On its own, subprocess.run stops the program but then waits
    without a limit for helpers that program started and that still hold its output open."""
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    try:
        out, err = proc.communicate(timeout=timeout)
        return subprocess.CompletedProcess(args, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        if IS_WINDOWS:          # the program and everything it started
            subprocess.Popen(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=0x08000000).wait(15)
        proc.kill()
        try:
            proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            for pipe in (proc.stdout, proc.stderr):     # a helper survived: leave it, do not wait for it
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
        raise


class PowerShellRunner:
    """Runs the shipped scripts with timeouts, without console windows, with optional elevation.

    PowerShell scripts run with Windows PowerShell; scripts marked as bash (`shell.Sh`, the Linux checks
    and repairs) are handed to the shell runner."""

    def __init__(self):
        from .shell import ShellRunner
        self.exe = self._find_powershell()
        self._admin = is_admin()
        self.shell = ShellRunner()

    @property
    def available(self) -> bool:
        return self.exe is not None or (not IS_WINDOWS and self.shell.available)

    @property
    def admin(self) -> bool:
        return self._admin

    def too_old(self) -> str:
        """Windows 7 ships PowerShell 2, which cannot run the checks. Returns what to install, or ''."""
        if not IS_WINDOWS or sys.getwindowsversion()[:2] >= (6, 2):
            return ""
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\PowerShell\3\PowerShellEngine") as k:
                version = str(winreg.QueryValueEx(k, "PowerShellVersion")[0])
        except OSError:
            version = "2.0"
        if version.startswith("5."):
            return ""
        return (f"This Windows 7 has PowerShell {version}. The doctor needs version 5.1: install 'Windows Management Framework 5.1' "
                "from Microsoft (free), restart, and open the doctor again.")

    @staticmethod
    def _find_powershell() -> Optional[str]:
        if IS_WINDOWS:
            root = os.environ.get("SystemRoot", r"C:\Windows")
            candidate = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
            if os.path.exists(candidate):
                return candidate
            return "powershell.exe"
        override = os.environ.get("AICD_PWSH")
        return override if override and os.path.exists(override) else None

    def run(self, body: str, params: Optional[dict] = None, timeout: int = 60,
            elevate: bool = False, backup: Any = None) -> PSResult:
        from .shell import Sh
        if isinstance(body, Sh):
            return self.shell.run(body, params, timeout, elevate, backup)
        if self.exe is None:
            return PSResult(False, error="PowerShell is not available on this system (Windows is required).")
        if elevate and not self._admin:
            return self._run_elevated(body, params, timeout, backup)
        script = build_script(body, params, backup)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        args = [self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
        if len(encoded) > 30000:
            return self._run_via_file(script, timeout)
        return self._spawn(args, timeout)

    def _spawn(self, args: list[str], timeout: int) -> PSResult:
        start = time.monotonic()
        kwargs: dict[str, Any] = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            if os.path.basename(str(args[0])).lower() == "powershell.exe":
                # Started from PowerShell 7, its module folders are inherited and Windows PowerShell then loads
                # modules that do not fit it. Without the variable it uses its own folders.
                kwargs["env"] = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        try:
            proc = run_limited(args, timeout, **kwargs)
        except subprocess.TimeoutExpired:
            return PSResult(False, error=f"Timed out after {timeout} seconds", timed_out=True,
                            duration=time.monotonic() - start)
        except OSError as exc:
            return PSResult(False, error=f"Could not start PowerShell: {exc}", duration=time.monotonic() - start)
        out = proc.stdout.decode("utf-8", errors="replace")
        err = proc.stderr.decode("utf-8", errors="replace")
        dur = time.monotonic() - start
        idx = out.rfind(MARKER)
        if idx < 0:
            msg = (err.strip() or out.strip() or "No output")[:600]
            return PSResult(False, error=msg, stdout=out, stderr=err, returncode=proc.returncode, duration=dur)
        ok, data, error = _parse_envelope(out[idx + len(MARKER):].strip())
        return PSResult(ok, data, error, out, err, proc.returncode, duration=dur)

    def _temp_dir(self) -> str:
        d = data_dir() / "run"
        d.mkdir(exist_ok=True)
        return str(d)

    def _run_via_file(self, script: str, timeout: int) -> PSResult:
        path = os.path.join(self._temp_dir(), f"s_{uuid.uuid4().hex}.ps1")
        try:
            with open(path, "w", encoding="utf-8-sig") as fh:
                fh.write(script)
            return self._spawn([self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", path], timeout)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def _run_elevated(self, body: str, params: Optional[dict], timeout: int, backup: Any) -> PSResult:
        """Run one script elevated through the standard Windows UAC prompt."""
        if not IS_WINDOWS:
            return PSResult(False, error="Administrator rights are required for this repair.")
        start = time.monotonic()
        tmp = self._temp_dir()
        token = uuid.uuid4().hex
        script_path = os.path.join(tmp, f"e_{token}.ps1")
        out_path = os.path.join(tmp, f"e_{token}.json")
        with open(script_path, "w", encoding="utf-8-sig") as fh:
            fh.write(build_script(body, params, backup, out_file=out_path.replace("'", "''")))
        try:
            code = _shell_execute_runas(
                self.exe,
                f'-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "{script_path}"',
                timeout,
            )
            dur = time.monotonic() - start
            if code == "declined":
                return PSResult(False, error="Administrator permission was declined.", declined=True, duration=dur)
            if code == "timeout":
                return PSResult(False, error=f"Timed out after {timeout} seconds", timed_out=True, duration=dur)
            if code == "error":
                return PSResult(False, error="Could not start the elevated repair process.", duration=dur)
            try:
                with open(out_path, "r", encoding="utf-8") as fh:
                    text = fh.read()
            except OSError:
                return PSResult(False, error="The elevated repair produced no result.", duration=dur)
            ok, data, error = _parse_envelope(text)
            return PSResult(ok, data, error, duration=dur)
        finally:
            for p in (script_path, out_path):
                try:
                    os.remove(p)
                except OSError:
                    pass


def _shell_execute_runas(exe: str, params: str, timeout: int) -> str:  # pragma: no cover - windows only
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
        ]

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SEE_MASK_NO_CONSOLE = 0x00008000
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NO_CONSOLE
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = params
    info.nShow = 0  # SW_HIDE
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = kernel32.GetLastError()
        return "declined" if err == 1223 else "error"
    if not info.hProcess:
        return "error"
    try:
        wait = kernel32.WaitForSingleObject(info.hProcess, int(timeout * 1000))
        if wait != 0:
            kernel32.TerminateProcess(info.hProcess, 1)
            return "timeout"
        return "done"
    finally:
        kernel32.CloseHandle(info.hProcess)


def relaunch_as_admin() -> bool:  # pragma: no cover - windows only
    """Restart the whole application elevated. Returns True if the new instance was started."""
    if not IS_WINDOWS:
        return False
    if getattr(sys, "frozen", False):
        exe, args = sys.executable, " ".join(f'"{a}"' for a in sys.argv[1:])
    else:
        exe = sys.executable.replace("python.exe", "pythonw.exe")
        if not os.path.exists(exe):
            exe = sys.executable
        args = " ".join(f'"{a}"' for a in [os.path.abspath(sys.argv[0])] + sys.argv[1:])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, args, None, 1)
    return rc > 32


def pid_alive(pid: int) -> bool:
    """True if a process with this id is still running (used to tell interrupted work from running work)."""
    if not pid or pid < 0:
        return False
    if pid == os.getpid():
        return True
    if IS_WINDOWS:  # pragma: no cover - windows only
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.GetLastError() == 5             # access denied: it exists
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return True
            return code.value == 259                      # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class OperationLock:
    """Prevents repairs from running concurrently (inside this process and across instances)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._path = data_dir() / "repair.lock"
        self._fh = None

    def acquire(self) -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._path.exists():
                try:
                    owner = int(self._path.read_text().strip() or 0)
                except (OSError, ValueError):
                    owner = 0
                if not pid_alive(owner) or time.time() - self._path.stat().st_mtime > 3 * 3600:
                    self._path.unlink()  # stale lock from an instance that crashed or was closed mid-repair
            fd = os.open(str(self._path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            self._lock.release()
            return False
        except OSError:
            return True  # cannot create lock file; still protected in-process

    def release(self):
        try:
            self._path.unlink()
        except OSError:
            pass
        if self._lock.locked():
            self._lock.release()
