"""Webcam: camera privacy permissions, camera hardware and drivers, and the camera service."""
from __future__ import annotations

from ..core.models import RISK_SAFE, Check, Finding, Repair
from .common import analyze_services, as_list, device_finding, services_script

CATEGORY = "camera"
SYM = ("camera_problem",)

CAM_PRIVACY_SCRIPT = r"""
$base = 'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam'
$hkcu = (Get-ItemProperty -Path "HKCU:\$base" -Name Value -ErrorAction SilentlyContinue).Value
$hklm = (Get-ItemProperty -Path "HKLM:\$base" -Name Value -ErrorAction SilentlyContinue).Value
$desk = (Get-ItemProperty -Path "HKCU:\$base\NonPackaged" -Name Value -ErrorAction SilentlyContinue).Value
$policy = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\AppPrivacy' -Name LetAppsAccessCamera -ErrorAction SilentlyContinue).LetAppsAccessCamera
$inUse = @()
foreach ($root in @("HKCU:\$base\NonPackaged", "HKCU:\$base")) {
    foreach ($k in @(Get-ChildItem -Path $root -ErrorAction SilentlyContinue)) {
        $start = (Get-ItemProperty -Path $k.PSPath -Name LastUsedTimeStart -ErrorAction SilentlyContinue).LastUsedTimeStart
        $stop = (Get-ItemProperty -Path $k.PSPath -Name LastUsedTimeStop -ErrorAction SilentlyContinue).LastUsedTimeStop
        if ($start -and $null -ne $stop -and [int64]$stop -eq 0) { $inUse += ([string]$k.PSChildName).Replace('#', '\') }
    }
}
@{ user = [string]$hkcu; machine = [string]$hklm; desktop_apps = [string]$desk; policy = $policy; in_use = $inUse }
"""

CAMERA_DEVICES_SCRIPT = r"""
$all = @(Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue | Where-Object { @('Camera', 'Image') -contains [string]$_.PNPClass -or ([string]$_.Name -match 'camera|webcam' -and [string]$_.PNPClass -ne 'SoftwareComponent') })
$devices = @()
foreach ($d in $all) {
    if ([string]$d.Name -match 'scanner|printer') { continue }
    $devices += [pscustomobject]@{ name = [string]$d.Name; id = [string]$d.PNPDeviceID; cls = [string]$d.PNPClass; code = [int]$d.ConfigManagerErrorCode; status = [string]$d.Status }
}
$kill = $null
try { $kill = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows Media Foundation\Platform' -Name EnableFrameServerMode -ErrorAction Stop).EnableFrameServerMode } catch { }
@{ devices = $devices; frame_server_mode = $kill }
"""


def _analyze_privacy(data, ctx):
    if not data:
        return []
    out = []
    if str(data.get("policy")) == "2":
        out.append(Finding(
            id="camera.policy_blocked", category=CATEGORY, severity="warning", confidence=0.8,
            title="Camera access is blocked by a system policy",
            detail="A Group Policy (set by an organisation or a tweaking tool) denies apps access to the camera.",
            symptoms=list(SYM),
            advice="On a work or school computer, ask your IT administrator. Otherwise the policy can be removed in the "
                   "Group Policy Editor (Computer Configuration > Administrative Templates > Windows Components > App Privacy)."))
    if data.get("machine") == "Deny" or data.get("user") == "Deny":
        scope = "machine" if data.get("machine") == "Deny" else "user"
        out.append(Finding(
            id="camera.privacy_blocked", category=CATEGORY, severity="critical", confidence=0.92,
            title="Apps are not allowed to use the camera",
            detail="Windows privacy settings block the camera, so apps show a black picture or 'no camera found'.",
            repairs=["camera.allow"], params={"scope": scope}, symptoms=list(SYM)))
    elif data.get("desktop_apps") == "Deny":
        out.append(Finding(
            id="camera.privacy_desktop", category=CATEGORY, severity="critical", confidence=0.88,
            title="Desktop apps are not allowed to use the camera",
            detail="'Let desktop apps access your camera' is off, so programs like Zoom, Teams, Skype or a browser get no picture.",
            repairs=["camera.allow"], params={"scope": "desktop"}, symptoms=list(SYM)))
    users = [u for u in as_list(data.get("in_use")) if u]
    if users and ctx.symptoms & set(SYM):
        names = ", ".join(u.rsplit("\\", 1)[-1] for u in users[:3])
        out.append(Finding(
            id="camera.in_use", category=CATEGORY, severity="warning", confidence=0.7,
            title=f"The camera is being used by another program ({names})",
            detail="Most webcams can only be used by one program at a time.",
            symptoms=list(SYM),
            advice=f"Close {names} (check the system tray too) and open your app again."))
    return out


