"""Everyday problems people report most often that no other module covers (see docs/REAL_PROBLEMS.md):
sign-in and PIN, sleep / wake / shut-down, USB drives and phones, desktop and File Explorer, default apps,
activation, games, OneDrive, file sharing, VPN and mobile hotspot, files that cannot be deleted.

Limits kept on purpose: passwords, PINs and activation are never bypassed (only Microsoft's own ways are
explained), a drive that asks to be formatted is never formatted, and default apps are not forced, because
Windows deliberately allows only the person to change them.
"""
from __future__ import annotations

import re

from ..core.models import RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from .common import analyze_services, as_list, num, services_script

SIGNIN, POWER, EXTERNAL, DESKTOP, GAMING, CLOUD, NETWORK = (
    "signin", "power", "external", "desktop", "gaming", "cloud", "network")

# ------------------------------------------------------------------ sign-in
SIGNIN_SCRIPT = r"""
$list = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList'
$bak = @(Get-ChildItem -Path $list -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like '*.bak' }).Count
$temp = ([string]$env:USERPROFILE) -match '\\TEMP(\.|$)'
$bl = $null
try { $bl = [int](New-Object -ComObject Shell.Application).NameSpace([string]$env:SystemDrive).Self.ExtendedProperty('System.Volume.BitLockerProtection') } catch { }
$svc = @()
foreach ($n in 'NgcSvc', 'NgcCtnrSvc', 'VaultSvc') {
    $s = Get-CimInstance Win32_Service -Filter "Name='$n'" -ErrorAction SilentlyContinue
    if ($s) { $svc += [pscustomobject]@{ name = $s.Name; display = $s.DisplayName; state = [string]$s.State; start = [string]$s.StartMode; exit = $s.ExitCode } }
}
@{ temp_profile = [bool]$temp; bak_profiles = $bak; bitlocker = $bl; services = $svc }
"""
PIN_SYM, PASS_SYM, BL_SYM, PROFILE_SYM = "pin_problem", "forgot_password", "bitlocker_key", "wrong_profile"


def _analyze_signin(data, ctx):
    if not data:
        return []
    out = []
    if data.get("temp_profile"):
        out.append(Finding(
            id="signin.temp_profile", category=SIGNIN, severity="critical", confidence=0.95,
            title="Windows signed you in with a temporary profile",
            detail="Your own profile could not be loaded, so the desktop looks empty or new. Your files are normally still in "
                   "C:\\Users. Anything saved in the temporary profile is lost when you sign out.",
            symptoms=[PROFILE_SYM, "files_lost"], evidence={"backup_entries": data.get("bak_profiles")},
            advice="Do not save new files now. Restart the computer and sign in again; this alone often fixes it. If it comes "
                   "back, copy your files from C:\\Users\\<your name> to another drive and let a technician repair the profile "
                   "entry. The registry is not edited here."))
    out += analyze_services(data, ctx, SIGNIN, [PIN_SYM], {"NgcSvc": "Manual", "NgcCtnrSvc": "Manual", "VaultSvc": "Manual"})
    out = [f for f in out if not (f.id == "service.stopped")]        # these start on demand; stopped is normal
    if PIN_SYM in ctx.symptoms:
        out.append(Finding(
            id="signin.pin_help", category=SIGNIN, severity="warning", confidence=0.6, title="The PIN has to be set up again",
            detail="A PIN belongs to this one computer. It stops working after some updates, or after firmware (BIOS/TPM) changes.",
            symptoms=[PIN_SYM],
            advice="On the sign-in screen choose 'Sign-in options' and use your password. Then open Settings > Accounts > Sign-in "
                   "options > PIN and choose 'I forgot my PIN'. Do not clear the TPM: with an encrypted drive that can lock you "
                   "out of your files."))
    if PASS_SYM in ctx.symptoms:
        out.append(Finding(
            id="signin.password_help", category=SIGNIN, severity="warning", confidence=0.6, title="The password has to be reset the official way",
            detail="This app never bypasses or removes a password.", symptoms=[PASS_SYM],
            advice="Microsoft account (you sign in with an e-mail address): reset it at account.live.com/password/reset on a phone, "
                   "then sign in with the new password while connected to the internet. Local account: choose 'Reset password' "
                   "under the password box and answer the security questions, or ask another administrator of this computer."))
    if data.get("bitlocker") == 1 and (BL_SYM in ctx.symptoms or PIN_SYM in ctx.symptoms or PASS_SYM in ctx.symptoms):
        out.append(Finding(
            id="signin.bitlocker_on", category=SIGNIN, severity="warning", confidence=0.7,
            title="This drive is encrypted: make sure you have the BitLocker recovery key",
            detail="After a firmware update or a repair, Windows can ask for a 48-digit recovery key. Without it the files cannot be read by anyone.",
            symptoms=[BL_SYM],
            advice="Open account.microsoft.com/devices/recoverykey, check that the key for this computer is there, and print it or "
                   "write it down. For a work computer ask the IT department."))
    elif BL_SYM in ctx.symptoms:
        out.append(Finding(
            id="signin.bitlocker_help", category=SIGNIN, severity="warning", confidence=0.6, title="The BitLocker recovery key is needed",
            detail="No tool can open a BitLocker drive without its key.", symptoms=[BL_SYM],
            advice="Look in account.microsoft.com/devices/recoverykey (match the key ID on the blue screen), on a printout, on a USB "
                   "stick, or ask the IT department for a work computer."))
    return out


