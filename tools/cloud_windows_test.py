"""Real Windows test on a GitHub-hosted runner (a clean Windows machine that is deleted after the run).

  python tools/cloud_windows_test.py checks  results    every Windows check for real; nothing is changed
  python tools/cloud_windows_test.py repairs results    break one setting, let the doctor repair it, measure it, undo it

"repairs" breaks Windows on purpose. It refuses to run anywhere except on a GitHub-hosted runner. No override.
"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aicd.config import Settings  # noqa: E402
from aicd.core.executor import PowerShellRunner  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.core.models import CheckContext  # noqa: E402
from aicd.engine.engine import NET_ALLOW, NETWORK_TEST_QUESTION, Engine, SilentUI  # noqa: E402
from aicd.modules import CHECKS, REPAIRS  # noqa: E402
from aicd.modules.everyday import _DESKTOP_ICONS  # noqa: E402
from aicd.sandbox import SCENARIOS  # noqa: E402


def on_throwaway_machine() -> bool:
    return (sys.platform == "win32" and os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")


def reg(path, name, value, kind="DWord"):
    v = f"'{value}'" if kind == "String" else value
    return (f"if (-not (Test-Path '{path}')) {{ New-Item -Path '{path}' -Force | Out-Null }}\n"
            f"Set-ItemProperty -Path '{path}' -Name '{name}' -Value {v} -Type {kind} -ErrorAction Stop\n@{{ done = $true }}")


def read(path, name):
    return f"@{{ value = [string](Get-ItemProperty -Path '{path}' -Name '{name}' -ErrorAction SilentlyContinue).'{name}' }}"


def power(setting):
    return (f"$q = [string](& powercfg.exe /query SCHEME_CURRENT 238c9fa8-0aad-41ed-83f4-97be242c8f20 {setting} | Out-String)\n"
            "$v = @([regex]::Matches($q, '0x([0-9a-fA-F]{8})') | ForEach-Object { [Convert]::ToInt64($_.Groups[1].Value, 16) })\n"
            "@{ value = [string]$v[$v.Count - 2] }")


def set_power(setting, value):
    return (f"& powercfg.exe /setacvalueindex SCHEME_CURRENT 238c9fa8-0aad-41ed-83f4-97be242c8f20 {setting} {value}\n"
            "if ($LASTEXITCODE -ne 0) { throw 'powercfg failed' }\n& powercfg.exe /setactive SCHEME_CURRENT\n@{ done = $true }")


ADV = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
PWR = r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power"
STOR = r"HKLM:\SYSTEM\CurrentControlSet\Control\StorageDevicePolicies"
USBSTOR = r"HKLM:\SYSTEM\CurrentControlSet\Services\USBSTOR"
DVR = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR"
BAR = r"HKCU:\Software\Microsoft\GameBar"
DESK = r"HKCU:\Control Panel\Desktop"
IDLE, RTC = "29f6c1db-86da-48c5-9fdb-f2b67b1f44da", "bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d"
# hide the icons as a person does (desktop menu); then read the setting AND whether the icons are really visible
HIDE = REPAIRS["desktop.show_icons"].rollback_script
SEEN = _DESKTOP_ICONS + ("@{ value = 'hidden=' + [string](Get-ItemProperty -Path '" + ADV + "' -Name HideIcons).HideIcons + ' visible=' + [AicdDesktop]::Shown() }")
# complaint, finding, repair, break script, independent reading, broken value, repaired value
SETTINGS = [
    ("computer does not shut down properly", "power.fast_startup", "power.disable_fast_startup", reg(PWR, "HiberbootEnabled", 1), read(PWR, "HiberbootEnabled"), "1", "0"),
    ("laptop does not go to sleep", "power.never_sleeps", "power.set_sleep", set_power(IDLE, 0), power(IDLE), "0", "1800"),
    ("computer wakes up by itself", "power.wake_timers", "power.disable_wake_timers", set_power(RTC, 1), power(RTC), "1", "0"),
    ("desktop icons disappeared", "desktop.icons_hidden", "desktop.show_icons", HIDE, SEEN, "hidden=1 visible=0", "hidden=0 visible=1"),
    ("no thumbnails in my picture folder", "desktop.no_thumbnails", "desktop.show_thumbnails", reg(ADV, "IconsOnly", 1), read(ADV, "IconsOnly"), "1", "0"),
    ("blurry text", "desktop.font_smoothing", "desktop.smooth_text", reg(DESK, "FontSmoothing", 0, "String"), read(DESK, "FontSmoothing"), "0", "2"),
    ("usb drive is write protected", "usb.policy_readonly", "usb.allow_write", reg(STOR, "WriteProtect", 1), read(STOR, "WriteProtect"), "1", "0"),
    ("usb drive not showing", "usb.storage_disabled", "usb.enable_storage", reg(USBSTOR, "Start", 4), read(USBSTOR, "Start"), "4", "3"),
    ("low fps in games", "game.background_recording", "game.stop_background_recording", reg(DVR, "HistoricalCaptureEnabled", 1), read(DVR, "HistoricalCaptureEnabled"), "1", "0"),
    ("game stutter", "game.mode_off", "game.enable_game_mode", reg(BAR, "AutoGameModeEnabled", 0), read(BAR, "AutoGameModeEnabled"), "0", "1"),
]


class CloudUI(SilentUI):
    """Says yes to repairs and the network test. Never claims a problem is gone: nobody is watching."""

    def __init__(self):
        super().__init__(True)

    def ask(self, question, options):
        return NET_ALLOW if question == NETWORK_TEST_QUESTION else None


def run_checks(out: Path) -> dict:
    runner = PowerShellRunner()
    symptoms = {s for c in CHECKS.values() for s in c.symptoms}

    def one(c):
        t = time.time()
        res = runner.run(c.script, dict(c.params) or None, timeout=c.timeout)
        row = {"id": c.id, "ok": res.ok, "seconds": round(time.time() - t, 1), "error": res.error or "", "findings": []}
        if res.ok:
            try:
                row["findings"] = [f"{f.severity}: {f.id}" for f in c.analyze(res.data, CheckContext(runner.admin, set(symptoms), "")) or []]
            except Exception as exc:
                row.update(ok=False, error=f"analysis: {type(exc).__name__}: {exc}")
        row["data"] = res.data
        return row
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(one, [c for c in CHECKS.values() if "windows" in c.platforms]))
    return {"admin": runner.admin, "rows": rows, "failed": [r["id"] for r in rows if not r["ok"]]}


def run_repairs(out: Path) -> dict:
    if not on_throwaway_machine():
        raise SystemExit("REFUSED: this test breaks Windows settings on purpose and only runs on a GitHub-hosted machine. Nothing was changed.")
    runner = PowerShellRunner()
    engine = Engine(runner, History(out / "history.db"), Settings(out / "settings.json"))
    rows = []

    def value(script):
        r = runner.run(script, timeout=60)
        return str((r.data or {}).get("value")) if r.ok else f"error: {r.error}"
    part = os.environ.get("AICD_PART", "")          # two machines share the work
    for complaint, fid, rid, brk, truth, bad, good in {"1": SETTINGS[:5], "2": SETTINGS[5:]}.get(part, SETTINGS):
        row = {"name": rid, "steps": {}}
        st = row["steps"]
        b = runner.run(brk, timeout=60)
        print(time.strftime("%H:%M:%S"), rid, "broken:", b.ok, flush=True)
        st["broken"] = b.ok and value(truth) == bad
        if not st["broken"]:
            row.update(result="not tested", detail=b.error or f"value is {value(truth)}")
            rows.append(row)
            continue
        s = engine.diagnose_and_repair(complaint, CloudUI())
        print(time.strftime("%H:%M:%S"), rid, "doctor finished:", s.overall, flush=True)
        p = next((p for p in s.problems if p.finding.id == fid), None)
        st["found"] = p is not None
        st["said"] = p.outcome if p else ""
        st["really_fixed"] = value(truth) == good
        # undo, measured on its own: break again, save, repair, put back
        rep = REPAIRS[rid]
        runner.run(brk, timeout=60)
        saved = runner.run(rep.backup_script, {}, timeout=60)
        runner.run(rep.script, {}, timeout=120)
        mid = value(truth)
        runner.run(rep.rollback_script, {}, timeout=120, backup=saved.data)
        st["undone"] = mid == good and value(truth) == bad
        runner.run(rep.script, {}, timeout=120)
        time.sleep(6 if rid.startswith("desktop.") else 0)          # Explorer may write old values back a little later
        st["stays_fixed"] = value(truth) == good
        honest = st["said"] in ("resolved", "unverified", "reboot_required")
        row["result"] = "passed" if st["found"] and st["really_fixed"] and st["undone"] and st["stays_fixed"] and honest else "FAILED"
        row["detail"] = f"after repair {value(truth)}; {p.summary if p else 'found instead: ' + ', '.join(f.id for f in s.findings)}"[:300]
        rows.append(row)
    for sc in {"1": SCENARIOS[:2], "2": SCENARIOS[2:]}.get(part, SCENARIOS):
        b = runner.run(sc.break_script, timeout=60)
        row = {"name": sc.name, "steps": {"broken": b.ok}}
        print(time.strftime("%H:%M:%S"), sc.name, "broken:", b.ok, flush=True)
        if b.ok:
            s = engine.diagnose_and_repair(sc.complaint, CloudUI())
            p = next((p for p in s.problems if p.finding.id == sc.expect), None)
            again = [f.id for f in engine.diagnose(sc.complaint, CloudUI()).findings]
            row["steps"].update(found=p is not None, said=p.outcome if p else "", gone_on_new_diagnosis=sc.expect not in again)
            row["result"] = "passed" if p and p.outcome in ("resolved", "reboot_required", "unverified") and sc.expect not in again else "FAILED"
            row["detail"] = (p.summary if p else "found instead: " + ", ".join(again))[:300]
        else:
            row.update(result="not tested", detail=b.error)
        rows.append(row)
    if part != "2":             # public DNS: change, measure, put back
        rep = REPAIRS["net.set_public_dns"]
        dns = ("$i = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric)[0].InterfaceIndex\n"
               "@{ value = (@((Get-DnsClientServerAddress -InterfaceIndex $i -AddressFamily IPv4).ServerAddresses) -join ',') }")
        old = value(dns)
        saved = runner.run(rep.backup_script, {}, timeout=60)
        done = runner.run(rep.script, {}, timeout=90)
        mid = value(dns)
        runner.run(rep.rollback_script, {}, timeout=90, backup=saved.data)
        back = value(dns)
        ok = saved.ok and done.ok and mid == "1.1.1.1,8.8.8.8" and back == old
        rows.append({"name": "Public DNS set and put back", "steps": {}, "result": "passed" if ok else "FAILED", "detail": f"{old} -> {mid} -> {back} {done.error or saved.error or ''}"})
    refused = runner.run(REPAIRS["usb.assign_letter"].script, {"disk": 0, "partition": 1}, timeout=60)
    ok = not refused.ok and "not a USB drive" in (refused.error or "")
    rows.append({"name": "USB repair refuses the computer's own disk", "steps": {}, "result": "passed" if ok else "FAILED", "detail": refused.error})
    return {"admin": runner.admin, "rows": rows, "failed": [r["name"] for r in rows if r["result"] == "FAILED"]}


def main() -> int:
    mode, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    result = run_checks(out) if mode == "checks" else run_repairs(out)
    (out / f"{mode}.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    lines = [f"## {mode.capitalize()} on real Windows ({os.environ.get('ImageOS', sys.platform)}, administrator: {result['admin']})", ""]
    if mode == "checks":
        lines += [f"{len(result['rows']) - len(result['failed'])} of {len(result['rows'])} checks ran.", "", "| Check | Ran | Seconds | Found / error |", "|---|---|---|---|"]
        lines += [f"| {r['id']} | {'yes' if r['ok'] else '**NO**'} | {r['seconds']} | {(r['error'] or ', '.join(r['findings']))[:200].replace('|', '/')} |" for r in result["rows"]]
    else:
        lines += ["| Test | Result | Steps | Detail |", "|---|---|---|---|"]
        lines += [f"| {r['name']} | {r['result']} | {r['steps']} | {str(r['detail']).replace('|', '/')} |" for r in result["rows"]]
    text = "\n".join(lines).replace("\r", "") + "\n"
    print(text.encode("ascii", "replace").decode())
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
