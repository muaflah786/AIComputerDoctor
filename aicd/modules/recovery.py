"""Lost files and recovery: Recycle Bin, older versions in restore-point snapshots, unsaved Office work, System Restore.

Everything here is non-destructive towards personal data: files are restored to where they were
(never overwriting an existing file) or copied into a new "Recovered files" folder.
"""
from __future__ import annotations

import re

from ..core.models import (OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_REBOOT, OUTCOME_RESOLVED, RISK_DISRUPTIVE,
                           RISK_SAFE, Check, Finding, Repair)
from .common import as_list, num

CATEGORY = "recovery"
SYM = ("files_lost", "unsaved_work", "undo_recent_change")


def _fmt(n: float) -> str:
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# ---------------------------------------------------------------- Recycle Bin
# The Recycle Bin keeps, per drive and per user, a "$I" file (original path, size, deletion time)
# next to the "$R" file/folder holding the data. Reading them directly works in every language.
RECYCLE_LIB = r"""
function ConvertFrom-AicdRecycleInfo([byte[]]$bytes) {
    if ($null -eq $bytes -or $bytes.Length -lt 28) { return $null }
    $ver = [BitConverter]::ToInt64($bytes, 0)
    $size = [BitConverter]::ToInt64($bytes, 8)
    $time = [DateTime]::FromFileTimeUtc([BitConverter]::ToInt64($bytes, 16))
    if ($ver -ge 2) {
        $len = [BitConverter]::ToInt32($bytes, 24)
        $chars = [Math]::Min($len, [int](($bytes.Length - 28) / 2))
        $orig = [Text.Encoding]::Unicode.GetString($bytes, 28, $chars * 2)
    } else {
        $orig = [Text.Encoding]::Unicode.GetString($bytes, 24, [Math]::Min(520, $bytes.Length - 24))
    }
    $orig = $orig.Split([char]0)[0]
    if (-not $orig) { return $null }
    [pscustomobject]@{ original = $orig; size = $size; deleted = $time.ToString('o') }
}
function Get-AicdRecycleItems {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $items = New-Object System.Collections.Generic.List[object]
    foreach ($d in @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' -ErrorAction SilentlyContinue)) {
        $bin = [string]$d.DeviceID + '\$Recycle.Bin\' + $sid
        try { if (-not [IO.Directory]::Exists($bin)) { continue } } catch { continue }
        foreach ($i in @(Get-ChildItem -LiteralPath $bin -Force -Filter '$I*' -ErrorAction SilentlyContinue)) {
            try {
                $r = $bin + '\$R' + $i.Name.Substring(2)
                $isDir = [IO.Directory]::Exists($r)
                if (-not $isDir -and -not [IO.File]::Exists($r)) { continue }
                $info = ConvertFrom-AicdRecycleInfo ([IO.File]::ReadAllBytes($i.FullName))
                if ($null -eq $info) { continue }
                $items.Add([pscustomobject]@{ info = $i.FullName; original = $info.original; size = $info.size; deleted = $info.deleted;
                                              folder = $isDir })
            } catch { }
        }
    }
    @($items | Sort-Object deleted -Descending)
}
"""

RECYCLE_SCRIPT = RECYCLE_LIB + r"""
$all = @(Get-AicdRecycleItems)
@{ count = $all.Count; items = @($all | Select-Object -First 300) }
"""

_INFO_RE = re.compile(r"^[A-Za-z]:\\\$Recycle\.Bin\\S-1-[0-9-]+\\\$I[^\\/:*?\"<>|]+$")


def _valid_recycle(params: dict) -> bool:
    items = as_list(params.get("items"))
    return bool(items) and all(isinstance(i, str) and _INFO_RE.match(i) for i in items)


