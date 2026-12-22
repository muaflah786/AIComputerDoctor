"""Windows Update: services, failed installations, download cache and functional update search."""
from __future__ import annotations

from ..core.models import OUTCOME_FAILED, OUTCOME_RESOLVED, RISK_MODERATE, Check, Finding, Repair
from .common import analyze_services, as_list, num, services_script

CATEGORY = "update"
SYM = ("update_failed",)

HISTORY_SCRIPT = r"""
$session = New-Object -ComObject Microsoft.Update.Session
$searcher = $session.CreateUpdateSearcher()
$count = $searcher.GetTotalHistoryCount()
$items = @()
if ($count -gt 0) {
    $hist = $searcher.QueryHistory(0, [Math]::Min($count, 40))
    foreach ($h in $hist) {
        if ($h.Operation -ne 1) { continue }
        $items += [pscustomobject]@{ title = [string]$h.Title; date = $h.Date.ToString('o'); result = [int]$h.ResultCode; hresult = ('0x{0:x8}' -f $h.HResult) }
    }
}
$dl = "$env:SystemRoot\SoftwareDistribution\Download"
$size = 0
try { $size = (Get-ChildItem -Path $dl -Recurse -Force -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } catch { }
$free = (Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$env:SystemDrive'").FreeSpace
@{ history = $items; cache_bytes = [double]$size; free_bytes = [double]$free }
"""

SEARCH_TEST_SCRIPT = r"""
$session = New-Object -ComObject Microsoft.Update.Session
$searcher = $session.CreateUpdateSearcher()
$ok = $false; $err = ''; $n = 0
try { $r = $searcher.Search("IsInstalled=0 and IsHidden=0"); $ok = $true; $n = $r.Updates.Count } catch { $err = ('0x{0:x8}' -f $_.Exception.HResult) + ' ' + $_.Exception.Message }
@{ ok = $ok; error = $err; available = $n }
"""


def _analyze_services(data, ctx):
    # wuauserv/BITS are trigger-started (Manual); only a Disabled start type is a fault.
    return analyze_services(data, ctx, CATEGORY, ["update_failed"],
                            {"wuauserv": "Manual", "BITS": "Manual", "CryptSvc": "Auto", "TrustedInstaller": "Manual",
                             "UsoSvc": "Auto"}, confidence=0.9)


def _analyze_history(data, ctx):
    from ..nlp.classifier import load_kb
    kb = load_kb()
    if not data:
        return []
    out = []
    hist = as_list(data.get("history"))
    failed = [h for h in hist if int(num(h.get("result"))) in (4, 5)]
    # failures that were not followed by a later success of the same update
    ok_titles = {h.get("title") for h in hist if int(num(h.get("result"))) in (2, 3)}
    still = [f for f in failed if f.get("title") not in ok_titles]
    if still:
        codes = {}
        for f in still:
            codes[f.get("hresult")] = codes.get(f.get("hresult"), 0) + 1
        top = max(codes, key=codes.get)
        meaning = kb.get("update_error_codes", {}).get(top, "Windows Update could not install the update.")
        repairs = ["update.reset_components", "sys.dism"]
        if top in ("0x80073712", "0x800f081f", "0x800f0922"):
            repairs = ["sys.dism", "update.reset_components", "sys.sfc"]
        if top == "0x80070070":
            repairs = ["storage.clean_temp", "storage.clean_system"]
        out.append(Finding(
            id="update.failures", category=CATEGORY, severity="critical", confidence=0.9,
            title=f"{len(still)} Windows update(s) failed to install (error {top})",
            detail=f"Failed: {still[0].get('title')}. Error {top}: {meaning}",
            repairs=repairs, params={"code": top, "_key": "failures"}, evidence={"failed": still[:8]},
            symptoms=["update_failed"]))
    free = num(data.get("free_bytes"))
    if 0 < free < 10 * 1024 ** 3:
        out.append(Finding(
            id="update.low_space", category=CATEGORY, severity="critical" if free < 5 * 1024 ** 3 else "warning",
            confidence=0.8,
            title=f"Only {free / 1024 ** 3:.1f} GB free on the system drive",
            detail="Windows updates need at least 10 GB of free space to download and install.",
            repairs=["storage.clean_temp", "storage.clean_system"], params={"_key": "space"}, symptoms=["update_failed", "disk_full"]))
    return out


