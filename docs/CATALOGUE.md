# Diagnostic and repair catalogue

Generated from the code by `tools/gen_catalogue.py` - every entry below is implemented.

**78 checks, 113 repairs.**

Risk levels: *safe* runs automatically (when "Run safe repairs automatically" is on); *moderate* and *disruptive* always ask first. *Admin* repairs trigger a Windows UAC prompt when the app is not already elevated. *Undo* means a backup is taken before the change and it can be reverted from History & Undo.

## Applications

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `apps.crashes` | Application crashes and hangs | yes | no |
| `apps.runtimes` | Visual C++ and .NET runtimes | yes | no |
| `apps.installer` | Installer and Microsoft Store | yes | no |
| `apps.services` | Installer services | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `apps.install_vcredist` | Install / repair the Visual C++ runtime - Downloads the official Microsoft Visual C++ 2015-2022 runtime from Microsoft (aka.ms), checks its Microsoft digital signature and installs or repairs it. Needs an internet connection. | moderate | yes | no | no | `apps.runtimes` + custom verification |
| `apps.reset_store` | Repair the Microsoft Store - Re-registers the Microsoft Store app for your account and clears its cache (wsreset). | moderate | no | no | no | `apps.installer` |
| `apps.reregister_store_app` | Repair the app's installation - Re-registers the Microsoft Store app for your account, which repairs a damaged app registration. Your app data is kept. | safe | no | no | no | finding's own check + custom verification |

## Sound and microphones

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `audio.services` | Windows audio services | yes | no |
| `audio.endpoints` | Speakers, headphones and microphones | yes | no |
| `audio.devices` | Sound hardware and drivers | yes | no |
| `audio.mic_privacy` | Microphone privacy permissions | yes | no |
| `lx.audio` | Sound output (Linux) | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `audio.unmute` | Unmute the audio device - Turns mute off on the device. | safe | no | no | no | `audio.endpoints` |
| `audio.set_volume` | Raise the volume - Sets the device volume to a normal level (60%). | safe | no | no | no | `audio.endpoints` |
| `audio.enable_endpoint` | Enable the audio device - Re-enables the device in Sound settings. | safe | no | no | no | `audio.endpoints` |
| `audio.set_default` | Choose the device sound should use - Makes the device you choose the default for sound, communications and apps. | safe | no | yes | no | `audio.endpoints` |
| `audio.allow_microphone` | Allow apps to use the microphone - Turns on microphone access for apps and desktop apps in Windows privacy settings. | safe | if needed | yes | no | `audio.mic_privacy` |
| `lx.audio.unmute` | Unmute the sound output - Turns mute off. | safe | no | no | no | `lx.audio` |
| `lx.audio.set_volume` | Raise the volume - Sets the volume to a normal level (50%). | safe | no | no | no | `lx.audio` |
| `lx.audio.restart_server` | Restart the sound service - Restarts PipeWire or PulseAudio. Sound that is playing stops for a moment. | moderate | no | no | no | `lx.audio` |

## Bluetooth

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `bt.service` | Bluetooth support service | yes | no |
| `bt.adapter` | Bluetooth adapter and devices | yes | no |
| `bt.radio` | Bluetooth radio switch | yes | no |

## Browser pop-ups and hijacks

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `browser.policies` | Browser homepage and search policies | yes | no |
| `browser.shortcuts` | Browser shortcuts and website notifications | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `browser.remove_hijack_policies` | Remove the forced homepage, search and add-on settings - Deletes only the browser policy entries listed above (homepage, start pages, search engine and forced extensions). Everything removed is saved first and can be put back with Undo. | moderate | if needed | yes | no | `browser.policies` |
| `browser.clean_shortcuts` | Clean the browser shortcuts - Removes the added web address from the browser shortcuts, so the browser opens normally. The original shortcut settings are saved for Undo. | safe | if needed | yes | no | `browser.shortcuts` |

