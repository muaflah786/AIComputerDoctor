"""Performance: CPU, memory, disk activity, startup programs, hung applications, uptime."""
from __future__ import annotations

import re

from ..core.models import RISK_DISRUPTIVE, RISK_SAFE, Check, Finding, Repair
from .common import as_list, num

CATEGORY = "performance"
SYM = ("slow_pc", "high_cpu", "high_memory", "high_disk", "freezing", "slow_startup", "overheating", "app_not_responding")

# Never offered for termination: core Windows, security software and this application's own helpers.
PROTECTED_PROCESSES = {
    "system", "idle", "registry", "memory compression", "smss", "csrss", "wininit", "winlogon", "services", "lsass",
    "lsaiso", "svchost", "fontdrvhost", "dwm", "explorer", "msmpeng", "nissrv", "mssense", "securityhealthservice",
    "securityhealthsystray", "audiodg", "spoolsv", "sihost", "ctfmon", "conhost", "taskhostw", "startmenuexperiencehost",
    "searchhost", "shellexperiencehost", "trustedinstaller", "tiworker", "wmiprvse", "powershell", "pwsh", "python",
    "pythonw", "aicomputerdoctor", "runtimebroker", "textinputhost", "dllhost", "wudfhost", "searchindexer",
    "msedgewebview2", "lockapp", "userinit", "smartscreen", "sgrmbroker", "mpdefendercoreservice", "secure system",
    "vmmem", "vmmemwsl", "csrss.exe", "applicationframehost", "systemsettings", "widgets", "phoneexperiencehost",
}
WINDOWS_WORKERS = {
    "tiworker": "Windows Update is installing components (TiWorker). This is temporary; let it finish.",
    "trustedinstaller": "Windows Update is installing updates. This is temporary; let it finish.",
    "msmpeng": "Microsoft Defender is scanning. This is normal and temporary; scans are scheduled when the PC is idle.",
    "searchindexer": "Windows Search is indexing your files. It slows down after indexing finishes.",
    "wmiprvse": "A management tool is querying Windows (WMI). If it stays high, a background program is polling the system.",
    "system": "The Windows kernel or a driver is busy. Persistent high 'System' usage usually means a driver problem.",
    "svchost": "A Windows service host is busy (often Windows Update or Delivery Optimization).",
    "dwm": "The Desktop Window Manager is busy drawing the screen; update the graphics driver if this stays high.",
    "memory compression": "Windows is compressing memory because RAM is nearly full.",
}

CPU_SCRIPT = r"""
$cores = [Environment]::ProcessorCount
$first = @{}
foreach ($p in Get-Process) { try { $first[$p.Id] = $p.TotalProcessorTime.TotalMilliseconds } catch { } }
$t0 = Get-Date
Start-Sleep -Milliseconds 2500
$elapsed = ((Get-Date) - $t0).TotalMilliseconds
$rows = @()
foreach ($p in Get-Process) {
    if ($p.Id -eq 0 -or -not $first.ContainsKey($p.Id)) { continue }
    try { $cpu = $p.TotalProcessorTime.TotalMilliseconds } catch { continue }
    $pct = [math]::Round(($cpu - $first[$p.Id]) / $elapsed / $cores * 100, 1)
    if ($pct -lt 2) { continue }
    $path = ''; $start = ''; $desc = ''
    try { $path = $p.Path } catch { }
    try { $start = $p.StartTime.ToString('o') } catch { }
    try { $desc = $p.Description } catch { }
    $rows += [pscustomobject]@{ name = $p.ProcessName; pid = $p.Id; cpu = $pct; mem_mb = [math]::Round($p.WorkingSet64 / 1MB); path = $path; start = $start; desc = $desc; window = ($p.MainWindowHandle -ne 0) }
}
$load = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
@{ cores = $cores; load = $load; top = @($rows | Sort-Object cpu -Descending | Select-Object -First 8) }
"""

