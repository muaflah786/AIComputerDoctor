"""Shared helpers, PowerShell fragments and generic repairs used by several modules."""
from __future__ import annotations

from typing import Any

from ..core.models import RISK_MODERATE, RISK_SAFE, Finding, Repair


def as_list(x: Any) -> list:
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]


def num(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


# Services the generic service repair is allowed to touch.
ALLOWED_SERVICES = {
    "NgcSvc": "Microsoft Passport (PIN)",
    "NgcCtnrSvc": "Microsoft Passport Container (PIN)",
    "VaultSvc": "Credential Manager",
    "LanmanServer": "File sharing (Server)",
    "fdPHost": "Function Discovery Provider Host",
    "FDResPub": "Function Discovery Resource Publication",
    "RasMan": "Remote Access Connection Manager (VPN)",
    "IKEEXT": "IKE and AuthIP (VPN)",
    "icssvc": "Windows Mobile Hotspot",
    "Audiosrv": "Windows Audio", "AudioEndpointBuilder": "Windows Audio Endpoint Builder",
    "Dhcp": "DHCP Client", "Dnscache": "DNS Client", "WlanSvc": "WLAN AutoConfig", "NlaSvc": "Network Location Awareness",
    "netprofm": "Network List Service", "bthserv": "Bluetooth Support Service", "BthAvctpSvc": "Bluetooth AVCTP Service",
    "wuauserv": "Windows Update", "BITS": "Background Intelligent Transfer Service", "CryptSvc": "Cryptographic Services",
    "TrustedInstaller": "Windows Modules Installer", "msiserver": "Windows Installer", "Spooler": "Print Spooler",
    "EventLog": "Windows Event Log", "Winmgmt": "Windows Management Instrumentation", "Schedule": "Task Scheduler",
    "WSearch": "Windows Search", "Themes": "Themes", "mpssvc": "Windows Defender Firewall", "BFE": "Base Filtering Engine",
    "SecurityHealthService": "Windows Security Service", "WinDefend": "Microsoft Defender Antivirus Service",
    "ShellHWDetection": "Shell Hardware Detection", "LanmanWorkstation": "Workstation", "ProfSvc": "User Profile Service",
    "SENS": "System Event Notification Service", "Power": "Power", "PlugPlay": "Plug and Play",
    "ClipSVC": "Client License Service", "AppXSvc": "AppX Deployment Service", "StorSvc": "Storage Service",
    "UsoSvc": "Update Orchestrator Service", "TabletInputService": "Touch Keyboard and Handwriting Panel Service",
    "hidserv": "Human Interface Device Service", "camsvc": "Capability Access Manager Service",
    "DeviceAssociationService": "Device Association Service", "RpcSs": "Remote Procedure Call (RPC)",
    "SysMain": "SysMain", "FontCache": "Windows Font Cache Service", "WpnService": "Windows Push Notifications System Service",
    "W32Time": "Windows Time", "FrameServer": "Windows Camera Frame Server", "iphlpsvc": "IP Helper", "WinHttpAutoProxySvc": "WinHTTP Web Proxy Auto-Discovery Service",
}


def services_script(names: list[str]) -> str:
    quoted = ",".join(f"'{n}'" for n in names)
    return f"""
$out = @()
foreach ($n in @({quoted})) {{
    $s = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if ($s) {{ $out += [pscustomobject]@{{ name = $s.Name; display = $s.DisplayName; state = [string]$s.State; start = [string]$s.StartMode; exit = $s.ExitCode }} }}
    else {{ $out += [pscustomobject]@{{ name = $n; display = $n; state = 'Missing'; start = 'Missing'; exit = 0 }} }}
}}
@{{ services = $out }}
"""


def analyze_services(data, ctx, category: str, symptoms: list[str], required: dict[str, str],
                     confidence: float = 0.9) -> list[Finding]:
    """required: service name -> expected start mode ('Auto' or 'Manual')."""
    findings = []
    for s in as_list((data or {}).get("services")):
        name = s.get("name")
        if name not in required:
            continue
        state, start = s.get("state"), s.get("start")
        if state == "Missing":
            continue
        friendly = ALLOWED_SERVICES.get(name, s.get("display") or name)
        if start == "Disabled":
            findings.append(Finding(
                id="service.disabled", category=category, severity="critical", confidence=confidence,
                title=f"The '{friendly}' service is disabled",
                detail=f"Windows needs the {friendly} service ({name}), but it has been set to Disabled.",
                repairs=["service.start"], params={"name": name, "startup": required[name]},
                evidence={"state": state, "start_mode": start}, symptoms=symptoms))
        elif required[name] == "Auto" and state != "Running" and start == "Manual":
            # Many Windows 11 builds ship these as Manual (trigger start): Windows starts them itself when
            # they are needed, so a stopped one is normal and not reported (found on a real PC).
            continue
        elif required[name] == "Auto" and state != "Running":
            findings.append(Finding(
                id="service.stopped", category=category, severity="critical", confidence=confidence,
                title=f"The '{friendly}' service is not running",
                detail=f"The {friendly} service ({name}) should run automatically but is currently {state}.",
                repairs=["service.start"], params={"name": name, "startup": required[name]},
                evidence={"state": state, "start_mode": start, "exit_code": s.get("exit")}, symptoms=symptoms))
    return findings


# ---- device problem helpers ------------------------------------------------

def device_problems_script(classes: list[str] | None = None, name_like: list[str] | None = None) -> str:
    """List Plug and Play devices that report a problem code (optionally filtered by class)."""
    cls = ",".join(f"'{c}'" for c in (classes or []))
    like = ",".join(f"'{n}'" for n in (name_like or []))
    return f"""
$classes = @({cls})
$likes = @({like})
$all = @(Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue)
$present = @()
$problems = @()
foreach ($d in $all) {{
    $match = ($classes.Count -eq 0)
    if (-not $match -and $classes -contains [string]$d.PNPClass) {{ $match = $true }}
    if (-not $match) {{ foreach ($l in $likes) {{ if ([string]$d.Name -like $l) {{ $match = $true }} }} }}
    if (-not $match) {{ continue }}
    $item = [pscustomobject]@{{ name = [string]$d.Name; id = [string]$d.PNPDeviceID; cls = [string]$d.PNPClass;
        code = [int]$d.ConfigManagerErrorCode; status = [string]$d.Status; present = [bool]$d.Present }}
    $present += $item
    if ($d.ConfigManagerErrorCode -ne 0 -and $d.ConfigManagerErrorCode -ne 45 -and $d.ConfigManagerErrorCode -ne 24) {{ $problems += $item }}
}}
@{{ devices = $present; problems = $problems; total = $present.Count }}
"""


def repairs_for_code(code: int) -> list[str]:
    if code == 22:
        return ["device.enable"]
    if code in (28, 1, 18, 3):
        return ["driver.windows_update", "device.rescan", "device.restart"]
    if code in (14, 21, 38, 47):
        return ["system.restart"]
    if code in (10, 31, 37, 39, 43, 19, 12, 29, 32, 41, 52, 48):
        return ["device.restart", "device.rescan", "driver.windows_update"]
    return ["device.restart", "device.rescan"]


def device_finding(dev: dict, category: str, symptoms: list[str], kb: dict, confidence: float = 0.75,
                   what: str = "device") -> Finding:
    code = int(dev.get("code") or 0)
    meaning = kb.get("device_error_codes", {}).get(str(code), "The device reports a problem.")
    hardware = code in (43,) and "USB" in (dev.get("id") or "").upper()
    sev = "warning" if code == 22 else "critical"
    return Finding(
        id="device.problem", category=category, severity=sev, confidence=confidence,
        title=f"{what.capitalize()} problem: {dev.get('name') or 'Unknown device'} (code {code})",
        detail=f"Device Manager reports error code {code} for '{dev.get('name')}'. {meaning}",
        repairs=repairs_for_code(code),
        params={"instance_id": dev.get("id"), "name": dev.get("name"), "code": code, "_key": dev.get("id")},
        evidence=dev, symptoms=symptoms,
        advice=("If the problem returns after a repair, try a different USB port or cable; code 43 often means the "
                "device itself or its connection is failing.") if hardware else "",
    )


# ---- generic repairs ---------------------------------------------------------

SERVICE_START = Repair(
    id="service.start", category="system", title="Start the Windows service",
    description="Sets the service back to its normal startup type (if it was disabled) and starts it.",
    risk=RISK_MODERATE, admin=True, timeout=90,
    validate=lambda p: p.get("name") in ALLOWED_SERVICES,
    backup_script="""
$s = Get-CimInstance Win32_Service -Filter "Name='$($P.name)'"
@{ start = [string]$s.StartMode; state = [string]$s.State }
""",
    script="""
$name = [string]$P.name
$svc = Get-Service -Name $name
$startup = 'Automatic'
if ([string]$P.startup -eq 'Manual') { $startup = 'Manual' }
$cim = Get-CimInstance Win32_Service -Filter "Name='$name'"
if ($cim.StartMode -eq 'Disabled') { Set-Service -Name $name -StartupType $startup }
if ($svc.Status -ne 'Running') {
    Start-Service -Name $name -ErrorAction Stop
} else {
    Restart-Service -Name $name -Force -ErrorAction Stop
}
$deadline = (Get-Date).AddSeconds(20)
do { Start-Sleep -Milliseconds 500; $svc = Get-Service -Name $name } while ($svc.Status -ne 'Running' -and (Get-Date) -lt $deadline)
@{ status = [string]$svc.Status }
""",
    rollback_script="""
$name = [string]$P.name
if ($B -and $B.start -eq 'Disabled') { Set-Service -Name $name -StartupType Disabled }
@{ restored = $true }
""",
)

SERVICE_RESTART = Repair(
    id="service.restart", category="system", title="Restart the Windows service",
    description="Stops and starts the service to clear a stuck state.",
    risk=RISK_MODERATE, admin=True, timeout=90,
    validate=lambda p: p.get("name") in ALLOWED_SERVICES,
    script="""
$name = [string]$P.name
Restart-Service -Name $name -Force -ErrorAction Stop
Start-Sleep -Seconds 2
@{ status = [string](Get-Service -Name $name).Status }
""",
)

DEVICE_ENABLE = Repair(
    id="device.enable", category="drivers", title="Enable the disabled device",
    description="Re-enables a device that has been disabled in Device Manager.",
    risk=RISK_MODERATE, admin=True, timeout=60,
    script="""
Enable-PnpDevice -InstanceId $P.instance_id -Confirm:$false -ErrorAction Stop
Start-Sleep -Seconds 3
$d = Get-PnpDevice -InstanceId $P.instance_id
@{ status = [string]$d.Status; problem = [string]$d.Problem }
""",
    rollback_script="""
Disable-PnpDevice -InstanceId $P.instance_id -Confirm:$false
@{ restored = $true }
""",
)

DEVICE_RESTART = Repair(
    id="device.restart", category="drivers", title="Restart the device",
    description="Restarts the device and reloads its driver (the device briefly disconnects).",
    risk=RISK_MODERATE, admin=True, timeout=90,
    script="""
$id = [string]$P.instance_id
$r = Get-AicdNative 'pnputil.exe' @('/restart-device', $id)
if ($r.code -ne 0) {
    Disable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction Stop
    Start-Sleep -Seconds 2
    Enable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction Stop
}
Start-Sleep -Seconds 4
$d = Get-PnpDevice -InstanceId $id
@{ status = [string]$d.Status; problem = [string]$d.Problem; pnputil = $r.output }
""",
)

DEVICE_RESCAN = Repair(
    id="device.rescan", category="drivers", title="Scan for hardware changes",
    description="Asks Windows to re-detect hardware and install drivers that are already on the computer.",
    risk=RISK_SAFE, admin=True, timeout=120,
    script="""
$r = Get-AicdNative 'pnputil.exe' @('/scan-devices')
Start-Sleep -Seconds 5
@{ code = $r.code; output = $r.output }
""",
)

DRIVER_WINDOWS_UPDATE = Repair(
    id="driver.windows_update", category="drivers", title="Install the driver from Windows Update",
    description="Searches Microsoft's Windows Update catalogue for a matching driver and installs it. Needs an internet connection.",
    risk=RISK_MODERATE, admin=True, timeout=1500, long_running=True,
    script="""
$session = New-Object -ComObject Microsoft.Update.Session
$session.ClientApplicationID = 'AI Computer Doctor'
$searcher = $session.CreateUpdateSearcher()
$searcher.Online = $true
$res = $searcher.Search("IsInstalled=0 and Type='Driver' and IsHidden=0")
$hwids = @()
if ($P.instance_id) {
    $prop = Get-PnpDeviceProperty -InstanceId $P.instance_id -KeyName 'DEVPKEY_Device_HardwareIds' -ErrorAction SilentlyContinue
    if ($prop -and $prop.Data) { $hwids = @($prop.Data | ForEach-Object { $_.ToUpper() }) }
}
$coll = New-Object -ComObject Microsoft.Update.UpdateColl
$names = @()
foreach ($u in $res.Updates) {
    $hw = ([string]$u.DriverHardwareID).ToUpper()
    if ($hwids.Count -eq 0 -or ($hwids -contains $hw) -or ($hwids | Where-Object { $_.StartsWith($hw) -or $hw.StartsWith($_) })) {
        if (-not $u.EulaAccepted) { $u.AcceptEula() }
        [void]$coll.Add($u); $names += $u.Title
    }
}
if ($coll.Count -eq 0) { return @{ found = 0; installed = 0; message = 'Windows Update has no newer driver for this device.' } }
$dl = $session.CreateUpdateDownloader(); $dl.Updates = $coll; [void]$dl.Download()
$inst = $session.CreateUpdateInstaller(); $inst.Updates = $coll
$r = $inst.Install()
@{ found = $coll.Count; result = [int]$r.ResultCode; reboot = [bool]$r.RebootRequired; titles = $names }
""",
)

RADIO_ON = Repair(
    id="radio.on", category="network", title="Turn the wireless radio on",
    description="Switches the Wi-Fi or Bluetooth radio back on (the same as the switch in Windows Settings).",
    risk=RISK_SAFE, admin=False, timeout=60,
    script=r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); [void]$task.Wait(15000); $task.Result }
