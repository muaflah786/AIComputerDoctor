"""Windows stability: blue screens, unexpected shutdowns, hardware errors, system file integrity,
essential services and the Windows shell (Start menu, taskbar, Explorer)."""
from __future__ import annotations

import re

from ..core.models import (OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_REBOOT, OUTCOME_RESOLVED, RISK_DISRUPTIVE,
                           RISK_MODERATE, Check, Finding, Repair)
from .common import analyze_services, as_list, num, services_script

CATEGORY = "system"
SYM = ("bsod", "random_restart", "boot_problem", "system_files", "service_error", "freezing")

CRASHES_SCRIPT = r"""
$start = (Get-Date).AddDays(-30)
$bsod = @(); $unexpected = @(); $whea = @(); $memdiag = @()
try {
    $bsod = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WER-SystemErrorReporting'; Id = 1001; StartTime = $start } -MaxEvents 30 -ErrorAction Stop |
        ForEach-Object { [pscustomobject]@{ time = $_.TimeCreated.ToString('o'); code = [string]$_.Properties[0].Value } })
} catch { }
try {
    $unexpected = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Power'; Id = 41; StartTime = $start } -MaxEvents 30 -ErrorAction Stop |
        ForEach-Object { [pscustomobject]@{ time = $_.TimeCreated.ToString('o'); bugcheck = [int64]$_.Properties[0].Value } })
} catch { }
try {
    $whea = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WHEA-Logger'; StartTime = $start } -MaxEvents 30 -ErrorAction Stop |
        Where-Object { $_.Level -le 2 } | ForEach-Object { [pscustomobject]@{ time = $_.TimeCreated.ToString('o'); id = $_.Id } })
} catch { }
try {
    $memdiag = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-MemoryDiagnostics-Results' } -MaxEvents 3 -ErrorAction Stop |
        ForEach-Object { [pscustomobject]@{ time = $_.TimeCreated.ToString('o'); id = $_.Id } })
} catch { }
$dumps = @(Get-ChildItem -Path "$env:SystemRoot\Minidump" -Filter *.dmp -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 10 | ForEach-Object { $_.LastWriteTime.ToString('o') })
@{ bsod = $bsod; unexpected = $unexpected; whea = $whea; memdiag = $memdiag; dumps = $dumps }
"""

INTEGRITY_SCRIPT = r"""
$pending = @()
if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') { $pending += 'Windows component servicing' }
if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') { $pending += 'Windows Update' }
$health = $null; $err = ''
try { $health = [string](Repair-WindowsImage -Online -CheckHealth -ErrorAction Stop).ImageHealthState } catch { $err = $_.Exception.Message }
$lastSfc = $null
try {
    $log = "$env:SystemRoot\Logs\CBS\CBS.log"
    if (Test-Path $log) {
        $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite')
        $len = $fs.Length; $take = [Math]::Min($len, 3MB); [void]$fs.Seek($len - $take, 'Begin')
        $buf = New-Object byte[] $take; [void]$fs.Read($buf, 0, $take); $fs.Close()
        $txt = [Text.Encoding]::UTF8.GetString($buf)
        $cannot = ([regex]::Matches($txt, 'Cannot repair member file')).Count
        $lastSfc = @{ cannot_repair = $cannot }
    }
} catch { }
@{ pending = $pending; image_health = $health; image_error = $err; sfc = $lastSfc }
"""

SERVICE_EVENTS_SCRIPT = r"""
$ev = @()
try {
    $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Service Control Manager'; Id = 7031, 7034, 7000, 7009, 7023; StartTime = (Get-Date).AddDays(-7) } -MaxEvents 200 -ErrorAction Stop |
        ForEach-Object { [pscustomobject]@{ id = $_.Id; service = [string]$_.Properties[0].Value } })
} catch { }
$groups = @($ev | Group-Object service | Sort-Object Count -Descending | Select-Object -First 8 | ForEach-Object { [pscustomobject]@{ service = $_.Name; count = $_.Count } })
@{ failures = $groups }
"""

SHELL_SCRIPT = r"""
$names = @('explorer', 'StartMenuExperienceHost', 'ShellExperienceHost', 'SearchHost', 'TextInputHost')
$state = @()
foreach ($n in $names) {
    $p = @(Get-Process -Name $n -ErrorAction SilentlyContinue)
    $resp = $true; foreach ($x in $p) { if ($x.MainWindowHandle -ne 0 -and -not $x.Responding) { $resp = $false } }
    $state += [pscustomobject]@{ name = $n; running = ($p.Count -gt 0); responding = $resp }
}
$crashes = 0
try {
    $crashes = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Id = 1000, 1002; StartTime = (Get-Date).AddDays(-7) } -MaxEvents 300 -ErrorAction Stop |
        Where-Object { [string]$_.Properties[0].Value -match '^(explorer|StartMenuExperienceHost|ShellExperienceHost|SearchHost)\.exe$' }).Count
} catch { }
@{ processes = $state; shell_crashes = $crashes }
"""