MEMORY_SCRIPT = r"""
$os = Get-CimInstance Win32_OperatingSystem
$mem = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -ErrorAction SilentlyContinue
$groups = Get-Process | Group-Object ProcessName | ForEach-Object {
    $ws = ($_.Group | Measure-Object WorkingSet64 -Sum).Sum
    $first = $_.Group | Sort-Object WorkingSet64 -Descending | Select-Object -First 1
    $start = ''; try { $start = $first.StartTime.ToString('o') } catch { }
    $desc = ''; try { $desc = $first.Description } catch { }
    [pscustomobject]@{ name = $_.Name; count = $_.Count; mem_mb = [math]::Round($ws / 1MB); pid = $first.Id; start = $start; desc = $desc; window = ($first.MainWindowHandle -ne 0) }
} | Sort-Object mem_mb -Descending | Select-Object -First 8
$pf = @(Get-CimInstance Win32_PageFileUsage -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name = $_.Name; size_mb = $_.AllocatedBaseSize; used_mb = $_.CurrentUsage } })
@{ total_mb = [math]::Round($os.TotalVisibleMemorySize / 1KB); free_mb = [math]::Round($os.FreePhysicalMemory / 1KB);
   commit = [double]$mem.CommittedBytes; commit_limit = [double]$mem.CommitLimit; top = @($groups); pagefiles = $pf }
"""

DISK_ACTIVITY_SCRIPT = r"""
$samples = @()
for ($i = 0; $i -lt 3; $i++) {
    $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'" -ErrorAction SilentlyContinue
    if ($d) { $samples += [pscustomobject]@{ idle = [double]$d.PercentIdleTime; queue = [double]$d.CurrentDiskQueueLength; resp = [double]$d.AvgDisksecPerTransfer } }
    Start-Sleep -Milliseconds 700
}
$procs = @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -ne '_Total' -and $_.Name -ne 'Idle' } | Sort-Object IODataBytesPersec -Descending | Select-Object -First 5 |
    ForEach-Object { [pscustomobject]@{ name = $_.Name; pid = $_.IDProcess; bytes = [double]$_.IODataBytesPersec } })
@{ samples = $samples; top = $procs }
"""

STARTUP_SCRIPT = r"""
$items = @()
function Approved([string]$hive, [string]$sub, [string]$name) {
    $v = (Get-ItemProperty -Path "$($hive):\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\$sub" -Name $name -ErrorAction SilentlyContinue).$name
    if ($v -and $v.Length -gt 0) { return (($v[0] % 2) -eq 0) }
    return $true
}
$sources = @(
    @{ hive = 'HKCU'; path = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'; sub = 'Run' },
    @{ hive = 'HKLM'; path = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run'; sub = 'Run' },
    @{ hive = 'HKLM'; path = 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'; sub = 'Run32' }
)
foreach ($s in $sources) {
    $k = Get-Item -Path $s.path -ErrorAction SilentlyContinue
    if (-not $k) { continue }
    foreach ($n in $k.GetValueNames()) {
        if (-not $n) { continue }
        $items += [pscustomobject]@{ name = $n; command = [string]$k.GetValue($n); hive = $s.hive; sub = $s.sub; enabled = (Approved $s.hive $s.sub $n) }
    }
}
$folders = @(@{ hive = 'HKCU'; dir = [Environment]::GetFolderPath('Startup') }, @{ hive = 'HKLM'; dir = [Environment]::GetFolderPath('CommonStartup') })
foreach ($f in $folders) {
    if (-not $f.dir -or -not (Test-Path $f.dir)) { continue }
    foreach ($file in @(Get-ChildItem -Path $f.dir -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'desktop.ini' })) {
        $items += [pscustomobject]@{ name = $file.Name; command = $file.FullName; hive = $f.hive; sub = 'StartupFolder'; enabled = (Approved $f.hive 'StartupFolder' $file.Name) }
    }
}
$boot = $null
try {
    $ev = Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-Diagnostics-Performance/Operational'; Id = 100 } -MaxEvents 5 -ErrorAction Stop
    $boot = @($ev | ForEach-Object { [int]$_.Properties[5].Value })
} catch { }
# Windows names what slowed each start-up (events 101-110: program, driver, service, device, ...)
$culprits = @()
try {
    $evs = Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-Diagnostics-Performance/Operational'; Id = 101, 102, 103, 104, 105, 106, 107, 108, 109, 110; StartTime = (Get-Date).AddDays(-30) } -MaxEvents 300 -ErrorAction Stop
    foreach ($e in $evs) {
        $d = @{}
        foreach ($x in @(([xml]$e.ToXml()).Event.EventData.Data)) { $d[[string]$x.Name] = [string]$x.'#text' }
        $culprits += [pscustomobject]@{ id = $e.Id; time = $e.TimeCreated.ToString('o'); name = $d['Name']; friendly = $d['FriendlyName'];
                                        total = $d['TotalTime']; degradation = $d['DegradationTime'] }
    }
} catch { }
@{ items = $items; boot_ms = $boot; culprits = $culprits }
"""