## Webcam and camera

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `camera.privacy` | Camera privacy permissions | yes | no |
| `camera.devices` | Camera hardware and driver | yes | no |
| `camera.service` | Windows Camera Frame Server service | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `camera.allow` | Allow apps to use the camera - Turns on camera access for apps and desktop apps in Windows privacy settings. | safe | if needed | yes | no | `camera.privacy` |

## OneDrive

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `cloud.onedrive` | OneDrive | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `cloud.start_onedrive` | Start OneDrive - Starts the installed OneDrive program. | safe | no | no | no | finding's own check |
| `cloud.reset_onedrive` | Reset OneDrive's sync - Uses OneDrive's own reset. No files are deleted here or online; it compares everything again, which can take a while. | moderate | no | no | no | `cloud.onedrive` + custom verification |

## Desktop, File Explorer and default apps

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `desktop.state` | Desktop, File Explorer and default apps | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `desktop.show_icons` | Show the desktop icons - Turns 'Show desktop icons' on and restarts the desktop. Open File Explorer windows close. | moderate | no | yes | no | finding's own check |
| `desktop.show_thumbnails` | Show picture previews - Lets File Explorer show small pictures again. | safe | no | yes | no | finding's own check |
| `desktop.smooth_text` | Turn on smooth text - Turns on ClearType. Sign out and in again to see it everywhere. | safe | no | yes | no | finding's own check |
| `desktop.rebuild_icon_cache` | Rebuild File Explorer's icon cache - Deletes only the stored icon and preview pictures, which Windows makes again. Open File Explorer windows close; programs stay open. | moderate | no | no | no | `sys.shell` + custom verification |

## Display and graphics

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `display.modes` | Screen resolution and monitors | yes | no |
| `display.adapters` | Graphics adapter and driver | yes | no |
| `display.colour` | Colour filters and contrast | yes | no |
| `display.brightness` | Screen brightness control | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `display.set_resolution` | Set the recommended resolution - Changes the screen to its native resolution and refresh rate. The previous setting is saved. | moderate | no | yes | no | finding's own check |
| `display.color_filter_off` | Turn off the colour filter - Switches off the accessibility colour filter. | safe | no | no | no | `display.colour` + custom verification |
| `display.high_contrast_off` | Turn off high contrast - Switches back to the normal colour theme. | safe | no | no | no | finding's own check |
| `display.close_magnifier` | Close Magnifier - Closes the Magnifier that is inverting colours. | safe | no | no | no | finding's own check |
| `display.extend` | Extend the desktop to all monitors - Switches projection mode to 'Extend' so every connected monitor shows part of the desktop. | moderate | no | no | no | finding's own check |
| `display.reset_graphics` | Restart the graphics driver - Restarts the graphics driver (Win+Ctrl+Shift+B). The screen goes black for a second; programs stay open. | moderate | no | no | no | finding's own check |
| `display.set_brightness` | Set the screen brightness - Sets the brightness directly through the display driver, stores it in the power plan so it stays, and reads it back. The previous level is saved. | safe | no | yes | no | `display.brightness` + custom verification |
| `display.reinstall_monitor` | Reinstall the monitor device - Removes the screen's entry from Device Manager and scans for hardware, so Windows sets it up again with a fresh driver. The screen may flicker for a moment; nothing else is changed. | moderate | yes | no | no | finding's own check |
| `display.set_external_brightness` | Set the external monitor brightness - Sends the brightness level to the monitor over its cable (DDC/CI) and reads it back. | safe | no | no | no | finding's own check + custom verification |
| `display.adaptive_brightness_off` | Turn off adaptive brightness - Stops Windows from changing the brightness automatically, so the level you choose stays. Can be undone. | safe | no | yes | no | `display.brightness` |

