"""Security: Microsoft Defender, firewall, UAC, active threats, suspicious processes, startup entries and hosts file."""
from __future__ import annotations

from ..core.models import (OUTCOME_FAILED, OUTCOME_REBOOT, OUTCOME_RESOLVED, RISK_DISRUPTIVE, RISK_MODERATE,
                           RISK_SAFE, Check, Finding, Repair)
from .common import as_list, num

CATEGORY = "security"
SYM = ("virus_suspected", "defender_problem", "firewall_problem")

DEFENDER_SCRIPT = r"""
$av = @()
try { $av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop | ForEach-Object { [pscustomobject]@{ name = [string]$_.displayName; state = [int]$_.productState } }) } catch { }
$s = $null; $err = ''
try { $s = Get-MpComputerStatus -ErrorAction Stop } catch { $err = $_.Exception.Message }
$threats = @()
try {
    $threats = @(Get-MpThreatDetection -ErrorAction Stop | Where-Object { $_.ThreatStatusID -notin @(2, 3, 4, 6, 106) -and $_.InitialDetectionTime -gt (Get-Date).AddDays(-30) } |
        ForEach-Object { [pscustomobject]@{ id = [string]$_.ThreatID; resources = @($_.Resources | Select-Object -First 3); status = [int]$_.ThreatStatusID; time = $_.InitialDetectionTime.ToString('o') } })
} catch { }
if ($s) {
    @{ products = $av; available = $true; service = [bool]$s.AMServiceEnabled; antivirus = [bool]$s.AntivirusEnabled; realtime = [bool]$s.RealTimeProtectionEnabled;
       sig_age = [double]$s.AntivirusSignatureAge; quick_age = [double]$s.QuickScanAge; full_age = [double]$s.FullScanAge; tamper = [bool]$s.IsTamperProtected; mode = [string]$s.AMRunningMode; threats = $threats }
} else { @{ products = $av; available = $false; error = $err; threats = $threats } }
"""

FIREWALL_SCRIPT = r"""
$profiles = @(Get-NetFirewallProfile -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; enabled = [string]$_.Enabled } })
$fw = @()
try { $fw = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName FirewallProduct -ErrorAction Stop | ForEach-Object { [string]$_.displayName }) } catch { }
$lua = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' -Name EnableLUA -ErrorAction SilentlyContinue).EnableLUA
$hosts = @()
$hp = "$env:SystemRoot\System32\drivers\etc\hosts"
if (Test-Path $hp) {
    foreach ($line in (Get-Content -Path $hp -ErrorAction SilentlyContinue)) {
        $t = $line.Trim()
        if ($t -and -not $t.StartsWith('#') -and $t -notmatch '^(127\.0\.0\.1|::1|0\.0\.0\.0)\s+(localhost|localhost\.localdomain)\s*$') { $hosts += $t }
    }
}
@{ profiles = $profiles; third_party = $fw; uac = $lua; hosts = $hosts }
"""

