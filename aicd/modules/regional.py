"""Clock and time zone, keyboard layout ("typing the wrong letters") and Windows Search."""
from __future__ import annotations

from ..core.models import OUTCOME_FAILED, OUTCOME_RESOLVED, RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from .common import analyze_services, as_list, num, services_script

CATEGORY = "regional"
TIME_SYM = ("wrong_time",)
KEY_SYM = ("keyboard_wrong_letters",)
SEARCH_SYM = ("search_not_working",)

# The skew is measured against the Date header of Microsoft's connectivity test site, which Windows itself
# contacts to decide whether you are online. Offline, the check still reports the clock settings.
TIME_SCRIPT = r"""
$tz = Get-TimeZone
$auto_tz = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\tzautoupdate' -Name Start -ErrorAction SilentlyContinue).Start
$type = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters' -Name Type -ErrorAction SilentlyContinue).Type
$svc = Get-CimInstance Win32_Service -Filter "Name='W32Time'" -ErrorAction SilentlyContinue
$skew = $null
$source = $null
try {
    $req = [Net.HttpWebRequest]::Create('http://www.msftconnecttest.com/connecttest.txt')
    $req.Method = 'HEAD'; $req.Timeout = 5000; $req.AllowAutoRedirect = $false
    $resp = $req.GetResponse()
    $date = $resp.Headers['Date']
    $resp.Close()
    if ($date) {
        $server = [DateTime]::Parse($date, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AdjustToUniversal)
        $skew = [int]([DateTime]::UtcNow - $server).TotalSeconds
        $source = 'www.msftconnecttest.com'
    }
} catch { }
@{ tz = [string]$tz.Id; tz_name = [string]$tz.DisplayName; auto_tz = $auto_tz; sync_type = [string]$type;
   w32time = $(if ($svc) { [string]$svc.State } else { 'Missing' }); w32time_start = $(if ($svc) { [string]$svc.StartMode } else { 'Missing' });
   skew = $skew; source = $source; now = (Get-Date).ToString('yyyy-MM-dd HH:mm') }
"""

KEYBOARD_SCRIPT = r"""
$langs = @()
foreach ($l in @(Get-WinUserLanguageList)) { $langs += [pscustomobject]@{ tag = [string]$l.LanguageTag; name = [string]$l.LocalizedName; tips = @($l.InputMethodTips) } }
$override = [string](Get-WinDefaultInputMethodOverride).InputMethodTip
$toggle = Get-ItemProperty -Path 'HKCU:\Keyboard Layout\Toggle' -ErrorAction SilentlyContinue
$filter = (Get-ItemProperty -Path 'HKCU:\Control Panel\Accessibility\Keyboard Response' -Name Flags -ErrorAction SilentlyContinue).Flags
@{ languages = $langs; override = $override; lang_hotkey = [string]$toggle.'Language Hotkey'; layout_hotkey = [string]$toggle.'Layout Hotkey'; hotkey = [string]$toggle.Hotkey }
"""

SEARCH_SCRIPT = r"""
$setup = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows Search' -Name SetupCompletedSuccessfully -ErrorAction SilentlyContinue).SetupCompletedSuccessfully
$hosts = @(Get-Process -Name SearchHost, SearchApp -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ pid = $_.Id; responding = [bool]$_.Responding } })
$mode = (Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Search' -Name SearchboxTaskbarMode -ErrorAction SilentlyContinue).SearchboxTaskbarMode
$db = Join-Path $env:ProgramData 'Microsoft\Search\Data\Applications\Windows'
$size = 0
try { $size = [double](Get-ChildItem -LiteralPath $db -Recurse -Force -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } catch { }
$errors = 0
try { $errors = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Microsoft-Windows-Search'; Level = 1, 2; StartTime = (Get-Date).AddDays(-7) } -MaxEvents 50 -ErrorAction Stop).Count } catch { }
@{ setup_ok = $setup; hosts = $hosts; taskbar_mode = $mode; index_bytes = $size; errors_7d = $errors }
"""