## Drivers and hardware

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `drv.problems` | Device Manager errors | yes | no |
| `drv.rollback` | Recently changed drivers that can be rolled back | no (deep) | no |
| `drv.outdated` | Outdated drivers | no (deep) | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `driver.rollback` | Go back to the previous driver - Puts back the earlier driver version that Windows still keeps for this device, like Device Manager's 'Roll Back Driver'. Only a signed driver already on this computer is used; nothing is downloaded. The device may stop for a few seconds. | disruptive | yes | yes | no | `drv.rollback` + custom verification |
| `device.enable` | Enable the disabled device - Re-enables a device that has been disabled in Device Manager. | moderate | yes | no | no | finding's own check |
| `device.restart` | Restart the device - Restarts the device and reloads its driver (the device briefly disconnects). | moderate | yes | no | no | finding's own check |
| `device.rescan` | Scan for hardware changes - Asks Windows to re-detect hardware and install drivers that are already on the computer. | safe | yes | no | no | finding's own check |
| `driver.windows_update` | Install the driver from Windows Update - Searches Microsoft's Windows Update catalogue for a matching driver and installs it. Needs an internet connection. | moderate | yes | no | no | finding's own check |
| `driver.update_all` | Install all driver updates from Windows Update - Searches Windows Update for newer drivers for this computer's hardware and installs them. Needs an internet connection; a restart may be required. | moderate | yes | no | no | finding's own check + custom verification |

## USB drives and phones

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `usb.drives` | USB drives, memory cards and phones | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `usb.assign_letter` | Give the drive a letter - Makes the drive appear in File Explorer. The files on it are not changed. | moderate | yes | no | no | finding's own check |
| `usb.set_online` | Switch the drive on in Windows - Lets Windows use the connected drive. The files on it are not changed. | moderate | yes | yes | no | finding's own check |
| `usb.allow_write` | Allow saving to USB drives - Turns off the Windows setting that makes every USB drive read-only. Plug the drive in again afterwards. | moderate | yes | yes | no | finding's own check |
| `usb.enable_storage` | Switch USB drives on again - Restores the normal start setting of Windows' USB storage driver. Plug the drive in again afterwards. | moderate | yes | yes | no | finding's own check |

## Games

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `game.settings` | Game settings and graphics choice | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `game.stop_background_recording` | Stop background game recording - You can still record a game yourself with Win+Alt+R. | safe | no | yes | no | finding's own check |
| `game.enable_game_mode` | Turn on Game Mode - Windows gives the running game priority. | safe | no | yes | no | finding's own check |

## Hardware (processor, memory, graphics)

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `hw.inventory` | Processor, memory, graphics and firmware | yes | no |
| `hw.errors` | Hardware error reports and memory test results | yes | no |

## Keyboard, mouse and touchpad

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `input.devices` | Keyboards, mice and touchpads | yes | no |
| `input.accessibility` | Keyboard and mouse settings | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `input.disable_filter_keys` | Turn off Filter Keys - Switches off Filter Keys so every key press registers. | safe | no | no | no | finding's own check |
| `input.disable_sticky_keys` | Turn off Sticky Keys - Switches off Sticky Keys. | safe | no | no | no | finding's own check |
| `input.unswap_mouse` | Make the left button the primary button - Restores normal left/right mouse buttons. | safe | no | no | no | finding's own check |