def _analyze_recycle(data, ctx):
    if not data or "files_lost" not in ctx.symptoms:
        return []
    items = as_list(data.get("items"))
    if not items:
        return []
    choices = []
    for it in items[:150]:
        path = it.get("original") or ""
        name = path.rsplit("\\", 1)[-1]
        folder = path.rsplit("\\", 1)[0] if "\\" in path else ""
        kind = "folder" if it.get("folder") else _fmt(num(it.get("size")))
        choices.append({"value": it.get("info"), "label": f"{name}  —  {folder}  ({kind}, deleted {str(it.get('deleted'))[:10]})"})
    return [Finding(
        id="recovery.recycle_bin", category=CATEGORY, severity="info", confidence=0.95,
        title=f"{int(num(data.get('count')))} deleted item(s) can be brought back from the Recycle Bin",
        detail="Files you delete normally go to the Recycle Bin first. Choose the ones you want back and they are "
               "put back exactly where they were (an existing file with the same name is never overwritten).",
        repairs=["recovery.restore_recycle"], params={"_choices": {"items": choices}, "_key": "recycle"},
        evidence={"newest": items[:5]}, symptoms=["files_lost"])]


def _verify_restore(results, params, output=None):
    o = output or {}
    restored = [r for r in as_list(o.get("results")) if r.get("ok")]
    failed = [r for r in as_list(o.get("results")) if not r.get("ok")]
    remaining = {i.get("info") for i in as_list((results.get("recovery.recycle_bin") or {}).get("items"))}
    still = [i for i in as_list(params.get("items")) if i in remaining]
    if restored and not failed and not still:
        where = restored[0].get("dest")
        more = f" and {len(restored) - 1} more" if len(restored) > 1 else ""
        return OUTCOME_RESOLVED, f"Restored {len(restored)} item(s), confirmed on disk: {where}{more}."
    if restored:
        return OUTCOME_PARTIAL, (f"Restored {len(restored)} item(s); {len(failed)} could not be restored"
                                 + (f" ({failed[0].get('error')})" if failed else "") + ".")
    return OUTCOME_FAILED, "Nothing could be restored" + (f": {failed[0].get('error')}" if failed else ".")


RESTORE_RECYCLE = RECYCLE_LIB + r"""
$results = @()
foreach ($infoPath in @($P.items)) {
    $infoPath = [string]$infoPath
    try {
        if ($infoPath -notmatch '^[A-Za-z]:\\\$Recycle\.Bin\\S-1-[0-9-]+\\\$I[^\\]+$') { throw 'Not a Recycle Bin entry.' }
        $info = ConvertFrom-AicdRecycleInfo ([IO.File]::ReadAllBytes($infoPath))
        $leaf = Split-Path $infoPath -Leaf
        $data = Join-Path (Split-Path $infoPath -Parent) ('$R' + $leaf.Substring(2))
        if ($null -eq $info -or -not (Test-Path -LiteralPath $data)) { throw 'The item is no longer in the Recycle Bin.' }
        $dest = $info.original
        if (Test-Path -LiteralPath $dest) {
            $dir = Split-Path $dest -Parent; $base = [IO.Path]::GetFileNameWithoutExtension($dest); $ext = [IO.Path]::GetExtension($dest)
            $n = 1
            do { $dest = Join-Path $dir ("$base (recovered" + $(if ($n -gt 1) { " $n" } else { '' }) + ")$ext"); $n++ } while (Test-Path -LiteralPath $dest)
        }
        $parent = Split-Path $dest -Parent
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        Move-Item -LiteralPath $data -Destination $dest -ErrorAction Stop
        if (Test-Path -LiteralPath $dest) {
            Remove-Item -LiteralPath $infoPath -Force -ErrorAction SilentlyContinue
            $results += [pscustomobject]@{ item = $infoPath; ok = $true; dest = $dest }
        } else { throw 'The file did not arrive at its destination.' }
    } catch {
        $results += [pscustomobject]@{ item = $infoPath; ok = $false; error = $_.Exception.Message }
    }
}
@{ results = $results }
"""