def _analyze_search(data, ctx):
    if data and not data.get("ok"):
        return [Finding(
            id="update.search_broken", category=CATEGORY, severity="critical", confidence=0.92,
            title="Windows Update cannot check for updates",
            detail=f"A test search for updates failed: {data.get('error')}.",
            repairs=["update.reset_components", "sys.dism"], params={"_key": "search"}, evidence=data,
            symptoms=["update_failed"],
            advice="Make sure the internet works; Windows Update needs a connection.")]
    return []


CHECKS = [
    Check("update.services", "Windows Update services", CATEGORY,
          services_script(["wuauserv", "BITS", "CryptSvc", "TrustedInstaller", "UsoSvc"]), _analyze_services, symptoms=SYM),
    Check("update.history", "Update history and failures", CATEGORY, HISTORY_SCRIPT, _analyze_history, timeout=90,
          symptoms=SYM),
    Check("update.search", "Windows Update functional test", CATEGORY, SEARCH_TEST_SCRIPT, _analyze_search,
          timeout=300, quick=False, symptoms=SYM),
]


def _verify_reset(results, params, output=None):
    s = results.get("update.search")
    if s is None:
        return OUTCOME_FAILED, "Windows Update could not be tested after the reset."
    if s.get("ok"):
        return OUTCOME_RESOLVED, (f"Windows Update works again: the update search succeeded ({s.get('available', 0)} update(s) available). "
                                  "Open Settings > Windows Update to install them.")
    return OUTCOME_FAILED, f"Windows Update still fails after the reset: {s.get('error')}"


REPAIRS = [
    Repair("update.reset_components", "Reset Windows Update",
           "Stops the update services, renames the update download cache and catalogue folders (they are kept as "
           "backups), and starts the services again. This is Microsoft's standard fix for stuck or failing updates.",
           CATEGORY, r"""
$svcs = @('wuauserv', 'BITS', 'CryptSvc', 'msiserver')
foreach ($s in $svcs) { Stop-Service -Name $s -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
$stamp = Get-Date -Format 'yyyyMMddHHmmss'
$renamed = @()
foreach ($f in @("$env:SystemRoot\SoftwareDistribution", "$env:SystemRoot\System32\catroot2")) {
    if (Test-Path $f) {
        $new = "$f.aicd-$stamp.bak"
        try { Rename-Item -Path $f -NewName (Split-Path $new -Leaf) -ErrorAction Stop; $renamed += [pscustomobject]@{ from = $f; to = $new } } catch { }
    }
}
[void](Get-AicdNative 'bitsadmin.exe' @('/reset', '/allusers'))
foreach ($s in @('CryptSvc', 'BITS', 'wuauserv')) {
    $c = Get-CimInstance Win32_Service -Filter "Name='$s'"
    if ($c.StartMode -eq 'Disabled') { Set-Service -Name $s -StartupType Manual }
    Start-Service -Name $s -ErrorAction SilentlyContinue
}
@{ renamed = $renamed }
""", risk=RISK_MODERATE, admin=True, timeout=300, verify_checks=("update.search",), verify=_verify_reset,
           rollback_script=r"""
foreach ($s in @('wuauserv', 'BITS', 'CryptSvc')) { Stop-Service -Name $s -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
foreach ($r in @($B.renamed)) {
    if ((Test-Path $r.to) -and (Test-Path $r.from)) { Remove-Item -Path $r.from -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path $r.to) { Rename-Item -Path $r.to -NewName (Split-Path $r.from -Leaf) }
}
foreach ($s in @('CryptSvc', 'BITS', 'wuauserv')) { Start-Service -Name $s -ErrorAction SilentlyContinue }
@{ restored = $true }
"""),
]