## Internet and networking

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `net.adapters` | Network adapters | yes | no |
| `net.ipconfig` | IP configuration | yes | no |
| `net.connectivity` | Internet connectivity test | yes | no |
| `net.proxy` | Proxy settings | yes | no |
| `net.wifi` | Wi-Fi status | yes | no |
| `net.services` | Networking services | yes | no |
| `net.locate` | Where the connection breaks (router, provider, internet, DNS) | no (deep) | no |
| `net.sharing` | File sharing, VPN and hotspot | yes | no |
| `lx.net` | Network connection (Linux) | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `net.enable_adapter` | Turn the network adapter on - Enables the disabled network adapter. | moderate | yes | no | no | `net.adapters`, `net.ipconfig`, `net.connectivity` |
| `net.restart_adapter` | Restart the network adapter - Turns the network adapter off and on again (connection drops for a few seconds). | moderate | yes | no | no | `net.adapters`, `net.ipconfig`, `net.connectivity` |
| `net.renew_ip` | Get a new IP address from the router - Releases and renews the IP address (like 'ipconfig /release' and '/renew'). | moderate | yes | no | no | `net.adapters`, `net.ipconfig`, `net.connectivity` |
| `net.flush_dns` | Clear the DNS cache - Removes stale or corrupted name lookups from the DNS cache. | safe | no | no | no | `net.connectivity` |
| `net.set_public_dns` | Use a reliable public DNS server - Changes the DNS servers of the active connection to Cloudflare (1.1.1.1) and Google (8.8.8.8). The previous settings are saved and can be restored from History. | moderate | yes | yes | no | `net.connectivity` |
| `net.disable_proxy` | Turn off the broken proxy - Switches off the unreachable proxy server so the browser connects directly. The old setting is saved. | safe | no | yes | no | `net.proxy`, `net.connectivity` |
| `net.wifi_connect` | Connect to your saved Wi-Fi network - Connects to the saved Wi-Fi network that is in range. | safe | no | no | no | `net.wifi`, `net.connectivity` |
| `net.reset_stack` | Reset the Windows network stack - Resets Winsock and TCP/IP to their default state (like 'netsh winsock reset'). Fixes deeply corrupted network settings. A restart is required, and VPN software may need reinstalling. | disruptive | yes | no | yes | `net.adapters`, `net.ipconfig`, `net.connectivity` |
| `net.set_private` | Treat this as a private (home) network - Lets devices on this network see this computer, so sharing works. Only for a network you trust. | moderate | yes | yes | no | finding's own check |
| `lx.net.rfkill_unblock` | Turn Wi-Fi back on (remove the software block) - Removes the software block from the wireless card. | safe | no | no | no | `lx.net` |
| `lx.net.wifi_on` | Turn Wi-Fi on - Switches the Wi-Fi radio on in NetworkManager. | safe | no | no | no | `lx.net` |
| `lx.net.restart_nm` | Restart the network service - Restarts NetworkManager. Connections drop for a few seconds and reconnect. | moderate | yes | no | no | `lx.net` |
| `lx.net.restart_resolved` | Restart the name lookup service (DNS) - Restarts systemd-resolved, which turns website names into addresses. | moderate | yes | no | no | `lx.net` |
| `radio.on` | Turn the wireless radio on - Switches the Wi-Fi or Bluetooth radio back on (the same as the switch in Windows Settings). | safe | no | no | no | finding's own check |

## Speed and performance

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `perf.cpu` | Processor usage | yes | no |
| `perf.memory` | Memory usage | yes | no |
| `perf.disk` | Disk activity | yes | no |
| `perf.startup` | Startup programs | yes | no |
| `perf.state` | Unresponsive programs and power plan | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `perf.end_process` | Close the program - Asks the program to close, and ends it if it does not respond. Unsaved work in that program may be lost. | disruptive | no | no | no | finding's own check |
| `perf.disable_startup` | Stop programs from starting automatically - Disables the selected startup programs the same way Task Manager does. Nothing is uninstalled, and they can be re-enabled any time (also from History > Undo). | safe | if needed | yes | no | finding's own check |
| `perf.balanced_plan` | Switch to the Balanced power plan - Activates Windows' recommended Balanced power plan instead of Power saver. | safe | no | yes | no | finding's own check |

## Heat, power and battery

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `power.thermal` | Temperature and processor throttling | yes | no |
| `power.battery` | Battery health | yes | no |
| `power.sleep` | Sleep, wake and shut-down settings | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `power.cool_mode` | Reduce heat by capping turbo boost - Sets the maximum processor state to 99%, which disables turbo boost. The computer runs noticeably cooler and quieter with a small loss of peak speed. Reversible from History > Undo. | moderate | yes | yes | no | `power.thermal` + custom verification |
| `power.restore_max_state` | Remove the processor speed cap - Sets the maximum processor state back to 100% so the processor can run at full speed. | moderate | yes | yes | no | `power.thermal` + custom verification |
| `power.disable_fast_startup` | Turn off Fast Startup - Makes 'Shut down' close Windows completely. Starting may take a few seconds longer. | moderate | yes | yes | no | finding's own check |
| `power.set_sleep` | Set a normal sleep time - Sets sleep to 30 minutes when plugged in and 15 minutes on battery. | moderate | no | yes | no | finding's own check |
| `power.disable_wake_timers` | Stop programs from waking the computer - Updates and scheduled tasks no longer switch the sleeping computer on. Alarms set in apps will not wake it either. | moderate | no | yes | no | finding's own check |
| `power.stop_device_wake` | Stop this device from waking the computer - The device keeps working; it only no longer wakes the computer. The power button always does. | moderate | yes | yes | no | finding's own check |