ESSENTIAL = {"EventLog": "Auto", "Winmgmt": "Auto", "RpcSs": "Auto", "Schedule": "Auto", "ProfSvc": "Auto",
             "Themes": "Auto", "SENS": "Auto", "Power": "Auto", "LanmanWorkstation": "Auto", "ShellHWDetection": "Auto",
             "FontCache": "Auto", "WpnService": "Auto", "CryptSvc": "Auto", "BFE": "Auto", "mpssvc": "Auto",
             "WSearch": "Auto", "Spooler": "Auto"}


def _bugcheck_key(code: str) -> str:
    m = re.search(r"0x([0-9a-fA-F]+)", code or "")
    if not m:
        return ""
    return "0x" + m.group(1).lower().lstrip("0").rjust(8, "0")


def _analyze_crashes(data, ctx):
    from ..nlp.classifier import load_kb
    kb = load_kb()
    if not data:
        return []
    out = []
    bsods = as_list(data.get("bsod"))
    unexpected = as_list(data.get("unexpected"))
    codes: dict[str, int] = {}
    for b in bsods:
        k = _bugcheck_key(b.get("code"))
        if k:
            codes[k] = codes.get(k, 0) + 1
    for u in unexpected:
        bc = int(num(u.get("bugcheck")))
        if bc:
            k = "0x" + format(bc, "x").rjust(8, "0")
            codes.setdefault(k, 0)
    whea = as_list(data.get("whea"))
    memdiag = as_list(data.get("memdiag"))
    mem_errors = any(int(num(m.get("id"))) == 1202 for m in memdiag[:1])
    for code, count in sorted(codes.items(), key=lambda kv: -kv[1]):
        info = kb["bugchecks"].get(code, {})
        name = info.get("name", "Unknown stop code")
        cause = info.get("cause", "A driver or hardware problem stopped Windows.")
        repairs = ["sys.sfc", "sys.dism"]
        hardware = False
        if code in ("0x0000001a", "0x00000050", "0x0000007f", "0x00000139"):
            repairs = ["sys.memory_diagnostic", "sys.sfc"]
        if code in ("0x0000007a", "0x00000077", "0x000000f4", "0x000000ef"):
            repairs = ["sys.sfc", "sys.dism", "storage.scan_volume"]
        if code in ("0x00000124", "0x00000101"):
            repairs, hardware = [], True
        if code in ("0x0000000a", "0x000000d1", "0x0000009f", "0x0000003b", "0x0000007e", "0x00000116", "0x00000133", "0x000000c2", "0x0000001e"):
            repairs = ["driver.update_all", "sys.sfc"]
        out.append(Finding(
            id="sys.bsod", category=CATEGORY, severity="critical", confidence=0.9 if count else 0.75,
            title=f"Blue screen crash: {name} ({code})" + (f" ×{count}" if count > 1 else ""),
            detail=f"Windows crashed with stop code {name} ({code}) in the last 30 days. Likely cause: {cause}",
            repairs=repairs, params={"code": code, "_key": code}, hardware=hardware,
            evidence={"count": count, "events": [b for b in bsods if _bugcheck_key(b.get("code")) == code][:5]},
            symptoms=["bsod", "random_restart"],
            advice=(info.get("advice", "") + " To see which driver was running at the crash, open Hardware Doctor and "
                    "press 'Read crash dumps' (needs administrator).").strip()))
    if unexpected and not codes:
        out.append(Finding(
            id="sys.power_loss", category=CATEGORY, severity="critical" if len(unexpected) >= 3 else "warning",
            confidence=0.75,
            title=f"The computer lost power or froze {len(unexpected)} times in 30 days",
            detail="Windows was shut down without warning and no blue-screen code was recorded. Usually this is a power "
                   "problem (power supply, battery, power cut), overheating, or a hard freeze.",
            params={"_key": "kp41"}, hardware=True, evidence={"events": unexpected[:10]},
            symptoms=["random_restart", "bsod", "freezing", "overheating"],
            advice="Check the power cable and power strip, clean dust from vents and fans, and avoid long power button presses. Frequent cases on a desktop often mean a failing power supply."))
    if len(whea) >= 1:
        out.append(Finding(
            id="sys.hardware_errors", category=CATEGORY, severity="critical" if len(whea) >= 3 else "warning",
            confidence=0.8, hardware=True,
            title=f"The processor or memory reported {len(whea)} hardware error(s)",
            detail="Windows Hardware Error Architecture (WHEA) logged errors from the hardware. Software cannot repair failing hardware.",
            params={"_key": "whea"}, evidence={"events": whea[:10]}, repairs=["sys.memory_diagnostic"],
            symptoms=["bsod", "random_restart", "freezing"],
            advice="Remove any overclocking, update the BIOS/UEFI, check temperatures. Repeated errors mean the CPU, RAM or motherboard needs service."))
    if mem_errors:
        out.append(Finding(
            id="sys.ram_faulty", category=CATEGORY, severity="critical", confidence=0.95, hardware=True,
            title="Windows Memory Diagnostic found errors in the RAM",
            detail="The last memory test detected hardware errors. Faulty RAM causes crashes and data corruption.",
            params={"_key": "ram"}, symptoms=["bsod", "random_restart", "freezing", "app_crash"],
            advice="Replace the faulty memory module (or reseat it). Software cannot repair defective RAM."))
    return out