PROCESSES_SCRIPT = r"""
$sysnames = @('svchost', 'lsass', 'csrss', 'winlogon', 'services', 'smss', 'wininit', 'explorer', 'dwm', 'taskhostw', 'spoolsv', 'conhost', 'rundll32', 'dllhost', 'ctfmon', 'sihost', 'runtimebroker')
$userdirs = @($env:TEMP, "$env:USERPROFILE\Downloads", "$env:PUBLIC", "$env:APPDATA", "$env:LOCALAPPDATA\Temp", "$env:ProgramData") | Where-Object { $_ }
$sus = @()
$seen = @{}
foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
    $path = [string]$p.ExecutablePath
    if (-not $path -or $seen.ContainsKey($path)) { continue }
    $seen[$path] = $true
    $name = [IO.Path]::GetFileNameWithoutExtension($path).ToLower()
    $reasons = @()
    if ($sysnames -contains $name -and $path -notmatch '^[A-Za-z]:\\Windows\\(System32|SysWOW64|explorer\.exe|WinSxS|SystemApps)') { $reasons += 'uses a Windows process name but runs from the wrong folder' }
    $inUser = $false; foreach ($d in $userdirs) { if ($path.StartsWith($d, [StringComparison]::OrdinalIgnoreCase)) { $inUser = $true } }
    if ($inUser -and $path -match '\\(Temp|Downloads|Public)\\') { $reasons += 'runs from a temporary or downloads folder' }
    if ($reasons.Count -gt 0 -or $inUser) {
        $sig = Get-AuthenticodeSignature -FilePath $path -ErrorAction SilentlyContinue
        $signed = ($sig -and $sig.Status -eq 'Valid')
        if (-not $signed -and $inUser -and $reasons.Count -eq 0 -and $path -match '\\AppData\\Roaming\\[^\\]+\.exe$') { $reasons += 'unsigned program running directly from AppData' }
        if ($reasons.Count -gt 0 -and -not ($signed -and $reasons[0] -eq 'runs from a temporary or downloads folder')) {
            $sus += [pscustomobject]@{ name = [string]$p.Name; pid = [int]$p.ProcessId; path = $path; signed = $signed; reasons = $reasons; cmd = ([string]$p.CommandLine).Substring(0, [Math]::Min(300, ([string]$p.CommandLine).Length)) }
        }
    }
}
$startup = @()
foreach ($k in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce')) {
    $item = Get-Item -Path $k -ErrorAction SilentlyContinue
    if (-not $item) { continue }
    foreach ($n in $item.GetValueNames()) {
        $v = [string]$item.GetValue($n)
        if ($v -match '(?i)(-enc(odedcommand)?\s|frombase64string|mshta\s|wscript.*\\(temp|appdata)|\\Temp\\.*\.(exe|vbs|js|bat|cmd|ps1)|iex\s*\(|downloadstring)') {
            $startup += [pscustomobject]@{ key = $k; name = $n; command = $v.Substring(0, [Math]::Min(300, $v.Length)) }
        }
    }
}
@{ suspicious = $sus; startup = $startup }
"""


def _analyze_defender(data, ctx):
    if not data:
        return []
    out = []
    third = [p for p in as_list(data.get("products")) if "defender" not in (p.get("name") or "").lower()]
    for t in as_list(data.get("threats")):
        out.append(Finding(
            id="security.active_threat", category=CATEGORY, severity="critical", confidence=0.95,
            title="Microsoft Defender detected a threat that has not been removed",
            detail=f"Detected {t.get('time', '')[:10]} in: {', '.join(as_list(t.get('resources'))[:2]) or 'unknown location'}.",
            repairs=["security.remove_threats", "security.full_scan", "security.offline_scan"], params={"_key": t.get("id")}, evidence=t,
            symptoms=["virus_suspected", "slow_pc", "high_cpu"]))
    if not data.get("available"):
        if not third:
            out.append(Finding(
                id="security.no_antivirus", category=CATEGORY, severity="critical", confidence=0.85,
                title="No working antivirus was found",
                detail=f"Microsoft Defender is not available ({data.get('error') or 'unknown reason'}) and no other antivirus is registered.",
                params={"_key": "noav"}, symptoms=list(SYM),
                advice="Open Windows Security and turn on Virus & threat protection. If it cannot be turned on, uninstall leftover third-party antivirus software and restart."))
        return out
    if third and data.get("mode") in ("Passive Mode", "SxS Passive Mode", "EDR Block Mode"):
        return out  # another antivirus is protecting the PC; Defender being passive is normal
    if not data.get("realtime") and not third:
        out.append(Finding(
            id="security.realtime_off", category=CATEGORY, severity="critical", confidence=0.92,
            title="Real-time virus protection is turned off",
            detail="Microsoft Defender is not scanning files as they are opened, so malware can run unnoticed.",
            repairs=["security.enable_realtime"], params={"_key": "rtp"}, evidence=data, symptoms=list(SYM),
            advice=("Tamper Protection is on, so Windows may only allow you to change this: open Windows Security > "
                    "Virus & threat protection > Manage settings and switch Real-time protection on."
                    if data.get("tamper") else "")))
    if int(num(data.get("sig_age"))) > 7:
        out.append(Finding(
            id="security.signatures_old", category=CATEGORY, severity="warning", confidence=0.8,
            title=f"Virus definitions are {int(num(data.get('sig_age')))} days old",
            detail="Defender cannot recognise new threats without current definitions.",
            repairs=["security.update_signatures"], params={"_key": "sig"}, evidence=data, symptoms=list(SYM)))
    full_age = num(data.get("full_age"), 1e9)
    if "virus_suspected" in ctx.symptoms and full_age > 7:
        # The person suspects an infection: a quick scan only covers the usual hiding places, so check every file,
        # then fall back to the offline scan that removes malware which hides while Windows is running.
        out.append(Finding(
            id="security.scan_needed", category=CATEGORY, severity="warning", confidence=0.75,
            title="The whole computer has not been scanned for viruses recently",
            detail=("No full scan has ever been run." if full_age > 3650 else
                    f"The last full scan was {int(full_age)} day(s) ago.")
                   + (" No quick scan has ever been run." if num(data.get("quick_age"), 1e9) > 3650 else
                      f" The last quick scan was {int(num(data.get('quick_age')))} day(s) ago."),
            repairs=["security.full_scan", "security.offline_scan"], params={"_key": "scan"}, symptoms=["virus_suspected"]))
    return out