# ------------------------------------------------- previous versions (restore-point snapshots)
FOLDERS_LIB = r"""
function Get-AicdUserFolders {
    $list = @()
    foreach ($n in @('Desktop', 'MyDocuments', 'MyPictures', 'MyVideos', 'MyMusic')) {
        $p = [Environment]::GetFolderPath($n); if ($p) { $list += $p }
    }
    $dl = (Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders' -Name '{374DE290-123F-4565-9164-39C4925E467B}' -ErrorAction SilentlyContinue).'{374DE290-123F-4565-9164-39C4925E467B}'
    if ($dl) { $list += [Environment]::ExpandEnvironmentVariables($dl) } else { $list += (Join-Path $env:USERPROFILE 'Downloads') }
    @($list | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique)
}
"""

PREVIOUS_SCRIPT = FOLDERS_LIB + r"""
$shadows = @(); $access = 'ok'
try {
    $shadows = @(Get-CimInstance Win32_ShadowCopy -ErrorAction Stop | Sort-Object InstallDate -Descending |
        ForEach-Object { [pscustomobject]@{ id = [string]$_.ID; created = $_.InstallDate.ToString('o'); volume = [string]$_.VolumeName } })
} catch { $access = 'denied' }
$fh = Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\FileHistory\Configuration\Config1.xml')
$od = [bool]$env:OneDrive
@{ shadows = $shadows; access = $access; file_history = $fh; onedrive = $od; folders = @(Get-AicdUserFolders) }
"""


def _analyze_previous(data, ctx):
    if not data or "files_lost" not in ctx.symptoms:
        return []
    out = []
    shadows = as_list(data.get("shadows"))
    folders = [f for f in as_list(data.get("folders")) if isinstance(f, str)]
    known = data.get("access") == "ok"
    if folders and (shadows or not known):
        newest = str(shadows[0].get("created"))[:16].replace("T", " ") if shadows else ""
        choices = [{"value": f, "label": f} for f in folders]
        out.append(Finding(
            id="recovery.previous_versions", category=CATEGORY, severity="info", confidence=0.9,
            title=(f"Windows has {len(shadows)} saved snapshot(s) of your drive (newest {newest})" if shadows
                   else "Older copies of your files may be saved in restore points"),
            detail="Restore points also keep earlier copies of your files. The doctor looks in them for files that are "
                   "now missing (or were emptied by a crash) and copies them into a new 'Recovered files' folder in "
                   "Documents. Nothing you have now is changed or overwritten.",
            repairs=["recovery.copy_previous_versions"], params={"_choices": {"folders": choices}, "_key": "previous"},
            evidence={"snapshots": shadows[:10], "access": data.get("access")}, symptoms=["files_lost"]))
    elif known and not shadows:
        tips = []
        if data.get("file_history"):
            tips.append("File History is set up: open Control Panel > File History > 'Restore personal files'.")
        if data.get("onedrive"):
            tips.append("OneDrive keeps deleted files for 30 days: open onedrive.live.com > Recycle bin.")
        tips.append("Stop saving new files to this drive until you have recovered what you need, because new data "
                    "can overwrite deleted files. Microsoft's free 'Windows File Recovery' tool (Microsoft Store) can "
                    "try to undelete files; on SSDs this is often impossible.")
        out.append(Finding(
            id="recovery.no_snapshots", category=CATEGORY, severity="info", confidence=0.8, hardware=True,
            title="No saved older versions of your files were found",
            detail="System Protection snapshots are the only built-in backup the doctor can read, and this computer has none.",
            params={"_key": "no_snapshots"}, evidence=data, symptoms=["files_lost"], advice=" ".join(tips)))
    return out


def _valid_folders(params: dict) -> bool:
    folders = as_list(params.get("folders"))
    return bool(folders) and all(isinstance(f, str) and re.match(r"^[A-Za-z]:\\", f) and ".." not in f for f in folders)