def _analyze_integrity(data, ctx):
    if not data:
        return []
    out = []
    pending = as_list(data.get("pending"))
    if pending:
        out.append(Finding(
            id="sys.reboot_pending", category=CATEGORY, severity="warning", confidence=0.6,
            title="Windows is waiting for a restart",
            detail=f"A restart is pending to finish changes from: {', '.join(pending)}. Until then, updates and repairs may not complete.",
            repairs=["system.restart"], params={"_key": "pending"}, symptoms=["update_failed", "system_files", "slow_pc", "app_wont_open"]))
    health = data.get("image_health")
    if health in ("Repairable", "NonRepairable", "1", "2"):
        out.append(Finding(
            id="sys.component_store", category=CATEGORY, severity="critical", confidence=0.92,
            title="The Windows component store is damaged",
            detail="Windows' own repair source is corrupted. This breaks updates and system file repairs.",
            repairs=["sys.dism", "sys.sfc"], params={"_key": "cbs"}, evidence=data,
            symptoms=["system_files", "update_failed", "app_crash", "bsod"]))
    sfc = data.get("sfc") or {}
    if int(num(sfc.get("cannot_repair"))) > 0:
        out.append(Finding(
            id="sys.unrepaired_files", category=CATEGORY, severity="critical", confidence=0.85,
            title="Earlier system file scans found files they could not repair",
            detail="The system file checker log records corrupted Windows files that were not fixed.",
            repairs=["sys.dism", "sys.sfc"], params={"_key": "sfc"}, evidence=sfc, symptoms=["system_files", "app_crash", "bsod"]))
    if not out and health is None and ({"system_files", "bsod", "app_crash"} & ctx.symptoms):
        out.append(Finding(
            id="sys.integrity_unverified", category=CATEGORY, severity="warning", confidence=0.55,
            title="Windows system files have not been verified",
            detail="Your symptoms can be caused by corrupted Windows files. A System File Check verifies every protected "
                   "file and repairs any that are damaged.",
            repairs=["sys.sfc", "sys.dism"], params={"_key": "verify"}, symptoms=["system_files", "app_crash", "bsod"]))
    if "boot_problem" in ctx.symptoms:
        out.append(Finding(
            id="sys.boot_help", category=CATEGORY, severity="info", confidence=0.5,
            title="If Windows does not start at all: use the USB Recovery Doctor",
            detail="This program can only examine Windows while Windows is running. For a computer that no longer "
                   "starts, the USB Recovery Doctor starts from a USB stick and checks the boot files, half-installed "
                   "updates, crash drivers and the disk, repairs them and rescues your files.",
            params={"_key": "boothelp"}, symptoms=["boot_problem"],
            advice="Make the recovery stick on a working PC (Settings > USB Recovery Doctor), then start the broken "
                   "computer from it (boot menu key: often F12, F11, F9 or Esc)."))
    return out


def _analyze_essential(data, ctx):
    conf = 0.85 if "service_error" in ctx.symptoms else 0.6
    return analyze_services(data, ctx, CATEGORY, ["service_error", "slow_pc", "system_files"], ESSENTIAL, confidence=conf)


def _analyze_service_events(data, ctx):
    out = []
    for g in as_list((data or {}).get("failures")):
        if int(num(g.get("count"))) >= 3:
            out.append(Finding(
                id="sys.service_crashing", category=CATEGORY, severity="warning", confidence=0.5,
                title=f"The service '{g.get('service')}' failed {g.get('count')} times this week",
                detail="Windows logged repeated failures or unexpected stops of this service.",
                params={"service": g.get("service"), "_key": g.get("service")}, evidence=g,
                symptoms=["service_error", "freezing"],
                advice="If it belongs to a program you installed, reinstall or update that program. If it is a Windows service, run the System File Check."))
    return out