def _analyze_time(data, ctx):
    if not data:
        return []
    out: list[Finding] = []
    skew = data.get("skew")
    asked = bool(ctx.symptoms & set(TIME_SYM))
    if skew is not None and abs(num(skew)) > 120:
        mins = abs(num(skew)) / 60
        human = f"{mins / 60:.1f} hours" if mins >= 90 else f"{mins:.0f} minutes"
        out.append(Finding(
            id="time.wrong", category=CATEGORY, severity="critical" if abs(num(skew)) > 600 else "warning", confidence=0.95,
            title=f"The computer clock is {human} {'fast' if num(skew) > 0 else 'slow'}",
            detail="A wrong clock breaks secure websites ('your clock is ahead/behind' errors), sign-ins and Windows Update.",
            repairs=["time.sync_now"], params={"_key": "clock"}, evidence={"skew_seconds": skew, "source": data.get("source")},
            symptoms=list(TIME_SYM) + ["no_internet", "update_failed"],
            advice="If the clock is wrong again after every start-up, the small battery on the motherboard (CMOS, CR2032) "
                   "is probably flat and should be replaced."))
    elif skew is None and asked and data.get("sync_type") == "NoSync":
        out.append(Finding(
            id="time.sync_off", category=CATEGORY, severity="warning", confidence=0.8,
            title="Automatic time setting is switched off",
            detail="Windows is not keeping the clock right by itself.",
            repairs=["time.sync_now"], params={"_key": "clock"}, symptoms=list(TIME_SYM)))
    if asked and str(data.get("auto_tz")) == "4" and not out:
        out.append(Finding(
            id="time.check_zone", category=CATEGORY, severity="info", confidence=0.6,
            title=f"The time zone is set by hand to {data.get('tz_name')}",
            detail="If the minutes are right but the hour is wrong, the time zone is the cause, not the clock.",
            symptoms=list(TIME_SYM),
            advice="Open Settings > Time & language > Date & time and choose your time zone (or turn on "
                   "'Set time zone automatically')."))
    return out


def _verify_time(results, params, output):
    data = results.get("time.clock") or {}
    skew = data.get("skew")
    if skew is None:
        return OUTCOME_RESOLVED, "Automatic time is on and a sync was requested; the clock could not be compared online right now."
    if abs(num(skew)) <= 60:
        return OUTCOME_RESOLVED, f"The clock is now correct (within {abs(int(num(skew)))} seconds)."
    return OUTCOME_FAILED, f"The clock is still {abs(int(num(skew)))} seconds off."


def _layouts(data):
    tips = []
    for lang in as_list((data or {}).get("languages")):
        for t in as_list(lang.get("tips")):
            tips.append({"tip": t, "lang": lang.get("name") or lang.get("tag")})
    return tips


def _analyze_keyboard(data, ctx):
    if not data or not (ctx.symptoms & set(KEY_SYM)):
        return []
    tips = _layouts(data)
    out: list[Finding] = []
    if len(tips) > 1:
        choices = [{"value": t["tip"], "label": f"{t['lang']}  ({t['tip']})"} for t in tips]
        out.append(Finding(
            id="keyboard.many_layouts", category=CATEGORY, severity="critical", confidence=0.85,
            title=f"{len(tips)} keyboard layouts are installed, so the keyboard can switch by accident",
            detail="Pressing Alt+Shift, Ctrl+Shift or Windows+Space switches the layout; then keys type different "
                   "letters or symbols (for example @ and \" swapped, or Y and Z swapped).",
            repairs=["keyboard.fix_layout"], params={"_choices": {"tip": choices}, "_key": "layout"},
            evidence={"layouts": [t["tip"] for t in tips]}, symptoms=list(KEY_SYM)))
    else:
        out.append(Finding(
            id="keyboard.one_layout", category=CATEGORY, severity="info", confidence=0.5,
            title="Only one keyboard layout is installed",
            detail="An accidental layout switch is not the cause. If one key types the wrong thing, the keyboard may be "
                   "a different model (for example a UK keyboard used with a US layout).",
            symptoms=list(KEY_SYM),
            advice="Compare the symbol printed on the key with what appears. If many keys are wrong, add the layout that "
                   "matches your keyboard in Settings > Time & language > Language & region."))
    return out


def _analyze_search_service(data, ctx):
    return analyze_services(data, ctx, CATEGORY, list(SEARCH_SYM), {"WSearch": "Auto"}, confidence=0.9)