# ------------------------------------------------------------------ sleep, wake and shut-down
SLEEP_SCRIPT = r"""
function Read-Index([string]$sub, [string]$set) {
    $q = Get-AicdNative 'powercfg.exe' @('/query', 'SCHEME_CURRENT', $sub, $set)
    $v = @([regex]::Matches([string]$q.output, '0x([0-9a-fA-F]{8})') | ForEach-Object { [Convert]::ToInt64($_.Groups[1].Value, 16) })
    if ($v.Count -ge 2) { return @{ ac = $v[$v.Count - 2]; dc = $v[$v.Count - 1] } }
    return $null
}
$sleep = $null; $timers = $null; $armed = @()
try { $sleep = Read-Index '238c9fa8-0aad-41ed-83f4-97be242c8f20' '29f6c1db-86da-48c5-9fdb-f2b67b1f44da' } catch { }
try { $timers = Read-Index '238c9fa8-0aad-41ed-83f4-97be242c8f20' 'bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d' } catch { }
try { $armed = @(([string](Get-AicdNative 'powercfg.exe' @('/devicequery', 'wake_armed')).output) -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }) } catch { }
$fast = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled -ErrorAction SilentlyContinue).HiberbootEnabled
$wakes = @()
try {
    foreach ($e in @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Power-Troubleshooter'; Id = 1; StartTime = (Get-Date).AddDays(-14) } -MaxEvents 20 -ErrorAction Stop)) {
        $d = @{}; foreach ($x in @(([xml]$e.ToXml()).Event.EventData.Data)) { $d[[string]$x.Name] = [string]$x.'#text' }
        $wakes += [pscustomobject]@{ time = $e.TimeCreated.ToString('yyyy-MM-dd HH:mm'); source = $d['WakeSourceText']; type = $d['WakeSourceType'] }
    }
} catch { }
@{ fast_startup = $fast; sleep = $sleep; wake_timers = $timers; armed = $armed; wakes = $wakes }
"""


def _analyze_sleep(data, ctx):
    if not data:
        return []
    out, sym = [], ctx.symptoms
    if int(num(data.get("fast_startup"))) == 1 and sym & {"shutdown_problem", "wont_wake"}:
        out.append(Finding(
            id="power.fast_startup", category=POWER, severity="warning", confidence=0.75, title="Fast Startup is on",
            detail="With Fast Startup, 'Shut down' saves part of Windows instead of closing it fully. It is a common cause of computers "
                   "that do not switch off, start again by themselves or do not wake properly.",
            repairs=["power.disable_fast_startup"], symptoms=["shutdown_problem", "wont_wake"],
            advice="If it still does not switch off, hold the power button for 10 seconds and install the maker's chipset driver."))
    sl = data.get("sleep") or {}
    if sl and "wont_sleep" in sym and int(num(sl.get("ac"))) == 0:
        out.append(Finding(
            id="power.never_sleeps", category=POWER, severity="warning", confidence=0.85, title="Automatic sleep is switched off",
            detail="Windows is set to never sleep while plugged in.", repairs=["power.set_sleep"], symptoms=["wont_sleep"]))
    elif sl and "wont_sleep" in sym:
        out.append(Finding(
            id="power.kept_awake", category=POWER, severity="warning", confidence=0.4, title="A program or device is probably keeping the computer awake",
            detail="The sleep setting itself is fine.", symptoms=["wont_sleep"],
            advice="Close video players, browsers playing media and download programs, unplug game controllers, and try again."))
    low = [k for k in ("ac", "dc") if sl and 0 < int(num(sl.get(k))) <= 300]
    if low and "sleeps_too_soon" in sym:
        out.append(Finding(
            id="power.sleeps_soon", category=POWER, severity="warning", confidence=0.85, title="The computer is set to sleep after a few minutes",
            detail="Sleep starts after " + " / ".join(f"{int(num(sl[k])) // 60} min ({'plugged in' if k == 'ac' else 'battery'})" for k in low) + ".",
            repairs=["power.set_sleep"], symptoms=["sleeps_too_soon"]))
    if "wakes_itself" in sym:
        wakes = [w for w in as_list(data.get("wakes")) if w.get("source")]
        armed = [str(a) for a in as_list(data.get("armed")) if a and str(a).upper() != "NONE"]
        src = str(wakes[0]["source"]) if wakes else ""
        dev = next((a for a in armed if a.lower() in src.lower() or src.lower() in a.lower()), "") if src else ""
        if dev:
            out.append(Finding(
                id="power.wake_device", category=POWER, severity="warning", confidence=0.9, title=f"'{dev}' wakes the computer",
                detail=f"Windows recorded this device as the reason for the last wake-up ({wakes[0].get('time')}).",
                repairs=["power.stop_device_wake"], params={"device": dev, "_key": dev}, symptoms=["wakes_itself"], evidence={"wakes": wakes[:5]}))
        t = data.get("wake_timers") or {}
        if any(int(num(t.get(k))) == 1 for k in ("ac", "dc")):
            out.append(Finding(
                id="power.wake_timers", category=POWER, severity="warning", confidence=0.7, title="Programs are allowed to wake the computer",
                detail="Wake timers let updates and scheduled tasks switch a sleeping computer on.", repairs=["power.disable_wake_timers"],
                symptoms=["wakes_itself"], evidence={"wakes": wakes[:5]}))
    return out


# ------------------------------------------------------------------ USB drives, memory cards, phones
EXTERNAL_SCRIPT = r"""
$disks = @()
foreach ($d in @(Get-Disk -ErrorAction SilentlyContinue | Where-Object { @('USB', 'SD', 'MMC') -contains [string]$_.BusType -and -not $_.IsBoot -and -not $_.IsSystem })) {
    $parts = @()
    foreach ($p in @(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue)) {
        $v = $null; try { $v = $p | Get-Volume -ErrorAction Stop } catch { }
        $letter = ''; if ([int][char]$p.DriveLetter -gt 0) { $letter = [string]$p.DriveLetter }
        $parts += [pscustomobject]@{ number = [int]$p.PartitionNumber; letter = $letter; type = [string]$p.Type; hidden = [bool]$p.IsHidden; size = [double]$p.Size; fs = $(if ($v) { [string]$v.FileSystemType } else { '' }) }
    }
    $disks += [pscustomobject]@{ number = [int]$d.Number; name = [string]$d.FriendlyName; bus = [string]$d.BusType; size = [double]$d.Size; offline = [bool]$d.IsOffline; readonly = [bool]$d.IsReadOnly; health = [string]$d.HealthStatus; parts = $parts }
}
$wp = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\StorageDevicePolicies' -Name WriteProtect -ErrorAction SilentlyContinue).WriteProtect
$stor = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\USBSTOR' -Name Start -ErrorAction SilentlyContinue).Start
$phones = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='WPD'" -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.Name })
$cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
@{ disks = $disks; write_protect = $wp; usbstor = $stor; phones = $phones; managed = [bool]$cs.PartOfDomain }
"""
USB_SYM = ("usb_drive_problem",)


