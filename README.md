<p align="center"><img src="docs/images/banner.png" alt="AI Computer Doctor. Say what is wrong. It finds it, fixes it and proves it." width="100%"></p>

<p align="center">
<a href="https://github.com/muaflah786/AIComputerDoctor/releases/latest"><img src="https://img.shields.io/github/v/release/muaflah786/AIComputerDoctor?label=download&color=2563eb" alt="Latest release"></a>
<a href="https://github.com/muaflah786/AIComputerDoctor/actions/workflows/windows-test.yml"><img src="https://github.com/muaflah786/AIComputerDoctor/actions/workflows/windows-test.yml/badge.svg" alt="Windows test"></a>
<a href="https://github.com/muaflah786/AIComputerDoctor/actions/workflows/usb-test.yml"><img src="https://github.com/muaflah786/AIComputerDoctor/actions/workflows/usb-test.yml/badge.svg" alt="Recovery USB test"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT licence"></a>
</p>

Type **"my laptop has no sound"** or **"Wi-Fi keeps dropping"**. The doctor checks the real Windows system, finds the most likely
cause, asks before it changes anything important, repairs it, and then **tests again before it says "fixed"**.
When Windows does not start at all, the same tool runs from a **recovery USB stick**.

<p align="center"><a href="https://github.com/muaflah786/AIComputerDoctor/releases/latest"><b>⬇ Download for Windows 10 and 11</b></a> &nbsp;·&nbsp; <a href="docs/USER_GUIDE.md">User guide</a> &nbsp;·&nbsp; <a href="docs/CATALOGUE.md">Everything it can check and repair</a></p>

<p align="center"><img src="docs/images/how-it-works.png" alt="Describe it, it finds the cause, it repairs, it proves it" width="100%"></p>

## Why it is different

| Most "PC fixer" programs | AI Computer Doctor |
|---|---|
| Scan everything and list hundreds of "problems" | Checks only what fits **your** problem |
| Say "fixed" because a command ran | Says "fixed" only after **testing the result**; otherwise it says "not confirmed" |
| Hide what they do | Shows cause, change, risk and way back **before** each repair that needs your yes |
| Accounts, ads, upselling | Free, open source, no account, no telemetry |
| Need the internet | Works offline; asks before every network test or online search |

## What it handles

78 checks and 113 repairs. It understands 85 kinds of complaints, with typing mistakes.

| | |
|---|---|
| 🔊 **Sound and screen** | no sound, microphone, brightness, flicker, second monitor, blurry text, webcam |
| 🌐 **Internet** | Wi-Fi, DNS, proxy, slow connection (finds whether it is your PC, your router or your provider), sharing, VPN |
| ⚡ **Speed** | slow PC, slow start-up (names the program), 100% disk, full disk, heat, games |
| 💥 **Crashes** | blue screens (reads the dump file and names the driver), app crashes, freezes, "what changed before it broke" |
| 🛡 **Security** | Defender, firewall, suspicious programs, hijacked browser |
| 🔄 **Windows** | updates, Start menu, search, printers, Store, drivers with rollback, sleep and shut-down |
| 📁 **Files and drives** | recycle bin, earlier versions, unsaved documents, USB drives that do not show up |
| 🔌 **Windows does not start** | see below |

The list comes from [real complaints since 2015](docs/REAL_PROBLEMS.md).

## When Windows does not start

<p align="center"><img src="docs/images/recovery-usb.png" alt="The recovery USB stick repairs the boot files of a PC that does not start" width="100%"></p>

Make a recovery USB stick once, on a working PC. On the broken PC, start from the stick: the doctor opens by itself in a simple
text menu that needs only the keyboard.

- **Finds out why:** missing or damaged boot files, half-installed updates, a driver that crashes Windows, file system errors,
  damaged registry files, a failing disk.
- **Fix everything with one YES**, in a safe order, with a saved copy of the start-up configuration.
- **Rescues your files** to another drive, also when Windows cannot be repaired.
- Opens BitLocker drives with your recovery key, and offers a Windows installation **only when no Windows is there**.

<p align="center"><img src="docs/images/usb-proof.png" alt="Three real pictures: a PC that does not start, the doctor started from the USB stick repairs it, and the PC starts from its own disk again" width="100%"></p>

