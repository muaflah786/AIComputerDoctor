"""Drivers and hardware detection: Device Manager errors, missing and outdated drivers."""
from __future__ import annotations

import re

from ..core.models import OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_REBOOT, OUTCOME_RESOLVED, RISK_DISRUPTIVE, Check, Finding, Repair
from .common import as_list, device_finding, device_problems_script, num

CATEGORY = "drivers"
SYM = ("driver_problem", "device_not_detected")

CLASS_SYMPTOMS = {
    "MEDIA": ["no_sound", "mic_not_working"], "AudioEndpoint": ["no_sound", "mic_not_working"],
    "Net": ["no_internet", "wifi_problem", "ethernet_problem"], "Bluetooth": ["bluetooth_problem"],
    "Display": ["graphics_driver", "display_flicker", "wrong_resolution", "black_screen", "multi_monitor"],
    "Monitor": ["multi_monitor", "wrong_resolution"], "Keyboard": ["keyboard_problem"], "Mouse": ["mouse_problem"],
    "HIDClass": ["keyboard_problem", "mouse_problem", "device_not_detected"], "USB": ["device_not_detected"],
    "Camera": ["device_not_detected"], "Image": ["device_not_detected"], "Printer": ["device_not_detected"],
    "DiskDrive": ["disk_errors", "device_not_detected"], "SCSIAdapter": ["disk_errors", "slow_pc"], "HDC": ["disk_errors"],
    "Battery": ["battery_drain"], "System": ["driver_problem"],
}

OLD_DRIVERS_SCRIPT = r"""
$limit = (Get-Date).AddYears(-6)
$out = @()
foreach ($d in @(Get-CimInstance Win32_PnPSignedDriver -ErrorAction SilentlyContinue)) {
    if (-not $d.DriverDate) { continue }
    if (@('DISPLAY','NET','MEDIA','BLUETOOTH','SCSIADAPTER','HDC') -notcontains ([string]$d.DeviceClass).ToUpper()) { continue }
    if ($d.DriverProviderName -match 'Microsoft') { continue }
    if ($d.DriverDate -lt $limit) {
        $out += [pscustomobject]@{ name = [string]$d.DeviceName; id = [string]$d.DeviceID; cls = [string]$d.DeviceClass;
            version = [string]$d.DriverVersion; date = $d.DriverDate.ToString('yyyy-MM-dd'); provider = [string]$d.DriverProviderName }
    }
}
@{ old = $out }
"""


def _analyze_problems(data, ctx):
    from ..nlp.classifier import load_kb
    kb = load_kb()
    out = []
    for d in as_list((data or {}).get("problems")):
        cls = d.get("cls") or ""
        syms = CLASS_SYMPTOMS.get(cls, []) + list(SYM)
        relevant = bool(set(syms) & ctx.symptoms)
        f = device_finding(d, CATEGORY, syms, kb, confidence=0.85 if relevant else 0.55, what=f"{cls or 'hardware'} device")
        if cls in ("MEDIA", "AudioEndpoint", "Net", "Bluetooth", "Display"):
            f.category = {"MEDIA": "audio", "AudioEndpoint": "audio", "Net": "network", "Bluetooth": "bluetooth",
                          "Display": "display"}[cls]
        out.append(f)
    return out


def _analyze_old(data, ctx):
    old = as_list((data or {}).get("old"))
    if not old:
        return []
    out = []
    for d in old[:6]:
        out.append(Finding(
            id="driver.outdated", category=CATEGORY, severity="info", confidence=0.35,
            title=f"Old driver: {d.get('name')} ({d.get('date')})",
            detail=f"The {d.get('cls')} driver for '{d.get('name')}' from {d.get('provider')} is version {d.get('version')} "
                   f"dated {d.get('date')}. Old drivers can cause crashes and compatibility problems on Windows 11.",
            repairs=["driver.windows_update"], params={"instance_id": d.get("id"), "_key": d.get("id")},
            evidence=d, symptoms=CLASS_SYMPTOMS.get(d.get("cls") or "", []) + ["driver_problem", "bsod"],
            advice="If Windows Update has nothing newer, check the computer or device manufacturer's support website."))
    return out