def _analyze_devices(data, ctx):
    from ..nlp.classifier import load_kb
    if data is None:
        return []
    kb = load_kb()
    devices = as_list(data.get("devices"))
    out: list[Finding] = []
    if not devices and ctx.symptoms & set(SYM):
        out.append(Finding(
            id="camera.none", category=CATEGORY, severity="critical", confidence=0.8,
            title="Windows does not see any camera",
            detail="No camera hardware is detected. A laptop camera may be switched off with a key (often F8 or F10 "
                   "with a camera symbol) or a small slider over the lens; a USB webcam may be unplugged.",
            repairs=["device.rescan"], symptoms=list(SYM),
            advice="Check for a camera privacy shutter or a camera key on the keyboard, re-plug a USB webcam into another "
                   "port, and check that the camera is enabled in the BIOS/UEFI settings."))
    for d in devices:
        code = int(d.get("code") or 0)
        if code not in (0, 45, 24):
            out.append(device_finding(d, CATEGORY, list(SYM), kb, confidence=0.9, what="camera"))
    return out


def _analyze_service(data, ctx):
    # FrameServer is trigger-started (Manual); only Disabled is a fault.
    return analyze_services(data, ctx, CATEGORY, list(SYM), {"FrameServer": "Manual"}, confidence=0.85)


CHECKS = [
    Check("camera.privacy", "Camera privacy permissions", CATEGORY, CAM_PRIVACY_SCRIPT, _analyze_privacy, symptoms=SYM),
    Check("camera.devices", "Camera hardware and driver", CATEGORY, CAMERA_DEVICES_SCRIPT, _analyze_devices, symptoms=SYM),
    Check("camera.service", "Windows Camera Frame Server service", CATEGORY, services_script(["FrameServer"]),
          _analyze_service, symptoms=SYM),
]

REPAIRS = [
    Repair("camera.allow", "Allow apps to use the camera",
           "Turns on camera access for apps and desktop apps in Windows privacy settings.", CATEGORY, r"""
$base = 'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam'
if ($P.scope -eq 'machine') { Set-ItemProperty -Path "HKLM:\$base" -Name Value -Value 'Allow' -Type String }
if (-not (Test-Path "HKCU:\$base")) { New-Item -Path "HKCU:\$base" -Force | Out-Null }
Set-ItemProperty -Path "HKCU:\$base" -Name Value -Value 'Allow' -Type String
if (-not (Test-Path "HKCU:\$base\NonPackaged")) { New-Item -Path "HKCU:\$base\NonPackaged" -Force | Out-Null }
Set-ItemProperty -Path "HKCU:\$base\NonPackaged" -Name Value -Value 'Allow' -Type String
@{ done = $true }
""", risk=RISK_SAFE, verify_checks=("camera.privacy",), admin_if=lambda p: p.get("scope") == "machine",
           backup_script=CAM_PRIVACY_SCRIPT, rollback_script=r"""
$base = 'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam'
if ($B.user) { Set-ItemProperty -Path "HKCU:\$base" -Name Value -Value $B.user -Type String }
if ($B.desktop_apps) { Set-ItemProperty -Path "HKCU:\$base\NonPackaged" -Name Value -Value $B.desktop_apps -Type String }
@{ restored = $true }
""", success_hint="Close and reopen the app that uses the camera."),
]
