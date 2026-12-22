"""Storage: free space, junk files, disk health (SMART / reliability counters), file system errors, TRIM."""
from __future__ import annotations

from ..core.models import (OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_REBOOT, OUTCOME_RESOLVED, RISK_DISRUPTIVE,
                           RISK_MODERATE, RISK_SAFE, Check, Finding, Repair)
from .common import as_list, num

CATEGORY = "storage"
SYM = ("disk_full", "disk_errors", "slow_pc", "high_disk")
GB = 1024 ** 3

VOLUMES_SCRIPT = r"""
$vols = @()
foreach ($d in @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' -ErrorAction SilentlyContinue)) {
    $vols += [pscustomobject]@{ letter = $d.DeviceID; size = [double]$d.Size; free = [double]$d.FreeSpace; fs = [string]$d.FileSystem; label = [string]$d.VolumeName; system = ($d.DeviceID -eq $env:SystemDrive) }
}
function Get-Size([string]$p) { try { if (-not (Test-Path -LiteralPath $p)) { return 0 } } catch { return 0 }; try { return [double](Get-ChildItem -LiteralPath $p -Recurse -Force -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } catch { return 0 } }
$junk = [ordered]@{
    user_temp = Get-Size $env:TEMP
    windows_temp = Get-Size "$env:SystemRoot\Temp"
    update_cache = Get-Size "$env:SystemRoot\SoftwareDistribution\Download"
    error_reports = (Get-Size "$env:ProgramData\Microsoft\Windows\WER\ReportArchive") + (Get-Size "$env:ProgramData\Microsoft\Windows\WER\ReportQueue")
    delivery_opt = Get-Size "$env:SystemRoot\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache"
    thumbnails = [double](Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\Windows\Explorer" -Filter 'thumbcache_*.db' -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
}
$rb = 0
# sum the Recycle Bin straight from the file system: the Shell view is very slow with thousands of items
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
foreach ($v in $vols) { $rb += Get-Size ($v.letter + '\$Recycle.Bin\' + $sid) }
$junk['recycle_bin'] = $rb
$old = Test-Path "$env:SystemDrive\Windows.old"
@{ volumes = $vols; junk = $junk; windows_old = $old }
"""

HEALTH_SCRIPT = r"""
$disks = @()
foreach ($d in @(Get-PhysicalDisk -ErrorAction SilentlyContinue)) {
    $rel = $null
    try { $rel = $d | Get-StorageReliabilityCounter -ErrorAction Stop } catch { }
    $disks += [pscustomobject]@{ name = [string]$d.FriendlyName; media = [string]$d.MediaType; bus = [string]$d.BusType;
        health = [string]$d.HealthStatus; op = (@($d.OperationalStatus) -join ','); size = [double]$d.Size;
        temp = $(if ($rel) { $rel.Temperature } else { $null }); wear = $(if ($rel) { $rel.Wear } else { $null });
        read_errors = $(if ($rel) { $rel.ReadErrorsUncorrected } else { $null }); write_errors = $(if ($rel) { $rel.WriteErrorsUncorrected } else { $null }) }
}
$smart = @()
try { $smart = @(Get-CimInstance -Namespace root/wmi -ClassName MSStorageDriver_FailurePredictStatus -ErrorAction Stop | ForEach-Object { [pscustomobject]@{ instance = $_.InstanceName; predict = [bool]$_.PredictFailure; reason = $_.Reason } }) } catch { }
$events = @()
try {
    $events = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'disk', 'Ntfs', 'Microsoft-Windows-Ntfs', 'stornvme', 'storahci', 'iaStorA', 'iaStorAVC'; Level = 1, 2, 3; StartTime = (Get-Date).AddDays(-30) } -MaxEvents 200 -ErrorAction Stop |
        Where-Object { @(7, 11, 15, 51, 52, 129, 153, 154, 55, 98, 137, 140) -contains $_.Id } |
        ForEach-Object { [pscustomobject]@{ id = $_.Id; provider = $_.ProviderName; time = $_.TimeCreated.ToString('o') } })
} catch { }
$trim = Get-AicdNative 'fsutil.exe' @('behavior', 'query', 'DisableDeleteNotify')
$dirty = Get-AicdNative 'fsutil.exe' @('dirty', 'query', $env:SystemDrive)
@{ disks = $disks; smart = $smart; events = $events; trim = $trim.output; dirty = $dirty.output; dirty_code = $dirty.code }
"""


