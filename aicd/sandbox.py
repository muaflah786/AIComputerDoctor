"""Safe real-repair testing in Windows Sandbox (a throw-away Windows that is deleted when it closes).

`make_wsb()` writes a .wsb file that starts Windows Sandbox with the portable build mapped read-only and a
results folder mapped writable, and runs `AIComputerDoctor.exe --sandbox-selftest`. Inside the sandbox each
scenario deliberately breaks one thing, runs the doctor with the complaint a person would type, lets it
repair (permission answered "yes" automatically) and records whether the problem was found, repaired and
verified.

The break scripts are dangerous on a real computer, so `run_selftest()` refuses to run anywhere except in
Windows Sandbox: `in_sandbox()` must be true (the sandbox's fixed user name). There is no override.
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SANDBOX_USER = "WDAGUtilityAccount"     # the only account Windows Sandbox has


@dataclass
class Scenario:
    name: str
    complaint: str            # what a person would type
    expect: str               # finding id the doctor must find
    break_script: str         # PowerShell that causes the problem (sandbox only)


SCENARIOS = [
    Scenario("Print Spooler stopped and disabled", "my printer is not printing", "service.disabled", r"""
Stop-Service -Name Spooler -Force -ErrorAction Stop
Set-Service -Name Spooler -StartupType Disabled -ErrorAction Stop
@{ done = $true }
"""),
    Scenario("Broken proxy set by adware", "internet is not working in the browser", "net.broken_proxy", r"""
$p = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
Set-ItemProperty -Path $p -Name ProxyServer -Value '127.0.0.1:9'
Set-ItemProperty -Path $p -Name ProxyEnable -Value 1 -Type DWord
@{ done = $true }
"""),
    Scenario("Camera blocked in privacy settings", "my camera is not working in zoom", "camera.privacy_blocked", r"""
$k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam'
New-Item -Path $k -Force | Out-Null
Set-ItemProperty -Path $k -Name Value -Value 'Deny'
@{ done = $true }
"""),
    Scenario("Browser homepage hijacked by a policy", "my browser homepage changed by itself", "browser.hijack_policies", r"""
$k = 'HKCU:\Software\Policies\Microsoft\Edge'
New-Item -Path $k -Force | Out-Null
Set-ItemProperty -Path $k -Name HomepageLocation -Value 'http://hijack.invalid/'
Set-ItemProperty -Path $k -Name RestoreOnStartup -Value 4 -Type DWord
@{ done = $true }
"""),
]


def in_sandbox() -> bool:
    return sys.platform == "win32" and os.environ.get("USERNAME", "").lower() == SANDBOX_USER.lower()


def make_wsb(app_folder: Path, results_folder: Path, out: Path) -> Path:
    """Write a Windows Sandbox configuration that runs the self-test of the portable build in app_folder."""
    app_folder, results_folder = Path(app_folder).resolve(), Path(results_folder).resolve()
    results_folder.mkdir(parents=True, exist_ok=True)
    inside_app = r"C:\Users\WDAGUtilityAccount\Desktop\AIComputerDoctor"
    inside_res = r"C:\Users\WDAGUtilityAccount\Desktop\results"
    exe = inside_app + r"\AIComputerDoctor.exe"
    from xml.sax.saxutils import escape
    xml = f"""<Configuration>
  <VGpu>Disable</VGpu>
  <Networking>Enable</Networking>
  <MappedFolders>
    <MappedFolder><HostFolder>{escape(str(app_folder))}</HostFolder><SandboxFolder>{inside_app}</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>{escape(str(results_folder))}</HostFolder><SandboxFolder>{inside_res}</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>cmd.exe /c "{exe}" --sandbox-selftest "{inside_res}" &gt; "{inside_res}\\console.txt" 2&gt;&amp;1</Command></LogonCommand>
</Configuration>
"""
    out = Path(out)
    out.write_text(xml, encoding="utf-8")
    return out


def run_selftest(results_folder: Path, runner=None, engine_factory=None) -> dict:
    """Break, diagnose, repair and verify each scenario. Only inside Windows Sandbox."""
    if not in_sandbox():
        raise PermissionError("The repair self-test changes Windows settings on purpose and only runs inside "
                              "Windows Sandbox. Nothing was changed.")
    from .config import Settings
    from .core.executor import PowerShellRunner
    from .core.history import History
    from .engine.engine import Engine, SilentUI
    results_folder = Path(results_folder)
    results_folder.mkdir(parents=True, exist_ok=True)
    runner = runner or PowerShellRunner()
    out = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "admin": bool(runner.admin), "scenarios": []}
    for sc in SCENARIOS:
        row = {"name": sc.name, "complaint": sc.complaint, "expected": sc.expect}
        broke = runner.run(sc.break_script, timeout=60)
        row["broken"] = broke.ok
        if not broke.ok:
            row.update(result="not tested", reason=f"could not create the problem: {broke.error}")
            out["scenarios"].append(row)
            continue
        settings = Settings(results_folder / "settings.json")
        engine = (engine_factory or Engine)(runner, History(results_folder / "history.db"), settings)
        session = engine.diagnose_and_repair(sc.complaint, SilentUI(True))
        found = next((p for p in session.problems if p.finding.id == sc.expect), None)
        row["found"] = found is not None
        row["outcome"] = found.outcome if found else None
        row["summary"] = found.summary if found else ""
        row["repairs"] = [(a.repair_id, a.outcome) for a in (found.attempts if found else [])]
        row["result"] = ("passed" if found and found.outcome in ("resolved", "reboot_required") else
                         ("found, not repaired" if found else "not found"))
        out["scenarios"].append(row)
    out["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out["passed"] = sum(r["result"] == "passed" for r in out["scenarios"])
    (results_folder / "selftest.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return out


def summary_text(result: dict) -> str:
    lines = [f"Repair self-test in Windows Sandbox: {result.get('passed', 0)} of {len(result.get('scenarios', []))} passed"]
    for r in result.get("scenarios", []):
        lines.append(f"- {r['name']}: {r['result']}" + (f" ({r.get('reason')})" if r.get("reason") else ""))
    return "\n".join(lines)


def find_build(start: Optional[Path] = None) -> Optional[Path]:
    """The portable build folder (dist/AIComputerDoctor), or the folder of the running exe."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    root = Path(start or Path(__file__).resolve().parents[1])
    cand = root / "dist" / "AIComputerDoctor"
    return cand if (cand / "AIComputerDoctor.exe").exists() else None