def _analyze_external(data, ctx):
    if not data:
        return []
    out, sym = [], list(USB_SYM) + ["device_not_detected"]
    asked = bool(ctx.symptoms & set(USB_SYM))
    managed = bool(data.get("managed"))
    work = "This is a work computer and its administrator may have set this on purpose. Ask the IT department."
    disks = as_list(data.get("disks"))
    for d in disks:
        name = d.get("name") or "USB drive"
        if d.get("offline"):
            out.append(Finding(id="usb.offline", category=EXTERNAL, severity="critical", confidence=0.9, title=f"'{name}' is switched off in Windows (offline)",
                               detail="The drive is connected, but Windows does not use it.", repairs=["usb.set_online"],
                               params={"disk": int(num(d.get("number"))), "name": name, "_key": name}, symptoms=sym))
            continue
        for p in as_list(d.get("parts")):
            if p.get("hidden") or str(p.get("type")) in ("System", "Reserved", "Recovery") or num(p.get("size")) < 50 * 1024 ** 2:
                continue
            fs = str(p.get("fs") or "")
            if fs.lower() in ("unknown", "raw"):
                out.append(Finding(
                    id="usb.unreadable", category=EXTERNAL, severity="critical", confidence=0.9, title=f"The files on '{name}' cannot be read (damaged file system)",
                    detail="Windows may offer to format this drive. Formatting would hide your files.", symptoms=sym + ["disk_errors"], hardware=False,
                    params={"_key": f"{name}{p.get('number')}"},
                    advice="Do NOT format it and do not save anything on it. Try another USB port and another computer first (a drive made on a "
                           "Mac or Linux also looks like this). Then recover the files with recovery software onto a different drive, or "
                           "take it to a data-recovery service if the files are important or the drive makes noises."))
            elif not p.get("letter"):
                out.append(Finding(
                    id="usb.no_letter", category=EXTERNAL, severity="critical", confidence=0.92, title=f"'{name}' has no drive letter, so it is not shown",
                    detail="The drive works, but File Explorer only shows drives with a letter. Its files are not changed by giving it one.",
                    repairs=["usb.assign_letter"], symptoms=sym,
                    params={"disk": int(num(d.get("number"))), "partition": int(num(p.get("number"))), "name": name, "_key": f"{name}{p.get('number')}"}))
        if d.get("readonly"):
            out.append(Finding(id="usb.readonly", category=EXTERNAL, severity="warning", confidence=0.7, title=f"'{name}' is write-protected",
                               detail="Files can be opened but not saved or deleted.", symptoms=sym, params={"_key": name},
                               advice="Slide the small lock switch on the stick or card, if it has one. A stick that became read-only by itself is "
                                      "usually worn out: copy your files off now and replace it."))
    if int(num(data.get("write_protect"))) == 1:
        out.append(Finding(id="usb.policy_readonly", category=EXTERNAL, severity="warning", confidence=0.9, title="Windows is set to make all USB drives read-only",
                           detail="A Windows setting blocks saving to every USB drive.", repairs=[] if managed else ["usb.allow_write"],
                           symptoms=sym, advice=work if managed else ""))
    if data.get("usbstor") is not None and int(num(data.get("usbstor"))) == 4:
        out.append(Finding(id="usb.storage_disabled", category=EXTERNAL, severity="critical", confidence=0.95, title="USB drives are switched off in Windows",
                           detail="The Windows driver for USB storage is disabled, so no USB drive can appear.", repairs=[] if managed else ["usb.enable_storage"],
                           symptoms=sym, advice=work if managed else ""))
    if asked and not disks and not out:
        out.append(Finding(id="usb.not_seen", category=EXTERNAL, severity="warning", confidence=0.6, title="Windows does not see any USB drive right now",
                           detail="If the drive is plugged in, the computer gets no signal from it.", repairs=["device.rescan"], symptoms=sym,
                           advice="Leave the drive plugged in and try: another USB port directly on the computer (no hub), another cable, another computer. "
                                  "If no computer sees it, the drive itself is faulty."))
    if "phone_not_detected" in ctx.symptoms and not as_list(data.get("phones")):
        out.append(Finding(id="usb.phone_not_seen", category=EXTERNAL, severity="warning", confidence=0.7, title="No phone is visible to Windows",
                           detail="Phones only charge until file transfer is allowed on the phone itself.", repairs=["device.rescan"], symptoms=["phone_not_detected"],
                           advice="Unlock the phone. Android: pull down the notifications, tap 'Charging this device via USB' and choose 'File transfer'. "
                                  "iPhone: tap 'Trust'. Use the original cable: many cheap cables only charge."))
    return out


# ------------------------------------------------------------------ desktop, File Explorer, default apps, text, activation
DESKTOP_SCRIPT = r"""
$adv = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced' -ErrorAction SilentlyContinue
$desk = Get-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -ErrorAction SilentlyContinue
$cache = Join-Path ([string]$env:LOCALAPPDATA) 'Microsoft\Windows\Explorer'
$files = @(Get-ChildItem -Path $cache -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^(iconcache|thumbcache)_.*\.db$' })
$web = [string](Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice' -Name ProgId -ErrorAction SilentlyContinue).ProgId
$shell = [string](Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders' -Name Desktop -ErrorAction SilentlyContinue).Desktop
@{ hide_icons = $adv.HideIcons; icons_only = $adv.IconsOnly; font_smoothing = [string]$desk.FontSmoothing; wallpaper = [string]$desk.WallPaper;
   wallpaper_ok = $(if ($desk.WallPaper) { [bool](Test-Path -LiteralPath $desk.WallPaper) } else { $null });
   cache_files = $files.Count; cache_mb = [math]::Round((($files | Measure-Object Length -Sum).Sum / 1MB), 1); browser = $web;
   desktop_in_onedrive = ($shell -match 'OneDrive') }
"""


