# Testing report

Date: 2026-12-17 · Version 1.2.0

This report states exactly what was tested, how, and what was **not** tested. Nothing here is
claimed as tested unless the test actually ran and passed.

## Test environment

Development happened in a Linux container. **No Windows computer was available.** To get as close to
Windows as possible without one:

- **PowerShell 7.4.6 for Linux** was used to parse every PowerShell script, compile every embedded C#
  class, and execute key scripts with Windows cmdlets/executables replaced by stubs returning realistic
  output.
- A **simulated Windows system** (`tests/fakes.py`) answers every check with realistic healthy data
  and lets tests inject faults and model what each repair changes, so the real engine, analysers,
  verification, rollback, history and UI run end-to-end.
- The **real Tkinter GUI** was driven under a virtual X display (Xvfb) with Python 3.12 / Tk 8.6.

## Automated test results (all passed)

Command: `AICD_PWSH=/path/to/pwsh python -W error::ResourceWarning -m unittest discover -s tests -t .`
Result: **74 tests, OK** (about 18 s). `-W error::ResourceWarning` makes any unclosed file or database
handle fail the run (important on Windows, where open handles lock files).

| Suite | Tests | What it proves |
|---|---|---|
| `test_classifier` | 7 | All 12 example complaints from the specification map to the right area; typos and missing apostrophes ("i cant here anything from my speekers", "wify keeps disconecting"); specific symptoms (connected-but-no-internet, microphone, DNS_PROBE_FINISHED_NXDOMAIN, black-and-white screen, Filter Keys); error codes (update 0x80070002, bugcheck 0x0000001a); "zoom keeps crashing" is an app problem, not a system crash; vague/empty text → broad scan; the new complaints (lost/deleted files, unsaved work, undo an update, brightness stuck or changing by itself, "clear all virus attacks") |
| `test_analyzers` | 24 | Every one of the 49 analysers produces **no false findings** on healthy evidence, does not crash on empty/missing data, and detects at least one injected fault per module; brightness (laptop, external DDC/CI, unsupported, adaptive, disabled monitor), virus-scan escalation and its verification, Recycle Bin/snapshot/AutoRecover/restore-point findings, and the path validators that stop a repair touching anything outside the Recycle Bin or user folders |
| `test_engine` | 28 | End-to-end scenarios (below) |
| `test_powershell` | 3 | Every check/repair/backup/rollback script (wrapped in the real envelope) parses with the PowerShell parser; no PowerShell-7-only syntax or parameters (scripts must run on Windows PowerShell 5.1); every embedded C# class compiles with `Add-Type` and uses only C# 5 features; the envelope passes parameters safely (injection attempt stays data), captures errors and enforces timeouts |
| `test_ps_runtime` | 12 | Real script execution with stubbed cmdlets: service analysis, Device Manager problem codes, `netsh wlan` output parsing, `powercfg` parsing, proxy detection, Windows Update history COM objects, Bluetooth classification, `fsutil`/storage volume parsing; **Recycle Bin `$I` records built byte-for-byte in both Windows formats** (v2 Windows 10/11, v1 Vista-8.1) plus a corrupt one; brightness script (active power plan only, adaptive setting, panel level); restore-point listing and the access-denied case; the screen test sets exactly dark (5%) → bright (100%) → the user's own level |

### Engine scenarios (test_engine)