# ------------------------------------------------------------------ driver rollback
# Devices whose driver changed in the last 30 days, or that report a problem, with the older driver
# packages Windows still keeps for them (pnputil /enum-devices /drivers, Windows 10 2004 and later).
ROLLBACK_SCRIPT = r"""
$since = (Get-Date).AddDays(-30)
$ids = @{}
try {
    foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-UserPnp'; Id = 20001, 20003; StartTime = $since } -MaxEvents 200 -ErrorAction Stop)) {
        $x = ([xml]$e.ToXml()).Event.UserData.InstallDeviceID
        $i = [string]$x.DeviceInstanceID
        if ($i -and -not $ids.ContainsKey($i)) { $ids[$i] = $e.TimeCreated.ToString('o') }
    }
} catch { }
try {
    foreach ($d in @(Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0' -ErrorAction Stop)) {
        if (-not $ids.ContainsKey([string]$d.PNPDeviceID)) { $ids[[string]$d.PNPDeviceID] = '' }
    }
} catch { }
if ($P -and $P.instance_id) { $ids = @{ ([string]$P.instance_id) = '' } }
$pnputil = $(if ($env:SystemRoot) { $env:SystemRoot } else { 'C:\Windows' }) + '\System32\pnputil.exe'
$hasPnp = $false
try { $hasPnp = [bool](Test-Path $pnputil) } catch { }
$devices = @()
foreach ($id in @($ids.Keys | Select-Object -First 10)) {
  try {
    $cur = Get-CimInstance Win32_PnPSignedDriver -Filter ("DeviceID='" + ($id -replace '\\', '\\' -replace "'", "''") + "'") -ErrorAction SilentlyContinue | Select-Object -First 1
    $ent = Get-CimInstance Win32_PnPEntity -Filter ("PNPDeviceID='" + ($id -replace '\\', '\\' -replace "'", "''") + "'") -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cur -or -not $ent) { continue }
    $blocks = @(); $b = $null
    if ($hasPnp) {
        foreach ($line in @(& $pnputil /enum-devices /instanceid "$id" /drivers 2>$null)) {
            if ($line -match '^\s*([^:]+?)\s*:\s*(.*)$') {
                $k = $Matches[1].Trim(); $v = $Matches[2].Trim()
                if ($k -eq 'Driver Name') { if ($b) { $blocks += [pscustomobject]$b }; $b = [ordered]@{} }
                if ($b -ne $null) { $b[$k] = $v }
            }
        }
        if ($b) { $blocks += [pscustomobject]$b }
    }
    $devices += [pscustomobject]@{
        instance_id = $id; name = [string]$ent.Name; cls = [string]$ent.PNPClass; code = [int]$ent.ConfigManagerErrorCode;
        installed = $ids[$id]; hardware_ids = @($ent.HardwareID);
        inf = [string]$cur.InfName; version = [string]$cur.DriverVersion; provider = [string]$cur.DriverProviderName;
        date = $(if ($cur.DriverDate) { $cur.DriverDate.ToString('yyyy-MM-dd') } else { '' }); packages = $blocks }
  } catch { }
}
@{ devices = $devices; pnputil = $hasPnp }
"""


def _version_key(v) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:4])


def older_packages(dev: dict) -> list[dict]:
    """Driver packages in the driver store for this device that are older than the one in use, newest first."""
    current_inf = str(dev.get("inf") or "").lower()
    cur_v = _version_key(dev.get("version"))
    out = []
    for b in as_list(dev.get("packages")):
        inf = str(b.get("Driver Name") or "").strip()
        if not re.fullmatch(r"oem\d+\.inf", inf, re.I) or inf.lower() == current_inf:
            continue
        m = re.match(r"(\d{1,2}/\d{1,2}/\d{4})\s+(\S+)", str(b.get("Driver Version") or ""))
        if not m:
            continue
        date, version = m.group(1), m.group(2)
        if not cur_v or _version_key(version) >= cur_v:
            continue
        if not str(b.get("Signer Name") or "").strip():
            continue                     # only signed packages
        out.append({"inf": inf, "version": version, "date": date, "provider": str(b.get("Provider Name") or ""),
                    "original": str(b.get("Original Name") or "")})
    return sorted(out, key=lambda o: _version_key(o["version"]), reverse=True)