BOOT_KINDS = {101: "program", 102: "driver", 103: "service", 104: "disk cache", 105: "Windows core part",
              106: "background optimisation", 107: "computer policy", 108: "user policy", 109: "device",
              110: "session start-up"}


def boot_culprits(data) -> list[dict]:
    """Group Windows' start-up delay events: what, how much it added on average, how often (last 30 days)."""
    groups: dict[tuple, dict] = {}
    for c in as_list((data or {}).get("culprits")):
        try:
            kid = int(num(c.get("id")))
            delay = float(num(c.get("degradation")))
        except (TypeError, ValueError):
            continue
        name = str(c.get("name") or c.get("friendly") or "").strip()
        if not name or delay <= 0:
            continue
        g = groups.setdefault((kid, name.lower()), {"id": kid, "name": name, "friendly": str(c.get("friendly") or "").strip(),
                                                  "kind": BOOT_KINDS.get(kid, "start-up step"), "count": 0, "total_ms": 0.0})
        g["count"] += 1
        g["total_ms"] += delay
    out = []
    for g in groups.values():
        g["avg_ms"] = g["total_ms"] / g["count"]
        out.append(g)
    return sorted(out, key=lambda g: -g["total_ms"])

UPTIME_SCRIPT = r"""
$os = Get-CimInstance Win32_OperatingSystem
$nr = @()
$cand = @(Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and -not $_.Responding })
if ($cand.Count -gt 0) {
    Start-Sleep -Seconds 4
    foreach ($c in $cand) {
        $p = Get-Process -Id $c.Id -ErrorAction SilentlyContinue
        if ($p -and -not $p.Responding) {
            $start = ''; try { $start = $p.StartTime.ToString('o') } catch { }
            $nr += [pscustomobject]@{ name = $p.ProcessName; pid = $p.Id; title = $p.MainWindowTitle; start = $start }
        }
    }
}
$scheme = Get-AicdNative 'powercfg.exe' @('/getactivescheme')
@{ uptime_hours = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1); not_responding = $nr; power_scheme = $scheme.output }
"""


def _protected(name: str) -> bool:
    return re.sub(r"\.exe$", "", (name or "").lower()) in PROTECTED_PROCESSES


def _proc_choice(p: dict) -> dict:
    label = p.get("desc") or p.get("name")
    return {"value": p.get("pid"), "label": f"{label} ({p.get('name')})"}