def _analyze_firewall(data, ctx):
    if not data:
        return []
    out = []
    off = [p.get("name") for p in as_list(data.get("profiles")) if str(p.get("enabled")) in ("False", "0", "false")]
    third = [f for f in as_list(data.get("third_party")) if "windows" not in f.lower()]
    if off and not third:
        out.append(Finding(
            id="security.firewall_off", category=CATEGORY, severity="critical", confidence=0.9,
            title=f"Windows Firewall is off ({', '.join(off)})",
            detail="The firewall blocks unwanted incoming connections; with it off, the computer is exposed on the network.",
            repairs=["security.enable_firewall"], params={"profiles": off, "_key": "fw"}, evidence=data,
            symptoms=["firewall_problem", "virus_suspected", "defender_problem"]))
    if str(data.get("uac")) == "0":
        out.append(Finding(
            id="security.uac_off", category=CATEGORY, severity="warning", confidence=0.7,
            title="User Account Control (UAC) is disabled",
            detail="Programs can make system changes without asking. This weakens protection against malware.",
            repairs=["security.enable_uac"], params={"_key": "uac"}, symptoms=["virus_suspected", "defender_problem"]))
    hosts = as_list(data.get("hosts"))
    hijack = [h for h in hosts if any(d in h.lower() for d in ("microsoft", "windowsupdate", "google", "bing", "facebook",
                                                                  "paypal", "bank", "defender", "avast", "kaspersky", "malwarebytes"))]
    if hijack:
        out.append(Finding(
            id="security.hosts_hijack", category=CATEGORY, severity="critical", confidence=0.8,
            title="The hosts file redirects well-known websites",
            detail=f"The Windows hosts file contains {len(hijack)} redirection(s) of important sites, e.g. '{hijack[0][:80]}'. Malware uses this to block security updates or fake websites.",
            repairs=["security.clean_hosts"], params={"_key": "hosts"}, evidence={"entries": hijack[:10]},
            symptoms=["virus_suspected", "no_internet", "update_failed", "dns_error"]))
    return out


def _analyze_processes(data, ctx):
    if not data:
        return []
    out = []
    for p in as_list(data.get("suspicious"))[:5]:
        reasons = "; ".join(as_list(p.get("reasons")))
        out.append(Finding(
            id="security.suspicious_process", category=CATEGORY, severity="critical" if "Windows process name" in reasons else "warning",
            confidence=0.75,
            title=f"Suspicious program running: {p.get('name')}",
            detail=f"{p.get('path')} — {reasons}" + ("" if p.get("signed") else " (no valid digital signature)."),
            repairs=["security.scan_file"], params={"path": p.get("path"), "_key": p.get("path")}, evidence=p,
            symptoms=["virus_suspected", "high_cpu", "slow_pc"],
            advice="Nothing is deleted automatically. If Defender finds nothing and you do not recognise the program, uninstall it from Settings > Apps."))
    for s in as_list(data.get("startup"))[:5]:
        out.append(Finding(
            id="security.suspicious_startup", category=CATEGORY, severity="critical", confidence=0.8,
            title=f"Suspicious startup entry: {s.get('name')}",
            detail=f"Runs at sign-in: {s.get('command')}. Obfuscated or temp-folder scripts at startup are typical of malware.",
            repairs=["security.full_scan", "security.offline_scan"], params={"_key": s.get("name")}, evidence=s,
            symptoms=["virus_suspected", "slow_startup"],
            advice="If Defender finds nothing and you do not recognise the entry, disable it in Task Manager > Startup apps."))
    return out