def _analyze_rollback(data, ctx):
    from datetime import datetime, timedelta
    out = []
    for dev in as_list((data or {}).get("devices")):
        older = older_packages(dev)
        if not older:
            continue
        cls = dev.get("cls") or ""
        syms = CLASS_SYMPTOMS.get(cls, []) + ["driver_problem", "bsod"]
        recent = False
        try:
            recent = bool(dev.get("installed")) and datetime.now().astimezone() - datetime.fromisoformat(
                str(dev["installed"])).astimezone() <= timedelta(days=30)
        except (TypeError, ValueError):
            pass
        code = int(num(dev.get("code")))
        relevant = bool(set(syms) & ctx.symptoms)
        if not (code or (recent and relevant)):
            continue
        prev = older[0]
        hw = [h for h in as_list(dev.get("hardware_ids")) if h]
        params = {"instance_id": dev.get("instance_id"), "hardware_id": hw[0] if hw else "", "inf": prev["inf"],
                  "version": prev["version"], "current_inf": dev.get("inf"), "current_version": dev.get("version"),
                  "_key": dev.get("instance_id")}
        if code:
            params["code"] = code
        why = (f"it reports problem code {code}" if code else "its driver was changed recently")
        out.append(Finding(
            id="driver.rollback_available", category=CATEGORY, severity="warning", confidence=0.7 if code else 0.5,
            title=f"{dev.get('name')}: the previous driver can be put back",
            detail=(f"'{dev.get('name')}' uses driver version {dev.get('version')} ({dev.get('provider')}, {dev.get('date')}), "
                    f"and {why}. Windows still has the earlier version {prev['version']} from {prev['date']} "
                    f"({prev['provider']}). Going back to it is like Device Manager's 'Roll Back Driver'."),
            repairs=["driver.rollback"], params=params, evidence={"device": dev.get("name"), "older": older[:3]},
            symptoms=syms,
            advice="If going back does not help, look for a newer driver from the device or computer maker."))
    return out


DRIVER_STATE = r"""
$id = [string]$P.instance_id
$f = ("DeviceID='" + ($id -replace '\\', '\\' -replace "'", "''") + "'")
$cur = Get-CimInstance Win32_PnPSignedDriver -Filter $f -ErrorAction Stop | Select-Object -First 1
if (-not $cur) { throw 'The device was not found.' }
"""

ROLLBACK_BACKUP = DRIVER_STATE + r"""
@{ instance_id = $id; inf = [string]$cur.InfName; version = [string]$cur.DriverVersion; provider = [string]$cur.DriverProviderName;
   date = $(if ($cur.DriverDate) { $cur.DriverDate.ToString('yyyy-MM-dd') } else { '' }); hardware_id = [string]$P.hardware_id }
"""

INSTALL_INF = r"""
function Install-Inf([string]$hwid, [string]$inf) {
    if ($inf -notmatch '^oem\d+\.inf$') { throw "Not a driver store package: $inf" }
    $path = Join-Path $env:SystemRoot ('INF\' + $inf)
    if (-not (Test-Path $path)) { throw "The driver package $inf is no longer on this computer." }
    if (-not ('AicdNewDev' -as [type])) {
        Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class AicdNewDev {
    [DllImport("newdev.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool UpdateDriverForPlugAndPlayDevicesW(IntPtr hwnd, string hardwareId, string infPath, uint flags, out bool reboot);
}
'@
    }
    $reboot = $false
    # INSTALLFLAG_FORCE (1): install this package even though Windows ranks the newer one higher
    if (-not [AicdNewDev]::UpdateDriverForPlugAndPlayDevicesW([IntPtr]::Zero, $hwid, $path, 1, [ref]$reboot)) {
        $err = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        throw ("Windows did not install the driver (error 0x{0:X8})." -f $err)
    }
    return $reboot
}
"""

