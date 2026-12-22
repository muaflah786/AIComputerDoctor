"""Browser hijacks: forced homepage/search/extensions through policies, shortcuts that open an advert page,
and websites allowed to send notifications (the usual source of 'virus' pop-ups in the corner of the screen)."""
from __future__ import annotations

import re

from ..core.models import RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from .common import as_list

CATEGORY = "browser"
SYM = ("browser_hijacked", "popups", "virus_suspected")

# Values that adware sets through browser policies. Only these are ever touched; other policies stay.
HIJACK_VALUES = ("HomepageLocation", "HomepageIsNewTabPage", "NewTabPageLocation", "RestoreOnStartup",
                 "RestoreOnStartupURLs", "DefaultSearchProviderEnabled", "DefaultSearchProviderName",
                 "DefaultSearchProviderSearchURL", "DefaultSearchProviderNewTabURL", "DefaultSearchProviderKeyword",
                 "ExtensionInstallForcelist")

POLICIES_SCRIPT = r"""
$names = @('HomepageLocation', 'HomepageIsNewTabPage', 'NewTabPageLocation', 'RestoreOnStartup', 'RestoreOnStartupURLs', 'DefaultSearchProviderEnabled', 'DefaultSearchProviderName', 'DefaultSearchProviderSearchURL', 'DefaultSearchProviderNewTabURL', 'DefaultSearchProviderKeyword', 'ExtensionInstallForcelist')
$found = @()
foreach ($hive in @('HKLM', 'HKCU')) {
    foreach ($b in @(@('Chrome', 'SOFTWARE\Policies\Google\Chrome'), @('Edge', 'SOFTWARE\Policies\Microsoft\Edge'), @('Brave', 'SOFTWARE\Policies\BraveSoftware\Brave'))) {
        $path = $hive + ':\' + $b[1]
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $props = Get-ItemProperty -LiteralPath $path -ErrorAction SilentlyContinue
        foreach ($n in $names) {
            if ($null -ne $props -and $null -ne $props.$n) { $found += [pscustomobject]@{ hive = $hive; browser = $b[0]; key = $b[1]; name = $n; kind = 'value'; data = [string]$props.$n } }
            $sub = $path + '\' + $n
            if (Test-Path -LiteralPath $sub) {
                $sp = Get-Item -LiteralPath $sub
                foreach ($v in @($sp.GetValueNames())) { $found += [pscustomobject]@{ hive = $hive; browser = $b[0]; key = $b[1] + '\' + $n; name = $v; kind = 'list'; data = [string]$sp.GetValue($v) } }
            }
        }
    }
}
$cs = Get-CimInstance Win32_ComputerSystem
$mdm = @(Get-ChildItem -Path 'HKLM:\SOFTWARE\Microsoft\Enrollments' -ErrorAction SilentlyContinue | Where-Object { $e = Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue; $e.ProviderID -and $e.UPN -and $e.EnrollmentState -eq 1 }).Count
@{ policies = $found; domain = [bool]$cs.PartOfDomain; mdm = $mdm }
"""

SHORTCUTS_SCRIPT = r"""
$dirs = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('CommonDesktopDirectory'),
          ($env:APPDATA + '\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'),
          [Environment]::GetFolderPath('StartMenu'), [Environment]::GetFolderPath('CommonStartMenu'))
$shell = New-Object -ComObject WScript.Shell
$bad = @()
foreach ($d in $dirs) {
    if (-not $d -or -not (Test-Path -LiteralPath $d)) { continue }
    foreach ($f in @(Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse -Force -ErrorAction SilentlyContinue)) {
        try {
            $l = $shell.CreateShortcut($f.FullName)
            if ([string]$l.TargetPath -match '\\(chrome|msedge|firefox|brave|opera|launcher|iexplore)\.exe$' -and [string]$l.Arguments -match '(https?://|www\.)') {
                $bad += [pscustomobject]@{ path = $f.FullName; target = [string]$l.TargetPath; args = [string]$l.Arguments }
            }
        } catch { }
    }
}
$notify = @()
foreach ($b in @(@('Chrome', ($env:LOCALAPPDATA + '\Google\Chrome\User Data')), @('Edge', ($env:LOCALAPPDATA + '\Microsoft\Edge\User Data')), @('Brave', ($env:LOCALAPPDATA + '\BraveSoftware\Brave-Browser\User Data')))) {
    if (-not (Test-Path -LiteralPath $b[1])) { continue }
    foreach ($pref in @(Get-ChildItem -LiteralPath $b[1] -Filter Preferences -Recurse -Depth 1 -File -ErrorAction SilentlyContinue)) {
        try {
            $j = [IO.File]::ReadAllText($pref.FullName) | ConvertFrom-Json
            $ex = $j.profile.content_settings.exceptions.notifications
            if ($ex) { foreach ($p in $ex.PSObject.Properties) { if ([int]$p.Value.setting -eq 1) { $notify += [pscustomobject]@{ browser = $b[0]; profile = $pref.Directory.Name; site = ($p.Name -split ',')[0] } } } }
        } catch { }
    }
}
@{ shortcuts = $bad; notifications = $notify }
"""

