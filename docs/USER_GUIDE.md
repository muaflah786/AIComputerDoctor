# User guide

A free, offline-first Windows application that **finds and fixes** computer problems.
You describe the problem in your own words ("my laptop has no sound", "Wi-Fi keeps dropping",
"PC is really slow since yesterday"). The doctor inspects the real Windows system, works out the most
likely cause, repairs it, and then **re-checks the system to prove the repair worked** before it tells
you anything was fixed.

- **Free.** No accounts, subscriptions, paid APIs or cloud services.
- **Offline.** Understanding, diagnosis and repair all run on your computer. Nothing is uploaded.
- **Light.** Pure Python standard library + Windows' built-in PowerShell. No GPU, no AI model download,
  no background CPU use (the optional health monitor runs one short query every 15 minutes).
- **Honest.** A repair counts as "fixed" only after re-inspection confirms the problem is gone.
  Problems that need a person (broken hardware, a router fault) are reported as such, not "fixed".
- **Safe.** Asks before anything administrative or disruptive, backs settings up before changing them,
  rolls back failed repairs, offers Undo, and never formats disks, deletes personal files, disables
  security, runs unknown scripts or resets Windows.

![Diagnose screen](screenshots/3_results.png)

---

## Contents

1. [Quick start](#quick-start)
2. [Using the application](#using-the-application)
3. [What it can diagnose and repair](#what-it-can-diagnose-and-repair)
4. [How it works](#how-it-works)
5. [Safety](#safety)
6. [Offline use](#offline-use)
7. [Optional local AI model](#optional-local-ai-model)
8. [Command line](#command-line)
9. [Building the Windows executable](#building-the-windows-executable)
10. [Project layout](#project-layout)
11. [Testing](#testing)
12. [Compatibility and known limitations](#compatibility-and-known-limitations)

---

## Quick start

**Requirements:** Windows 10 or 11, and Python 3.8 or newer from python.org
(includes Tkinter). No other packages are needed.

1. Download/copy this folder anywhere, e.g. `C:\AIComputerDoctor`.
2. Double-click **`install.bat`**.
   - If Python is missing it offers to install Python 3.12 with `winget` (free, one-time download).
   - It runs a self-test and creates a desktop shortcut **AI Computer Doctor**.
3. Start the app from the desktop shortcut, or double-click **`Start AI Computer Doctor.bat`**.

If you prefer a single-file-free, no-Python setup, build or download the executable
(see [Building the Windows executable](#building-the-windows-executable)) and run
`AIComputerDoctor.exe` from the extracted folder.

**Administrator rights.** The app runs as a normal user. When a repair needs administrator rights,
Windows shows its usual UAC prompt for just that repair. You can also click **Restart as administrator**
in the banner to avoid repeated prompts during a long session.

## Using the application

**Diagnose & Repair**
- Type the problem (or click **Speak** to dictate it with Windows' offline speech recognition), then
  press **Diagnose and Repair** (or Ctrl+Enter). Example chips fill in common problems.
- **Full check-up** inspects every area when you don't know what is wrong.
- Progress and every step taken appear in the *Activity* panel. Results show each problem found,
  what was done, and the verified outcome: *Fixed*, *Partly fixed*, *Restart needed*, *Could not fix*,
  *Needs your attention* (hardware/manual), or *Skipped*.
- Safe, reversible repairs (e.g. unmute, flush DNS) run automatically. Anything administrative,
  disruptive or long-running shows a permission dialog explaining what will happen; **Skip** is always
  available. Some repairs ask a choice (e.g. which startup apps to disable, which audio device to use).

**Health** — score, processor, memory, security, uptime, per-drive storage, and warnings with a
**Fix** button that starts the right diagnosis. Background monitoring can be switched off in Settings.

**History & Undo** — every diagnosis, repair attempt and verification result; select a change in
*Undo changes* and press **Undo selected** to restore the previous setting.

**Settings** — background monitoring and interval, automatic safe repairs on/off, optional local AI
model, data folder location.

All data (history database, backups, settings, logs) is stored in
`%LOCALAPPDATA%\AIComputerDoctor`.

## What it can diagnose and repair

66 checks and 94 repairs in 20 modules (63 checks on Windows, 3 on Linux). The full, code-generated list with risk level, admin need,
undo support and verification method is in **[CATALOGUE.md](CATALOGUE.md)**. Summary:

| Area | Examples of what it detects | Examples of what it fixes automatically |
|---|---|---|
| Sound | stopped audio services, muted/zero-volume/disabled/unplugged outputs, wrong default device, driver errors, microphone privacy blocks | starts services, unmutes, raises volume, enables device, sets default device, allows microphone, restarts/reinstalls the audio device |
| Internet & network | disabled/disconnected adapters, APIPA/no gateway, DNS failure, broken proxy, Wi-Fi off/not connected, stopped network services | enables/restarts adapter, renews IP, flushes DNS, switches to public DNS (undoable), removes broken proxy, reconnects known Wi-Fi, resets the network stack |
| Bluetooth | service stopped, adapter disabled/errored, radio off | starts service, enables/restarts adapter, turns the radio on, driver from Windows Update |
| Drivers | Device Manager error codes (with meaning), very old drivers | enable/restart device, rescan hardware, install driver from Windows Update |
| Performance | runaway CPU/memory processes, saturated disk, heavy startup apps, unresponsive programs, power-saver plan | ends a runaway process (with permission), disables chosen startup apps (undoable), balanced power plan, optimise drive |
| Power & heat | high temperature (where sensors exist), CPU throttling, worn battery | cooling power profile, restore full performance limit |
| Display & colours | wrong/low resolution, second monitor not detected, graphics driver errors, colour filters, high contrast, magnifier, brightness stuck or changing by itself, disabled monitor device | set recommended resolution, turn off colour filter/high contrast, close magnifier, extend displays, reset graphics driver, set brightness directly (laptop screens via the display driver, external monitors via DDC/CI), reinstall the monitor device when the level moves but the screen does not respond, confirm every brightness fix with a visible dim/brighten test that you judge, turn off adaptive brightness, reinstall the graphics driver |
| Crashes & stability | blue screens (bugcheck explained), unexpected power loss, hardware (WHEA) errors, RAM faults, corrupt system files, pending restarts, failing essential services | SFC, DISM, restart Explorer, re-register Start/shell, schedule memory test, create restore point |
| Windows Update | stopped update services, failed updates (error explained), broken update engine | starts services, resets update components (undoable), verifies with a real update search |
| Apps | crashing/hanging apps, missing Visual C++ runtime, side-by-side errors, Store/installer issues | installs signed Microsoft VC++ runtime, repairs the Store, re-registers broken Store apps |
| Storage | low free space, junk files, disk SMART/health warnings, file-system errors, TRIM disabled | cleans temp files, Windows cleanup, recycle bin (asks), component cleanup, scan/repair volume, enable TRIM, optimise |
| Security | Defender off/outdated/threats, no recent full scan, firewall off, UAC off, hijacked hosts file, suspicious processes and startup entries | enables real-time protection, updates signatures, quick/full scans that remove what they find, Microsoft Defender Offline scan (restart, removes malware that hides while Windows runs), enables firewall/UAC, cleans hosts file (backup kept) |
| Keyboard & mouse | disabled/errored input devices, Filter Keys/Sticky Keys on, swapped mouse buttons | enables/restarts device, turns Filter/Sticky Keys off, restores mouse buttons |
| Lost files & recovery | deleted files in the Recycle Bin, missing or crash-emptied files that still exist in restore-point snapshots, unsaved Office work (AutoRecover), restore points to undo a bad update/install | puts chosen files back where they were (never overwriting), copies older versions into *Documents\\Recovered files*, rescues AutoRecover copies, System Restore (asks first; personal files untouched) |
| Printers | Print Spooler stopped, stuck print queue, printer set offline or paused, out of paper/toner/jam, no or virtual default printer | Clear the stuck queue, switch the printer online, resume, choose the default printer |
| Webcam | Camera blocked in privacy settings (all apps or desktop apps), camera used by another program, no camera found, driver errors | Allow camera access, restart/reinstall the camera device |
| Clock, keyboard language, search | Clock minutes or hours off, automatic time off, several keyboard layouts switching by accident, frozen search window, damaged search index | Sync the clock, keep the right layout and turn off the accidental switch shortcuts, restart search, rebuild the index |
| Browser pop-ups and hijacks | Homepage/search/extension forced by policies (adware), browser shortcuts that open an ad page, websites allowed to send pop-up notifications | Remove only the hijack policy entries (backed up), clean the shortcuts; lists the notification sites to remove |

**About viruses and lost data.** The doctor removes what Microsoft Defender can detect, including with
the offline scan, but no tool can promise to remove every attack, and files already encrypted by ransomware
cannot be decrypted. Recovery only works where Windows kept a copy (Recycle Bin, restore-point snapshots,
Office AutoRecover); files deleted outright from an SSD usually cannot be recovered by any software, and the
doctor says so instead of pretending.

Problems software cannot fix (failing disk, overheating from dust, a dead battery, a faulty router or
an ISP outage) are explained clearly with the evidence and what to do next.

## How it works

```
complaint ──► understand ──► select checks ──► collect evidence ──► analyse ──► rank causes
  (text/voice)  local NLP       by area & symptom  PowerShell/CIM/      rule-based   confidence ×
                (+optional                         event logs/netsh…    analysers    severity ×
                 local LLM)                                                          relevance
                                                                                         │
   history ◄── report ◄── verify (re-run checks) ◄── execute (elevate if needed) ◄── choose repair
                 │              │ failed                    ▲  backup + restore point      ▲
                 │              └──► roll back ──► next strategy (max 3, loop guard) ──────┘
```

1. **Understanding** — a local classifier (`aicd/nlp`) maps free text to ~60 symptoms in 19 areas using
   a knowledge base of phrases, synonyms, typo correction, negation handling and error-code recognition
   (Windows Update codes, blue-screen codes, Device Manager codes, DNS errors). Vague complaints trigger
   a broad scan instead of guessing.
2. **Evidence** — each *check* is a read-only PowerShell script (CIM/WMI, event logs, `netsh`,
   `powercfg`, Defender cmdlets, Core Audio and display APIs via small embedded C#). Checks run in
   parallel with timeouts.
3. **Analysis** — Python analysers turn evidence into *findings* with severity, confidence, the
   evidence itself, and candidate repairs.
4. **Repair** — repairs are fixed, reviewed scripts with risk levels. Parameters are passed as encoded
   JSON (never spliced into code), validated against whitelists, and backed up first when reversible.
5. **Verification** — the relevant checks run again; only if the finding is gone is it reported as
   fixed. If not, the change is rolled back where possible and the next strategy is tried. A repair
   that already failed twice for the same problem in 24 hours is not retried (no endless loops).

Architecture details: [ARCHITECTURE.md](ARCHITECTURE.md).

## Where the connection breaks (network fault locator)

For a slow, dropping or missing internet connection (and only with your permission) the doctor measures
each part of the path separately for about half a minute: this computer's Wi-Fi or cable link to the
router, the internet provider's first server, the internet (Cloudflare and Google), name lookup (DNS)
and a secure web page. It reports message loss, average delay and unevenness (jitter) for each, and
blames the right place:
- loss before the router → this computer's Wi-Fi or cable (restart adapter offered, plus advice);
- loss or slowness after the router → modem, router or internet provider (no change is made on this
  PC; the measurements are in the report to show the provider);
- slow name lookup compared with a public DNS server → switch to public DNS (saved, can be undone).
Routers and providers that ignore test messages, and networks that block ping but allow the web, are
recognised and not reported as faults.

## Background monitoring (off until you turn it on)

Monitoring is **off by default**. In Settings > Background monitoring you can turn it on, pause it for an hour,
for a day or until you resume, or turn it off. The page lists exactly what each round looks at (drive space,
disk health, crashes, device errors, stopped services, Defender status, load and memory). Everything stays on
this computer, and monitoring never changes anything by itself. Turning it off also removes the
"start when I sign in" entry. Older versions monitored by default; after updating, monitoring stays on only
for people who had chosen to keep watching after sign-in.

## Why start-up is slow, and what changed before it broke

- **Named start-up delays:** Windows records which program, driver or service made each start-up slower.
  The doctor reads those records for the last 30 days and names the main culprits with the seconds they add.
  A culprit that is a startup program can be switched off (reversibly); for drivers and services, advice is given.
- **What changed before the problem:** for crashes, blue screens and similar complaints, a timeline of drivers,
  Windows updates and programs installed in the last 30 days is shown. When problems began soon after a change
  (at least two problems, none in the days before, the change within 3 days before the first), that change
  is named as a likely trigger, clearly marked as a link in time, not proof. Nothing is removed
  automatically; the advice explains how to roll back, uninstall or use a restore point.

## Going back to the previous driver (driver rollback)

When a device reports a problem, or its driver changed in the last 30 days and the complaint is about that
kind of device, the doctor looks for an earlier driver version that Windows still keeps on this computer.
If one exists, it offers to go back to it, like Device Manager's "Roll Back Driver":
- **Only after you say yes:** this is a "big change" and is never done automatically, not even with automatic
  repairs turned on.
- **A System Restore point is made first** where Windows allows it.
- **The driver in use now is recorded first** (version, maker, file), so it can be put back from History.
- **Only signed drivers already on this computer are used.** Nothing is downloaded, and a package name that is
  not a Windows driver-store package is refused.
- **It stops if the driver changed since the check.**
- **Checked independently afterwards:** the device is read again through a separate query (is the earlier
  version really in use?), and Windows' device API is asked whether the device problem is gone. If the old
  driver did not take effect, the recorded driver is put back and the result is "failed", not "repaired".

## Searching official help online (only when you allow it)

When a problem is still not solved, the results show **"Search official help online"**:
- **You are asked every time**, and the question shows the exact words that would be sent and the sites
  that would be used. "Not now" sends nothing.
- **The search words come from the diagnosis** (symptom, error codes, device name), never from your own
  sentence. User name, computer name, file paths, network addresses and e-mail addresses are removed.
- **Only official sources:** Microsoft (learn.microsoft.com, support.microsoft.com), plus your computer's or
  device's maker. Maker sites are only offered as links you open yourself. HTTPS only, and every redirect is
  checked against the same list.
- **Nothing from the internet is run or downloaded.** The articles are read only to see whether they recommend
  a fix this app already has (for example "sfc /scannow" or "ipconfig /renew"). That fix then goes through the
  normal path: explanation, your yes, restore point, backup, independent check. Commands and scripts in
  articles are never executed.
- Command line: `--research` (asks first; `--research --allow-network` answers yes for scripts).

## Optional local AI (explains, never repairs)

If you turn it on in Settings (it is **off by default**) and a local model runs on this computer (Ollama),
the AI can:
- understand unclear descriptions (it can only pick from the app's own symptom list);
- write the short summary;
- **"Explain with local AI"**: say in plain words which problem most likely causes the others, and suggest
  repairs **only by name from this app's own safe list** for this diagnosis (never big changes such as
  System Restore or driver rollback).

It **never generates or runs repair code**. Everything it writes passes through a guard that removes any
sentence with a command, code, script, registry key, file path or web address. An answer that is mostly code
is not shown at all. Suggested repairs are only shown; doing one goes through the normal steps with your yes.
The model runs only on this computer (localhost); nothing is sent to an online AI. Command line: `--ai-explain`.

## Recovery USB stick: more tools (1.17)

- **START-HERE.txt and START.cmd** at the top of the stick: simple steps for both uses. On a working PC,
  START.cmd opens the normal app; on a PC that does not start, the text explains the boot menu keys.
- **Fix everything (one YES):** shows the whole list of safe repairs in a safe order (file system, half-installed
  update, system files, crashing driver, boot files), then runs them after one YES. Each repair still saves
  what it changes and is checked afterwards. Refused when a hardware fault (failing disk) is found.
- **Install Windows only when no Windows is found:** never offered when a Windows exists (or a BitLocker-locked
  drive might hold one). It finds the Windows installation USB, offers to rescue the files it finds first,
  shows the disks with a clear warning, and starts Microsoft's own Windows Setup only after you type YES.
- **Make a separate D: drive (split C:):** shrinks C: (Windows keeps at least 30 GB free) and makes a new, empty
  "Data" drive from the freed space only. Nothing is erased; the layout is recorded first; refused on BitLocker
  drives and full MBR disks.
- **Start-up menu entry:** copies the recovery system to the PC's disk and adds "AI Computer Doctor (recovery)"
  to the start-up menu (5 seconds, Windows stays the default), so it works without the stick. Refused on
  BitLocker drives. It can be removed again.
- **Copy files back from Windows.old:** into a separate "Recovered from Windows.old" folder; nothing is
  overwritten, moved or deleted.

## Everyday problems (1.18)

Forgotten PIN or password (explained, never bypassed), sleep, wake and shut-down, USB drives and phones, desktop
icons and File Explorer, blurry text, default apps, activation, games, OneDrive, file sharing, VPN and hotspot.
Chosen from real complaints since 2015: see [REAL_PROBLEMS.md](REAL_PROBLEMS.md).

## Safety

- **Never automatic:** formatting, deleting personal files, disabling security, running unknown
  scripts, removing drivers, resetting Windows. The app contains no code that does these at all.
- **Permission:** every administrative, disruptive or long operation shows what it will do first.
- **Backups and Undo:** registry values, service startup types, DNS settings, proxy settings, startup
  entries, the hosts file and Windows Update folders are backed up before changing.
- **Restore point:** created once per session before the first administrative repair (when running
  elevated and System Protection is on).
- **Explained first:** before every repair the app shows the suspected cause, what will change, the
  risk, how to recover if something goes wrong, and how the result will be checked.
- **Independent verification:** a repair is reported as *fixed* only when evidence that does not come
  from the check that found the problem confirms it: a separate functional test (a secure web page
  opens, a test tone reaches the speaker, the device API reports no problem, the service stays
  running), the repair's own measurement (Windows Update search, Defender scan, free space, files on
  disk), or you confirming the result. Otherwise the result is *Changed, not yet confirmed*, which is
  never counted as a success.
- **Rollback:** if verification fails (including when you say the problem is still there), the change
  is reverted where a rollback exists.
- **Root cause first:** when one fault explains others (a failing disk, a stopped DHCP service, a wrong
  clock, a missing graphics driver, …), the cause is shown and handled first. Problems it explains are
  checked again afterwards instead of being repaired blindly, and risky repairs (such as chkdsk or
  system file repair on a failing disk) are held back on purpose, with the reason shown.
- **Network tests only with permission:** tests that send messages outside this computer (to the
  router, the internet provider and public servers) run only after you allow them, asked once per
  diagnosis. Refusing skips them and nothing is sent. On the command line use `--allow-network`.
- **Crash-safe repair record:** every repair step is written down before it happens. If the app, Windows
  or the power stops in the middle of a repair, the next start says so and offers to undo the
  half-finished change (when the earlier settings were saved).
- **One repair at a time:** a lock prevents two windows repairing simultaneously.
- **No exposed commands:** the user can only trigger the predefined repairs; there is no free-form
  command box.
- **Recovered files never overwrite anything:** Recycle Bin items go back to their folder (renamed
  "(recovered)" if a file of that name exists); snapshot and AutoRecover copies go into a new
  *Recovered files* folder in Documents.
- **Downloads:** the only download (Visual C++ runtime) comes from Microsoft and its Authenticode
  signature is checked to be Microsoft's before it runs.

## Home, doctors and reports

- **Home** offers *Describe a problem*, *Full check-up* and eight doctors: Software, Hardware,
  Security, Performance, Network, Sound & Screen, Devices and the Recovery Centre. A doctor runs only
  the checks of its own areas, then repairs with the usual permission, backup and verification.
- **Reports** lists every saved report (technician, weekly health, medical history) and shows the
  **problems that came back**. *Export medical history* saves the whole record as HTML and JSON.
- **Medical history in repairs:** when a problem was found before, the result says how often, when,
  which repair fixed it last time, and warns that a returning problem may have a deeper cause.
- *Clear history* can keep or also delete the undo backups.

## Testing real repairs safely (Windows Sandbox)

Settings → *Start the sandbox test* (or `python -m aicd --make-sandbox`) starts Windows Sandbox, a
throw-away Windows that is deleted when it closes, with the portable build mapped read-only. Inside
it the doctor breaks four things on purpose (stopped and disabled Print Spooler, adware proxy, camera
blocked, browser homepage policy), then diagnoses them from a normal complaint, repairs and verifies.
Results: `selftest.json` and `console.txt` in the `sandbox-results` folder. The breaking part refuses
to run anywhere except inside Windows Sandbox. Needs Windows Pro/Enterprise with the *Windows Sandbox*
feature turned on (administrator).

## Hardware Doctor

The *Hardware Doctor* page lists the processor, memory (modules and slots), graphics, firmware
(BIOS/UEFI, Secure Boot), motherboard, disks (health, wear, temperature), battery capacity and
temperature sensors - only what Windows actually reports; anything else is shown as *Unknown*.
It reads Windows' hardware error log (WHEA) and Windows Memory Diagnostic results and separates:
**driver or setting problems** (can often be repaired) from **suspected** and **confirmed** hardware
faults (inspection recommended, with the evidence). Software never pretends to fix a broken part.
Hardware questions ("is my RAM faulty", "graphics card problem") run only these checks, and crashes,
sudden restarts and freezes also look at the hardware error log.

### Which driver caused a blue screen

Hardware Doctor → *Read crash dumps* (one administrator prompt; files are only read) or
`--crash-dumps` reads the small dump files Windows saves after a blue screen, with no extra tools. It
shows the stop code and, for crash types that record it, the driver at the crash address and what it
belongs to (for example *nvlddmkm.sys — NVIDIA graphics driver*). A crash inside Windows' own files
is reported as weak evidence, because the real cause is usually a driver, memory or the disk. When
running as administrator, a blue-screen diagnosis reads the dumps automatically. A full analysis still
needs Microsoft WinDbg; the summary says so.

## USB Recovery Doctor (for a Windows that does not start)

**Make the stick:** double-click `MAKE USB STICK` in the program folder, type the number of the stick, then ERASE. Nothing has to be installed. The way
with Microsoft's Windows ADK described below still works and also offers splitting C:.

A bootable USB stick with Windows PE and a text-menu doctor that works on the broken Windows from
outside. It can:
- unlock a BitLocker drive with its recovery key;
- find out why Windows does not start: missing or wrong boot files, a half-installed update,
  Windows' own Startup Repair log, blue-screen dumps (and the driver in them), damaged registry files,
  file-system errors and a disk that reports it is failing;
- repair, each only after you type YES, with a saved copy on the stick first and a re-check after:
  rebuild the boot files (bcdboot), undo a half-installed update (DISM), fix file-system errors
  (chkdsk /f), repair system files (sfc offline), remove the driver that crashes Windows (all drivers are
  exported to the stick first and can be put back);
- rescue personal folders (Desktop, Documents, Pictures, …) to another drive, copying only;
- save a report on the stick.
It never formats, deletes personal files, resets Windows or edits the registry, and each repair is tried
at most twice. A failing disk is reported as hardware: rescue files, then replace it.

**Making the stick** (on a working Windows PC, administrator): install Microsoft's free Windows ADK
(Deployment Tools) and its Windows PE add-on, run `build_exe.bat`, then

```bat
build_recovery_usb.bat        :: makes dist\AIComputerDoctor-Recovery.iso
build_recovery_usb.bat E:     :: also writes the USB stick E: (it is erased; only USB drives are accepted)
```

The same stick also runs the normal program inside Windows (portable mode).

## Linux (early support)

On Linux the same window runs (`python3 -m aicd`, needs Python 3.10+ with tkinter) with checks for
**network** (Wi-Fi switched off or blocked, NetworkManager stopped, no address, no gateway, DNS, no
internet), **disk space** (almost full, read-only file system, too many files) and **sound**
(PipeWire/PulseAudio stopped, muted, volume at zero, no output, no sound card). Repairs follow the same
rules as on Windows: asked first, verified afterwards; administrator steps use the desktop's own
password prompt (pkexec). Health, Hardware Doctor, early warnings and recovery are Windows-only for
now, and the app says so. Linux support has not yet been tested on a real Linux desktop.

## Undo, restore points and technician reports

- **Restore point before big repairs:** before a disruptive system repair (network reset, system file
  repair, firewall reset…) the doctor saves a Windows System Restore point, asking for administrator
  permission if needed. Windows makes at most one per day, so a point from the last 24 hours is reused.
  If none can be made, the repair stops unless you choose *Continue without it*.
- **Undo center** (History & Undo): undo one change, or *Undo this whole session* (newest change first).
  *Open Windows System Restore* starts Windows' own wizard for bigger roll-backs.
- **Report for a technician:** an HTML page per repair session: your description, the computer, every
  check that ran, each problem with the evidence, how sure the diagnosis is (confirmed / probable /
  possible / hardware inspection recommended), what was done, what the re-check showed, changes that
  can still be undone, remaining risks and next steps. User and computer names can be hidden.
  It can also be saved as **PDF** (printed offline by Microsoft Edge, which is part of Windows).
- **Search** the history by any word.

## Offline use

Everything except three clearly labelled optional actions works without internet:

| Needs internet | Why |
|---|---|
| Install driver from Windows Update / install all driver updates | drivers come from Microsoft Update |
| Install the Visual C++ runtime | downloaded from Microsoft |
| Update Defender signatures, Windows Update functional test | contact Microsoft servers |

Network checks naturally test connectivity; when offline they report "no internet" as a finding and
try local repairs (adapter, IP, DNS, proxy, Wi-Fi). Speech input uses Windows' offline recogniser.

## Early warnings

Settings → *Early warnings*. Everything stays on the computer (`history.db` in the data folder).

- **Predictions:** every health check is saved (60 days). With at least two days of history the app
  warns when a drive is filling up (and says in how many days it will be full), when a disk's health
  got worse than Healthy, or when programs crash much more often than before.
- **Windows notifications:** problems and early warnings appear as Windows notifications. The same
  warning is repeated at most once a day (problems) or once a week (early warnings).
- **Start with Windows:** runs a small background watcher at sign-in (`--background`, current user
  only, no administrator rights). Only one watcher runs at a time.
- **Weekly report:** an HTML health report saved in `reports\` (button *Open weekly reports*).
- **Weekly clean-up (off by default):** runs the safe temporary-files clean-up once a week.

## Optional local AI model

Not required — the built-in engine is fully functional. If [Ollama](https://ollama.com) is installed
and running locally with any model, and "Use a local AI model" is on, the doctor asks it (on
`127.0.0.1` only) to map unusual complaints to known symptoms and to word summaries. The model never
chooses or writes commands; all repairs come from the fixed catalogue. No external AI API is used.

## Command line

```bat
python -m aicd                          :: open the application
python -m aicd --diagnose "no sound"    :: read-only diagnosis, prints the report
python -m aicd --diagnose ""            :: read-only full check-up
python -m aicd --repair "no sound"      :: diagnose and apply SAFE repairs only (no prompts)
python -m aicd --health                 :: health snapshot as JSON
python -m aicd --list                   :: list all checks and repairs
python -m aicd --report [N] [--pdf]     :: technician report of session N (default: latest), optionally PDF
python -m aicd --crash-dumps [FOLDER]   :: which driver crashed (reads blue-screen dump files)
AIComputerDoctorPE.exe                  :: USB Recovery Doctor menu (also: python -m aicd --recovery)
python -m aicd --background            :: background watcher (early warnings, weekly report)
AIComputerDoctor.exe --install          :: install for this user (Start menu, desktop, Apps list; no admin)
AIComputerDoctor.exe --uninstall        :: remove it (asks whether to keep history and reports)
AIComputerDoctor.exe --update-from E:\AIComputerDoctor   :: update from a newer build
```

## Building the Windows executable

On a Windows machine with Python:

```bat
build_exe.bat
```

It creates a private virtual environment, installs PyInstaller (build-time only), runs the tests and
produces `dist\AIComputerDoctor\AIComputerDoctor.exe` (with a `version.txt`) plus a portable
`dist\AIComputerDoctor-windows.zip`.

**Three ways to use the build**
- *Portable / USB stick:* copy the `AIComputerDoctor` folder to a USB stick and run it there. On a
  removable drive (or with an empty `portable.txt` next to the exe) history and reports are kept in a
  `data` folder beside the program, so nothing is left on the computer being examined.
- *Install:* Settings → *Install on this computer* (or `--install`) copies it to
  `%LOCALAPPDATA%\Programs\AIComputerDoctor`, adds Start menu and desktop shortcuts and an entry in
  Windows *Apps* for uninstalling. No administrator rights are needed.
- *Update from a USB stick:* put a newer build in `<stick>\AIComputerDoctor\` and press Settings →
  *Update from USB stick*. Only a newer version is accepted; the program closes, is replaced and starts
  again. History and settings are kept.

The included GitHub Actions workflow (`.github/workflows/build.yml`) does the same on GitHub's free
Windows runners on every push, uploads the zip, and also runs a **real read-only diagnosis** on that
Windows machine and uploads its output.

## Project layout

```
aicd/
  __main__.py          command line / entry point
  config.py            paths and settings
  core/                models, PowerShell executor (+UAC elevation), bash runner (shell.py), history DB,
                       logging, technician report (report.py), blue-screen dump reader (crashdump.py)
  platform.py          which operating system; what each one supports
  nlp/                 knowledge_base.json, classifier, optional local LLM bridge
  engine/engine.py     diagnosis → repair → verification → rollback orchestration
  modules/             20 diagnostic/repair modules (audio, network, bluetooth, drivers, performance, recovery, printer, camera, regional, browser, hardware,
                       power, display, system, update, apps, storage, security, input_devices; linux = Linux checks)
  monitor/health.py    background health monitor
  monitor/watch.py     early warnings: history, predictions, notifications, weekly report
  rescue/              USB Recovery Doctor (Windows PE): offline diagnosis/repairs, text menu
  install.py           per-user install, uninstall, update from a USB stick
  sandbox.py           Windows Sandbox repair self-test
  ui/                  Tkinter desktop interface
  assets/              icon
tests/                 unit, scenario and PowerShell tests (fake Windows system in tests/fakes.py)
tools/                 GUI smoke test, catalogue generator, recovery stick builder (make_recovery_usb.ps1)
docs/                  feature status, catalogue, compatibility, architecture, testing report, limitations
install.bat  Start AI Computer Doctor.bat  build_exe.bat  build_recovery_usb.bat  AIComputerDoctor.spec
run.pyw  run_recovery.py
```

## Testing

```bat
python -m unittest discover -s tests
```

184 automated tests: classifier, every analyser (healthy and faulty evidence), 28 end-to-end engine
scenarios against a simulated Windows system, PowerShell parsing/compile checks of every script, and
stubbed runtime execution of key scripts. The PowerShell tests run when `AICD_PWSH` points to a
PowerShell 7 binary. See **[TESTING.md](TESTING.md)** for exactly what was and was not tested, and
**[FEATURE_STATUS.md](FEATURE_STATUS.md)** for every feature marked as real-PC tested, simulated only,
or awaiting real-world testing.

## Compatibility and known limitations

Built for Windows 11 (also designed to run on Windows 10 1809+), x64 and ARM64, using Windows
PowerShell 5.1 which ships with Windows. Development took place without access to a real Windows PC,
so behaviour on real hardware has not yet been verified — read
**[LIMITATIONS.md](LIMITATIONS.md)** before relying on it.

## License

MIT — see [LICENSE](../LICENSE).