def _analyze_desktop(data, ctx):
    if not data:
        return []
    out, sym = [], ctx.symptoms
    if int(num(data.get("hide_icons"))) == 1:
        out.append(Finding(id="desktop.icons_hidden", category=DESKTOP, severity="warning", confidence=0.95, title="Desktop icons are switched off",
                           detail="The icons and files still exist; Windows is set not to show them.", repairs=["desktop.show_icons"], symptoms=["desktop_icons", "files_lost"]))
    if int(num(data.get("icons_only"))) == 1 and "desktop_icons" in sym:
        out.append(Finding(id="desktop.no_thumbnails", category=DESKTOP, severity="warning", confidence=0.9, title="Picture previews are switched off",
                           detail="File Explorer is set to show icons instead of small pictures.", repairs=["desktop.show_thumbnails"], symptoms=["desktop_icons"]))
    if sym & {"explorer_slow", "desktop_icons"} and int(num(data.get("cache_files"))) > 0 and not out:
        out.append(Finding(id="desktop.icon_cache", category=DESKTOP, severity="warning", confidence=0.45, title="File Explorer's icon and preview cache should be rebuilt",
                           detail=f"No fault is visible in the settings. A damaged or large cache ({data.get('cache_mb')} MB here) is a usual cause of wrong or blank icons and slow folders.",
                           repairs=["desktop.rebuild_icon_cache"], symptoms=["explorer_slow", "desktop_icons"],
                           advice="If folders stay slow: open File Explorer > ... > Options and choose 'Open File Explorer to: This PC', and remove network drives you no longer use."))
    if data.get("font_smoothing") == "0":
        out.append(Finding(id="desktop.font_smoothing", category=DESKTOP, severity="warning", confidence=0.9, title="Smooth text (ClearType) is switched off",
                           detail="Letters look jagged or blurry without it.", repairs=["desktop.smooth_text"], symptoms=["blurry_text"]))
    elif "blurry_text" in sym:
        out.append(Finding(id="desktop.blurry_help", category=DESKTOP, severity="warning", confidence=0.5, title="Blurry text usually comes from the display scale",
                           detail="Older programs are stretched when the scale is above 100% or when two monitors use different scales.", symptoms=["blurry_text"],
                           advice="Settings > System > Display: use the recommended resolution and scale, then sign out and in. For one blurry program: "
                                  "right-click it > Properties > Compatibility > Change high DPI settings > Override: Application."))
    if data.get("wallpaper_ok") is False and "desktop_background" in sym:
        out.append(Finding(id="desktop.wallpaper_missing", category=DESKTOP, severity="warning", confidence=0.9, title="The background picture was moved or deleted",
                           detail="Windows still points to a picture that is no longer there.", symptoms=["desktop_background"],
                           advice="Settings > Personalisation > Background > Browse photos, and choose a picture again."))
    if "default_apps" in sym:
        out.append(Finding(id="desktop.default_apps", category=DESKTOP, severity="warning", confidence=0.6, title="Default apps must be chosen by you",
                           detail=f"Current web browser setting: {data.get('browser') or 'not set'}. Windows blocks programs from changing defaults and resets them when one tries.",
                           symptoms=["default_apps"],
                           advice="Settings > Apps > Default apps: choose the app, then 'Set default'. For one file type: right-click the file > Open with > "
                                  "Choose another app > Always. If it changes back every day, uninstall 'browser helper' and 'tune-up' programs."))
    if data.get("desktop_in_onedrive") and sym & {"files_lost", "onedrive_problem"}:
        out.append(Finding(id="desktop.in_onedrive", category=CLOUD, severity="warning", confidence=0.75, title="Your Desktop folder is kept in OneDrive",
                           detail="OneDrive backup moved the Desktop into the OneDrive folder. Files that seem to be gone are often there or in OneDrive's recycle bin.",
                           symptoms=["files_lost", "onedrive_problem"],
                           advice="Look in the OneDrive folder in File Explorer and at onedrive.com > Recycle bin (kept 30 days). To stop it: OneDrive icon > "
                                  "Settings > Sync and backup > Manage backup. Check that your files are on this computer before you switch it off."))
    return out


ACTIVATION_SCRIPT = r"""
$p = @(Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f' AND PartialProductKey IS NOT NULL" -ErrorAction SilentlyContinue)[0]
@{ found = [bool]$p; status = $(if ($p) { [int]$p.LicenseStatus } else { $null }); name = [string]$p.Name; reason = $(if ($p) { '0x{0:X8}' -f [uint32]$p.LicenseStatusReason } else { '' }) }
"""


def _analyze_activation(data, ctx):
    if not data or (data.get("found") and int(num(data.get("status"))) == 1) or (not data.get("found") and "activation" not in ctx.symptoms):
        return []
    return [Finding(
        id="system.not_activated", category="system", severity="warning", confidence=0.9, title="Windows is not activated",
        detail="Windows works, but shows a watermark and blocks some personal settings." + (f" Reason code: {data.get('reason')}." if data.get("reason") else ""),
        repairs=["system.retry_activation"] if data.get("found") else [], symptoms=["activation"],
        advice="Settings > System > Activation > Troubleshoot. After changing the motherboard choose 'I changed hardware on this device recently'. "
               "If this computer never had a licence, one has to be bought. 'Activator' downloads very often contain viruses.")]


# ------------------------------------------------------------------ games
GAME_SCRIPT = r"""
$dvr = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR' -ErrorAction SilentlyContinue
$bar = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\GameBar' -ErrorAction SilentlyContinue
$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; hz = $_.CurrentRefreshRate; max_hz = $_.MaxRefreshRate } })
@{ background_recording = $dvr.HistoricalCaptureEnabled; game_mode = $bar.AutoGameModeEnabled; gpus = $gpus }
"""