1. Healthy computer → no findings, no repairs, "healthy" outcome.
2. "No sound" with muted speakers → safe unmute runs automatically and is **verified** fixed.
3. Stopped audio service → administrative repair **asks permission** first.
4. User declines → nothing changes, reported as declined.
5. User declines the UAC prompt → reported as declined, not failed or fixed.
6. DNS failure where flushing DNS does not help → falls back to public DNS, which verifies.
7. Repair that runs but does not fix → **rolled back**, next strategy tried.
8. Repair command succeeds but the problem remains → **not** reported as fixed.
9. Verification cannot run → reported as failed, never as fixed.
10. Same repair failed twice for the same problem in 24 h → skipped (**loop guard**).
11. Vague complaint → broad scan of all areas.
12. Specific complaint → only relevant areas scanned.
13. Hardware fault → reported as "needs attention" with advice; no fake repair.
14. Startup-app repair → user **choice dialog** respected.
15. Runaway process → ends only the chosen process after permission.
16. SFC → custom verification parses the CBS log result.
17. Windows Update reset → verified, then **Undo** restores previous state.
18. History records sessions, problems and attempts.
19. Two repairs at once → second is refused by the **operation lock**.
20. New evidence after a repair → follow-up finding handled (bounded budget).
21. An analyser that throws → that check is reported as failed; the rest of the diagnosis continues.
22. "Brightness stuck" → user picks 75% → level set, read back as 75% → fixed; previous level backed up first.
23. Display driver ignores the brightness change → **not** reported fixed; graphics driver from Windows Update offered next (asks permission).
24. "Accidentally deleted my files" → user picks the item → restored and confirmed gone from the Recycle Bin; snapshot recovery asks permission.
25. "Clear all virus attacks" → full scan finds threats it cannot remove → reported not fixed → offline scan (asks first, restart required).
26. "Go back to a restore point" → user declines → System Restore never runs.
27. "We adjust the level but it not change the brightness" → skips setting the level, reinstalls the monitor device → person answers "No change" → restarts the graphics driver → "Show me again" repeats the test → "Yes" → fixed.
28. Brightness set and read back correctly but nobody confirms the screen changed → "partly fixed", never "fixed".

## Manual / interactive tests performed

| Test | Result |
|---|---|
| GUI smoke test (`tools/gui_smoke.py`) under Xvfb: types "My computer has no sound" against a simulated PC with muted speakers + stopped audio service + unplugged HDMI, accepts the permission dialog | Permission dialog shown for the service repair; both repairs ran and verified; results, health, history, undo and settings pages rendered; no Tk errors. Screenshots in `docs/screenshots/`. Layout issues found (clipped chips, clipped health tile text, clipped Undo button) were fixed and re-checked. |
| Envelope test with real PowerShell 7: parameter injection, error capture, timeout | Passed |
| C# interop classes (Core Audio, input settings, display) compiled with `Add-Type` | Passed |
| `python -m aicd --list` | Lists 49 checks, 72 repairs |
| "Did your screen go dark and then bright?" dialog (Xvfb): rendered, clicking "Yes, it changed" returned that answer | Passed |
| New choice dialog with 40 Recycle Bin items (Xvfb): search box filtered to one item, "Select all" selected only that item, Continue returned exactly its Recycle Bin entry | Passed |
| PowerShell-side safety pattern for Recycle Bin entries: accepts a real `$I` path, rejects a normal file, a `..` path and a `$R` data file | Passed |
| Every repair id referenced by any finding exists in the registry | Passed |

## NOT tested (be aware)

- **Anything on a real Windows computer.** Real cmdlet output, real hardware, real driver states,
  real UAC elevation (`ShellExecuteEx runas`), real Core Audio/display API calls at runtime, real
  System.Speech dictation, real restore-point creation, and the real effect of every repair have
  **not** been observed. The scripts are syntactically valid for PowerShell 5.1 and their parsing logic
  was tested with realistic sample output, but behaviour on real machines may differ.
- **The Windows executable build.** PyInstaller cannot cross-compile from Linux. `build_exe.bat` and
  the GitHub Actions workflow are provided but have not been run.
- Non-English Windows (see LIMITATIONS.md).
- The optional Ollama integration against a real model (the code path is exercised only for the
  "no model available" case).
- Long-running repairs to completion (SFC, DISM, update reset) on real systems.
- Real Recycle Bin restores, snapshot (Volume Shadow Copy) file recovery via `mklink`, Defender full/offline
  scans, System Restore, WMI brightness changes and DDC/CI monitor commands: scripts are parsed, compiled and
  partly executed with stubs, but none has run against real Windows APIs.

## How to complete testing on Windows