ROLLBACK_RUN = INSTALL_INF + DRIVER_STATE.replace("$cur = ", "$before = ").replace("if (-not $cur)", "if (-not $before)") + r"""
if (-not $P.hardware_id) { throw 'The device has no hardware ID.' }
if ([string]$before.InfName -ne [string]$P.current_inf) { throw 'The driver changed since the check; nothing was done.' }
$reboot = Install-Inf ([string]$P.hardware_id) ([string]$P.inf)
Start-Sleep -Seconds 3
$after = Get-CimInstance Win32_PnPSignedDriver -Filter $f -ErrorAction SilentlyContinue | Select-Object -First 1
@{ reboot = [bool]$reboot; inf = [string]$after.InfName; version = [string]$after.DriverVersion }
"""

ROLLBACK_UNDO = INSTALL_INF + r"""
$reboot = Install-Inf ([string]$B.hardware_id) ([string]$B.inf)
@{ restored = $true; reboot = [bool]$reboot }
"""


def _valid_rollback(p: dict) -> bool:
    return (bool(re.fullmatch(r"oem\d+\.inf", str(p.get("inf") or ""), re.I))
            and bool(str(p.get("hardware_id") or "").strip()) and bool(p.get("instance_id"))
            and str(p.get("inf")).lower() != str(p.get("current_inf") or "").lower())


def _verify_rollback(results, params, output=None):
    """Read the device again (separate query): is the older driver in use, and is the device problem gone?"""
    devs = as_list((results.get("drv.rollback") or {}).get("devices"))
    dev = next((d for d in devs if str(d.get("instance_id")).lower() == str(params.get("instance_id")).lower()), None)
    o = output or {}
    if dev is None:
        if o.get("reboot"):
            return OUTCOME_REBOOT, (f"Driver {params.get('version')} was installed. Restart the computer to finish; "
                                    "afterwards check that the problem is gone.")
        return OUTCOME_FAILED, "The device could not be read again after the change."
    if _version_key(dev.get("version")) != _version_key(params.get("version")):
        if o.get("reboot"):
            return OUTCOME_REBOOT, (f"Driver {params.get('version')} is waiting for a restart (still {dev.get('version')} "
                                    "until then).")
        return OUTCOME_FAILED, (f"The device still uses driver {dev.get('version')}; the earlier version "
                                f"{params.get('version')} did not take effect.")
    if int(num(dev.get("code"))):
        return OUTCOME_PARTIAL, (f"The device now uses the earlier driver {dev.get('version')}, but it still reports "
                                 f"problem code {dev.get('code')}.")
    return OUTCOME_RESOLVED, f"The device now uses the earlier driver {dev.get('version')} and reports no problem."


CHECKS = [
    Check("drv.problems", "Device Manager errors", CATEGORY, device_problems_script(), _analyze_problems,
          timeout=60, symptoms=SYM + ("no_sound", "wifi_problem", "bluetooth_problem", "graphics_driver", "keyboard_problem",
                                      "mouse_problem", "bsod")),
    Check("drv.rollback", "Recently changed drivers that can be rolled back", CATEGORY, ROLLBACK_SCRIPT, _analyze_rollback,
          timeout=120, quick=False,
          symptoms=("driver_problem", "bsod", "graphics_driver", "no_sound", "wifi_problem", "bluetooth_problem",
                    "display_flicker", "black_screen", "device_not_detected")),
    Check("drv.outdated", "Outdated drivers", CATEGORY, OLD_DRIVERS_SCRIPT, _analyze_old, timeout=90, quick=False,
          symptoms=("driver_problem", "bsod", "graphics_driver")),
]

REPAIRS: list = [
    Repair("driver.rollback", "Go back to the previous driver",
           "Puts back the earlier driver version that Windows still keeps for this device, like Device Manager's "
           "'Roll Back Driver'. Only a signed driver already on this computer is used; nothing is downloaded. "
           "The device may stop for a few seconds.", CATEGORY, ROLLBACK_RUN,
           risk=RISK_DISRUPTIVE, admin=True, timeout=300, backup_script=ROLLBACK_BACKUP, rollback_script=ROLLBACK_UNDO,
           verify_checks=("drv.rollback",), verify=_verify_rollback, validate=_valid_rollback,
           verify_params=lambda p: {"instance_id": p.get("instance_id")}),
]