def _analyze_cpu(data, ctx):
    if not data:
        return []
    out = []
    load = num(data.get("load"))
    top = as_list(data.get("top"))
    for p in top:
        cpu = num(p.get("cpu"))
        name = (p.get("name") or "").lower()
        if cpu < 40:
            continue
        if _protected(name):
            note = WINDOWS_WORKERS.get(name)
            out.append(Finding(
                id="perf.system_cpu", category=CATEGORY, severity="warning", confidence=0.55,
                title=f"Windows component '{p.get('name')}' is using {cpu:.0f}% CPU",
                detail=note or f"'{p.get('name')}' is a Windows component and is not closed automatically.",
                params={"name": p.get("name"), "_key": name}, evidence=p, symptoms=["slow_pc", "high_cpu", "overheating"],
                advice="If it stays high for more than an hour, restart the computer." if note else
                       "If this continues, run the full health check; a driver or update problem may be the cause."))
            continue
        out.append(Finding(
            id="perf.runaway_process", category=CATEGORY, severity="critical" if cpu >= 60 else "warning",
            confidence=0.88 if cpu >= 60 else 0.7,
            title=f"'{p.get('desc') or p.get('name')}' is using {cpu:.0f}% of the processor",
            detail=f"The program {p.get('name')} (process {p.get('pid')}) is consuming most of the CPU, which slows everything else down.",
            repairs=["perf.end_process"],
            params={"pid": p.get("pid"), "name": p.get("name"), "start": p.get("start"), "_key": name},
            evidence=p, symptoms=["slow_pc", "high_cpu", "freezing", "overheating"]))
    if load >= 90 and not out:
        out.append(Finding(
            id="perf.cpu_saturated", category=CATEGORY, severity="warning", confidence=0.6,
            title=f"The processor is fully loaded ({load:.0f}%)",
            detail="The CPU is busy, but no single program stands out; many processes share the load.",
            params={"_key": "cpu"}, evidence=data, symptoms=["slow_pc", "high_cpu"],
            advice="Close programs you are not using, and check startup programs."))
    return out


def _analyze_memory(data, ctx):
    if not data:
        return []
    out = []
    total, free = num(data.get("total_mb")), num(data.get("free_mb"))
    if total <= 0:
        return []
    used_pct = 100 * (total - free) / total
    commit, limit = num(data.get("commit")), num(data.get("commit_limit"))
    commit_pct = 100 * commit / limit if limit else 0
    if used_pct >= 88 or commit_pct >= 90:
        hogs = [p for p in as_list(data.get("top")) if not _protected(p.get("name")) and num(p.get("mem_mb")) >= 300]
        choices = [{"value": p.get("pid"), "label": f"{p.get('desc') or p.get('name')} – {p.get('mem_mb')} MB"
                    + (f" ({p.get('count')} processes)" if num(p.get("count")) > 1 else "")} for p in hogs[:6]]
        out.append(Finding(
            id="perf.memory_pressure", category=CATEGORY, severity="critical" if used_pct >= 94 else "warning",
            confidence=0.85,
            title=f"Memory is almost full ({used_pct:.0f}% of {total / 1024:.1f} GB used)",
            detail="When RAM is full, Windows moves data to the disk, which makes everything slow. Biggest users: "
                   + ", ".join(f"{p.get('name')} {p.get('mem_mb')} MB" for p in as_list(data.get("top"))[:4]) + ".",
            repairs=["perf.end_process"] if choices else [],
            params={"_choices": {"pid": choices}, "all_instances": True, "_key": "memory"}, evidence=data,
            symptoms=["slow_pc", "high_memory", "freezing"],
            advice=("This computer has little memory for Windows 11; adding RAM is the lasting fix." if total < 6000
                    else "Close browser tabs and programs you are not using.")))
    pfs = as_list(data.get("pagefiles"))
    if not pfs and total < 16000:
        out.append(Finding(
            id="perf.no_pagefile", category=CATEGORY, severity="warning", confidence=0.6,
            title="The paging file is turned off",
            detail="Without a paging file, programs can crash or freeze when memory runs out.",
            params={"_key": "pagefile"}, symptoms=["high_memory", "freezing", "app_crash"],
            advice="Open System > About > Advanced system settings > Performance Settings > Advanced > Virtual memory, and choose 'Automatically manage paging file size'."))
    return out


