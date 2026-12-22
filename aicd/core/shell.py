"""Safe shell (bash) execution for Linux checks and repairs.

Same rules as the PowerShell runner: only scripts that ship with the application run, and parameters are
never pasted into script text. Each parameter is passed as an environment variable AICD_P_<NAME> and the
script reads it as "$AICD_P_NAME" (always quoted), so evidence data cannot change what a script does.

A script reports its result in sections:

    section links          # starts the section "links"
    ip -o link             # everything printed until the next section belongs to it

The result data is a dict {section name: text}. A script fails by calling `fail "reason"`; reaching
the end of the script means success. Elevation uses pkexec (the desktop's own password prompt).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Optional

SECTION = "@@AICD@@"
DECLINED_CODES = (126, 127)          # pkexec: dialog dismissed / not authorised

PRELUDE = f"""set -u
export LC_ALL=C LANG=C
section() {{ printf '\\n{SECTION}%s\\n' "$1"; }}
fail() {{ printf '%s\\n' "$*" >&2; exit 3; }}
have() {{ command -v "$1" >/dev/null 2>&1; }}
"""


class Sh(str):
    """Marks a script as a bash script (runs with ShellRunner instead of PowerShell)."""


def _env_name(key: str) -> str:
    name = re.sub(r"[^A-Za-z0-9]", "_", str(key)).upper()
    return f"AICD_P_{name}"


def param_env(params: Optional[dict], backup: Any = None) -> dict[str, str]:
    env = {}
    for k, v in (params or {}).items():
        if isinstance(v, bool):
            v = "1" if v else ""
        elif isinstance(v, (dict, list)):
            v = json.dumps(v)
        elif v is None:
            v = ""
        env[_env_name(k)] = str(v).replace("\x00", "")
    if backup is not None:
        env["AICD_BACKUP"] = backup if isinstance(backup, str) else json.dumps(backup)
    return env


def parse_sections(text: str) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    name = "_"
    for line in text.splitlines():
        if line.startswith(SECTION):
            name = line[len(SECTION):].strip() or "_"
            out.setdefault(name, [])
            continue
        out.setdefault(name, []).append(line)
    data = {k: "\n".join(v).strip() for k, v in out.items()}
    if not data.get("_"):
        data.pop("_", None)
    return data


class ShellRunner:
    """Runs bash scripts with a timeout; returns the same result type as the PowerShell runner."""

    def __init__(self):
        self.bash = shutil.which("bash")

    @property
    def available(self) -> bool:
        return self.bash is not None

    @property
    def admin(self) -> bool:
        return hasattr(os, "geteuid") and os.geteuid() == 0

    def run(self, body: str, params: Optional[dict] = None, timeout: int = 60,
            elevate: bool = False, backup: Any = None):
        from .executor import PSResult
        if not self.available:
            return PSResult(False, error="bash is not available on this system.")
        start = time.monotonic()
        fd, path = tempfile.mkstemp(prefix="aicd_", suffix=".sh")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(PRELUDE + str(body) + "\nexit 0\n")
            env_vars = param_env(params, backup)
            if elevate and not self.admin:
                pk = shutil.which("pkexec")
                if not pk:
                    return PSResult(False, error="Administrator rights are needed and no password prompt (pkexec) is available.")
                os.chmod(path, 0o644)
                args = [pk, "/usr/bin/env"] + [f"{k}={v}" for k, v in env_vars.items()] + [self.bash, path]
                env = None
            else:
                args = [self.bash, path]
                env = dict(os.environ, **env_vars)
            try:
                proc = subprocess.run(args, capture_output=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                return PSResult(False, error=f"Timed out after {timeout} seconds", timed_out=True,
                                duration=time.monotonic() - start)
            except OSError as exc:
                return PSResult(False, error=f"Could not start bash: {exc}", duration=time.monotonic() - start)
            out = proc.stdout.decode("utf-8", errors="replace")
            err = proc.stderr.decode("utf-8", errors="replace")
            dur = time.monotonic() - start
            if elevate and not self.admin and proc.returncode in DECLINED_CODES:
                return PSResult(False, error="Administrator permission was declined.", declined=True, duration=dur)
            if proc.returncode != 0:
                msg = (err.strip().splitlines() or [f"exit code {proc.returncode}"])[-1][:600]
                return PSResult(False, error=msg, stdout=out, stderr=err, returncode=proc.returncode, duration=dur)
            return PSResult(True, parse_sections(out), "", out, err, 0, duration=dur)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