def _analyze_games(data, ctx):
    if not data or "game_performance" not in ctx.symptoms:
        return []
    out = []
    if int(num(data.get("background_recording"))) == 1:
        out.append(Finding(id="game.background_recording", category=GAMING, severity="warning", confidence=0.75, title="Games are recorded in the background all the time",
                           detail="Background recording uses the graphics card and disk during every game.", repairs=["game.stop_background_recording"], symptoms=["game_performance"]))
    if data.get("game_mode") is not None and int(num(data.get("game_mode"))) == 0:
        out.append(Finding(id="game.mode_off", category=GAMING, severity="warning", confidence=0.5, title="Game Mode is switched off",
                           detail="Game Mode stops updates and background work from disturbing a game.", repairs=["game.enable_game_mode"], symptoms=["game_performance"]))
    slow = [g for g in as_list(data.get("gpus")) if num(g.get("max_hz")) >= 100 and 0 < num(g.get("hz")) <= 60]
    if slow:
        out.append(Finding(id="game.low_refresh", category=GAMING, severity="warning", confidence=0.5, title=f"The screen runs at {int(num(slow[0]['hz']))} Hz",
                           detail=f"The graphics card reports up to {int(num(slow[0]['max_hz']))} Hz; the monitor may support more than it uses now.", symptoms=["game_performance"],
                           advice="Settings > System > Display > Advanced display > Choose a refresh rate, and pick the highest one listed."))
    names = [str(g.get("name")) for g in as_list(data.get("gpus"))]
    if len(names) > 1 and any(re.search(r"nvidia|geforce|radeon rx|arc", n, re.I) for n in names):
        out.append(Finding(id="game.two_gpus", category=GAMING, severity="info", confidence=0.4, title="This computer has two graphics chips",
                           detail="A game may be running on the slower one: " + ", ".join(names) + ".", symptoms=["game_performance"],
                           advice="Settings > System > Display > Graphics: add the game > Options > High performance. On a desktop, plug the monitor into the graphics card, not the motherboard."))
    return out


# ------------------------------------------------------------------ OneDrive
ONEDRIVE_SCRIPT = r"""
$exe = @((Join-Path ([string]$env:LOCALAPPDATA) 'Microsoft\OneDrive\OneDrive.exe'), (Join-Path ([string]$env:ProgramFiles) 'Microsoft OneDrive\OneDrive.exe')) | Where-Object { $_ -and [IO.File]::Exists($_) } | Select-Object -First 1
$run = [bool](Get-Process -Name OneDrive -ErrorAction SilentlyContinue)
$signed = $false
foreach ($a in @(Get-ChildItem -Path 'HKCU:\Software\Microsoft\OneDrive\Accounts' -ErrorAction SilentlyContinue)) { if ($a.GetValue('UserFolder')) { $signed = $true } }
@{ installed = [bool]$exe; running = $run; signed_in = $signed }
"""


def _analyze_onedrive(data, ctx):
    if not data or "onedrive_problem" not in ctx.symptoms:
        return []
    f = dict(category=CLOUD, severity="warning", symptoms=["onedrive_problem"])
    if not data.get("installed"):
        return [Finding(id="cloud.not_installed", confidence=0.8, title="OneDrive is not installed", detail="Files cannot sync without the OneDrive program.",
                        advice="Install it from microsoft.com/onedrive/download. Your online files are at onedrive.com.", **f)]
    if not data.get("signed_in"):
        return [Finding(id="cloud.signed_out", confidence=0.85, title="OneDrive is not signed in", detail="Nothing syncs until you sign in.",
                        advice="Open OneDrive from the Start menu and sign in with your Microsoft account.", **f)]
    if not data.get("running"):
        return [Finding(id="cloud.not_running", confidence=0.9, title="OneDrive is not running", detail="Files are not synced while it is closed.",
                        repairs=["cloud.start_onedrive"], **f)]
    return [Finding(id="cloud.sync_stuck", confidence=0.45, title="OneDrive runs, but its sync state may be stuck",
                    detail="No fault is visible from outside. Resetting OneDrive is Microsoft's own fix for stuck syncing. No files are deleted; everything is compared again.",
                    repairs=["cloud.reset_onedrive"], advice="Check that your online storage is not full at onedrive.com.", **f)]


# ------------------------------------------------------------------ file sharing, VPN, hotspot
SHARE_SERVICES = {"LanmanServer": "Auto", "LanmanWorkstation": "Auto", "fdPHost": "Manual", "FDResPub": "Manual"}
SHARING_SCRIPT = services_script(list(SHARE_SERVICES) + ["RasMan", "IKEEXT", "icssvc"]).replace("@{ services = $out }", "") + r"""
$profiles = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; index = [int]$_.InterfaceIndex; category = [string]$_.NetworkCategory } })
@{ services = $out; profiles = $profiles }
"""


def _analyze_sharing(data, ctx):
    if not data:
        return []
    out, sym = [], ctx.symptoms
    if "file_sharing" in sym:
        out += analyze_services(data, ctx, NETWORK, ["file_sharing"], SHARE_SERVICES)
        for p in as_list(data.get("profiles")):
            if p.get("category") == "Public":
                out.append(Finding(id="net.public_profile", category=NETWORK, severity="warning", confidence=0.85, title=f"'{p.get('name')}' is treated as a public network",
                                   detail="On a public network Windows hides this computer and blocks shared folders and printers.", repairs=["net.set_private"],
                                   params={"index": int(num(p.get("index"))), "name": p.get("name"), "_key": p.get("name")}, symptoms=["file_sharing"],
                                   advice="Only do this for your own home or office network, never for a cafe, hotel or airport."))
    if "vpn_problem" in sym:
        out += [f for f in analyze_services(data, ctx, NETWORK, ["vpn_problem"], {"RasMan": "Manual", "IKEEXT": "Manual"}) if f.id != "service.stopped"]
        out.append(Finding(id="net.vpn_help", category=NETWORK, severity="info", confidence=0.3, title="VPN checks", symptoms=["vpn_problem"],
                           detail="If the internet works without the VPN, the fault is in the VPN program, its password or its server.",
                           advice="Check date and time, update or reinstall the VPN program, and try another network (some block VPNs)."))
    if "hotspot_problem" in sym:
        out += [f for f in analyze_services(data, ctx, NETWORK, ["hotspot_problem"], {"icssvc": "Manual"}) if f.id != "service.stopped"]
        out.append(Finding(id="net.hotspot_help", category=NETWORK, severity="info", confidence=0.3, title="Mobile hotspot checks", symptoms=["hotspot_problem"],
                           detail="The hotspot needs a working internet connection and a Wi-Fi driver that supports sharing.",
                           advice="Connect to the internet first, set the hotspot band to 2.4 GHz, and install the maker's newest Wi-Fi driver."))
    return out