COPY_PREVIOUS = r"""
$stamp = Get-Date -Format 'yyyy-MM-dd HHmm'
$dest = Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Recovered files $stamp"
$shadows = @(Get-CimInstance Win32_ShadowCopy -ErrorAction Stop | Sort-Object InstallDate -Descending)
$volumes = @{}
foreach ($v in @(Get-CimInstance Win32_Volume -ErrorAction SilentlyContinue)) { if ($v.DriveLetter) { $volumes[[string]$v.DeviceID] = [string]$v.DriveLetter } }
$folders = @($P.folders | ForEach-Object { ([string]$_).TrimEnd('\') })
$destDrive = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='" + $dest.Substring(0, 2) + "'")
$budget = [double]$destDrive.FreeSpace - 2GB
$done = @{}; $copied = 0; $bytes = 0.0; $skippedSpace = 0; $errors = 0
foreach ($s in $shadows) {
    $letter = $volumes[[string]$s.VolumeName]
    if (-not $letter) { continue }
    $mine = @($folders | Where-Object { $_.StartsWith($letter + '\', [StringComparison]::OrdinalIgnoreCase) })
    if ($mine.Count -eq 0) { continue }
    $link = Join-Path $env:TEMP ('aicd-snapshot-' + [guid]::NewGuid().ToString('N'))
    $mk = Get-AicdNative 'cmd.exe' @('/c', 'mklink', '/d', $link, ([string]$s.DeviceObject + '\'))
    if (-not (Test-Path -LiteralPath $link)) { $errors++; continue }
    try {
        foreach ($folder in $mine) {
            $rel = $folder.Substring(3)
            $src = Join-Path $link $rel
            if (-not (Test-Path -LiteralPath $src)) { continue }
            $label = Split-Path $folder -Leaf
            foreach ($f in @(Get-ChildItem -LiteralPath $src -Recurse -File -Force -ErrorAction SilentlyContinue)) {
                if ($copied -ge 20000) { break }
                if ($f.Name -like '~$*' -or $f.Extension -eq '.tmp' -or $f.Name -eq 'desktop.ini' -or $f.Name -eq 'Thumbs.db') { continue }
                $inner = $f.FullName.Substring($src.Length).TrimStart('\')
                $key = $folder + '\' + $inner
                if ($done.ContainsKey($key)) { continue }
                $current = Join-Path $folder $inner
                $missing = -not (Test-Path -LiteralPath $current)
                $emptied = $false
                if (-not $missing -and $f.Length -gt 0) { $emptied = ((Get-Item -LiteralPath $current -Force).Length -eq 0) }
                if (-not ($missing -or $emptied)) { continue }
                if ($bytes + $f.Length -gt $budget) { $skippedSpace++; continue }
                $target = Join-Path (Join-Path $dest $label) $inner
                try {
                    New-Item -ItemType Directory -Path (Split-Path $target -Parent) -Force | Out-Null
                    Copy-Item -LiteralPath $f.FullName -Destination $target -Force -ErrorAction Stop
                    $done[$key] = $true; $copied++; $bytes += $f.Length
                } catch { $errors++ }
            }
        }
    } finally { [IO.Directory]::Delete($link) }
}
$present = 0
if (Test-Path -LiteralPath $dest) {
    $present = @(Get-ChildItem -LiteralPath $dest -Recurse -File -Force -ErrorAction SilentlyContinue).Count
    try { Start-Process explorer.exe -ArgumentList ('"' + $dest + '"') } catch { }
}
@{ snapshots = $shadows.Count; copied = $copied; present = $present; bytes = $bytes; dest = $dest; skipped_space = $skippedSpace; errors = $errors }
"""


def _verify_copied(results, params, output=None):
    o = output or {}
    copied, present = int(num(o.get("copied"))), int(num(o.get("present")))
    if "snapshots" in o and not int(num(o.get("snapshots"))):
        return OUTCOME_FAILED, "Windows has no saved snapshots to recover from."
    if copied and present >= copied:
        msg = f"Recovered {copied} file(s) ({_fmt(num(o.get('bytes')))}), confirmed in: {o.get('dest')}. Check them and move what you need back."
        if int(num(o.get("skipped_space"))):
            return OUTCOME_PARTIAL, msg + f" {int(num(o.get('skipped_space')))} file(s) were skipped because the drive is nearly full."
        return OUTCOME_RESOLVED, msg
    if copied:
        return OUTCOME_PARTIAL, f"Copied {copied} file(s) but only {present} are present in {o.get('dest')}."
    if "snapshots" in o:
        return OUTCOME_FAILED, "The saved snapshots do not contain any files that are missing now."
    return OUTCOME_FAILED, "No files could be copied."