def _analyze_search(data, ctx):
    if not data:
        return []
    out: list[Finding] = []
    asked = bool(ctx.symptoms & set(SEARCH_SYM))
    hung = [h for h in as_list(data.get("hosts")) if not h.get("responding")]
    if hung:
        out.append(Finding(
            id="search.host_hung", category=CATEGORY, severity="critical", confidence=0.85,
            title="The Windows search window is not responding",
            detail="The search program (SearchHost) is frozen, so typing in the Start menu shows nothing.",
            repairs=["search.restart_host"], symptoms=list(SEARCH_SYM)))
    if asked and str(data.get("setup_ok")) == "0":
        out.append(Finding(
            id="search.index_pending", category=CATEGORY, severity="info", confidence=0.6,
            title="The search index is being rebuilt",
            detail="Search results stay incomplete until Windows has finished re-reading your files (can take hours).",
            symptoms=list(SEARCH_SYM), advice="Leave the computer on and plugged in for a while."))
    elif asked and (int(num(data.get("errors_7d"))) >= 3 or not hung):
        out.append(Finding(
            id="search.index_broken", category=CATEGORY, severity="warning" if int(num(data.get("errors_7d"))) >= 3 else "info",
            confidence=0.75 if int(num(data.get("errors_7d"))) >= 3 else 0.5,
            title="The search index may be damaged" if int(num(data.get("errors_7d"))) >= 3 else "The search index can be rebuilt",
            detail=(f"Windows Search logged {int(num(data.get('errors_7d')))} errors this week. " if int(num(data.get("errors_7d"))) else "")
                   + "Rebuilding the index makes Windows read all your files again so they can be found. Your files are not changed.",
            repairs=["search.rebuild_index"], symptoms=list(SEARCH_SYM)))
    if asked and str(data.get("taskbar_mode")) == "0":
        out.append(Finding(
            id="search.box_hidden", category=CATEGORY, severity="info", confidence=0.5,
            title="The search box is hidden from the taskbar",
            detail="You can still search by pressing the Windows key and typing.",
            repairs=["search.show_box"], symptoms=list(SEARCH_SYM)))
    return out


CHECKS = [
    Check("time.clock", "Clock, time zone and time sync", CATEGORY, TIME_SCRIPT, _analyze_time, timeout=30, symptoms=TIME_SYM),
    Check("keyboard.layouts", "Keyboard layouts and languages", CATEGORY, KEYBOARD_SCRIPT, _analyze_keyboard, quick=False,
          symptoms=KEY_SYM),
    Check("search.service", "Windows Search service", CATEGORY, services_script(["WSearch"]), _analyze_search_service,
          symptoms=SEARCH_SYM),
    Check("search.state", "Windows Search index and search window", CATEGORY, SEARCH_SCRIPT, _analyze_search, timeout=60,
          symptoms=SEARCH_SYM),
]