def _analyze_shell(data, ctx):
    if not data:
        return []
    out = []
    procs = {p.get("name"): p for p in as_list(data.get("processes"))}
    exp = procs.get("explorer", {})
    if not exp.get("running") or not exp.get("responding", True):
        out.append(Finding(
            id="sys.explorer_down", category=CATEGORY, severity="critical", confidence=0.9,
            title="Windows Explorer (taskbar and desktop) is not working",
            detail="The Explorer process is " + ("not running." if not exp.get("running") else "not responding."),
            repairs=["sys.restart_explorer"], params={"_key": "explorer"}, symptoms=["system_files", "freezing"]))
    start = procs.get("StartMenuExperienceHost", {})
    if exp.get("running") and start and not start.get("responding", True):
        out.append(Finding(
            id="sys.start_menu_hung", category=CATEGORY, severity="critical", confidence=0.85,
            title="The Start menu is not responding", detail="The Start menu process is hung.",
            repairs=["sys.restart_explorer", "sys.reregister_shell"], params={"_key": "start"}, symptoms=["system_files"]))
    crashes = int(num(data.get("shell_crashes")))
    if crashes >= 3:
        out.append(Finding(
            id="sys.shell_crashes", category=CATEGORY, severity="warning", confidence=0.75,
            title=f"Explorer or the Start menu crashed {crashes} times this week",
            detail="Repeated shell crashes are usually caused by a broken shell extension, corrupted system files or a damaged Start menu package.",
            repairs=["sys.reregister_shell", "sys.sfc"], params={"_key": "shellcrash"}, symptoms=["system_files", "app_crash", "freezing"]))
    return out


DUMPS_SCRIPT = r"""
$dir = Join-Path $env:SystemRoot 'Minidump'
$out = @(); $denied = $false
try {
    $files = @(Get-ChildItem -Path $dir -Filter *.dmp -ErrorAction Stop | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-60) } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 3)
    foreach ($f in $files) {
        if ($f.Length -gt 16MB) { $out += [pscustomobject]@{ name = $f.Name; time = $f.LastWriteTime.ToString('o'); data = ''; error = 'too large' }; continue }
        $out += [pscustomobject]@{ name = $f.Name; time = $f.LastWriteTime.ToString('o'); data = [Convert]::ToBase64String([IO.File]::ReadAllBytes($f.FullName)); error = '' }
    }
} catch [System.UnauthorizedAccessException] { $denied = $true } catch { if ($_.Exception -is [System.UnauthorizedAccessException]) { $denied = $true } }
@{ dumps = $out; denied = $denied; folder = $dir }
"""


def read_dumps(data) -> list:
    """Turn the dump script's output into parsed dump summaries."""
    import base64
    from ..core.crashdump import DumpSummary, parse
    out = []
    for d in as_list((data or {}).get("dumps")):
        if not d.get("data"):
            out.append(DumpSummary(file=str(d.get("name")), error="The dump file is too large to read here."))
            continue
        try:
            raw = base64.b64decode(d["data"])
        except (ValueError, TypeError):
            out.append(DumpSummary(file=str(d.get("name")), error="The dump file could not be transferred."))
            continue
        s = parse(raw, str(d.get("name")))
        s.when = s.when or str(d.get("time") or "")
        out.append(s)
    return out


def crash_dump_findings(summaries: list) -> list:
    from ..core.crashdump import blame, text_summary
    from ..nlp.classifier import load_kb
    readable = [s for s in summaries if s.ok]
    if not readable:
        return []
    summary = text_summary(summaries, load_kb().get("bugchecks", {}))
    ev = {"dumps": [s.as_dict() for s in summaries], "summary": summary}
    strong = [g for g in blame(readable) if g["strong"]]
    third = [g for g in strong if not g["core"]]
    if third:
        g = third[0]
        sure = 0.85 if g["strong"] >= 2 or len(readable) == 1 else 0.7
        return [Finding(
            id="sys.crash_driver", category=CATEGORY, severity="critical", confidence=sure,
            title=f"Blue screens point to {g['driver']} ({g['what']})",
            detail=(f"In {g['strong']} of {len(readable)} crash dump(s) the crash address was inside {g['driver']}, "
                    f"which belongs to {g['what']}. Stop code(s): {', '.join(g['codes'])}. A driver named this way is "
                    "the most likely cause, though a driver can also crash because of faulty memory."),
            repairs=["driver.update_all", "sys.sfc"], params={"_key": g["driver"].lower(), "driver": g["driver"]},
            evidence=ev, symptoms=["bsod", "random_restart", "freezing"],
            advice=(f"Update {g['what']} from the computer maker's or the driver maker's website. If the crashes began "
                    "after an update, roll that driver back in Device Manager (driver Properties > Roll Back Driver). "
                    "If it belongs to antivirus, VPN, anti-cheat or tuning software, update or uninstall that program."))]
    if strong:
        g = strong[0]
        return [Finding(
            id="sys.crash_core", category=CATEGORY, severity="warning", confidence=0.5,
            title=f"Blue screens happened inside Windows' own {g['driver']}",
            detail=(f"The crash address was inside {g['driver']} ({g['what']}). Windows' own files rarely fail by "
                    "themselves: usually a driver passed them bad data, or memory or the disk is faulty."),
            repairs=["sys.sfc", "sys.memory_diagnostic", "driver.update_all"], params={"_key": g["driver"].lower()},
            evidence=ev, symptoms=["bsod", "random_restart", "freezing"],
            advice="Run the memory test, install driver updates and check the disk. If it keeps happening, a full dump analysis with WinDbg can name the driver.")]
    return [Finding(
        id="sys.crash_unknown", category=CATEGORY, severity="info", confidence=0.3,
        title=f"{len(readable)} crash dump(s) read: no driver could be named",
        detail="The stop codes were read, but these crash types do not record which driver was running, "
               "or the driver list could not be read safely.",
        params={"_key": "dumps"}, evidence=ev, symptoms=["bsod"],
        advice="A full analysis needs Microsoft WinDbg with symbols.")]


