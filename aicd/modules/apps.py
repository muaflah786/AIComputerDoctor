"""Applications: crashes, hangs, missing runtimes, installer problems and Microsoft Store apps."""
from __future__ import annotations

import re

from ..core.models import (OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_RESOLVED, RISK_MODERATE, RISK_SAFE, Check, Finding, Repair)
from .common import analyze_services, as_list, num, services_script

CATEGORY = "apps"
SYM = ("app_wont_open", "app_crash", "app_not_responding", "install_failed", "missing_dll", "store_problem")

CRASHES_SCRIPT = r"""
$ev = @()
try { $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Id = 1000, 1002; StartTime = (Get-Date).AddDays(-14) } -MaxEvents 400 -ErrorAction Stop) } catch { }
$rows = @()
foreach ($e in $ev) {
    $p = $e.Properties
    if ($e.Id -eq 1000 -and $p.Count -ge 11) {
        $rows += [pscustomobject]@{ kind = 'crash'; app = [string]$p[0].Value; module = [string]$p[3].Value; code = [string]$p[6].Value; path = [string]$p[10].Value; time = $e.TimeCreated.ToString('o') }
    } elseif ($e.Id -eq 1002 -and $p.Count -ge 1) {
        $path = ''; if ($p.Count -ge 6) { $path = [string]$p[5].Value }
        $rows += [pscustomobject]@{ kind = 'hang'; app = [string]$p[0].Value; module = ''; code = ''; path = $path; time = $e.TimeCreated.ToString('o') }
    }
}
$sxs = 0
try { $sxs = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'SideBySide'; Level = 2; StartTime = (Get-Date).AddDays(-14) } -MaxEvents 100 -ErrorAction Stop).Count } catch { }
$groups = @($rows | Group-Object app | Sort-Object Count -Descending | Select-Object -First 8 | ForEach-Object {
    $last = $_.Group | Sort-Object time -Descending | Select-Object -First 1
    $mods = @($_.Group | Where-Object { $_.module } | Group-Object module | Sort-Object Count -Descending | Select-Object -First 2 | ForEach-Object { $_.Name })
    [pscustomobject]@{ app = $_.Name; count = $_.Count; crashes = @($_.Group | Where-Object { $_.kind -eq 'crash' }).Count;
        hangs = @($_.Group | Where-Object { $_.kind -eq 'hang' }).Count; modules = $mods; code = $last.code; path = $last.path; last = $last.time }
})
@{ apps = $groups; sidebyside_errors = $sxs }
"""

RUNTIMES_SCRIPT = r"""
$vc = @{}
foreach ($arch in @('x64', 'x86')) {
    $k = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\$arch" -ErrorAction SilentlyContinue
    if (-not $k) { $k = Get-ItemProperty -Path "HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\$arch" -ErrorAction SilentlyContinue }
    $vc[$arch] = [pscustomobject]@{ installed = [bool]($k -and $k.Installed -eq 1); version = [string]$k.Version }
}
$net = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full' -Name Release -ErrorAction SilentlyContinue).Release
$is64 = [Environment]::Is64BitOperatingSystem
@{ vc_x64 = $vc['x64']; vc_x86 = $vc['x86']; dotnet_release = $net; os64 = $is64 }
"""

INSTALLER_SCRIPT = r"""
$fails = @()
try {
    $fails = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'MsiInstaller'; Id = 11708, 1033, 11724; StartTime = (Get-Date).AddDays(-14) } -MaxEvents 100 -ErrorAction Stop |
        Where-Object { $_.Id -eq 11708 -or ($_.Id -eq 1033 -and [string]$_.Properties[3].Value -ne '0') } |
        ForEach-Object { [pscustomobject]@{ id = $_.Id; product = [string]$_.Properties[0].Value; time = $_.TimeCreated.ToString('o') } })
} catch { }
$store = $null
$pkg = Get-AppxPackage -Name Microsoft.WindowsStore -ErrorAction SilentlyContinue
if ($pkg) { $store = [pscustomobject]@{ status = [string]$pkg.Status; version = [string]$pkg.Version } }
@{ msi_failures = $fails; store = $store }
"""