REPAIRS = [
    Repair("time.sync_now", "Set the clock automatically and sync it now",
           "Turns on automatic time, starts the Windows Time service and asks it to correct the clock now.", CATEGORY, r"""
$key = 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters'
if ([string](Get-ItemProperty -Path $key -Name Type -ErrorAction SilentlyContinue).Type -eq 'NoSync') { Set-ItemProperty -Path $key -Name Type -Value 'NTP' }
$svc = Get-CimInstance Win32_Service -Filter "Name='W32Time'"
if ($svc.StartMode -eq 'Disabled') { Set-Service -Name W32Time -StartupType Manual }
if ((Get-Service W32Time).Status -ne 'Running') { Start-Service W32Time -ErrorAction Stop; Start-Sleep -Seconds 2 }
$cfg = Get-AicdNative 'w32tm.exe' @('/config', '/update')
$r = Get-AicdNative 'w32tm.exe' @('/resync', '/force')
if ($r.code -ne 0) { Start-Sleep -Seconds 3; $r = Get-AicdNative 'w32tm.exe' @('/resync', '/rediscover') }
Start-Sleep -Seconds 3
@{ code = $r.code; output = $r.output }
""", risk=RISK_SAFE, admin=True, timeout=90, verify_checks=("time.clock",), verify=_verify_time,
           backup_script=r"""
@{ type = [string](Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters' -Name Type -ErrorAction SilentlyContinue).Type }
""", rollback_script=r"""
if ($B.type) { Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters' -Name Type -Value $B.type }
@{ restored = $true }
"""),
    Repair("keyboard.fix_layout", "Keep the keyboard on the right layout",
           "Makes the layout you choose the default and turns off the Alt+Shift / Ctrl+Shift shortcuts that switch "
           "layouts by accident. Other layouts stay installed (Windows+Space still switches on purpose).", CATEGORY, r"""
Set-WinDefaultInputMethodOverride -InputTip ([string]$P.tip)
$key = 'HKCU:\Keyboard Layout\Toggle'
if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
Set-ItemProperty -Path $key -Name 'Language Hotkey' -Value '3' -Type String
Set-ItemProperty -Path $key -Name 'Layout Hotkey' -Value '3' -Type String
Set-ItemProperty -Path $key -Name 'Hotkey' -Value '3' -Type String
@{ override = [string](Get-WinDefaultInputMethodOverride).InputMethodTip }
""", risk=RISK_SAFE, timeout=60, validate=lambda p: isinstance(p.get("tip"), str) and len(p["tip"]) < 80 and "'" not in p["tip"],
           choice={"param": "tip", "prompt": "Which keyboard layout matches your keyboard?", "multiple": False},
           backup_script=KEYBOARD_SCRIPT, rollback_script=r"""
$key = 'HKCU:\Keyboard Layout\Toggle'
foreach ($pair in @(@('Language Hotkey', $B.lang_hotkey), @('Layout Hotkey', $B.layout_hotkey), @('Hotkey', $B.hotkey))) {
    if ($pair[1]) { Set-ItemProperty -Path $key -Name $pair[0] -Value ([string]$pair[1]) -Type String }
    else { Remove-ItemProperty -Path $key -Name $pair[0] -ErrorAction SilentlyContinue }
}
if ($B.override) { Set-WinDefaultInputMethodOverride -InputTip ([string]$B.override) }
else { Set-WinDefaultInputMethodOverride }
@{ restored = $true }
""", verify=lambda results, params, output: (OUTCOME_RESOLVED, "The chosen layout is now the default and the accidental "
                                              "switch shortcuts are off. Type a few keys to check.")
           if (output or {}).get("override") == params.get("tip") else (OUTCOME_FAILED, "Windows did not accept the layout."),
           success_hint="Sign out and in again if a program still uses the old layout."),
    Repair("search.restart_host", "Restart the Windows search window",
           "Closes the frozen search program; Windows starts it again by itself.", CATEGORY, r"""
Get-Process -Name SearchHost, SearchApp -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 4
@{ running = @(Get-Process -Name SearchHost, SearchApp -ErrorAction SilentlyContinue).Count }
""", risk=RISK_SAFE, timeout=60, verify_checks=("search.state",)),
    Repair("search.rebuild_index", "Rebuild the search index",
           "Resets the Windows Search index so all files are read again. Your files are not touched; for a few hours "
           "search results are incomplete and the computer is a little busier.", CATEGORY, r"""
Stop-Service -Name WSearch -Force -ErrorAction Stop
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows Search' -Name SetupCompletedSuccessfully -Value 0 -Type DWord
Start-Service -Name WSearch -ErrorAction Stop
Start-Sleep -Seconds 5
@{ status = [string](Get-Service WSearch).Status }
""", risk=RISK_MODERATE, admin=True, timeout=120, verify_checks=("search.service",),
           verify=lambda results, params, output: (OUTCOME_RESOLVED, "Windows Search is rebuilding its index; results "
                                                   "will be complete once it finishes (usually within a few hours).")
           if (output or {}).get("status") == "Running" else (OUTCOME_FAILED, "The search service did not start again."),
           success_hint="Leave the computer on for a while so indexing can finish."),
    Repair("search.show_box", "Show the search box on the taskbar",
           "Puts the search box back on the taskbar.", CATEGORY, r"""
Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Search' -Name SearchboxTaskbarMode -Value 2 -Type DWord
@{ done = $true }
""", risk=RISK_SAFE, timeout=30, rollback_script=r"""
Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Search' -Name SearchboxTaskbarMode -Value 0 -Type DWord
@{ restored = $true }
"""),
]