def _analyze_dumps(data, ctx):
    return crash_dump_findings(read_dumps(data))


# ------------------------------------------------------------------ what changed before it broke
TIMELINE_SCRIPT = r"""
$days = 30
$since = (Get-Date).AddDays(-$days)
$changes = @()
function Add-Change($when, $kind, $name) { if ($name) { $script:changes += [pscustomobject]@{ time = $when.ToString('o'); kind = $kind; name = [string]$name } } }
try {   # drivers installed or updated (Plug and Play)
    foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-UserPnp'; Id = 20001, 20003; StartTime = $since } -MaxEvents 200 -ErrorAction Stop)) {
        $d = @(([xml]$e.ToXml()).Event.UserData.InstallDeviceID | ForEach-Object { $_.DriverDescription, $_.DriverName, $_.DeviceInstanceID })
        $n = @($d | Where-Object { $_ })[0]
        Add-Change $e.TimeCreated 'driver' $n
    }
} catch { }
try {   # Windows updates installed
    foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WindowsUpdateClient'; Id = 19; StartTime = $since } -MaxEvents 200 -ErrorAction Stop)) {
        Add-Change $e.TimeCreated 'update' ([string]$e.Properties[0].Value)
    }
} catch { }
try {   # programs installed or removed (Windows Installer)
    foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'MsiInstaller'; Id = 11707, 11724; StartTime = $since } -MaxEvents 200 -ErrorAction Stop)) {
        $n = ([string]$e.Properties[0].Value) -replace '^Product:\s*', '' -replace '\s*--.*$', ''
        Add-Change $e.TimeCreated $(if ($e.Id -eq 11707) { 'program' } else { 'removed' }) $n
    }
} catch { }
foreach ($root in 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall') {
    foreach ($k in @(Get-ChildItem $root -ErrorAction SilentlyContinue)) {
        $p = Get-ItemProperty $k.PSPath -ErrorAction SilentlyContinue
        if ($p.DisplayName -and $p.InstallDate -match '^\d{8}$') {
            try { $t = [datetime]::ParseExact($p.InstallDate, 'yyyyMMdd', $null); if ($t -ge $since.Date) { Add-Change $t 'program_day' $p.DisplayName } } catch { }
        }
    }
}
$problems = @()
try { foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 41, 1001, 6008; StartTime = $since } -MaxEvents 100 -ErrorAction Stop)) {
    if ($e.Id -ne 1001 -or $e.ProviderName -match 'BugCheck|WER') { $problems += [pscustomobject]@{ time = $e.TimeCreated.ToString('o'); kind = $(if ($e.Id -eq 1001) { 'bluescreen' } else { 'unexpected_shutdown' }) } } } } catch { }
try { foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Id = 1000, 1002; StartTime = $since } -MaxEvents 200 -ErrorAction Stop)) {
    $problems += [pscustomobject]@{ time = $e.TimeCreated.ToString('o'); kind = 'app_crash'; name = [string]$e.Properties[0].Value } } } catch { }
@{ changes = $changes; problems = $problems; days = $days; now = (Get-Date).ToString('o') }
"""

CHANGE_WORDS = {"driver": "Driver installed", "update": "Windows update installed", "program": "Program installed",
                "program_day": "Program installed", "removed": "Program removed"}
PROBLEM_WORDS = {"bluescreen": "blue screens", "unexpected_shutdown": "unexpected shutdowns", "app_crash": "program crashes"}