## Printers and printing

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `printer.spooler` | Print Spooler service | yes | no |
| `printer.printers` | Printers and print queues | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `printer.clear_queue` | Clear the stuck print queue - Stops the Print Spooler, removes the stuck print jobs, and starts it again. Your documents are not touched; print them again afterwards. | moderate | yes | no | no | `printer.printers` |
| `printer.set_online` | Switch the printer back online - Turns off 'Use printer offline' so documents are sent to the printer again. | safe | no | no | no | finding's own check |
| `printer.resume` | Resume the paused printer - Un-pauses the print queue so waiting documents are printed. | safe | no | no | no | finding's own check |
| `printer.set_default` | Choose the default printer - Makes the printer you choose the one programs print to. Windows' 'manage default printer for me' setting is turned off so it stays your choice. | safe | no | yes | no | finding's own check |

## Lost files and recovery

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `recovery.recycle_bin` | Recycle Bin | yes | no |
| `recovery.previous_versions` | Saved older versions of files | yes | no |
| `recovery.unsaved` | Unsaved Office work (AutoRecover) | yes | no |
| `recovery.restore_points` | System Restore points | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `recovery.restore_recycle` | Restore files from the Recycle Bin - Puts the chosen items back in their original folders. If a file with the same name exists there now, the restored one is named '... (recovered)' so nothing is overwritten. | safe | no | no | no | `recovery.recycle_bin` + custom verification |
| `recovery.copy_previous_versions` | Recover missing files from restore-point snapshots - Searches Windows' saved snapshots of the chosen folders for files that are missing now (or were emptied by a crash) and copies the newest saved copy into Documents\Recovered files. Your current files are not touched. Can take a while for large folders. | safe | yes | no | no | finding's own check + custom verification |
| `recovery.copy_unsaved` | Rescue unsaved Office work - Copies Office's automatic AutoRecover copies into Documents\Recovered files so they are not cleaned up. | safe | no | no | no | finding's own check + custom verification |
| `recovery.system_restore` | Take Windows back to a restore point - Undoes programs, drivers, updates and settings installed after the chosen date, then restarts the computer (in 90 seconds - save your work). Personal files are not changed. Windows makes its own restore point first, so this can be undone. | disruptive | yes | no | yes | finding's own check + custom verification |

## Clock, keyboard language and search

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `time.clock` | Clock, time zone and time sync | yes | no |
| `keyboard.layouts` | Keyboard layouts and languages | no (deep) | no |
| `search.service` | Windows Search service | yes | no |
| `search.state` | Windows Search index and search window | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `time.sync_now` | Set the clock automatically and sync it now - Turns on automatic time, starts the Windows Time service and asks it to correct the clock now. | safe | yes | yes | no | `time.clock` + custom verification |
| `keyboard.fix_layout` | Keep the keyboard on the right layout - Makes the layout you choose the default and turns off the Alt+Shift / Ctrl+Shift shortcuts that switch layouts by accident. Other layouts stay installed (Windows+Space still switches on purpose). | safe | no | yes | no | finding's own check + custom verification |
| `search.restart_host` | Restart the Windows search window - Closes the frozen search program; Windows starts it again by itself. | safe | no | no | no | `search.state` |
| `search.rebuild_index` | Rebuild the search index - Resets the Windows Search index so all files are read again. Your files are not touched; for a few hours search results are incomplete and the computer is a little busier. | moderate | yes | no | no | `search.service` + custom verification |
| `search.show_box` | Show the search box on the taskbar - Puts the search box back on the taskbar. | safe | no | no | no | finding's own check |