CHECKS = [
    Check("security.defender", "Microsoft Defender status", CATEGORY, DEFENDER_SCRIPT, _analyze_defender, symptoms=SYM),
    Check("security.firewall", "Firewall, UAC and hosts file", CATEGORY, FIREWALL_SCRIPT, _analyze_firewall,
          symptoms=SYM + ("no_internet",)),
    Check("security.processes", "Suspicious processes and startup entries", CATEGORY, PROCESSES_SCRIPT, _analyze_processes,
          timeout=120, symptoms=SYM + ("high_cpu", "slow_pc")),
]


def _verify_offline(results, params, output=None):
    if (output or {}).get("started"):
        return OUTCOME_REBOOT, ("The offline scan is starting: Windows restarts within a minute and scans for about "
                                "15 minutes before signing in again. Results: Windows Security > Protection history.")
    return OUTCOME_FAILED, "The offline scan could not be started."


def _verify_scan(results, params, output=None):
    o = output or {}
    found = int(num(o.get("found")))
    active = int(num(o.get("active"), found))
    if found and active:
        return OUTCOME_FAILED, (f"The scan found {found} threat(s) but {active} could not be removed while Windows "
                                "is running. The Microsoft Defender Offline scan can remove them.")
    if found:
        return OUTCOME_RESOLVED, f"The scan found {found} threat(s) and Microsoft Defender removed or quarantined all of them."
    if o.get("completed"):
        return OUTCOME_RESOLVED, "Microsoft Defender scanned the computer and found no threats."
    return OUTCOME_FAILED, "The scan did not complete."


SCAN_RESULT = r"""
$after = @()
$active = @()
try {
    $after = @(Get-MpThreatDetection -ErrorAction Stop | Where-Object { $_.InitialDetectionTime -gt $start })
    $active = @($after | Where-Object { $_.ThreatStatusID -notin @(2, 3, 4, 6, 106) })
} catch { }
@{ completed = $true; found = $after.Count; active = $active.Count }
"""