def _when(value):
    from datetime import datetime
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00")[:32])
        return t.replace(tzinfo=None) if t.tzinfo is None else t.astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def change_timeline(data) -> tuple[list[dict], list[dict]]:
    """Sorted, de-duplicated changes and problems with parsed times."""
    seen, changes = set(), []
    for c in as_list((data or {}).get("changes")):
        t, name = _when(c.get("time")), str(c.get("name") or "").strip()
        kind = str(c.get("kind") or "")
        if not t or not name or kind not in CHANGE_WORDS:
            continue
        key = ("program" if kind == "program_day" else kind, name.lower(), t.date())
        if key in seen:
            continue
        seen.add(key)
        changes.append({"time": t, "kind": kind, "name": name, "day_only": kind == "program_day"})
    problems = [{"time": t, "kind": str(p.get("kind")), "name": str(p.get("name") or "")}
                for p in as_list((data or {}).get("problems")) if (t := _when(p.get("time")))]
    return sorted(changes, key=lambda c: c["time"]), sorted(problems, key=lambda p: p["time"])


def _analyze_timeline(data, ctx):
    from datetime import timedelta
    changes, problems = change_timeline(data)
    if not changes and not problems:
        return []
    out = []
    lines = [f"{c['time']:%d %b}{'' if c['day_only'] else c['time'].strftime(' %H:%M')}  {CHANGE_WORDS[c['kind']]}: {c['name']}"
             for c in changes[-15:]]
    out.append(Finding(
        id="sys.change_timeline", category=CATEGORY, severity="info", confidence=0.3,
        title=f"What changed in the last {int(num(data.get('days')) or 30)} days: {len(changes)} installs or updates",
        detail=("\n".join(lines) if lines else "No drivers, updates or programs were installed in this time."),
        evidence={"changes": [dict(c, time=c["time"].isoformat()) for c in changes[-40:]],
                  "problems": len(problems)}, symptoms=list(SYM) + ["app_crash", "slow_pc", "no_sound", "no_internet"]))
    # Did problems start soon after a change? The 30-day record must show a quiet time first (at least 3 days),
    # at least 2 problems after, and a change in the 3 days before the first problem.
    now = _when(data.get("now"))
    start = now - timedelta(days=int(num(data.get("days")) or 30)) if now else None
    serious = [p for p in problems if p["kind"] in ("bluescreen", "unexpected_shutdown")]
    crashes = [p for p in problems if p["kind"] == "app_crash"]
    for group, kinds in ((serious, "blue screens or unexpected shutdowns"), (crashes, "program crashes")):
        if len(group) < 2 or not start:
            continue
        first = group[0]["time"]
        if first - start < timedelta(days=3):
            continue                     # may have been happening before the record starts
        if group is crashes and len({p["name"].lower() for p in group if p["name"]}) > 3:
            continue                     # many unrelated programs crash: no single trigger
        before = [c for c in changes if timedelta(0) <= first - c["time"] <= timedelta(days=3)]
        if not before:
            continue
        suspects = sorted(before, key=lambda c: ({"driver": 0, "update": 1}.get(c["kind"], 2), first - c["time"]))[:3]
        names = "; ".join(f"{CHANGE_WORDS[c['kind']].lower()}: {c['name']} ({c['time']:%d %b})" for c in suspects)
        out.append(Finding(
            id="sys.changed_before_problem", category=CATEGORY, severity="warning", confidence=0.6,
            title=f"The {kinds} started soon after: " + ", ".join(c["name"] for c in suspects),
            detail=(f"{len(group)} {kinds} since {first:%d %b %H:%M}, and none in the {(first - start).days} days before. "
                    f"Changed in the 3 days before the first one: {names}. This is a link in time, not proof."),
            evidence={"first_problem": first.isoformat(), "problems": len(group),
                      "suspects": [dict(c, time=c["time"].isoformat()) for c in suspects]},
            symptoms=list(SYM) + (["app_crash"] if group is crashes else []),
            advice=("If the problem began right after this change: for a driver, roll it back in Device Manager "
                    "(device > Properties > Driver > Roll Back Driver) or install the maker's newer version; for a "
                    "Windows update, uninstall it in Settings > Windows Update > Update history > Uninstall updates; "
                    "for a program, update or uninstall it. A restore point from before that date undoes all of them "
                    "(Recovery tools).")))
    return out