[void][Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime]
[void][Windows.Devices.Radios.RadioAccessStatus, Windows.System.Devices, ContentType = WindowsRuntime]
[void][Windows.Devices.Radios.RadioState, Windows.System.Devices, ContentType = WindowsRuntime]
[void](Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]))
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$changed = @()
foreach ($r in $radios) {
    if ([string]$r.Kind -eq [string]$P.kind -and [string]$r.State -ne 'On') {
        $res = Await ($r.SetStateAsync([Windows.Devices.Radios.RadioState]::On)) ([Windows.Devices.Radios.RadioAccessStatus])
        $changed += [pscustomobject]@{ name = $r.Name; result = [string]$res }
    }
}
@{ changed = $changed }
""",
)

RADIOS_CHECK_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); [void]$task.Wait(15000); $task.Result }
[void][Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime]
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$out = @()
foreach ($r in $radios) { $out += [pscustomobject]@{ name = [string]$r.Name; kind = [string]$r.Kind; state = [string]$r.State } }
@{ radios = $out }
"""

SYSTEM_RESTART = Repair(
    id="system.restart", category="system", title="Restart the computer",
    description="Restarts Windows in 2 minutes so pending changes and driver installations can finish. Save your work first.",
    risk="disruptive", admin=False, reboot_required=True, timeout=30,
    script="""
$r = Get-AicdNative 'shutdown.exe' @('/r', '/t', '120', '/c', 'AI Computer Doctor: restarting to complete repairs. Save your work.')
@{ code = $r.code; output = $r.output; reboot = $true }
""",
)