# ---------------------------------------------------------------- unsaved Office work
UNSAVED_LIB = r"""
function Get-AicdUnsavedFiles {
    $since = (Get-Date).AddDays(-30)
    $spots = @(
        @{ app = 'Word'; path = (Join-Path $env:APPDATA 'Microsoft\Word'); filter = @('*.asd', '*.wbk') },
        @{ app = 'Excel'; path = (Join-Path $env:APPDATA 'Microsoft\Excel'); filter = @('*.xlsb', '*.xar') },
        @{ app = 'PowerPoint'; path = (Join-Path $env:APPDATA 'Microsoft\PowerPoint'); filter = @('*.pptx', '*.ppt') },
        @{ app = 'Office'; path = (Join-Path $env:LOCALAPPDATA 'Microsoft\Office\UnsavedFiles'); filter = @('*') }
    )
    foreach ($v in @('16.0', '15.0')) {
        $p = (Get-ItemProperty -Path "HKCU:\Software\Microsoft\Office\$v\Word\Options" -Name AutoRecover-Path -ErrorAction SilentlyContinue).'AutoRecover-Path'
        if ($p) { $spots += @{ app = 'Word'; path = [Environment]::ExpandEnvironmentVariables($p); filter = @('*.asd', '*.wbk') } }
    }
    $seen = @{}; $files = @()
    foreach ($s in $spots) {
        if (-not $s.path -or -not (Test-Path -LiteralPath $s.path)) { continue }
        foreach ($flt in $s.filter) {
            foreach ($f in @(Get-ChildItem -LiteralPath $s.path -Recurse -File -Force -Filter $flt -ErrorAction SilentlyContinue)) {
                if ($f.LastWriteTime -lt $since -or $f.Length -eq 0 -or $seen.ContainsKey($f.FullName)) { continue }
                if ($f.FullName -match '\\(XLSTART|Templates|AddIns)\\') { continue }
                $seen[$f.FullName] = $true
                $files += [pscustomobject]@{ app = $s.app; path = $f.FullName; name = $f.Name; size = $f.Length; modified = $f.LastWriteTime.ToString('o') }
            }
        }
    }
    @($files | Sort-Object modified -Descending)
}
"""

UNSAVED_SCRIPT = UNSAVED_LIB + r"""
$files = @(Get-AicdUnsavedFiles)
@{ count = $files.Count; files = @($files | Select-Object -First 100) }
"""


def _analyze_unsaved(data, ctx):
    if data is None or not ({"unsaved_work", "files_lost"} & ctx.symptoms):
        return []
    files = as_list((data or {}).get("files"))
    if files:
        apps = sorted({f.get("app") for f in files if f.get("app")})
        return [Finding(
            id="recovery.unsaved_files", category=CATEGORY, severity="info", confidence=0.95,
            title=f"{int(num(data.get('count')))} automatically saved copy(ies) of unsaved {', '.join(apps)} work were found",
            detail="Office saves your work in the background every few minutes. These copies are kept in hidden folders "
                   "and are lost when Office cleans up, so the doctor copies them to 'Recovered files' in Documents.",
            repairs=["recovery.copy_unsaved"], params={"_key": "unsaved"}, evidence={"files": files[:10]},
            symptoms=["unsaved_work", "files_lost"],
            advice="Open the copies with the same program (File > Open, choose 'All files'), then save them properly.")]
    if "unsaved_work" in ctx.symptoms:
        return [Finding(
            id="recovery.no_unsaved", category=CATEGORY, severity="info", confidence=0.6, hardware=True,
            title="No automatically saved copies of unsaved work were found",
            detail="Office has not kept any AutoRecover copies from the last 30 days.",
            params={"_key": "no_unsaved"}, symptoms=["unsaved_work"],
            advice="Open the program again: Word, Excel and PowerPoint show a 'Document Recovery' pane after a crash, and "
                   "File > Info > Manage Document > 'Recover Unsaved Documents' lists anything they still hold. "
                   "Turn on AutoSave/AutoRecover (every 1-5 minutes) to protect future work.")]
    return []