def _analyze_crashes(data, ctx):
    if not data:
        return []
    out = []
    text = (ctx.text or "").lower()
    for g in as_list(data.get("apps")):
        count = int(num(g.get("count")))
        app = g.get("app") or "?"
        base = re.sub(r"\.exe$", "", app.lower())
        mentioned = base and len(base) >= 3 and base in text
        if count < 2 and not mentioned:
            continue
        if base in ("explorer", "startmenuexperiencehost", "shellexperiencehost", "searchhost"):
            continue  # handled by the system module
        path = g.get("path") or ""
        uwp = "\\windowsapps\\" in path.lower()
        mods = [m for m in as_list(g.get("modules")) if m]
        module_hint = ""
        repairs: list[str] = []
        params = {"app": app, "path": path, "_key": base}
        low_mods = [m.lower() for m in mods]
        if any(m.startswith(("vcruntime", "msvcp", "ucrtbase", "api-ms-win-crt")) for m in low_mods):
            module_hint = " The crash happens in the Visual C++ runtime, which is often damaged or outdated."
            repairs.append("apps.install_vcredist")
        elif any(m in ("clr.dll", "coreclr.dll", "kernelbase.dll") for m in low_mods) and g.get("code") in ("e0434352", "0xe0434352"):
            module_hint = " The crash is a .NET exception inside the program."
        elif any(m.startswith(("nvwgf", "atig", "amdxx", "igd", "d3d", "dxgi", "nvoglv", "atio")) for m in low_mods):
            module_hint = " The crash is inside the graphics driver."
            repairs.append("driver.update_all")
        elif any(m in ("ntdll.dll",) for m in low_mods):
            module_hint = " The crash is in a core Windows library, which can mean corrupted system files or a broken program installation."
            repairs.append("sys.sfc")
        if uwp:
            repairs.insert(0, "apps.reregister_store_app")
        crashes, hangs = int(num(g.get("crashes"))), int(num(g.get("hangs")))
        what = []
        if crashes:
            what.append(f"crashed {crashes} time(s)")
        if hangs:
            what.append(f"stopped responding {hangs} time(s)")
        out.append(Finding(
            id="apps.crashing", category=CATEGORY, severity="critical" if count >= 3 or mentioned else "warning",
            confidence=0.92 if mentioned else (0.75 if count >= 3 else 0.5),
            title=f"{app} {' and '.join(what)} in the last 2 weeks",
            detail=f"Windows recorded problems with {app}" + (f" (faulting module: {', '.join(mods)})" if mods else "") + "." + module_hint,
            repairs=repairs, params=params, evidence=g,
            symptoms=["app_crash", "app_not_responding", "app_wont_open"],
            advice="If it keeps crashing, update or reinstall the program (Settings > Apps > Installed apps > Modify/Repair)."))
    if int(num(data.get("sidebyside_errors"))) >= 1:
        out.append(Finding(
            id="apps.sidebyside", category=CATEGORY, severity="critical", confidence=0.85,
            title="A program could not start because a runtime library is missing",
            detail=f"Windows logged {int(num(data.get('sidebyside_errors')))} 'side-by-side configuration' error(s): a program needs a Visual C++ runtime that is missing or damaged.",
            repairs=["apps.install_vcredist"], params={"_key": "sxs"}, symptoms=["app_wont_open", "missing_dll"]))
    return out


