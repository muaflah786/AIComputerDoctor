# Real problems people report (2015-2026) and what this app does about them

## Where the problems come from
- **Super User** (public Q&A site, official API): 1,375 top Windows questions asked since 2015, with dates and view counts, plus a second set about USB, sleep, Bluetooth, Wi-Fi, printers, sound, batteries, displays and drives.
- **Microsoft's own known-issue lists** for Windows 10 22H2 and Windows 11 23H2-26H2.
- **Repair-shop reports** (RESCUECOM 2015, 2017, 2018): Windows faults, programs, malware, slowness, start-up failure, forgotten passwords.
- **Guides and forum threads** found by web search (TechRadar's 100 Windows 10 problems, ITPro, Computerworld, Dell, HP, Microsoft Q&A).

**Not read directly:** Reddit refuses automated reading, and YouTube's rules forbid automated reading of its search pages. Their topics are covered only as far as web search showed them. This is a broad sample, not every problem that exists.

## How well the app understands real complaints
| Test set | Before 1.18: right first choice | Now: right first choice | Now: right in the top 3 |
|---|---|---|---|
| 102 complaints used while improving | 40 | 97 | 102 |
| 57 complaints labelled first and only measured | 38 | 46 (81%) | 53 |

The second row is the fair number. After it was measured, a few of its misses were fixed too, so the current code scores 49 and 56 on it. These numbers are about *understanding the complaint*. They do not say the repair works on a real PC.

## Problem areas that were missing and are now covered
| Problem | Repairs in the app | Only explained (on purpose) |
|---|---|---|
| Forgotten password, PIN not available, temporary profile, BitLocker key | switched-off PIN services | Passwords and keys are never bypassed; Microsoft's own way is explained |
| Does not shut down, wakes by itself, does not sleep, sleeps too soon | Fast Startup off, wake timers off, one device's wake right off, normal sleep time | Programs that keep it awake |
| USB drive or phone not shown, read-only drive | drive letter, switch on, USB storage on, allow writing | "You need to format the disk": never formatted; phone settings; worn-out sticks |
| Desktop icons gone, wrong icons, slow File Explorer, blurry text | show icons, previews, icon cache, smooth text | display scale, lost wallpaper |
| Default browser or app keeps changing | - | Windows lets only the person change it |
| Windows not activated | ask Microsoft again with the existing licence | no licence = one has to be bought; no "activators" |
| Low FPS, stutter | background recording off, Game Mode on (heat, drivers and memory are checked too) | refresh rate, choice of graphics chip |
| OneDrive not syncing, Desktop moved into OneDrive | start, reset | sign-in, full storage |
| Shared folders, VPN, mobile hotspot | private network, needed services | VPN server or password |
| File cannot be deleted | - | what to close; never take over Windows' own files |

## The most-viewed real faults in the test sets
| Year | Views | Real question |
|---|---|---|
| 2015 | 3,340,057 | [Windows 7 SP1 Windows Update stuck checking for updates](https://superuser.com/questions/951960/windows-7-sp1-windows-update-stuck-checking-for-updates) |
| 2015 | 1,448,268 | [Option to Turn Bluetooth on or off is Missing](https://superuser.com/questions/946581/option-to-turn-bluetooth-on-or-off-is-missing) |
| 2018 | 634,444 | [How to fix blurry text in Windows 10 with multiple monitors](https://superuser.com/questions/1287429/how-to-fix-blurry-text-in-windows-10-with-multiple-monitors) |
| 2015 | 545,127 | [Keyboard language keeps changing in Windows 10](https://superuser.com/questions/976947/keyboard-language-keeps-changing-in-windows-10) |
| 2015 | 492,723 | [Windows 10 Wi-Fi issue: "Can't connect to this network"](https://superuser.com/questions/1003835/windows-10-wi-fi-issue-cant-connect-to-this-network) |
| 2016 | 489,833 | [Windows 10 upgrade assistant stuck at 99%](https://superuser.com/questions/1087029/windows-10-upgrade-assistant-stuck-at-99) |
| 2015 | 453,565 | [Windows 10 high memory usage (unknown reason)](https://superuser.com/questions/949244/windows-10-high-memory-usage-unknown-reason) |
| 2015 | 453,565 | [Windows 10 high memory usage (unknown reason)](https://superuser.com/questions/949244/windows-10-high-memory-usage-unknown-reason) |
| 2016 | 446,977 | [Windows 10 computer paired w/ bluetooth speaker, but doesn't send music to speaker](https://superuser.com/questions/1024006/windows-10-computer-paired-w-bluetooth-speaker-but-doesnt-send-music-to-speak) |
| 2015 | 417,815 | [Realtek HD Audio low and bad quality sound after Windows 10 upgrade](https://superuser.com/questions/958121/realtek-hd-audio-low-and-bad-quality-sound-after-windows-10-upgrade) |
| 2015 | 366,759 | [Locked out of Windows 10: login no longer shows Administrator, but only an account that I never used](https://superuser.com/questions/951907/locked-out-of-windows-10-login-no-longer-shows-administrator-but-only-an-accou) |
| 2015 | 345,179 | [Windows 10 is unable to load Android devices as MTP devices](https://superuser.com/questions/950405/windows-10-is-unable-to-load-android-devices-as-mtp-devices) |
| 2015 | 332,894 | [Windows 10 doesn't shut down properly](https://superuser.com/questions/957433/windows-10-doesnt-shut-down-properly) |
| 2015 | 285,744 | [Unable to access shared folder without user name and password in windows 10](https://superuser.com/questions/959218/unable-to-access-shared-folder-without-user-name-and-password-in-windows-10) |
| 2016 | 285,008 | [Bluetooth headphones - "Uncheck Handsfree Telephony profile" did not work](https://superuser.com/questions/1036379/bluetooth-headphones-uncheck-handsfree-telephony-profile-did-not-work) |
| 2018 | 280,059 | [Cannot boot windows 10, “bootrec /fixboot” gives “access denied”](https://superuser.com/questions/1285268/cannot-boot-windows-10-bootrec-fixboot-gives-access-denied) |
| 2015 | 273,626 | [Dual monitor setup issue - Both monitors detected but 2nd screen Is black](https://superuser.com/questions/1008957/dual-monitor-setup-issue-both-monitors-detected-but-2nd-screen-is-black) |
| 2015 | 272,034 | [Windows Update doesn't work and consumes 100% of CPU (Win7 SP1)](https://superuser.com/questions/944574/windows-update-doesnt-work-and-consumes-100-of-cpu-win7-sp1) |
| 2015 | 266,164 | [Windows 10 Media Creation Tool "We can't find a USB flash drive"](https://superuser.com/questions/957228/windows-10-media-creation-tool-we-cant-find-a-usb-flash-drive) |
| 2015 | 260,414 | [Windows Disk I/O 100% at boot for 20 Minutes](https://superuser.com/questions/944067/windows-disk-i-o-100-at-boot-for-20-minutes) |
| 2017 | 252,009 | [Ping works fine, but no Internet connection in browser](https://superuser.com/questions/1211083/ping-works-fine-but-no-internet-connection-in-browser) |
| 2017 | 249,133 | [Can't connect to VPN on Windows 10](https://superuser.com/questions/1180952/cant-connect-to-vpn-on-windows-10) |
| 2016 | 244,109 | [How long can I use Windows 10 without activation?](https://superuser.com/questions/1024274/how-long-can-i-use-windows-10-without-activation) |
| 2016 | 242,886 | [Where can I find last "blue screen" error message after reboot in Windows 10?](https://superuser.com/questions/1097234/where-can-i-find-last-blue-screen-error-message-after-reboot-in-windows-10) |
| 2015 | 242,053 | [Very low sound in Windows 10](https://superuser.com/questions/948954/very-low-sound-in-windows-10) |
| 2015 | 227,479 | [Windows 10 DNS resolution via VPN connection not working](https://superuser.com/questions/966832/windows-10-dns-resolution-via-vpn-connection-not-working) |
| 2015 | 225,108 | [Unable to select printer as default (Error 0x00000709​)](https://superuser.com/questions/904919/unable-to-select-printer-as-default-error-0x00000709) |
| 2019 | 213,727 | [Mouse pointer moving on arrow keys pressed in Windows?](https://superuser.com/questions/1467313/mouse-pointer-moving-on-arrow-keys-pressed-in-windows) |
| 2018 | 210,012 | [Can't delete empty folder because it is used](https://superuser.com/questions/1333118/cant-delete-empty-folder-because-it-is-used) |
| 2015 | 209,707 | [Windows 10 volume randomly jumps to 100%](https://superuser.com/questions/948602/windows-10-volume-randomly-jumps-to-100) |
| 2015 | 200,259 | [Windows 8.1 stuck on "Checking for updates..."](https://superuser.com/questions/922261/windows-8-1-stuck-on-checking-for-updates) |
| 2015 | 192,654 | [Win10 Error: "We can't set up mobile hotspot."](https://superuser.com/questions/970940/win10-error-we-cant-set-up-mobile-hotspot) |
| 2015 | 183,759 | [Conclusively stop wake timers from waking Windows 10 desktop](https://superuser.com/questions/973009/conclusively-stop-wake-timers-from-waking-windows-10-desktop) |
| 2015 | 181,964 | [I cannot adjust screen brightness in Windows 10](https://superuser.com/questions/948587/i-cannot-adjust-screen-brightness-in-windows-10) |
| 2016 | 173,676 | [Why does Windows 10 fail to boot after an HDD clone to SSD?](https://superuser.com/questions/1093305/why-does-windows-10-fail-to-boot-after-an-hdd-clone-to-ssd) |
| 2016 | 172,783 | [AltGr randomly stops working on windows 10](https://superuser.com/questions/1149165/altgr-randomly-stops-working-on-windows-10) |
| 2015 | 171,290 | [Unable to install fonts on Windows 10](https://superuser.com/questions/957907/unable-to-install-fonts-on-windows-10) |
| 2017 | 155,258 | [Dual monitors won't "wake up" after sleep](https://superuser.com/questions/1225764/dual-monitors-wont-wake-up-after-sleep) |
| 2023 | 144,817 | [Keyboard not working but making clicking sounds](https://superuser.com/questions/1778681/keyboard-not-working-but-making-clicking-sounds) |
| 2021 | 141,303 | [Cannot ping a Windows 11 machine](https://superuser.com/questions/1683853/cannot-ping-a-windows-11-machine) |

Super User question titles are used under CC BY-SA with links to the originals. All entries: `tests/data/real_problems.json` and `real_problems_unseen.json`.

## Still not covered
- Physical faults (broken screen, dead power supply, liquid damage): only recognised and explained.
- Developer topics (WSL, Docker, virtual machines), work-domain and Azure sign-in, Remote Desktop.
- Wireless screen casting, faults inside single programs (one Outlook add-in, one game), and printer mechanics.