def _fmt(b: float) -> str:
    return f"{b / GB:.1f} GB" if b >= GB else f"{b / 1024 ** 2:.0f} MB"


def _analyze_volumes(data, ctx):
    if not data:
        return []
    out = []
    junk = data.get("junk") or {}
    junk_total = sum(num(v) for k, v in junk.items() if k != "recycle_bin")
    for v in as_list(data.get("volumes")):
        size, free = num(v.get("size")), num(v.get("free"))
        if size <= 0:
            continue
        pct = 100 * free / size
        low = free < 10 * GB if v.get("system") else (pct < 5 and free < 5 * GB)
        if low or (pct < 10 and v.get("system")):
            repairs = ["storage.clean_temp", "storage.clean_system", "storage.empty_recycle_bin", "storage.component_cleanup"] \
                if v.get("system") else []
            out.append(Finding(
                id="storage.low_space", category=CATEGORY, severity="critical" if free < 3 * GB else "warning",
                confidence=0.9 if "disk_full" in ctx.symptoms else 0.7,
                title=f"Drive {v.get('letter')} is almost full ({_fmt(free)} free of {_fmt(size)})",
                detail=f"Low free space slows Windows down, blocks updates and makes programs fail. "
                       f"About {_fmt(junk_total)} of temporary and cache files can be removed safely"
                       + (f", and the Recycle Bin holds {_fmt(num(junk.get('recycle_bin')))}." if num(junk.get("recycle_bin")) > 100 * 1024 ** 2 else "."),
                repairs=repairs, params={"drive": v.get("letter"), "_key": v.get("letter")}, evidence={"volume": v, "junk": junk},
                symptoms=["disk_full", "slow_pc", "update_failed", "install_failed"],
                advice="Move photos and videos to an external drive or cloud storage, and uninstall programs you no longer use "
                       "(Settings > Apps > Installed apps)." + (" A previous Windows installation (Windows.old) can be removed with Disk Cleanup."
                                                                if data.get("windows_old") else "")))
    if not out and junk_total > 3 * GB and ("disk_full" in ctx.symptoms or "slow_pc" in ctx.symptoms):
        out.append(Finding(
            id="storage.junk", category=CATEGORY, severity="info", confidence=0.55,
            title=f"{_fmt(junk_total)} of temporary files can be cleaned",
            detail="Temporary files, update downloads and error reports have accumulated.",
            repairs=["storage.clean_temp", "storage.clean_system"], params={"_key": "junk"}, evidence={"junk": junk},
            symptoms=["disk_full", "slow_pc"]))
    return out