These are real pictures from the automatic test: a virtual PC whose boot files were deleted, repaired from the stick with the keyboard.

**What no software can do:** if the computer shows nothing at all when you press the power button (no light, no fan, no maker's
logo), it is a hardware fault such as the power supply, battery, memory or motherboard. No USB stick can start there.

### Make the USB stick: nothing to install

1. Download the zip from the [latest release](https://github.com/muaflah786/AIComputerDoctor/releases/latest) on a working Windows 10 or 11 PC and extract it.
2. Plug in a USB stick (2 GB or more) and double-click **MAKE USB STICK**.
3. Type the number of the stick, then the word ERASE. **Everything on the stick is erased**; internal disks are never offered.

It uses the small recovery system that Windows already has, so there is nothing to download. That computer itself is not changed.

<details><summary><b>Other way, with Microsoft's Windows ADK</b></summary>

This stick can also split C: to make a separate drive for files. Install Microsoft's free [Windows ADK and its Windows PE add-on](https://learn.microsoft.com/windows-hardware/get-started/adk-install),
then run this in the program's `recovery` folder, with your stick's letter:

```powershell
powershell -ExecutionPolicy Bypass -File make_recovery_usb.ps1 -Drive E:
```

A ready-made image is not offered, because it would contain Microsoft's files, which have their own licence terms.

</details>

## Install

1. Download the zip from the [latest release](https://github.com/muaflah786/AIComputerDoctor/releases/latest) and extract it.
2. Open `AIComputerDoctor.exe`. Nothing has to be installed.

Windows may show "Windows protected your PC", because the program is not code-signed yet. You can compare the file with
`SHA256SUMS.txt` in the release, or run it from source with Python 3.8 or newer: `python run.pyw`.

| System | Status |
|---|---|
| Windows 11 | Supported |
| Windows 10 | Supported |
| Windows 7 SP1 | **Experimental**, separate download. Needs Microsoft's free [Windows Management Framework 5.1](https://learn.microsoft.com/powershell/scripting/windows-powershell/install/installing-windows-powershell). Checks that need newer Windows are skipped. Never tested on a real Windows 7 |
| Linux | Early support: network, disk and sound |

## Screenshots

| | |
|---|---|
| ![Home: pick an area or describe a problem](docs/screenshots/1_home.png) | ![Result: fixed and tested](docs/screenshots/3_results.png) |
| ![Computer health](docs/screenshots/4_health.png) | ![History and undo](docs/screenshots/5_history.png) |

The pictures show the app with a simulated computer.

## Safety

- Asks before anything that needs administrator rights or interrupts your work. Small, safe settings can be repaired without asking; switch that off in Settings.
- Saves old settings first and offers **Undo** where Windows allows it.
- Never formats a disk, deletes personal files, bypasses a password, switches off security, or runs scripts from the internet.
- The optional AI runs on your own computer, is off by default, and can only explain. It cannot run anything.

<p align="center"><img src="docs/screenshots/2_permission_dialog.png" alt="The question before a repair: cause, change, risk, way back and how the result is checked" width="70%"></p>

## How it is tested

Every change runs on GitHub's own Windows machines, which are deleted afterwards: automatic tests, every check for real, and
repairs that are tested by **breaking a setting, letting the doctor repair it, measuring it separately and undoing it**.
The recovery doctor repairs a **real disk that is broken on purpose**: deleted boot files, damaged boot configuration, missing boot entry. A virtual PC is then started from the stick, repaired and started again.
Not yet tested on real hardware: sound, Wi-Fi, Bluetooth, brightness, batteries, printers and driver rollback.
[What was tested, and what was only simulated](docs/FEATURE_STATUS.md).

## Help

- **It did not solve your problem?** [Tell us what you typed](https://github.com/muaflah786/AIComputerDoctor/issues/new/choose). That is the best way to make it better.
- **Want to add a repair?** Read [CONTRIBUTING.md](CONTRIBUTING.md). How it is built: [ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Does it help you?** A ⭐ helps other people find it.

[MIT licence](LICENSE). Not affiliated with Microsoft. Windows is a trademark of Microsoft. Use it at your own risk and keep a backup of important files.