def _analyze_disk(data, ctx):
    samples = as_list((data or {}).get("samples"))
    if not samples:
        return []
    busy = sum(100 - num(s.get("idle"), 100) for s in samples) / len(samples)
    if busy < 85:
        return []
    top = as_list((data or {}).get("top"))
    names = ", ".join(f"{p.get('name')}" for p in top[:3])
    return [Finding(
        id="perf.disk_saturated", category=CATEGORY, severity="warning", confidence=0.75,
        title=f"The disk is constantly busy ({busy:.0f}%)",
        detail=f"Disk activity is at its limit, which causes freezes and slow program starts. Most active: {names}.",
        repairs=["storage.optimize"], params={"_key": "disk"}, evidence=data,
        symptoms=["slow_pc", "high_disk", "freezing", "slow_startup"],
        advice="On older computers with a hard disk (HDD), upgrading to an SSD is the most effective fix.")]


def _analyze_startup(data, ctx):
    if not data:
        return []
    out = []
    items = as_list(data.get("items"))
    enabled = [i for i in items if i.get("enabled") and "securityhealth" not in (i.get("name") or "").lower()
               and "windowsdefender" not in (i.get("command") or "").lower().replace(" ", "")]
    boot = [b for b in as_list(data.get("boot_ms")) if b]
    slow_boot = boot and (sum(boot) / len(boot)) > 90_000
    if len(enabled) >= 8 or (slow_boot and len(enabled) >= 4) or ("slow_startup" in ctx.symptoms and len(enabled) >= 4):
        choices = [{"value": f"{i.get('hive')}|{i.get('sub')}|{i.get('name')}",
                    "label": f"{i.get('name')}  —  {(i.get('command') or '')[:70]}"} for i in enabled]
        out.append(Finding(
            id="perf.startup_load", category=CATEGORY, severity="warning", confidence=0.75 if "slow_startup" in ctx.symptoms else 0.55,
            title=f"{len(enabled)} programs start automatically with Windows",
            detail="Every startup program delays sign-in and uses memory in the background."
                   + (f" Recent startups took {sum(boot) / len(boot) / 1000:.0f} seconds on average." if boot else ""),
            repairs=["perf.disable_startup"], params={"_choices": {"items": choices}, "_key": "startup"},
            evidence={"enabled": [i.get("name") for i in enabled], "boot_ms": boot},
            symptoms=["slow_startup", "slow_pc", "high_memory"]))
    top = [g for g in boot_culprits(data) if g["avg_ms"] >= 1500][:3]
    avg_boot = sum(boot) / len(boot) if boot else 0
    if top and ("slow_startup" in ctx.symptoms or avg_boot > 60_000):
        def label(g):
            return g["friendly"] or g["name"]
        parts = [f"{label(g)} ({g['kind']}, about {g['avg_ms'] / 1000:.0f} s extra, {g['count']}× in 30 days)" for g in top]
        programs = [g for g in top if g["id"] == 101]
        matches = []
        for g in programs:
            exe = g["name"].lower().rsplit("\\", 1)[-1]
            for i in enabled:
                if exe and exe in (i.get("command") or "").lower() and i not in matches:
                    matches.append(i)
        choices = [{"value": f"{i.get('hive')}|{i.get('sub')}|{i.get('name')}",
                    "label": f"{i.get('name')}  —  {(i.get('command') or '')[:70]}"} for i in matches]
        others = [g for g in top if g["id"] != 101 or not any(g["name"].lower().rsplit("\\", 1)[-1] in (i.get("command") or "").lower() for i in matches)]
        advice = []
        if any(g["id"] in (102, 109) for g in others):
            advice.append("For a driver or device: install its update from Windows Update or the computer maker's website.")
        if any(g["id"] == 103 for g in others):
            advice.append("For a service: update or uninstall the program it belongs to.")
        if any(g["id"] == 101 for g in others):
            advice.append("For a program that is not a startup item: update it, or uninstall it if you do not use it.")
        out.append(Finding(
            id="perf.boot_culprits", category=CATEGORY, severity="warning", confidence=0.85,
            title="Start-up is slowed down mainly by " + ", ".join(label(g) for g in top),
            detail=("Windows itself measured what made start-up slower: " + "; ".join(parts) + "."
                    + (f" Start-up takes {avg_boot / 1000:.0f} seconds on average." if boot else "")),
            repairs=["perf.disable_startup"] if choices else [],
            params={"_choices": {"items": choices}, "_key": "boot_culprits"} if choices else {"_key": "boot_culprits"},
            evidence={"culprits": top, "boot_ms": boot}, symptoms=["slow_startup", "slow_pc"],
            advice=" ".join(advice)))
    return out