CHECKS = [
    Check("sys.crashes", "Blue screens, crashes and hardware errors", CATEGORY, CRASHES_SCRIPT, _analyze_crashes,
          symptoms=SYM + ("overheating",)),
    Check("sys.crash_dumps", "Read the blue-screen dump files (which driver crashed)", CATEGORY, DUMPS_SCRIPT,
          _analyze_dumps, timeout=90, needs_admin=True, symptoms=("bsod", "random_restart")),
    Check("sys.timeline", "What changed before the problem started (drivers, updates, programs)", CATEGORY,
          TIMELINE_SCRIPT, _analyze_timeline, timeout=90,
          symptoms=SYM + ("app_crash", "app_wont_open", "no_sound", "no_internet", "display_problem")),
    Check("sys.integrity", "System file integrity and pending restarts", CATEGORY, INTEGRITY_SCRIPT, _analyze_integrity,
          timeout=120, symptoms=SYM + ("update_failed", "app_crash", "app_wont_open")),
    Check("sys.services", "Essential Windows services", CATEGORY, services_script(list(ESSENTIAL)), _analyze_essential,
          symptoms=SYM + ("slow_pc",)),
    Check("sys.service_events", "Service failures", CATEGORY, SERVICE_EVENTS_SCRIPT, _analyze_service_events,
          symptoms=("service_error", "freezing", "slow_pc")),
    Check("sys.shell", "Start menu, taskbar and Explorer", CATEGORY, SHELL_SCRIPT, _analyze_shell,
          symptoms=("system_files", "freezing", "app_wont_open")),
]


def _verify_sfc(results, params, output=None):
    o = output or {}
    if o.get("unrepaired", 0) > 0:
        return OUTCOME_FAILED, f"System File Check found {o['unrepaired']} damaged file(s) it could not repair."
    if o.get("repaired", 0) > 0:
        return OUTCOME_REBOOT, f"System File Check repaired {o['repaired']} file(s). Restart to complete the repair."
    if o.get("clean"):
        return OUTCOME_RESOLVED, "System File Check verified all protected Windows files: no corruption."
    return OUTCOME_PARTIAL, "System File Check finished, but its result could not be read."


def _verify_dism(results, params, output=None):
    state = str((output or {}).get("state"))
    if state in ("Healthy", "0"):
        return OUTCOME_RESOLVED, "The Windows component store is healthy (confirmed by DISM)."
    return OUTCOME_FAILED, f"DISM reports the component store is still '{state}'. An internet connection is needed for repair."