COPY_UNSAVED = UNSAVED_LIB + r"""
$files = @(Get-AicdUnsavedFiles)
$stamp = Get-Date -Format 'yyyy-MM-dd HHmm'
$dest = Join-Path ([Environment]::GetFolderPath('MyDocuments')) "Recovered files $stamp\Unsaved work"
$copied = 0
foreach ($f in $files) {
    $dir = Join-Path $dest $f.app
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $name = (Get-Date ([datetime]$f.modified) -Format 'yyyy-MM-dd HHmm') + ' - ' + $f.name
    try { Copy-Item -LiteralPath $f.path -Destination (Join-Path $dir $name) -Force -ErrorAction Stop; $copied++ } catch { }
}
$present = 0
if (Test-Path -LiteralPath $dest) {
    $present = @(Get-ChildItem -LiteralPath $dest -Recurse -File -Force -ErrorAction SilentlyContinue).Count
    try { Start-Process explorer.exe -ArgumentList ('"' + $dest + '"') } catch { }
}
@{ copied = $copied; present = $present; dest = $dest; bytes = [double](($files | Measure-Object size -Sum).Sum) }
"""

# ---------------------------------------------------------------- System Restore
RESTORE_POINTS_SCRIPT = r"""
$points = @(); $access = 'ok'
try {
    $points = @(Get-CimInstance -Namespace root/default -ClassName SystemRestore -ErrorAction Stop | Sort-Object SequenceNumber -Descending |
        ForEach-Object {
            $c = [string]$_.CreationTime
            try { $c = [Management.ManagementDateTimeConverter]::ToDateTime($c).ToString('o') } catch { }
            [pscustomobject]@{ sequence = [int]$_.SequenceNumber; description = [string]$_.Description; created = $c } })
} catch { $access = 'denied' }
@{ access = $access; points = $points }
"""


def _analyze_restore_points(data, ctx):
    if not data or "undo_recent_change" not in ctx.symptoms:
        return []
    points = as_list(data.get("points"))
    if points:
        choices = [{"value": p.get("sequence"),
                    "label": f"{str(p.get('created'))[:16].replace('T', ' ')}  —  {p.get('description')}"} for p in points[:20]]
        return [Finding(
            id="recovery.restore_point", category=CATEGORY, severity="info", confidence=0.9,
            title=f"Windows can be taken back to an earlier restore point ({len(points)} available)",
            detail="System Restore undoes recent changes to Windows (programs, drivers, updates and settings installed "
                   "after the chosen date). Your documents, photos and other personal files are not changed.",
            repairs=["recovery.system_restore"], params={"_choices": {"sequence": choices}, "_key": "restore_point"},
            evidence={"points": points[:10]}, symptoms=["undo_recent_change"])]
    if data.get("access") == "denied":
        return [Finding(
            id="recovery.restore_points_locked", category=CATEGORY, severity="info", confidence=0.6, hardware=True,
            title="Restore points can only be listed with administrator rights",
            detail="Windows only shows restore points to administrators.",
            params={"_key": "restore_locked"}, symptoms=["undo_recent_change"],
            advice="Click 'Restart as administrator' at the top of the window and describe the problem again.")]
    return [Finding(
        id="recovery.no_restore_points", category=CATEGORY, severity="info", confidence=0.7, hardware=True,
        title="There are no restore points to go back to",
        detail="System Protection has not saved any restore points on this computer.",
        params={"_key": "no_restore_points"}, symptoms=["undo_recent_change"],
        advice="To undo a recent Windows update: Settings > Windows Update > Update history > Uninstall updates. "
               "To remove a recently installed program: Settings > Apps > Installed apps.")]


def _valid_sequence(params: dict) -> bool:
    try:
        return int(params.get("sequence")) > 0
    except (TypeError, ValueError):
        return False