GENERIC_REPAIRS = [SERVICE_START, SERVICE_RESTART, DEVICE_ENABLE, DEVICE_RESTART, DEVICE_RESCAN,
                   DRIVER_WINDOWS_UPDATE, RADIO_ON, SYSTEM_RESTART]

DRIVER_UPDATE_ALL = Repair(
    id="driver.update_all", category="drivers", title="Install all driver updates from Windows Update",
    description="Searches Windows Update for newer drivers for this computer's hardware and installs them. "
                "Needs an internet connection; a restart may be required.",
    risk=RISK_MODERATE, admin=True, timeout=2400, long_running=True,
    script=DRIVER_WINDOWS_UPDATE.script,
    verify=lambda r, p, o=None: _verify_driver_update(o),
)


def _verify_driver_update(o):
    from ..core.models import OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_REBOOT, OUTCOME_RESOLVED
    o = o or {}
    if not o.get("found"):
        return OUTCOME_PARTIAL, o.get("message") or "Windows Update has no newer drivers for this computer."
    result = int(o.get("result") or 0)
    titles = ", ".join((o.get("titles") or [])[:3])
    if result in (2, 3):
        if o.get("reboot"):
            return OUTCOME_REBOOT, f"Installed: {titles}. Restart to finish."
        return OUTCOME_RESOLVED, f"Installed: {titles}."
    return OUTCOME_FAILED, f"Driver installation failed (Windows Update result code {result})."


GENERIC_REPAIRS.append(DRIVER_UPDATE_ALL)