def _analyze_health(data, ctx):
    if not data:
        return []
    out = []
    for d in as_list(data.get("disks")):
        name = d.get("name")
        bad = d.get("health") not in ("Healthy", "0", "", None)
        wear = num(d.get("wear"), 0)
        temp = num(d.get("temp"), 0)
        rerr = num(d.get("read_errors"), 0)
        if bad or wear >= 90 or rerr > 0:
            out.append(Finding(
                id="storage.disk_failing", category=CATEGORY, severity="critical", confidence=0.95, hardware=True,
                title=f"The disk '{name}' is failing",
                detail=f"Health: {d.get('health')} ({d.get('op')}); wear {wear:.0f}%; uncorrected read errors: {int(rerr)}. "
                       "A failing disk can stop working at any time.",
                params={"_key": name}, evidence=d, symptoms=["disk_errors", "bsod", "freezing", "slow_pc", "boot_problem"],
                advice="BACK UP YOUR FILES NOW to an external drive or cloud storage, then replace the disk. Software cannot repair physical disk damage."))
        elif wear >= 75:
            out.append(Finding(
                id="storage.disk_worn", category=CATEGORY, severity="warning", confidence=0.7, hardware=True,
                title=f"The SSD '{name}' has used {wear:.0f}% of its lifespan",
                detail="The drive is healthy but approaching the end of its rated write endurance.",
                params={"_key": name}, evidence=d, symptoms=["disk_errors"],
                advice="Keep regular backups and plan to replace the drive."))
        if temp >= 70:
            out.append(Finding(
                id="storage.disk_hot", category=CATEGORY, severity="warning", confidence=0.6, hardware=True,
                title=f"The disk '{name}' is hot ({temp:.0f} °C)", detail="High drive temperatures cause throttling and shorten lifespan.",
                params={"_key": name + "t"}, evidence=d, symptoms=["overheating", "slow_pc", "high_disk"],
                advice="Improve airflow around the drive; NVMe SSDs benefit from a heatsink."))
    for s in as_list(data.get("smart")):
        if s.get("predict"):
            out.append(Finding(
                id="storage.smart_failure", category=CATEGORY, severity="critical", confidence=0.97, hardware=True,
                title="The disk's own self-test (S.M.A.R.T.) predicts failure",
                detail="The drive reports that it is likely to fail soon.", params={"_key": s.get("instance")}, evidence=s,
                symptoms=["disk_errors", "bsod", "freezing", "slow_pc"],
                advice="BACK UP YOUR FILES NOW and replace the disk."))
    events = as_list(data.get("events"))
    bad_blocks = [e for e in events if int(num(e.get("id"))) in (7, 154)]
    fs_errors = [e for e in events if int(num(e.get("id"))) in (55, 98, 137, 140)]
    io_errors = [e for e in events if int(num(e.get("id"))) in (11, 15, 51, 52, 129, 153)]
    if bad_blocks:
        out.append(Finding(
            id="storage.bad_blocks", category=CATEGORY, severity="critical", confidence=0.9, hardware=True,
            title=f"The disk reported {len(bad_blocks)} bad block(s) this month",
            detail="Windows logged unreadable areas on the disk. This is physical damage.",
            repairs=["storage.scan_volume"], params={"drive": "C:", "_key": "badblocks"}, evidence={"events": bad_blocks[:10]},
            symptoms=["disk_errors", "freezing", "bsod", "slow_pc"],
            advice="Back up your files and plan to replace the disk."))
    if fs_errors or "dirty" in (data.get("dirty") or "").lower().replace("not dirty", ""):
        out.append(Finding(
            id="storage.fs_errors", category=CATEGORY, severity="critical", confidence=0.85,
            title="The file system has errors",
            detail=f"NTFS reported corruption ({len(fs_errors)} event(s) this month) or the volume is marked as needing a check.",
            repairs=["storage.scan_volume", "storage.fix_volume"], params={"drive": "C:", "_key": "fs"},
            evidence={"events": fs_errors[:10], "dirty": data.get("dirty")}, symptoms=["disk_errors", "app_crash", "system_files", "bsod"]))
    if len(io_errors) >= 3:
        out.append(Finding(
            id="storage.io_errors", category=CATEGORY, severity="warning", confidence=0.7,
            title=f"{len(io_errors)} disk communication errors/timeouts this month",
            detail="The storage controller reported resets or timeouts. Causes: loose cable (desktops), outdated storage/SSD firmware or drivers, or a failing disk.",
            repairs=["driver.update_all"], params={"_key": "io"}, evidence={"events": io_errors[:10]},
            symptoms=["disk_errors", "freezing", "high_disk", "bsod"],
            advice="Update the SSD firmware with the manufacturer's tool; on desktops reseat the SATA cable."))
    trim = (data.get("trim") or "")
    if "NTFS DisableDeleteNotify = 1" in trim and any((d.get("media") or "") == "SSD" for d in as_list(data.get("disks"))):
        out.append(Finding(
            id="storage.trim_off", category=CATEGORY, severity="warning", confidence=0.6,
            title="TRIM is disabled for the SSD",
            detail="Without TRIM, SSD write performance degrades over time.",
            repairs=["storage.enable_trim"], params={"_key": "trim"}, symptoms=["slow_pc", "high_disk"]))
    return out


CHECKS = [
    Check("storage.volumes", "Free space and junk files", CATEGORY, VOLUMES_SCRIPT, _analyze_volumes, timeout=120,
          symptoms=SYM + ("update_failed", "install_failed")),
    Check("storage.health", "Disk health and file system", CATEGORY, HEALTH_SCRIPT, _analyze_health, timeout=90,
          symptoms=SYM + ("bsod", "freezing", "boot_problem", "system_files")),
]