LOCKED_SCRIPT = r"""@{ explorer = @(Get-Process -Name explorer -ErrorAction SilentlyContinue).Count }"""


def _analyze_locked(data, ctx):
    if not data or "file_locked" not in ctx.symptoms:
        return []
    return [Finding(id="files.in_use", category="storage", severity="warning", confidence=0.5, title="A file or folder is in use or belongs to another account",
                    detail="Windows does not delete or change files that a program has open, or that your account has no rights to.", symptoms=["file_locked"],
                    advice="Close all programs and restart, then try again before opening anything. Pause OneDrive if the file is in its folder. "
                           "Never take ownership of files in C:\\Windows or C:\\Program Files.")]


# ------------------------------------------------------------------ registry
CHECKS = [
    Check("signin.state", "Sign-in, profile and drive encryption", SIGNIN, SIGNIN_SCRIPT, _analyze_signin, symptoms=(PIN_SYM, PASS_SYM, BL_SYM, PROFILE_SYM)),
    Check("power.sleep", "Sleep, wake and shut-down settings", POWER, SLEEP_SCRIPT, _analyze_sleep,
          symptoms=("shutdown_problem", "wont_sleep", "wakes_itself", "sleeps_too_soon", "wont_wake")),
    Check("usb.drives", "USB drives, memory cards and phones", EXTERNAL, EXTERNAL_SCRIPT, _analyze_external,
          symptoms=USB_SYM + ("device_not_detected", "phone_not_detected")),
    Check("desktop.state", "Desktop, File Explorer and default apps", DESKTOP, DESKTOP_SCRIPT, _analyze_desktop,
          symptoms=("desktop_icons", "explorer_slow", "default_apps", "blurry_text", "desktop_background", "onedrive_problem", "files_lost")),
    Check("system.activation", "Windows activation", "system", ACTIVATION_SCRIPT, _analyze_activation, symptoms=("activation",)),
    Check("game.settings", "Game settings and graphics choice", GAMING, GAME_SCRIPT, _analyze_games, symptoms=("game_performance",)),
    Check("cloud.onedrive", "OneDrive", CLOUD, ONEDRIVE_SCRIPT, _analyze_onedrive, symptoms=("onedrive_problem",)),
    Check("net.sharing", "File sharing, VPN and hotspot", NETWORK, SHARING_SCRIPT, _analyze_sharing, symptoms=("file_sharing", "vpn_problem", "hotspot_problem")),
    Check("files.locked", "Files that cannot be changed", "storage", LOCKED_SCRIPT, _analyze_locked, symptoms=("file_locked",)),
]


def _reg(path: str, name: str, value, kind: str = "DWord") -> tuple[str, str, str]:
    """(backup, change, undo) scripts for one fixed registry value; the old value (or its absence) is restored."""
    v = f"'{value}'" if kind == "String" else str(value)
    backup = f"$o = (Get-ItemProperty -Path '{path}' -Name '{name}' -ErrorAction SilentlyContinue).'{name}'\n@{{ had = ($null -ne $o); value = $o }}"
    change = (f"if (-not (Test-Path '{path}')) {{ New-Item -Path '{path}' -Force | Out-Null }}\n"
              f"Set-ItemProperty -Path '{path}' -Name '{name}' -Value {v} -Type {kind} -ErrorAction Stop\n"
              f"@{{ value = (Get-ItemProperty -Path '{path}' -Name '{name}').'{name}' }}")
    undo = (f"if ($B.had) {{ Set-ItemProperty -Path '{path}' -Name '{name}' -Value $B.value -Type {kind} -ErrorAction Stop }} "
            f"else {{ Remove-ItemProperty -Path '{path}' -Name '{name}' -ErrorAction SilentlyContinue }}\n@{{ restored = $true }}")
    return backup, change, undo


def _reg_repair(rid, title, text, cat, path, name, value, kind="DWord", **kw):
    backup, change, undo = _reg(path, name, value, kind)
    return Repair(rid, title, text, cat, change, backup_script=backup, rollback_script=undo, **kw)


# "Show desktop icons" the way the desktop's own right-click menu does it. Explorer keeps this setting in memory and
# writes it back, so changing only the registry value does not last (found on a real Windows machine).
_DESKTOP_ICONS = r"""
if (-not ('AicdDesktop' -as [type])) {
    Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class AicdDesktop {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint flags, uint ms, out IntPtr result);
    static IntPtr View() {
        foreach (string cls in new string[] { "Progman", "WorkerW" }) {
            IntPtr top = IntPtr.Zero;
            while ((top = FindWindowEx(IntPtr.Zero, top, cls, null)) != IntPtr.Zero) {
                IntPtr v = FindWindowEx(top, IntPtr.Zero, "SHELLDLL_DefView", null);
                if (v != IntPtr.Zero) return v;
            }
        }
        return IntPtr.Zero;
    }
    // 1 = icons shown, 0 = hidden, -1 = no desktop found
    public static int Shown() {
        IntPtr v = View(); if (v == IntPtr.Zero) return -1;
        IntPtr list = FindWindowEx(v, IntPtr.Zero, "SysListView32", null);
        return list != IntPtr.Zero && IsWindowVisible(list) ? 1 : 0;
    }
    public static void Toggle() { IntPtr r; SendMessageTimeout(View(), 0x0111, (IntPtr)0x7402, IntPtr.Zero, 2, 5000, out r); }
}
'@
}
function Set-AicdDesktopIcons([int]$show) {
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced'
    $now = [AicdDesktop]::Shown()
    if ($now -ge 0 -and $now -ne $show) { [AicdDesktop]::Toggle(); Start-Sleep -Seconds 1 }
    if ((Get-ItemProperty -Path $key -Name HideIcons -ErrorAction SilentlyContinue).HideIcons -ne (1 - $show)) {
        Set-ItemProperty -Path $key -Name HideIcons -Value (1 - $show) -Type DWord -ErrorAction Stop
    }
    $now = [AicdDesktop]::Shown()
    if ($now -ge 0 -and $now -ne $show) { throw 'The desktop did not accept the change.' }
    @{ shown = $now; hide_icons = [int](Get-ItemProperty -Path $key -Name HideIcons).HideIcons }
}
"""