SYSTEM_RESTORE = r"""
$seq = [int]$P.sequence
$rp = @(Get-CimInstance -Namespace root/default -ClassName SystemRestore -ErrorAction Stop | Where-Object { $_.SequenceNumber -eq $seq })
if ($rp.Count -eq 0) { throw 'That restore point no longer exists.' }
$r = Invoke-CimMethod -Namespace root/default -ClassName SystemRestore -MethodName Restore -Arguments @{ SequenceNumber = [uint32]$seq } -ErrorAction Stop
if ([int]$r.ReturnValue -ne 0) { throw "Windows refused to start System Restore (code $($r.ReturnValue))." }
$sd = Get-AicdNative 'shutdown.exe' @('/r', '/t', '90', '/c', 'AI Computer Doctor: Windows restarts in 90 seconds to finish System Restore. Please save your work.')
@{ scheduled = $true; restart_code = $sd.code; reboot = $true }
"""


def _verify_system_restore(results, params, output=None):
    o = output or {}
    if o.get("scheduled"):
        return OUTCOME_REBOOT, ("System Restore is scheduled. Windows restarts in 90 seconds and finishes it during "
                                "start-up (10-30 minutes). If anything is worse afterwards, open 'Create a restore point' > "
                                "System Restore > 'Undo System Restore'.")
    return OUTCOME_FAILED, "System Restore could not be started."


CHECKS = [
    Check("recovery.recycle_bin", "Recycle Bin", CATEGORY, RECYCLE_SCRIPT, _analyze_recycle, timeout=90,
          symptoms=("files_lost",)),
    Check("recovery.previous_versions", "Saved older versions of files", CATEGORY, PREVIOUS_SCRIPT, _analyze_previous,
          timeout=60, symptoms=("files_lost",)),
    Check("recovery.unsaved", "Unsaved Office work (AutoRecover)", CATEGORY, UNSAVED_SCRIPT, _analyze_unsaved,
          timeout=60, symptoms=("unsaved_work", "files_lost")),
    Check("recovery.restore_points", "System Restore points", CATEGORY, RESTORE_POINTS_SCRIPT, _analyze_restore_points,
          timeout=60, symptoms=("undo_recent_change",)),
]

REPAIRS = [
    Repair("recovery.restore_recycle", "Restore files from the Recycle Bin",
           "Puts the chosen items back in their original folders. If a file with the same name exists there now, "
           "the restored one is named '... (recovered)' so nothing is overwritten.", CATEGORY, RESTORE_RECYCLE,
           risk=RISK_SAFE, timeout=1800, verify_checks=("recovery.recycle_bin",), verify=_verify_restore,
           validate=_valid_recycle,
           choice={"param": "items", "prompt": "Choose the deleted items to bring back:", "multiple": True}),
    Repair("recovery.copy_previous_versions", "Recover missing files from restore-point snapshots",
           "Searches Windows' saved snapshots of the chosen folders for files that are missing now (or were emptied by "
           "a crash) and copies the newest saved copy into Documents\\Recovered files. Your current files are not "
           "touched. Can take a while for large folders.", CATEGORY, COPY_PREVIOUS,
           risk=RISK_SAFE, admin=True, timeout=7200, long_running=True, verify=_verify_copied, validate=_valid_folders,
           choice={"param": "folders", "prompt": "Which folders had the missing files?", "multiple": True}),
    Repair("recovery.copy_unsaved", "Rescue unsaved Office work",
           "Copies Office's automatic AutoRecover copies into Documents\\Recovered files so they are not cleaned up.",
           CATEGORY, COPY_UNSAVED, risk=RISK_SAFE, timeout=600, verify=_verify_copied),
    Repair("recovery.system_restore", "Take Windows back to a restore point",
           "Undoes programs, drivers, updates and settings installed after the chosen date, then restarts the computer "
           "(in 90 seconds - save your work). Personal files are not changed. Windows makes its own restore point "
           "first, so this can be undone.", CATEGORY, SYSTEM_RESTORE,
           risk=RISK_DISRUPTIVE, admin=True, reboot_required=True, timeout=300, verify=_verify_system_restore,
           validate=_valid_sequence,
           choice={"param": "sequence", "prompt": "Go back to which restore point?", "multiple": False}),
]