def _verify_space(results, params, output=None):
    freed = num((output or {}).get("freed"))
    data = results.get("storage.volumes")
    msg = f"Freed {_fmt(freed)}."
    if data is None:
        return (OUTCOME_PARTIAL if freed else OUTCOME_FAILED), msg
    sysvol = next((v for v in as_list(data.get("volumes")) if v.get("system")), None)
    if sysvol:
        msg += f" Drive {sysvol.get('letter')} now has {_fmt(num(sysvol.get('free')))} free."
    return None, msg   # None = let the engine decide from the re-run findings, but use this message


CLEAN_TEMP = r"""
function Remove-Old([string]$path, [int]$hours) {
    $freed = 0
    if (-not (Test-Path $path)) { return 0 }
    $limit = (Get-Date).AddHours(-$hours)
    foreach ($f in @(Get-ChildItem -LiteralPath $path -Recurse -Force -File -ErrorAction SilentlyContinue)) {
        if ($f.LastWriteTime -lt $limit -and $f.LastAccessTime -lt $limit) {
            $len = $f.Length
            try { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction Stop; $freed += $len } catch { }
        }
    }
    foreach ($d in @(Get-ChildItem -LiteralPath $path -Recurse -Force -Directory -ErrorAction SilentlyContinue | Sort-Object { $_.FullName.Length } -Descending)) {
        if (-not (Get-ChildItem -LiteralPath $d.FullName -Force -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $d.FullName -Force -ErrorAction SilentlyContinue }
    }
    return $freed
}
"""