def _analyze_runtimes(data, ctx):
    if not data:
        return []
    out = []
    missing = [a for a in ("x64", "x86") if not (data.get(f"vc_{a}") or {}).get("installed")]
    if a_missing := [a for a in missing if a == "x86" or data.get("os64")]:
        relevant = bool({"missing_dll", "app_wont_open", "app_crash"} & ctx.symptoms)
        out.append(Finding(
            id="apps.vcredist_missing", category=CATEGORY, severity="warning", confidence=0.85 if relevant else 0.4,
            title=f"The Microsoft Visual C++ runtime ({', '.join(a_missing)}) is not installed",
            detail="Most games and many programs need the Visual C++ 2015-2022 runtime. Without it they fail with "
                   "'VCRUNTIME140.dll / MSVCP140.dll was not found'.",
            repairs=["apps.install_vcredist"], params={"_key": "vc"}, evidence=data,
            symptoms=["missing_dll", "app_wont_open", "app_crash"]))
    release = int(num(data.get("dotnet_release")))
    if release and release < 528040 and ({"missing_dll", "app_wont_open"} & ctx.symptoms):
        out.append(Finding(
            id="apps.old_dotnet", category=CATEGORY, severity="info", confidence=0.35,
            title=".NET Framework is older than 4.8",
            detail="Some programs need .NET Framework 4.8, which Windows Update normally installs.",
            repairs=["update.reset_components"], params={"_key": "dotnet"}, symptoms=["missing_dll", "app_wont_open"],
            advice="Install the latest updates from Settings > Windows Update."))
    return out


def _analyze_installer(data, ctx):
    if not data:
        return []
    out = []
    fails = as_list(data.get("msi_failures"))
    if fails and "install_failed" in ctx.symptoms:
        names = sorted({f.get("product") for f in fails if f.get("product")})[:3]
        out.append(Finding(
            id="apps.msi_failures", category=CATEGORY, severity="warning", confidence=0.7,
            title=f"{len(fails)} program installation(s) failed recently",
            detail=f"Windows Installer reported failures for: {', '.join(names) or 'unknown products'}.",
            repairs=["service.restart", "storage.clean_temp"], params={"name": "msiserver", "_key": "msi"}, evidence={"failures": fails[:8]},
            symptoms=["install_failed"],
            advice="Run the installer again after the repair. Make sure you downloaded it for 64-bit Windows from the official website."))
    store = data.get("store")
    if store and store.get("status") not in (None, "", "Ok", "0") and ({"store_problem", "app_wont_open"} & ctx.symptoms):
        out.append(Finding(
            id="apps.store_broken", category=CATEGORY, severity="critical", confidence=0.85,
            title="The Microsoft Store app is damaged",
            detail=f"The Store package reports status '{store.get('status')}'.",
            repairs=["apps.reset_store"], params={"_key": "store"}, evidence=store, symptoms=["store_problem", "app_wont_open"]))
    elif store is None and "store_problem" in ctx.symptoms:
        out.append(Finding(
            id="apps.store_missing", category=CATEGORY, severity="critical", confidence=0.8,
            title="The Microsoft Store is not installed for your account",
            detail="The Microsoft Store package is missing.", repairs=["apps.reset_store"], params={"_key": "store"},
            symptoms=["store_problem"]))
    return out


def _analyze_installer_service(data, ctx):
    return analyze_services(data, ctx, CATEGORY, ["install_failed", "store_problem"],
                            {"msiserver": "Manual", "AppXSvc": "Manual", "ClipSVC": "Manual"}, confidence=0.9)


CHECKS = [
    Check("apps.crashes", "Application crashes and hangs", CATEGORY, CRASHES_SCRIPT, _analyze_crashes, timeout=60,
          symptoms=SYM + ("freezing",)),
    Check("apps.runtimes", "Visual C++ and .NET runtimes", CATEGORY, RUNTIMES_SCRIPT, _analyze_runtimes, symptoms=SYM),
    Check("apps.installer", "Installer and Microsoft Store", CATEGORY, INSTALLER_SCRIPT, _analyze_installer,
          symptoms=("install_failed", "store_problem", "app_wont_open")),
    Check("apps.services", "Installer services", CATEGORY, services_script(["msiserver", "AppXSvc", "ClipSVC"]),
          _analyze_installer_service, symptoms=("install_failed", "store_problem")),
]