The fastest way: push the project to a GitHub repository. `.github/workflows/windows-test.yml` runs on a
free Windows Server runner, executes the unit and PowerShell tests, runs **read-only** diagnoses
(`--health`, full check-up, "no sound", network, slow PC) against that real machine, uploads their
output as the `real-windows-diagnosis` artifact, builds the executable and checks that it starts.

On your own PC (safe, read-only first):

```bat
python -m aicd --diagnose ""
python -m aicd --health
```

Review the output for checks reported as "not run" (script errors) or findings that are clearly wrong,
then try the GUI with a real, harmless problem (e.g. mute the speakers, then type "no sound").

## Real Windows 11 PC test (December 2026)

Run on a real desktop: Windows 11 Enterprise build 26300, Intel H310, 8 GB RAM, HDD + NVMe SSD,
Ethernet only (no Wi-Fi, no Bluetooth adapter), external monitor, standard (non-admin) user,
Python 3.14 and Windows PowerShell 5.1. Only read-only diagnosis was run; no repair was applied.

- Unit tests with `AICD_PWSH` set to Windows PowerShell 5.1: all pass. This includes the real-PowerShell
  script tests, the C# compile tests and the screen-test scripts.
- `--health` works and reports the correct disks, memory, Defender and uptime.
- `--diagnose "full check up"`: all 47 checks run. Before the fixes below, two checks failed and two false
  alarms were shown.
- Complaints tried and judged correct for this PC:
  - "no sound from speakers": nothing wrong found.
  - "internet not working": nothing wrong found; two stopped on-demand services listed as info only.
  - "my pc is very slow": one failing Windows service.
  - "brightness not changing": the external monitor's real brightness (30%) was read over DDC/CI.
  - "bluetooth not working": correctly says the PC has no Bluetooth adapter.

Fixes made from this test:
1. "full check up" was read as "disk full". General check-up wording now runs the full check.
2. The free-space check stopped with "Access is denied" on a protected Windows folder. Protected folders are now skipped.
3. The Recycle Bin check timed out with 3,451 items, and the free-space check was slow for the same reason.
   - Before: about 90 seconds and a time-out.
   - Now: a few seconds. Items are read straight from the file system, and the list no longer slows down as it grows.
4. Network Location Awareness and WLAN AutoConfig were reported as "critical, not running". On this build they
   are set to start only when needed (Manual), so being stopped is normal. They are now shown as info and only
   acted on when the complaint is about that area.

## Version 1.3.0: new areas (simulated only so far)

Printers, webcam, clock, keyboard layout, Windows Search and browser hijacks were added after the real-PC test.
They are covered by healthy-fixture tests, 9 end-to-end scenarios in `tests/test_engine.py` (`EverydayAreaScenarios`)
and the PowerShell 5.1/7 parse test.

They were then run read-only on the same real Windows 11 PC, where every check ran with no errors:
- "my printer is not printing": correctly reports that only virtual printers are installed.
- "camera not working in zoom": correctly reports that no camera is detected (the desktop has none).
- "the time is wrong": the clock was compared online and found correct; it notes the time zone is set by hand.
- "keyboard typing wrong letters": found the 2 installed layouts and offered the layout fix.
- "start menu search not working": the search window responds; it offers an index rebuild.
- "browser homepage changed / pop-ups": no hijack policies, shortcuts or spam notification sites were found.

Fixes from this run:
- The old "several layouts" note duplicated the new layout finding, so it is no longer shown when the new one applies.
- Stopped on-demand (Manual) services are no longer listed at all. Windows starts them itself when they are needed.

No repair in these areas has been tried on the real PC yet.

## Step 3: understanding messy descriptions

- 36 short, broken or misspelled real-world sentences are now a permanent test (`MessyRealWorldText`), for example:
  - "isit could need to clear all virur attack"
  - "cant here anything"
  - "net not working"
  - "printr not print"
  - "pc not starting"