REPAIRS = [
    Repair("security.enable_realtime", "Turn on real-time protection",
           "Switches Microsoft Defender real-time protection back on.", CATEGORY,
           "Set-MpPreference -DisableRealtimeMonitoring $false -ErrorAction Stop\nStart-Sleep -Seconds 3\n"
           "@{ realtime = [bool](Get-MpComputerStatus).RealTimeProtectionEnabled }",
           risk=RISK_SAFE, admin=True, verify_checks=("security.defender",)),
    Repair("security.update_signatures", "Update virus definitions",
           "Downloads the latest Microsoft Defender definitions (needs an internet connection).", CATEGORY,
           "Update-MpSignature -ErrorAction Stop\n@{ age = [double](Get-MpComputerStatus).AntivirusSignatureAge }",
           risk=RISK_SAFE, admin=True, timeout=600, verify_checks=("security.defender",)),
    Repair("security.quick_scan", "Run a Microsoft Defender quick scan",
           "Scans the places malware usually hides. Takes about 5–15 minutes; you can keep working.", CATEGORY,
           "$start = Get-Date\nStart-MpScan -ScanType QuickScan -ErrorAction Stop\n" + SCAN_RESULT,
           risk=RISK_SAFE, admin=True, timeout=3600, long_running=True, verify=_verify_scan),
    Repair("security.full_scan", "Scan the whole computer for viruses",
           "Runs a Microsoft Defender full scan of every file and running program, and removes what it finds. "
           "Usually takes 1-3 hours; you can keep working.", CATEGORY,
           "$start = Get-Date\nStart-MpScan -ScanType FullScan -ErrorAction Stop\n"
           "try { Remove-MpThreat -ErrorAction SilentlyContinue } catch { }\n" + SCAN_RESULT,
           risk=RISK_SAFE, admin=True, timeout=6 * 3600, long_running=True, verify=_verify_scan),
    Repair("security.offline_scan", "Run Microsoft Defender Offline scan (restarts the PC)",
           "Restarts the computer into a special scanner that removes viruses and rootkits which hide while Windows "
           "is running. The PC restarts within a minute - save your work first. Takes about 15 minutes.", CATEGORY,
           "Start-MpWDOScan -ErrorAction Stop\n@{ started = $true; reboot = $true }",
           risk=RISK_DISRUPTIVE, admin=True, reboot_required=True, timeout=300, verify=_verify_offline),
    Repair("security.scan_file", "Scan the suspicious program with Defender",
           "Scans the program file with Microsoft Defender. Nothing is deleted unless Defender confirms it is malware.", CATEGORY,
           "$start = Get-Date\nStart-MpScan -ScanType CustomScan -ScanPath ([string]$P.path) -ErrorAction Stop\n" + SCAN_RESULT,
           risk=RISK_SAFE, admin=True, timeout=1800, long_running=True, verify=_verify_scan),
    Repair("security.remove_threats", "Remove detected threats",
           "Tells Microsoft Defender to take its recommended action (quarantine/remove) on all active threats.", CATEGORY,
           "Remove-MpThreat -ErrorAction Stop\nStart-Sleep -Seconds 5\n@{ done = $true }",
           risk=RISK_MODERATE, admin=True, timeout=900, verify_checks=("security.defender",)),
    Repair("security.enable_firewall", "Turn Windows Firewall on", "Enables the firewall for the affected network profiles.",
           CATEGORY,
           "$names = @($P.profiles | ForEach-Object { [string]$_ } | Where-Object { @('Domain','Private','Public') -contains $_ })\n"
           "if ($names.Count -eq 0) { $names = @('Domain','Private','Public') }\n"
           "Set-NetFirewallProfile -Profile $names -Enabled True -ErrorAction Stop\n@{ enabled = $names }",
           risk=RISK_SAFE, admin=True, verify_checks=("security.firewall",)),
    Repair("security.enable_uac", "Turn User Account Control back on",
           "Re-enables UAC so programs must ask before changing system settings. Requires a restart.", CATEGORY,
           "Set-ItemProperty -Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System' -Name EnableLUA -Value 1 -Type DWord\n@{ reboot = $true }",
           risk=RISK_DISRUPTIVE, admin=True, reboot_required=True, verify_checks=("security.firewall",),
           backup_script="@{ lua = (Get-ItemProperty -Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System' -Name EnableLUA -ErrorAction SilentlyContinue).EnableLUA }",
           rollback_script="Set-ItemProperty -Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System' -Name EnableLUA -Value ([int]$B.lua) -Type DWord\n@{ restored = $true }"),
    Repair("security.clean_hosts", "Remove malicious redirections from the hosts file",
           "Comments out the hosts file lines that redirect well-known websites. A copy of the original file is kept next to it.",
           CATEGORY, r"""
$hp = "$env:SystemRoot\System32\drivers\etc\hosts"
$backup = "$hp.aicd-" + (Get-Date -Format 'yyyyMMddHHmmss') + '.bak'
Copy-Item -Path $hp -Destination $backup -Force
$pattern = '(?i)(microsoft|windowsupdate|google|bing|facebook|paypal|bank|defender|avast|kaspersky|malwarebytes)'
$lines = Get-Content -Path $hp
$new = foreach ($l in $lines) { $t = $l.Trim(); if ($t -and -not $t.StartsWith('#') -and $t -match $pattern) { '# disabled by AI Computer Doctor: ' + $l } else { $l } }
Set-Content -Path $hp -Value $new -Encoding ASCII
[void](Get-AicdNative 'ipconfig.exe' @('/flushdns'))
@{ backup = $backup }
""", risk=RISK_MODERATE, admin=True, verify_checks=("security.firewall",),
           rollback_script=r"""
$hp = "$env:SystemRoot\System32\drivers\etc\hosts"
if ($B.backup -and (Test-Path $B.backup)) { Copy-Item -Path $B.backup -Destination $hp -Force }
@{ restored = $true }
"""),
]