def _verify_vc(results, params, output=None):
    data = results.get("apps.runtimes") or {}
    ok = (data.get("vc_x64") or {}).get("installed") or not data.get("os64")
    ok = ok and (data.get("vc_x86") or {}).get("installed")
    code = (output or {}).get("codes")
    if ok:
        return OUTCOME_RESOLVED, "The Visual C++ runtime is installed (confirmed)."
    return OUTCOME_FAILED, f"The Visual C++ runtime installation did not complete (installer exit codes: {code})."


REPAIRS = [
    Repair("apps.install_vcredist", "Install / repair the Visual C++ runtime",
           "Downloads the official Microsoft Visual C++ 2015-2022 runtime from Microsoft (aka.ms), checks its "
           "Microsoft digital signature and installs or repairs it. Needs an internet connection.", CATEGORY,
           r"""
$urls = @()
if ([Environment]::Is64BitOperatingSystem) { $urls += 'https://aka.ms/vs/17/release/vc_redist.x64.exe' }
$urls += 'https://aka.ms/vs/17/release/vc_redist.x86.exe'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$codes = @()
foreach ($u in $urls) {
    $file = Join-Path $env:TEMP ('aicd_' + (Split-Path $u -Leaf))
    Invoke-WebRequest -Uri $u -OutFile $file -UseBasicParsing -TimeoutSec 300
    $sig = Get-AuthenticodeSignature -FilePath $file
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') { Remove-Item $file -Force; throw 'The downloaded file is not signed by Microsoft; it was deleted and not run.' }
    $p = Start-Process -FilePath $file -ArgumentList '/install', '/quiet', '/norestart' -Wait -PassThru
    $codes += $p.ExitCode
    Remove-Item $file -Force -ErrorAction SilentlyContinue
}
@{ codes = $codes }
""", risk=RISK_MODERATE, admin=True, timeout=900, long_running=True, verify_checks=("apps.runtimes",), verify=_verify_vc),
    Repair("apps.reset_store", "Repair the Microsoft Store",
           "Re-registers the Microsoft Store app for your account and clears its cache (wsreset).", CATEGORY,
           r"""
$pkg = Get-AppxPackage -AllUsers -Name Microsoft.WindowsStore -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $pkg) { $pkg = Get-AppxPackage -Name Microsoft.WindowsStore -ErrorAction SilentlyContinue | Select-Object -First 1 }
if ($pkg) { Add-AppxPackage -DisableDevelopmentMode -Register (Join-Path $pkg.InstallLocation 'AppxManifest.xml') -ErrorAction Stop }
$p = Start-Process -FilePath "$env:SystemRoot\System32\wsreset.exe" -PassThru
if (-not $p.WaitForExit(60000)) { }
Get-Process -Name WinStore.App -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
@{ registered = [bool]$pkg }
""", risk=RISK_MODERATE, verify_checks=("apps.installer",)),
    Repair("apps.reregister_store_app", "Repair the app's installation",
           "Re-registers the Microsoft Store app for your account, which repairs a damaged app registration. Your app data is kept.",
           CATEGORY, r"""
$path = [string]$P.path
if ($path -notmatch '\\WindowsApps\\([^\\]+)\\') { throw 'This is not a Microsoft Store app.' }
$full = $Matches[1]
$pkg = Get-AppxPackage | Where-Object { $_.PackageFullName -eq $full -or $full.StartsWith($_.Name + '_') } | Select-Object -First 1
if (-not $pkg) { throw 'The app package was not found for this account.' }
Add-AppxPackage -DisableDevelopmentMode -Register (Join-Path $pkg.InstallLocation 'AppxManifest.xml') -ErrorAction Stop
@{ package = $pkg.Name; status = [string](Get-AppxPackage -Name $pkg.Name).Status }
""", risk=RISK_SAFE,
           verify=lambda r, p, o=None: (OUTCOME_PARTIAL, f"The app registration was repaired (status {o.get('status')}). "
                                        "Crashes can only be confirmed gone by using the app again.")
           if (o or {}).get("status") in ("Ok", "0") else (OUTCOME_FAILED, "The app registration could not be repaired.")),
]