def _analyze_uptime(data, ctx):
    if not data:
        return []
    out = []
    for p in as_list(data.get("not_responding")):
        if _protected(p.get("name")):
            continue
        out.append(Finding(
            id="perf.not_responding", category=CATEGORY, severity="critical", confidence=0.9,
            title=f"'{p.get('title') or p.get('name')}' is not responding",
            detail=f"The program {p.get('name')} has stopped responding to Windows.",
            repairs=["perf.end_process"], params={"pid": p.get("pid"), "name": p.get("name"), "start": p.get("start"),
                                                  "_key": (p.get("name") or "").lower()},
            evidence=p, symptoms=["freezing", "app_not_responding", "slow_pc"]))
    hours = num(data.get("uptime_hours"))
    if hours > 24 * 7:
        out.append(Finding(
            id="perf.long_uptime", category=CATEGORY, severity="info", confidence=0.45,
            title=f"Windows has not been restarted for {hours / 24:.0f} days",
            detail="Long uptimes leave memory leaks and pending updates unresolved. Note: 'Shut down' with Fast Startup does not reset this; use 'Restart'.",
            repairs=["system.restart"], params={"_key": "uptime"}, symptoms=["slow_pc", "freezing", "update_failed"]))
    scheme = (data.get("power_scheme") or "").lower()
    if "a1841308-3541-4fab-bc81-f71556f20b4a" in scheme:
        out.append(Finding(
            id="perf.power_saver", category=CATEGORY, severity="warning", confidence=0.65,
            title="The 'Power saver' plan is limiting performance",
            detail="Windows is using the Power saver plan, which slows the processor down.",
            repairs=["perf.balanced_plan"], params={"_key": "plan"}, symptoms=["slow_pc"]))
    return out


CHECKS = [
    Check("perf.cpu", "Processor usage", CATEGORY, CPU_SCRIPT, _analyze_cpu, symptoms=SYM),
    Check("perf.memory", "Memory usage", CATEGORY, MEMORY_SCRIPT, _analyze_memory, symptoms=SYM + ("app_crash",)),
    Check("perf.disk", "Disk activity", CATEGORY, DISK_ACTIVITY_SCRIPT, _analyze_disk, symptoms=SYM),
    Check("perf.startup", "Startup programs", CATEGORY, STARTUP_SCRIPT, _analyze_startup,
          symptoms=("slow_startup", "slow_pc", "boot_problem")),
    Check("perf.state", "Unresponsive programs and power plan", CATEGORY, UPTIME_SCRIPT, _analyze_uptime,
          symptoms=SYM + ("app_crash", "app_wont_open")),
]


def _valid_end(p: dict) -> bool:
    return bool(p.get("pid")) and not _protected(str(p.get("name") or ""))