## Security

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `security.defender` | Microsoft Defender status | yes | no |
| `security.firewall` | Firewall, UAC and hosts file | yes | no |
| `security.processes` | Suspicious processes and startup entries | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `security.enable_realtime` | Turn on real-time protection - Switches Microsoft Defender real-time protection back on. | safe | yes | no | no | `security.defender` |
| `security.update_signatures` | Update virus definitions - Downloads the latest Microsoft Defender definitions (needs an internet connection). | safe | yes | no | no | `security.defender` |
| `security.quick_scan` | Run a Microsoft Defender quick scan - Scans the places malware usually hides. Takes about 5–15 minutes; you can keep working. | safe | yes | no | no | finding's own check + custom verification |
| `security.full_scan` | Scan the whole computer for viruses - Runs a Microsoft Defender full scan of every file and running program, and removes what it finds. Usually takes 1-3 hours; you can keep working. | safe | yes | no | no | finding's own check + custom verification |
| `security.offline_scan` | Run Microsoft Defender Offline scan (restarts the PC) - Restarts the computer into a special scanner that removes viruses and rootkits which hide while Windows is running. The PC restarts within a minute - save your work first. Takes about 15 minutes. | disruptive | yes | no | yes | finding's own check + custom verification |
| `security.scan_file` | Scan the suspicious program with Defender - Scans the program file with Microsoft Defender. Nothing is deleted unless Defender confirms it is malware. | safe | yes | no | no | finding's own check + custom verification |
| `security.remove_threats` | Remove detected threats - Tells Microsoft Defender to take its recommended action (quarantine/remove) on all active threats. | moderate | yes | no | no | `security.defender` |
| `security.enable_firewall` | Turn Windows Firewall on - Enables the firewall for the affected network profiles. | safe | yes | no | no | `security.firewall` |
| `security.enable_uac` | Turn User Account Control back on - Re-enables UAC so programs must ask before changing system settings. Requires a restart. | disruptive | yes | yes | yes | `security.firewall` |
| `security.clean_hosts` | Remove malicious redirections from the hosts file - Comments out the hosts file lines that redirect well-known websites. A copy of the original file is kept next to it. | moderate | yes | no | no | `security.firewall` |

## Sign-in, PIN and passwords

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `signin.state` | Sign-in, profile and drive encryption | yes | no |

## Storage and disks

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `storage.volumes` | Free space and junk files | yes | no |
| `storage.health` | Disk health and file system | yes | no |
| `files.locked` | Files that cannot be changed | yes | no |
| `lx.storage` | Disk space and file systems (Linux) | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `storage.clean_temp` | Delete your temporary files - Deletes temporary files in your user TEMP folder that have not been used for 24 hours, and the thumbnail cache. Personal files are never touched. | safe | no | no | no | `storage.volumes` + custom verification |
| `storage.clean_system` | Clean Windows temporary and cache files - Removes Windows temporary files, the Windows Update download cache, Delivery Optimization cache, old error reports and old Windows Update reset backups. Personal files are never touched. | moderate | yes | no | no | `storage.volumes` + custom verification |
| `storage.empty_recycle_bin` | Empty the Recycle Bin - Permanently deletes the files in the Recycle Bin. Check that it contains nothing you still need. | disruptive | no | no | no | `storage.volumes` + custom verification |
| `storage.component_cleanup` | Remove superseded Windows update files - Runs DISM component cleanup to delete old versions of Windows components replaced by updates. Takes several minutes. | moderate | yes | no | no | `storage.volumes` + custom verification |
| `storage.scan_volume` | Scan the drive for file system errors - Runs an online file system scan (no restart, no data changes) and lists any problems found. | safe | yes | no | no | finding's own check + custom verification |
| `storage.fix_volume` | Repair the file system - Repairs file system errors. Problems on the Windows drive are fixed during the next restart (takes a few minutes before sign-in). | disruptive | yes | no | no | finding's own check + custom verification |
| `storage.enable_trim` | Turn on TRIM for SSDs - Enables TRIM so the SSD keeps its write performance. | safe | yes | no | no | `storage.health` |
| `storage.optimize` | Optimise the drive - Runs TRIM on SSDs or defragmentation on hard disks. | safe | yes | no | no | finding's own check + custom verification |
| `lx.storage.clean_thumbnails` | Delete the picture preview cache - Deletes saved thumbnail previews. They are rebuilt automatically; no pictures or personal files are touched. | safe | no | no | no | `lx.storage` |
| `lx.storage.vacuum_journal` | Shrink the system log to 200 MB - Deletes the oldest system log entries until the log uses 200 MB. | moderate | yes | no | no | `lx.storage` |
| `lx.storage.clean_packages` | Delete downloaded installation packages - Deletes cached package downloads (already installed; they can be downloaded again). | moderate | yes | no | no | `lx.storage` |