_ADV = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
_SLEEP, _IDLE, _RTC = "238c9fa8-0aad-41ed-83f4-97be242c8f20", "29f6c1db-86da-48c5-9fdb-f2b67b1f44da", "bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d"


def _power_scripts(setting: str, ac: int, dc: int) -> tuple[str, str, str]:
    read = (f"$q = Get-AicdNative 'powercfg.exe' @('/query', 'SCHEME_CURRENT', '{_SLEEP}', '{setting}')\n"
            "$v = @([regex]::Matches([string]$q.output, '0x([0-9a-fA-F]{8})') | ForEach-Object { [Convert]::ToInt64($_.Groups[1].Value, 16) })\n"
            "if ($v.Count -lt 2) { throw 'The current power setting could not be read.' }\n@{ ac = $v[$v.Count - 2]; dc = $v[$v.Count - 1] }")

    def write(a, d):
        return "\n".join(f"$r = Get-AicdNative 'powercfg.exe' @({x})\nif ($r.code -ne 0) {{ throw ('powercfg failed: ' + $r.output) }}" for x in (
            f"'/setacvalueindex', 'SCHEME_CURRENT', '{_SLEEP}', '{setting}', {a}", f"'/setdcvalueindex', 'SCHEME_CURRENT', '{_SLEEP}', '{setting}', {d}",
            "'/setactive', 'SCHEME_CURRENT'")) + "\n@{ done = $true }"
    return read, write(f"'{ac}'", f"'{dc}'"), write("([string]$B.ac)", "([string]$B.dc)")


_sb, _sc, _su = _power_scripts(_IDLE, 1800, 900)
_tb, _tc, _tu = _power_scripts(_RTC, 0, 0)
_NATIVE_WAKE = ("$r = Get-AicdNative 'powercfg.exe' @('%s', [string]$P.device)\nif ($r.code -ne 0) { throw ('powercfg failed: ' + $r.output) }\n@{ device = [string]$P.device }")


def _is_index(*names):
    return lambda p: all(isinstance(p.get(n), int) and 0 <= p[n] < 1000 for n in names)


_CHECK_USB = ("$d = Get-Disk -Number ([int]$P.disk) -ErrorAction Stop\n"
              "if (@('USB', 'SD', 'MMC') -notcontains [string]$d.BusType -or $d.IsBoot -or $d.IsSystem) { throw 'This is not a USB drive; nothing was changed.' }\n")
_ONEDRIVE_EXE = ("$exe = @((Join-Path ([string]$env:LOCALAPPDATA) 'Microsoft\\OneDrive\\OneDrive.exe'), (Join-Path ([string]$env:ProgramFiles) 'Microsoft OneDrive\\OneDrive.exe')) | "
                 "Where-Object { [IO.File]::Exists($_) } | Select-Object -First 1\nif (-not $exe) { throw 'OneDrive was not found.' }\n")