- Before the fixes 31/36 were understood; now all 36 are.
- The fixes:
  - a looser typo match for longer words, only when the first letter is the same;
  - never "correcting" a normal word form (this had turned "starting" into "restarting");
  - sound-alike mistakes ("cant here");
  - more everyday wordings.
- When a description is still unclear, the app now asks one or two simple questions with buttons:
  - First "Which part of the computer is it about?", then for example "What is wrong with the screen?".
  - No answer, or "Check everything", runs the full check-up as before.
  - Covered by `FollowUpQuestionTests`.
- On the real PC: four of the messy sentences were run through the PC copy and all were understood correctly.
  The question window has not been tried on the real PC yet.

## Step 4: early warnings (1.4.0)

Automated (`tests/test_watch.py`): disk-full prediction from 10 days of shrinking free space,
no warning for a stable disk or less than two days of history, disk health getting worse, crash
rate rising, stable warning keys, the same notification not repeated, the weekly report written
once, and HTML escaping in the report. The notification and start-up PowerShell scripts are
parse-checked with the other scripts. Real-PC results are added below when tried.

Real PC (Windows 11 Enterprise, not administrator): a Windows notification was shown
(`notify` returned true), one full watcher round ran (score 100, no warnings) and the HTML report was
saved in `%LOCALAPPDATA%\AIComputerDoctor\reports`. Predictions need two days of history, so they
have not been seen on the real PC yet. "Start with Windows" was not switched on during the test.

## Step 5: safety and trust (1.5.0)

Automated (`tests/test_safety.py`, 13 tests): a restore point is made before a big repair (also
asking for permission when not administrator), no restore point → the person is asked and *Stop*
means the repair never runs, *Continue* runs it, a restore point from the last 24 hours is reused
and only one is made per session, declined permission stops the repair, small changes without
administrator rights get no extra prompt, *Undo this whole session* undoes only that session's
changes newest first, the technician report contains every section and hides names (any letter
case), text is HTML-escaped, search works, and an old 1.4 history database is upgraded in place.
The restore-point PowerShell script is parse-checked with the other scripts.

## Hardware Doctor (1.5.0)

Automated (`tests/test_hardware.py`, 9 tests): healthy hardware gives no problems; a fatal WHEA error
is a *suspected* hardware fault with no software repair; a few corrected errors are ignored, many are
reported; a memory test with errors is *confirmed* (confidence ≥ 0.9); little RAM, a slowed processor
and a graphics device error are reported with the right wording; missing readings show *Unknown*;
the overview runs only the five hardware checks and never a repair; "is my ram faulty" selects the
hardware checks and not unrelated areas. Not yet run on the real PC.

PDF export: the exact command line (headless, own throw-away profile, `--print-to-pdf`) was run with
real Chromium in the Linux build container and produced a valid 12 KB PDF (Chromium there needed
`--no-sandbox` only because the container runs as root). Two automated tests cover the call and the
"no browser" message. Not yet run with Edge on the real PC.

## Problem-based rule and platforms (1.5.0)

Automated: an unclear description that is not clarified runs no checks and asks for more detail
(never a full scan); a full check-up runs only for an empty description, "full check up" or *Check
everything*; checks are selected only for the current operating system (none on Linux yet).

## Home, doctors, reports, medical history (1.5.0)

Automated (`tests/test_medical.py`, 5 tests): a doctor runs only its own areas and repairs within
them; a problem found three times is recognised ("found 2 time(s) before", the repair that fixed it,
"keeps coming back"); medical history exports as HTML and JSON; the report list; clearing history
keeps undo backups unless asked. GUI smoke test (`tools/gui_smoke.py`, real Tk under a virtual
display on Linux with the simulated Windows backend): Home, Diagnose, permission dialog, results,
Health, History, Hardware Doctor, Reports, Settings and a Security Doctor run - no errors, and the
Security Doctor ran only security and browser checks. Not yet run on the real PC.

## Windows Sandbox self-test (1.5.0)