REPAIRS = [
    Repair("perf.end_process", "Close the program", "Asks the program to close, and ends it if it does not respond. "
           "Unsaved work in that program may be lost.", CATEGORY,
           r"""
$p = Get-Process -Id ([int]$P.pid) -ErrorAction Stop
if ($P.name -and $p.ProcessName -ne [string]$P.name) { throw 'The process has changed since diagnosis; nothing was closed.' }
if ($P.start) { try { if ($p.StartTime.ToString('o') -ne [string]$P.start) { throw 'The process has changed since diagnosis; nothing was closed.' } } catch [System.ComponentModel.Win32Exception] { } }
$name = $p.ProcessName
$all = @(Get-Process -Name $name -ErrorAction SilentlyContinue)
if (-not $P.all_instances) { $all = @($p) }
foreach ($x in $all) { if ($x.MainWindowHandle -ne 0) { [void]$x.CloseMainWindow() } }
Start-Sleep -Seconds 5
foreach ($x in $all) { $x.Refresh(); if (-not $x.HasExited) { Stop-Process -Id $x.Id -Force -ErrorAction SilentlyContinue } }
Start-Sleep -Seconds 1
@{ closed = $name; remaining = @(Get-Process -Name $name -ErrorAction SilentlyContinue).Count }
""", risk=RISK_DISRUPTIVE, validate=_valid_end,
           choice={"param": "pid", "prompt": "Which program should be closed to free memory?", "multiple": False}),
    Repair("perf.disable_startup", "Stop programs from starting automatically",
           "Disables the selected startup programs the same way Task Manager does. Nothing is uninstalled, and "
           "they can be re-enabled any time (also from History > Undo).", CATEGORY,
           r"""
$done = @()
foreach ($it in @($P.items)) {
    $parts = ([string]$it) -split '\|', 3
    $hive = $parts[0]; $sub = $parts[1]; $name = $parts[2]
    if (@('HKCU','HKLM') -notcontains $hive -or @('Run','Run32','StartupFolder') -notcontains $sub) { continue }
    $key = "$($hive):\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\$sub"
    if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
    $bytes = [byte[]](@(3,0,0,0) + [BitConverter]::GetBytes([DateTime]::Now.ToFileTime()))
    Set-ItemProperty -Path $key -Name $name -Value $bytes -Type Binary
    $done += $name
}
@{ disabled = $done }
""", risk=RISK_SAFE, admin_if=lambda p: any(str(i).startswith("HKLM|") for i in (p.get("items") or [])),
           choice={"param": "items", "prompt": "Choose the programs that should NOT start automatically "
                   "(you can still open them yourself):", "multiple": True},
           backup_script=r"""
$saved = @()
foreach ($it in @($P.items)) {
    $parts = ([string]$it) -split '\|', 3
    $key = "$($parts[0]):\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\$($parts[1])"
    $v = (Get-ItemProperty -Path $key -Name $parts[2] -ErrorAction SilentlyContinue).($parts[2])
    $hex = $null; if ($v) { $hex = [BitConverter]::ToString($v) }
    $saved += [pscustomobject]@{ item = [string]$it; hex = $hex }
}
@{ saved = $saved }
""",
           rollback_script=r"""
foreach ($s in @($B.saved)) {
    $parts = ([string]$s.item) -split '\|', 3
    $key = "$($parts[0]):\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\$($parts[1])"
    if ($s.hex) { $bytes = [byte[]](($s.hex -split '-') | ForEach-Object { [Convert]::ToByte($_, 16) }); Set-ItemProperty -Path $key -Name $parts[2] -Value $bytes -Type Binary }
    else { Remove-ItemProperty -Path $key -Name $parts[2] -ErrorAction SilentlyContinue }
}
@{ restored = $true }
"""),
    Repair("perf.balanced_plan", "Switch to the Balanced power plan",
           "Activates Windows' recommended Balanced power plan instead of Power saver.", CATEGORY,
           r"""
$r = Get-AicdNative 'powercfg.exe' @('/setactive', '381b4222-f694-41f0-9685-ff5bb260df2e')
if ($r.code -ne 0) { throw ('powercfg failed: ' + $r.output) }
@{ ok = $true }
""", risk=RISK_SAFE,
           backup_script=r"""
$s = Get-AicdNative 'powercfg.exe' @('/getactivescheme')
$g = ''; if ($s.output -match '([0-9a-fA-F-]{36})') { $g = $Matches[1] }
@{ guid = $g }
""",
           rollback_script=r"""
if ($B.guid) { [void](Get-AicdNative 'powercfg.exe' @('/setactive', [string]$B.guid)) }
@{ restored = $true }
"""),
]