REPAIRS = [
    _reg_repair("power.disable_fast_startup", "Turn off Fast Startup", "Makes 'Shut down' close Windows completely. Starting may take a few seconds longer.", POWER,
                r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled", 0, risk=RISK_MODERATE, admin=True),
    Repair("power.set_sleep", "Set a normal sleep time", "Sets sleep to 30 minutes when plugged in and 15 minutes on battery.", POWER, _sc, risk=RISK_MODERATE,
           backup_script=_sb, rollback_script=_su),
    Repair("power.disable_wake_timers", "Stop programs from waking the computer", "Updates and scheduled tasks no longer switch the sleeping computer on. Alarms set in apps will not wake it either.",
           POWER, _tc, risk=RISK_MODERATE, backup_script=_tb, rollback_script=_tu),
    Repair("power.stop_device_wake", "Stop this device from waking the computer", "The device keeps working; it only no longer wakes the computer. The power button always does.", POWER,
           _NATIVE_WAKE % "/devicedisablewake", risk=RISK_MODERATE, admin=True, backup_script="@{ device = [string]$P.device }",
           rollback_script=_NATIVE_WAKE % "/deviceenablewake", validate=lambda p: bool(p.get("device")) and '"' not in str(p["device"]) and len(str(p["device"])) < 200),
    Repair("usb.assign_letter", "Give the drive a letter", "Makes the drive appear in File Explorer. The files on it are not changed.", EXTERNAL, _CHECK_USB + r"""
Add-PartitionAccessPath -DiskNumber ([int]$P.disk) -PartitionNumber ([int]$P.partition) -AssignDriveLetter -ErrorAction Stop
$p2 = Get-Partition -DiskNumber ([int]$P.disk) -PartitionNumber ([int]$P.partition)
@{ letter = [string]$p2.DriveLetter }
""", risk=RISK_MODERATE, admin=True, validate=_is_index("disk", "partition")),
    Repair("usb.set_online", "Switch the drive on in Windows", "Lets Windows use the connected drive. The files on it are not changed.", EXTERNAL,
           _CHECK_USB + "Set-Disk -Number ([int]$P.disk) -IsOffline $false -ErrorAction Stop\n@{ offline = [bool](Get-Disk -Number ([int]$P.disk)).IsOffline }",
           risk=RISK_MODERATE, admin=True, validate=_is_index("disk"), backup_script="@{ disk = [int]$P.disk }",
           rollback_script="Set-Disk -Number ([int]$B.disk) -IsOffline $true -ErrorAction Stop\n@{ restored = $true }"),
    _reg_repair("usb.allow_write", "Allow saving to USB drives", "Turns off the Windows setting that makes every USB drive read-only. Plug the drive in again afterwards.", EXTERNAL,
                r"HKLM:\SYSTEM\CurrentControlSet\Control\StorageDevicePolicies", "WriteProtect", 0, risk=RISK_MODERATE, admin=True),
    _reg_repair("usb.enable_storage", "Switch USB drives on again", "Restores the normal start setting of Windows' USB storage driver. Plug the drive in again afterwards.", EXTERNAL,
                r"HKLM:\SYSTEM\CurrentControlSet\Services\USBSTOR", "Start", 3, risk=RISK_MODERATE, admin=True),
    Repair("desktop.show_icons", "Show the desktop icons", "Turns 'Show desktop icons' on, like the right-click menu of the desktop. Nothing is closed.", DESKTOP,
           _DESKTOP_ICONS + "Set-AicdDesktopIcons 1", risk=RISK_SAFE, backup_script="@{ hidden = $true }", rollback_script=_DESKTOP_ICONS + "Set-AicdDesktopIcons 0"),
    _reg_repair("desktop.show_thumbnails", "Show picture previews", "Lets File Explorer show small pictures again.", DESKTOP, _ADV, "IconsOnly", 0, risk=RISK_SAFE),
    _reg_repair("desktop.smooth_text", "Turn on smooth text", "Turns on ClearType. Sign out and in again to see it everywhere.", DESKTOP, r"HKCU:\Control Panel\Desktop", "FontSmoothing", 2, "String", risk=RISK_SAFE),
    Repair("desktop.rebuild_icon_cache", "Rebuild File Explorer's icon cache", "Deletes only the stored icon and preview pictures, which Windows makes again. Open File Explorer windows close; programs stay open.",
           DESKTOP, r"""
$cache = Join-Path ([string]$env:LOCALAPPDATA) 'Microsoft\Windows\Explorer'
Get-Process -Name explorer -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 1
$removed = 0
foreach ($f in @(Get-ChildItem -Path $cache -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^(iconcache|thumbcache)_.*\.db$' })) {
    try { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction Stop; $removed++ } catch { }
}
if (-not (Get-Process -Name explorer -ErrorAction SilentlyContinue)) { Start-Process "$env:SystemRoot\explorer.exe" }
Start-Sleep -Seconds 4
if (-not (Get-Process -Name explorer -ErrorAction SilentlyContinue)) { throw 'The desktop did not start again. Press Ctrl+Shift+Esc, choose Run new task and type explorer.' }
@{ removed = $removed }
""", risk=RISK_MODERATE, verify_checks=("sys.shell",), verify=lambda results, params, output=None: (
               ("resolved", f"The cache was rebuilt ({int(num((output or {}).get('removed')))} files) and the desktop is running.")
               if num((output or {}).get("removed")) > 0 else ("failed", "The cache files were in use and could not be replaced."))),
    Repair("system.retry_activation", "Try activation again", "Asks Microsoft's activation server to activate the licence already on this computer. Needs internet. No key is changed.", "system", r"""
$svc = Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f' AND PartialProductKey IS NOT NULL" -ErrorAction Stop | Select-Object -First 1
if (-not $svc) { throw 'No Windows licence was found on this computer.' }
Invoke-CimMethod -InputObject $svc -MethodName Activate -ErrorAction Stop | Out-Null
@{ asked = $true }
""", risk=RISK_MODERATE, admin=True, timeout=180),
    _reg_repair("game.stop_background_recording", "Stop background game recording", "You can still record a game yourself with Win+Alt+R.", GAMING,
                r"HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR", "HistoricalCaptureEnabled", 0, risk=RISK_SAFE),
    _reg_repair("game.enable_game_mode", "Turn on Game Mode", "Windows gives the running game priority.", GAMING, r"HKCU:\Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, risk=RISK_SAFE),
    Repair("cloud.start_onedrive", "Start OneDrive", "Starts the installed OneDrive program.", CLOUD, _ONEDRIVE_EXE + r"""
Start-Process -FilePath $exe -ArgumentList '/background'
Start-Sleep -Seconds 5
@{ running = [bool](Get-Process -Name OneDrive -ErrorAction SilentlyContinue) }
""", risk=RISK_SAFE),
    Repair("cloud.reset_onedrive", "Reset OneDrive's sync", "Uses OneDrive's own reset. No files are deleted here or online; it compares everything again, which can take a while.", CLOUD, _ONEDRIVE_EXE + r"""
Start-Process -FilePath $exe -ArgumentList '/reset'
Start-Sleep -Seconds 20
if (-not (Get-Process -Name OneDrive -ErrorAction SilentlyContinue)) { Start-Process -FilePath $exe -ArgumentList '/background'; Start-Sleep -Seconds 8 }
if (-not (Get-Process -Name OneDrive -ErrorAction SilentlyContinue)) { throw 'OneDrive did not start again. Open it from the Start menu.' }
@{ running = $true }
""", risk=RISK_MODERATE, timeout=120, verify_checks=("cloud.onedrive",), verify=lambda results, params, output=None: (
        ("resolved", "OneDrive was reset and is running again.") if (results.get("cloud.onedrive") or {}).get("running") else ("failed", "OneDrive is not running after the reset."))),
    Repair("net.set_private", "Treat this as a private (home) network", "Lets devices on this network see this computer, so sharing works. Only for a network you trust.", NETWORK, r"""
Set-NetConnectionProfile -InterfaceIndex ([int]$P.index) -NetworkCategory Private -ErrorAction Stop
@{ category = [string](Get-NetConnectionProfile -InterfaceIndex ([int]$P.index)).NetworkCategory }
""", risk=RISK_MODERATE, admin=True, validate=_is_index("index"),
           backup_script="@{ index = [int]$P.index; category = [string](Get-NetConnectionProfile -InterfaceIndex ([int]$P.index)).NetworkCategory }",
           rollback_script="Set-NetConnectionProfile -InterfaceIndex ([int]$B.index) -NetworkCategory ([string]$B.category) -ErrorAction Stop\n@{ restored = $true }"),
]