Automated (`tests/test_sandbox.py`, 5 tests): the self-test refuses outside Windows Sandbox and runs
no script; sandbox detection needs both Windows and the sandbox account; each scenario's complaint
reaches the area whose check finds the problem; the runner records results; the .wsb file maps the
build read-only and escapes paths. The break scripts are parse-checked. **Not yet run in a real
Windows Sandbox:** on the test PC (Windows 11 Enterprise) virtualization is on in the firmware but
the Windows Sandbox feature is not installed, and turning it on needs an administrator.

## Install, portable mode and USB update (1.6.0)

Automated (`tests/test_install.py`, 8 tests, temporary folders and a fake PowerShell): install copies
the build but not a portable stick's `data` folder or `portable.txt`, writes the Apps entry with an
uninstall command, and refuses without a build; uninstall keeps history unless asked; USB builds are
found only with an exe and a `version.txt`; update accepts only a newer version and excludes `data`;
portable mode puts data beside the program. The shortcut script is parse-checked. The Settings section
was checked in the GUI smoke test. **Not yet run on the real PC:** the actual install, shortcuts,
uninstall, the update hand-over (robocopy after the program closes) and a real USB stick.

## Blue-screen dump reader (1.7.0)

Automated (`tests/test_crashdump.py`, 8 tests) on **synthetic** dumps built to the documented 64-bit
header layout: stop code, parameters and time; the driver at the crash address for stop codes whose
parameters hold a code address; drivers on the crashed stack (Windows' own files left out); two
possible driver-list layouts; a damaged driver list names no driver; app-crash, 32-bit, kernel and
unknown files are refused with a reason; findings for a third-party driver, a Windows file, and
"no driver can be named". **Not yet tested on a real Windows dump file.** The header fields are
documented; the driver-list layout of small dumps is not, so the reader checks every entry and names no
driver if the checks fail. The test PC needs administrator rights to read `C:\Windows\Minidump` and
may have no dumps at all.

## Linux early support (1.8.0)

Automated (`tests/test_linux.py`, 16 tests): the bash runner with **real bash** (parameters cannot be
executed even with `;`, `$( )` and backticks in them; sections; `fail`; time-outs; no password prompt
means a clear refusal); every Linux script passes `bash -n`; network, disk and sound analysers on
healthy and faulty samples (the Trash is never emptied automatically; a hardware Wi-Fi switch gets no
software repair); engine runs with the platform set to Linux: "no sound" unmuted and verified, a DNS
repair asks permission and makes no restore point, a full check-up runs only Linux checks, and a
problem whose checks cannot run is reported as **"Could not be checked"**, never as healthy.

Real run on a Linux server container (not a desktop): the three checks ran read-only from the command
line and in the window. The disk check read real data. The container has no `ip` and no `pactl`, so the
network and sound checks correctly reported "could not run". **No Linux repair has been run on a real
Linux desktop yet.**

## USB Recovery Doctor (1.9.0)

Automated (`tests/test_rescue.py`, 16 tests) on a **simulated** broken Windows (temporary folders as
C:, the EFI partition and the USB stick; bcdedit, bcdboot, dism, chkdsk, sfc, manage-bde, reg and
robocopy faked): finding Windows, its edition and users (the offline registry is unloaded again); a
healthy Windows gives no issues; missing boot entry rebuilt with the old BCD saved; half-installed
update undone with pending.xml saved; nothing runs when the person does not type YES; chkdsk repair and
the two-attempt limit; crash driver found from a dump, removed only after every driver was exported,
and put back; sfc "ran" is not "fixed" until the re-check agrees; Startup Repair log; damaged registry
files get advice only; a SMART failure is hardware advice only; BitLocker key format and unlock; file
rescue copies only and refuses the broken drive as target; repairs refuse to run inside a running
Windows; the whole menu flow and the report on the stick; reports go next to the built program. The
stick builder script is parse-checked and checked for its USB-only and type-again safeguards.

**Not yet done:** building the stick (needs the Windows ADK on a Windows PC), starting a computer from
it, and any repair on a real broken Windows. Whether the built console program runs in every Windows
PE version is not yet known.