REPAIRS = [
    Repair("storage.clean_temp", "Delete your temporary files",
           "Deletes temporary files in your user TEMP folder that have not been used for 24 hours, and the thumbnail cache. "
           "Personal files are never touched.", CATEGORY,
           CLEAN_TEMP + r"""
$freed = Remove-Old $env:TEMP 24
$thumbs = 0
foreach ($t in @(Get-ChildItem -Path "$env:LOCALAPPDATA\Microsoft\Windows\Explorer" -Filter 'thumbcache_*.db' -Force -ErrorAction SilentlyContinue)) {
    $len = $t.Length; try { Remove-Item -LiteralPath $t.FullName -Force -ErrorAction Stop; $thumbs += $len } catch { }
}
@{ freed = $freed + $thumbs }
""", risk=RISK_SAFE, timeout=600, verify_checks=("storage.volumes",), verify=_verify_space),
    Repair("storage.clean_system", "Clean Windows temporary and cache files",
           "Removes Windows temporary files, the Windows Update download cache, Delivery Optimization cache, old error "
           "reports and old Windows Update reset backups. Personal files are never touched.", CATEGORY,
           CLEAN_TEMP + r"""
$freed = 0
$freed += Remove-Old "$env:SystemRoot\Temp" 24
$freed += Remove-Old "$env:ProgramData\Microsoft\Windows\WER\ReportArchive" 0
$freed += Remove-Old "$env:ProgramData\Microsoft\Windows\WER\ReportQueue" 0
try { Delete-DeliveryOptimizationCache -Force -ErrorAction Stop } catch { }
Stop-Service -Name wuauserv -Force -ErrorAction SilentlyContinue
Stop-Service -Name BITS -Force -ErrorAction SilentlyContinue
$freed += Remove-Old "$env:SystemRoot\SoftwareDistribution\Download" 0
Start-Service -Name BITS -ErrorAction SilentlyContinue
Start-Service -Name wuauserv -ErrorAction SilentlyContinue
foreach ($bak in @(Get-ChildItem -Path $env:SystemRoot, "$env:SystemRoot\System32" -Filter '*.aicd-*.bak' -Directory -Force -ErrorAction SilentlyContinue)) {
    if ($bak.CreationTime -lt (Get-Date).AddDays(-14)) {
        $len = [double](Get-ChildItem -LiteralPath $bak.FullName -Recurse -Force -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
        try { Remove-Item -LiteralPath $bak.FullName -Recurse -Force -ErrorAction Stop; $freed += $len } catch { }
    }
}
@{ freed = $freed }
""", risk=RISK_MODERATE, admin=True, timeout=900, verify_checks=("storage.volumes",), verify=_verify_space),
    Repair("storage.empty_recycle_bin", "Empty the Recycle Bin",
           "Permanently deletes the files in the Recycle Bin. Check that it contains nothing you still need.", CATEGORY,
           r"""
$before = 0
try { $shell = New-Object -ComObject Shell.Application; foreach ($i in $shell.Namespace(10).Items()) { $before += [double]$i.Size } } catch { }
Clear-RecycleBin -Force -ErrorAction SilentlyContinue
@{ freed = $before }
""", risk=RISK_DISRUPTIVE, timeout=600, verify_checks=("storage.volumes",), verify=_verify_space),
    Repair("storage.component_cleanup", "Remove superseded Windows update files",
           "Runs DISM component cleanup to delete old versions of Windows components replaced by updates. Takes several minutes.",
           CATEGORY, r"""
$before = (Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'").FreeSpace
$r = Get-AicdNative 'dism.exe' @('/Online', '/Cleanup-Image', '/StartComponentCleanup', '/Quiet')
$after = (Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'").FreeSpace
@{ code = $r.code; freed = [double]([Math]::Max(0, $after - $before)) }
""", risk=RISK_MODERATE, admin=True, timeout=3600, long_running=True, verify_checks=("storage.volumes",), verify=_verify_space),
    Repair("storage.scan_volume", "Scan the drive for file system errors",
           "Runs an online file system scan (no restart, no data changes) and lists any problems found.", CATEGORY,
           r"""
$letter = ([string]$P.drive).TrimEnd(':')
if (-not $letter) { $letter = $env:SystemDrive.TrimEnd(':') }
$r = Repair-Volume -DriveLetter $letter -Scan -ErrorAction Stop
@{ result = [string]$r }
""", risk=RISK_SAFE, admin=True, timeout=3600, long_running=True,
           verify=lambda r, p, o=None: (OUTCOME_RESOLVED, "The file system scan found no errors.")
           if str((o or {}).get("result")) in ("NoErrorsFound", "0") else
           (OUTCOME_PARTIAL, f"The scan reported '{(o or {}).get('result')}'. A repair is needed (next step).")),
    Repair("storage.fix_volume", "Repair the file system",
           "Repairs file system errors. Problems on the Windows drive are fixed during the next restart (takes a few minutes before sign-in).",
           CATEGORY, r"""
$letter = ([string]$P.drive).TrimEnd(':')
if (-not $letter) { $letter = $env:SystemDrive.TrimEnd(':') }
$r = Repair-Volume -DriveLetter $letter -SpotFix -ErrorAction Stop
$reboot = ($letter + ':') -eq $env:SystemDrive
@{ result = [string]$r; reboot = $reboot }
""", risk=RISK_DISRUPTIVE, admin=True, timeout=3600, long_running=True,
           verify=lambda r, p, o=None: (OUTCOME_REBOOT, "The repair is scheduled for the next restart.") if (o or {}).get("reboot")
           else ((OUTCOME_RESOLVED, "The file system was repaired.") if str((o or {}).get("result")) in ("NoErrorsFound", "0")
                 else (OUTCOME_FAILED, f"The file system repair reported '{(o or {}).get('result')}'."))),
    Repair("storage.enable_trim", "Turn on TRIM for SSDs", "Enables TRIM so the SSD keeps its write performance.", CATEGORY,
           "$r = Get-AicdNative 'fsutil.exe' @('behavior', 'set', 'DisableDeleteNotify', '0')\n@{ code = $r.code }",
           risk=RISK_SAFE, admin=True, verify_checks=("storage.health",),
           rollback_script="$r = Get-AicdNative 'fsutil.exe' @('behavior', 'set', 'DisableDeleteNotify', '1')\n@{ restored = $true }"),
    Repair("storage.optimize", "Optimise the drive", "Runs TRIM on SSDs or defragmentation on hard disks.", CATEGORY,
           r"""
$letter = $env:SystemDrive.TrimEnd(':')
Optimize-Volume -DriveLetter $letter -ErrorAction Stop
@{ done = $true }
""", risk=RISK_SAFE, admin=True, timeout=3600, long_running=True,
           verify=lambda r, p, o=None: (None, "Drive optimisation completed.") if (o or {}).get("done")
           else (OUTCOME_FAILED, "Drive optimisation did not complete.")),
]