REPAIRS = [
    Repair("sys.sfc", "Check and repair Windows system files (SFC)",
           "Runs the System File Checker, which verifies every protected Windows file and replaces damaged ones. "
           "Takes 5–20 minutes.", CATEGORY,
           r"""
$log = "$env:SystemRoot\Logs\CBS\CBS.log"
$startLen = 0; if (Test-Path $log) { $startLen = (Get-Item $log).Length }
$tmp = [IO.Path]::GetTempFileName()
$p = Start-Process -FilePath "$env:SystemRoot\System32\sfc.exe" -ArgumentList '/scannow' -NoNewWindow -Wait -PassThru -RedirectStandardOutput $tmp
$out = [IO.File]::ReadAllText($tmp, [Text.Encoding]::Unicode); Remove-Item $tmp -ErrorAction SilentlyContinue
$repaired = 0; $unrepaired = 0; $found = $false
if (Test-Path $log) {
    $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite')
    $len = $fs.Length; $from = [Math]::Max(0, [Math]::Min($startLen, $len)); if ($len - $from -gt 20MB) { $from = $len - 20MB }
    [void]$fs.Seek($from, 'Begin'); $buf = New-Object byte[] ($len - $from); [void]$fs.Read($buf, 0, $buf.Length); $fs.Close()
    $txt = [Text.Encoding]::UTF8.GetString($buf)
    $repaired = ([regex]::Matches($txt, '\[SR\] Repairing corrupted file|\[SR\] Repaired file')).Count
    $unrepaired = ([regex]::Matches($txt, '\[SR\] Cannot repair member file')).Count
    $found = ($txt -match '\[SR\] Verify complete')
}
$clean = $found -and $repaired -eq 0 -and $unrepaired -eq 0
if ($out -match 'did not find any integrity violations') { $clean = $true }
@{ exit = $p.ExitCode; repaired = $repaired; unrepaired = $unrepaired; clean = $clean; text = ($out -replace "`0", '').Trim() }
""", risk=RISK_MODERATE, admin=True, timeout=3600, long_running=True, verify=_verify_sfc),
    Repair("sys.dism", "Repair the Windows component store (DISM)",
           "Uses DISM to repair Windows' own repair source, downloading clean files from Windows Update if needed. "
           "Takes 10–30 minutes and works best with an internet connection.", CATEGORY,
           r"""
$r = Repair-WindowsImage -Online -RestoreHealth -NoRestart -ErrorAction Stop
@{ state = [string]$r.ImageHealthState; restart = [string]$r.RestartNeeded }
""", risk=RISK_MODERATE, admin=True, timeout=5400, long_running=True, verify=_verify_dism),
    Repair("sys.restart_explorer", "Restart Windows Explorer",
           "Restarts the taskbar, Start menu and desktop. Open File Explorer windows will close; programs stay open.", CATEGORY,
           r"""
Get-Process -Name explorer -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 3
if (-not (Get-Process -Name explorer -ErrorAction SilentlyContinue)) { Start-Process "$env:SystemRoot\explorer.exe" }
Start-Sleep -Seconds 4
@{ running = [bool](Get-Process -Name explorer -ErrorAction SilentlyContinue) }
""", risk=RISK_MODERATE, verify_checks=("sys.shell",)),
    Repair("sys.reregister_shell", "Repair the Start menu and taskbar packages",
           "Re-registers the built-in Start menu, taskbar and search packages for your account (the official fix for a broken Start menu).",
           CATEGORY, r"""
$names = @('Microsoft.Windows.StartMenuExperienceHost', 'Microsoft.Windows.ShellExperienceHost', 'MicrosoftWindows.Client.CBS', 'MicrosoftWindows.Client.Core', 'Microsoft.Windows.Search')
$done = @()
foreach ($n in $names) {
    foreach ($pkg in @(Get-AppxPackage -Name $n -ErrorAction SilentlyContinue)) {
        $manifest = Join-Path $pkg.InstallLocation 'AppxManifest.xml'
        if (Test-Path $manifest) { try { Add-AppxPackage -DisableDevelopmentMode -Register $manifest -ErrorAction Stop; $done += $n } catch { } }
    }
}
Get-Process -Name StartMenuExperienceHost -ErrorAction SilentlyContinue | Stop-Process -Force
@{ registered = $done }
""", risk=RISK_MODERATE, verify_checks=("sys.shell",)),
    Repair("sys.memory_diagnostic", "Schedule a memory (RAM) test",
           "Schedules Windows Memory Diagnostic to test the RAM at the next restart (takes 10–20 minutes during startup). "
           "Results appear here afterwards.", CATEGORY,
           r"""
$r = Get-AicdNative 'bcdedit.exe' @('/bootsequence', '{memdiag}')
if ($r.code -ne 0) { throw ('Could not schedule the memory test: ' + $r.output) }
@{ scheduled = $true; reboot = $true }
""", risk=RISK_DISRUPTIVE, admin=True, reboot_required=True,
           verify=lambda r, p, o=None: (OUTCOME_REBOOT, "The memory test runs at the next restart; open AI Computer Doctor afterwards to see the result.")
           if (o or {}).get("scheduled") else (OUTCOME_FAILED, "The memory test could not be scheduled.")),
    Repair("sys.restore_point", "Create a System Restore point",
           "Saves a restore point so system changes can be undone from Windows System Restore.", CATEGORY,
           r"""
Checkpoint-Computer -Description 'AI Computer Doctor repair' -RestorePointType MODIFY_SETTINGS -ErrorAction Stop
@{ created = $true }
""", risk=RISK_MODERATE, admin=True, timeout=600,
           verify=lambda r, p, o=None: (OUTCOME_RESOLVED, "Restore point created.") if (o or {}).get("created")
           else (OUTCOME_FAILED, "No restore point was created.")),
]


# Used before big repairs. Never throws: reports whether a restore point was made now, or one from the last
# 24 hours already exists (Windows makes at most one a day), or why none could be made.
SNAPSHOT_SCRIPT = r"""
function Get-AicdNewestPoint {
    try {
        $pts = @(Get-ComputerRestorePoint -ErrorAction Stop)
        if ($pts.Count -eq 0) { return $null }
        $last = $pts | Sort-Object SequenceNumber | Select-Object -Last 1
        return [Management.ManagementDateTimeConverter]::ToDateTime($last.CreationTime)
    } catch { return $null }
}
$before = Get-AicdNewestPoint
if ($before -and ((Get-Date) - $before).TotalHours -lt 24) {
    @{ created = $false; recent = $true; when = $before.ToString('yyyy-MM-dd HH:mm') }
    return
}
$err = ''
try {
    Checkpoint-Computer -Description ('AI Computer Doctor: before ' + [string]$P.repair) -RestorePointType MODIFY_SETTINGS -ErrorAction Stop -WarningAction SilentlyContinue
} catch { $err = $_.Exception.Message }
$after = Get-AicdNewestPoint
if ($after -and ((Get-Date) - $after).TotalMinutes -lt 15) {
    @{ created = $true; recent = $false; when = $after.ToString('yyyy-MM-dd HH:mm') }
} else {
    if (-not $err) { $err = 'System Protection may be turned off for drive C:.' }
    @{ created = $false; recent = $false; error = $err }
}
"""