## Windows stability and startup

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `sys.crashes` | Blue screens, crashes and hardware errors | yes | no |
| `sys.crash_dumps` | Read the blue-screen dump files (which driver crashed) | yes | yes |
| `sys.timeline` | What changed before the problem started (drivers, updates, programs) | yes | no |
| `sys.integrity` | System file integrity and pending restarts | yes | no |
| `sys.services` | Essential Windows services | yes | no |
| `sys.service_events` | Service failures | yes | no |
| `sys.shell` | Start menu, taskbar and Explorer | yes | no |
| `system.activation` | Windows activation | yes | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `sys.sfc` | Check and repair Windows system files (SFC) - Runs the System File Checker, which verifies every protected Windows file and replaces damaged ones. Takes 5–20 minutes. | moderate | yes | no | no | finding's own check + custom verification |
| `sys.dism` | Repair the Windows component store (DISM) - Uses DISM to repair Windows' own repair source, downloading clean files from Windows Update if needed. Takes 10–30 minutes and works best with an internet connection. | moderate | yes | no | no | finding's own check + custom verification |
| `sys.restart_explorer` | Restart Windows Explorer - Restarts the taskbar, Start menu and desktop. Open File Explorer windows will close; programs stay open. | moderate | no | no | no | `sys.shell` |
| `sys.reregister_shell` | Repair the Start menu and taskbar packages - Re-registers the built-in Start menu, taskbar and search packages for your account (the official fix for a broken Start menu). | moderate | no | no | no | `sys.shell` |
| `sys.memory_diagnostic` | Schedule a memory (RAM) test - Schedules Windows Memory Diagnostic to test the RAM at the next restart (takes 10–20 minutes during startup). Results appear here afterwards. | disruptive | yes | no | yes | finding's own check + custom verification |
| `sys.restore_point` | Create a System Restore point - Saves a restore point so system changes can be undone from Windows System Restore. | moderate | yes | no | no | finding's own check + custom verification |
| `system.retry_activation` | Try activation again - Asks Microsoft's activation server to activate the licence already on this computer. Needs internet. No key is changed. | moderate | yes | no | no | finding's own check |
| `service.start` | Start the Windows service - Sets the service back to its normal startup type (if it was disabled) and starts it. | moderate | yes | yes | no | finding's own check |
| `service.restart` | Restart the Windows service - Stops and starts the service to clear a stuck state. | moderate | yes | no | no | finding's own check |
| `system.restart` | Restart the computer - Restarts Windows in 2 minutes so pending changes and driver installations can finish. Save your work first. | disruptive | no | no | yes | finding's own check |

## Windows Update

### Checks

| Id | What it inspects | Quick | Needs admin |
|---|---|---|---|
| `update.services` | Windows Update services | yes | no |
| `update.history` | Update history and failures | yes | no |
| `update.search` | Windows Update functional test | no (deep) | no |

### Repairs

| Id | Repair | Risk | Admin | Undo | Restart | Verified by |
|---|---|---|---|---|---|---|
| `update.reset_components` | Reset Windows Update - Stops the update services, renames the update download cache and catalogue folders (they are kept as backups), and starts the services again. This is Microsoft's standard fix for stuck or failing updates. | moderate | yes | no | no | `update.search` + custom verification |