# Sites people normally allow notifications from: not reported.
_TRUSTED = re.compile(r"(google|gmail|youtube|microsoft|outlook|office|live\.com|whatsapp|facebook|messenger|instagram|"
                      r"linkedin|twitter|x\.com|teams|slack|discord|telegram|zoom|github|amazon|netflix|spotify)\.", re.I)


def _analyze_policies(data, ctx):
    if not data:
        return []
    items = [p for p in as_list(data.get("policies")) if p.get("name") or p.get("kind") == "list"]
    if not items:
        return []
    managed = bool(data.get("domain")) or int(data.get("mdm") or 0) > 0
    browsers = sorted({p.get("browser") for p in items})
    shown = "; ".join(f"{p.get('browser')}: {p.get('key', '').rsplit(chr(92), 1)[-1] if p.get('kind') == 'list' else p.get('name')}"
                      f" = {str(p.get('data'))[:60]}" for p in items[:6])
    if managed:
        return [Finding(
            id="browser.managed_policies", category=CATEGORY, severity="info", confidence=0.4,
            title=f"{', '.join(browsers)} settings are controlled by your organisation",
            detail=f"This computer is managed (work or school), so browser policies are probably intended. {shown}",
            symptoms=list(SYM),
            advice="Ask your IT department before changing these.")]
    return [Finding(
        id="browser.hijack_policies", category=CATEGORY, severity="critical", confidence=0.85,
        title=f"{', '.join(browsers)} is forced to use a homepage, search engine or add-on",
        detail="On a home computer, these policies are almost always set by adware: they bring back an unwanted "
               f"start page or search engine every time you change it. Found: {shown}",
        repairs=["browser.remove_hijack_policies"], params={"items": items, "_key": "policies"},
        symptoms=list(SYM), evidence={"count": len(items)},
        advice="Afterwards, remove unknown extensions in the browser (Menu > Extensions) and run a virus scan.")]


def _analyze_shortcuts(data, ctx):
    if not data:
        return []
    out: list[Finding] = []
    bad = as_list(data.get("shortcuts"))
    if bad:
        out.append(Finding(
            id="browser.hijacked_shortcuts", category=CATEGORY, severity="critical", confidence=0.85,
            title=f"{len(bad)} browser shortcut(s) always open an extra web page",
            detail="Adware adds a web address to the browser's shortcut, so that page opens every time you start the "
                   "browser. Examples: " + "; ".join(f"{b.get('path', '').rsplit(chr(92), 1)[-1]} → {b.get('args', '')[:70]}"
                                                    for b in bad[:3]),
            repairs=["browser.clean_shortcuts"], params={"items": [b.get("path") for b in bad], "_key": "shortcuts"},
            symptoms=list(SYM)))
    sites = [n for n in as_list(data.get("notifications")) if not _TRUSTED.search(str(n.get("site", "")))]
    if sites and ctx.symptoms & set(SYM):
        names = sorted({str(s.get("site", "")).replace("https://", "").replace("http://", "").split(":")[0] for s in sites})
        out.append(Finding(
            id="browser.spam_notifications", category=CATEGORY, severity="warning", confidence=0.8,
            title=f"{len(names)} website(s) may show pop-up notifications on your screen",
            detail="Pop-ups in the corner of the screen that say 'virus found' or offer prizes usually come from websites "
                   "you once clicked 'Allow' on, not from a real virus. Allowed: " + ", ".join(names[:8])
                   + ("…" if len(names) > 8 else ""),
            symptoms=list(SYM), evidence={"sites": names[:30]},
            advice="In the browser open Settings > Privacy and security > Site settings > Notifications, and remove "
                   "the sites you do not know. Never 'Allow' notifications on pages that ask to 'click Allow to continue'."))
    return out


def _valid_items(p):
    items = as_list(p.get("items"))
    if not items:
        return False
    for it in items:
        if not isinstance(it, dict) or it.get("hive") not in ("HKLM", "HKCU"):
            return False
        key = str(it.get("key", ""))
        if not re.match(r"^SOFTWARE\\Policies\\(Google\\Chrome|Microsoft\\Edge|BraveSoftware\\Brave)(\\[A-Za-z]+)?$", key):
            return False
        last = key.rsplit("\\", 1)[-1]
        if it.get("kind") == "list" and last not in HIJACK_VALUES:
            return False
        if it.get("kind") == "value" and it.get("name") not in HIJACK_VALUES:
            return False
    return True


def _valid_shortcuts(p):
    items = as_list(p.get("items"))
    return bool(items) and all(isinstance(i, str) and i.lower().endswith(".lnk") and ":\\" in i for i in items)


CHECKS = [
    Check("browser.policies", "Browser homepage and search policies", CATEGORY, POLICIES_SCRIPT, _analyze_policies,
          symptoms=SYM),
    Check("browser.shortcuts", "Browser shortcuts and website notifications", CATEGORY, SHORTCUTS_SCRIPT,
          _analyze_shortcuts, timeout=60, symptoms=SYM),
]

REPAIRS = [
    Repair("browser.remove_hijack_policies", "Remove the forced homepage, search and add-on settings",
           "Deletes only the browser policy entries listed above (homepage, start pages, search engine and forced "
           "extensions). Everything removed is saved first and can be put back with Undo.", CATEGORY, r"""
$removed = 0
foreach ($it in @($P.items)) {
    $path = [string]$it.hive + ':\' + [string]$it.key
    Remove-ItemProperty -LiteralPath $path -Name ([string]$it.name) -ErrorAction Stop
    $removed++
}
@{ removed = $removed }
""", risk=RISK_MODERATE, timeout=60, validate=_valid_items, admin_if=lambda p: any(i.get("hive") == "HKLM" for i in as_list(p.get("items"))),
           backup_script=r"""
$saved = @()
foreach ($it in @($P.items)) {
    $path = [string]$it.hive + ':\' + [string]$it.key
    $k = Get-Item -LiteralPath $path -ErrorAction SilentlyContinue
    if ($k -and ($k.GetValueNames() -contains [string]$it.name)) {
        $saved += [pscustomobject]@{ hive = $it.hive; key = $it.key; name = $it.name; kind = [string]$k.GetValueKind([string]$it.name); data = $k.GetValue([string]$it.name) }
    }
}
@{ saved = $saved }
""", rollback_script=r"""
foreach ($s in @($B.saved)) {
    $path = [string]$s.hive + ':\' + [string]$s.key
    if (-not (Test-Path -LiteralPath $path)) { New-Item -Path $path -Force | Out-Null }
    $kind = [string]$s.kind
    if (-not $kind) { $kind = 'String' }
    New-ItemProperty -LiteralPath $path -Name ([string]$s.name) -Value $s.data -PropertyType $kind -Force | Out-Null
}
@{ restored = @($B.saved).Count }
""", verify_checks=("browser.policies",), success_hint="Close and reopen the browser, then set your homepage and search engine again."),
    Repair("browser.clean_shortcuts", "Clean the browser shortcuts",
           "Removes the added web address from the browser shortcuts, so the browser opens normally. The original "
           "shortcut settings are saved for Undo.", CATEGORY, r"""
$shell = New-Object -ComObject WScript.Shell
$fixed = 0
foreach ($p in @($P.items)) {
    $l = $shell.CreateShortcut([string]$p)
    $clean = ([string]$l.Arguments -replace '(?i)"?(https?://|www\.)[^"\s]*"?', '').Trim()
    $l.Arguments = $clean
    $l.Save()
    $fixed++
}
@{ fixed = $fixed }
""", risk=RISK_SAFE, timeout=60, validate=_valid_shortcuts, admin_if=lambda p: any("\\ProgramData\\" in i or "\\Public\\" in i for i in as_list(p.get("items"))),
           backup_script=r"""
$shell = New-Object -ComObject WScript.Shell
$saved = @()
foreach ($p in @($P.items)) { $l = $shell.CreateShortcut([string]$p); $saved += [pscustomobject]@{ path = [string]$p; args = [string]$l.Arguments } }
@{ saved = $saved }
""", rollback_script=r"""
$shell = New-Object -ComObject WScript.Shell
foreach ($s in @($B.saved)) { if (Test-Path -LiteralPath $s.path) { $l = $shell.CreateShortcut([string]$s.path); $l.Arguments = [string]$s.args; $l.Save() } }
@{ restored = @($B.saved).Count }
""", verify_checks=("browser.shortcuts",)),
]
