# Feature status: implemented, simulated, awaiting real-world testing

Version 1.20.0. Development continues in phases from the audit (docs/AUDIT.md); each phase is recorded below.

How each feature has been tested:
- **Real PC**: run on the real Windows 11 test computer (the test PC). Most of these were read-only runs.
- **Automated**: unit and scenario tests against a simulated Windows or Linux system (356 tests, all passing; 2 need a real model or internet and are skipped by default).
- **Simulated only**: works in tests and on simulated systems, but has not run on real hardware yet.

Every feature below is implemented and covered by automated tests. The last column shows what real-world
testing is still needed.

## Windows desktop application

| Feature | Real PC | Still to test in the real world |
|---|---|---|
| Problem description → targeted checks (full check-up only when asked) | Yes (read-only) | Problem computers with real faults |
| Messy wording, typos, follow-up questions | Yes | — |
| Root cause ranking, confidence, evidence | Yes (read-only) | Real faults |
| Repairs with consent, backup, verification, rollback, loop guard | No repair on the test PC (you reported a brightness problem solved on another computer; not recorded in detail) | Every repair on real faults |
| Restore point before big repairs | No | Needs administrator and System Protection on |
| Undo one change / a whole session; System Restore button | No | Real undo after real repairs |
| Early warnings, notifications, weekly report, background mode | Yes | Long-term run over days |
| Computer Health page, health score | Health snapshot (`--health`) yes; the page itself no | The page on Windows |
| Hardware Doctor (inventory, WHEA errors, memory test, disks, battery, temperatures, fans) | No | Desktops and laptops of different makers |
| Blue-screen dump reader (stop code, driver at crash address) | No | Real dump files (needs a computer with blue screens) |
| Security checks (Defender, firewall, suspicious processes, browser hijack) | Yes (read-only, full check-up and browser complaint) | Infected / hijacked test machine |
| Recovery centre (Recycle Bin, Previous Versions, AutoRecover, System Restore) | Recycle Bin read-only (3,451 items) | Real lost files |
| Home with 8 doctors, Reports page, History & Undo, Settings | No (checked on Linux with a virtual display) | Real Windows screen sizes and scaling |
| Technician report HTML, PDF via Edge, medical history export | No (PDF tested with Chromium on Linux) | Edge on Windows |
| Search history, "found before / last fixed by" | No | Real history over time |
| "Could not be checked" instead of "healthy" when checks cannot run | Automated only | — |
| "Won't start" complaint points to the USB Recovery Doctor | Automated only | — |
| Install for this user, uninstall, Start menu / Apps entry | No | Install and uninstall on a real PC |
| Portable mode on a USB stick, update from a USB stick | No | Real USB stick |
| Windows Sandbox repair self-test (4 scenarios) | No (Sandbox not enabled on the test PC) | A PC with Windows Sandbox turned on |
| Voice input | No record of a real test | Microphone and Windows speech on a real PC |
| Optional local AI model (Ollama) | No model installed | A PC with Ollama |

## USB Recovery Doctor (Windows PE)

| Feature | Tested | Still to test in the real world |
|---|---|---|
| Find Windows installations, edition, users | Simulated | Real disks |
| BitLocker unlock with recovery key | Simulated | Encrypted test disk |
| Diagnosis: boot files, half-installed update, Startup Repair log, crash driver, registry files, file system, failing disk (SMART) | Simulated | Real broken Windows (best in a virtual machine first) |
| Repairs: rebuild boot files, undo update, chkdsk /f, offline sfc, remove crashing driver (with export and put-back) | Simulated | Real broken Windows in a virtual machine, then a real PC |
| Copy-only file rescue to another drive | Simulated | Real disk with user files |
| Reports and backups on the USB stick | Simulated | Real FAT32 stick |
| Console program AIComputerDoctorPE.exe in the build | Build specification only (CI runs it on Windows once built) | Start inside Windows PE |
| Stick builder (ADK, Windows PE add-on, ISO, USB with USB-only and type-again safeguards) | Script syntax checked | Build the ISO; start a virtual machine from it; then write a stick |

The physical USB stick has **not** been created or formatted, as requested.

## Linux (early support)

| Feature | Tested | Still to test in the real world |
|---|---|---|
| Bash runner (safe parameters, pkexec elevation) | Real bash (container) | pkexec prompt on a desktop |
| Network, disk, sound checks | Real read-only run in a Linux container (disk data real; no network or sound tools there) | Ubuntu / Fedora desktop |
| 10 Linux repairs | Simulated | Linux desktop with real faults |
| Window on Linux (Windows-only pages say so) | Virtual display | Real desktop |

## Not possible in software (by design, reported as advice)

Failing disks, faulty RAM, worn batteries, broken fans or ports, hardware Wi-Fi switches, damaged
registry files (System Restore is advised), files already encrypted by ransomware.


## Phase 1 (1.10.0): independent verification and explained repairs

| Change | Tested how | Real Windows PC |
|---|---|---|
| Card before every repair: cause, change, risk, recovery, verification method (dialog, activity log, command line) | Automated: every one of the 94 repairs produces a complete card; card appears before the repair runs; GUI rendered on Linux (virtual display) | **Not yet** (the PC was not connected) |
| "Fixed" needs independent evidence; otherwise "Changed, not yet confirmed" (never counted as success, not used for learning) | Automated scenario tests on the simulated Windows | Not yet |
| Network probe: secure page www.microsoft.com must answer 200-399 | Automated, **and the real script ran in PowerShell 7 on Linux** (it correctly rejected a proxy's 403 reply) | Not yet on Windows PowerShell 5.1 |
| Service probe: service still running 8 seconds later (.NET ServiceController) | Automated (simulated) | Not yet |
| Device probe: problem code via `Get-PnpDeviceProperty` (a different API from the check) | Automated; script parsed and ran in PowerShell 7 on Linux (no devices there) | Not yet |
| Audio probe: quiet 1.5 s test tone, peak level measured on the default speaker | Automated; its C# code **compiled** in PowerShell 7 on Linux. The sound measurement itself needs Windows audio | **Not yet: the most important real-PC test of this phase** |
| Person's confirmation ("Is this problem gone now?"); "No" undoes the change | Automated | Not yet |
| Probe fails → next repair is tried | Automated | Not yet |
| Technician details option (ids, verification method per attempt) | Automated GUI smoke (virtual display) | Not yet |
| Honest wording: "Restart needed to finish" instead of "Fixed – restart needed" | Automated | Not yet |

Known risks of this phase:
- **More questions:** repairs without a functional probe now ask "Is this problem gone now?" (up to 52 of 84 Windows repairs; 16 have a functional test, 16 measure their own result).
- **Audio probe needs real hardware:** the test tone is audible, and on some sound drivers the level meter may stay at zero even when sound plays. If so, the result becomes "not fixed" or falls back to asking you. This must be checked on real hardware.
- **Network probe needs Microsoft:** it contacts www.microsoft.com after network repairs. On networks that block it, the result is "not fixed" even when other sites work.

## Phase 2 (1.11.0): root cause across findings, crash-safe repair record

| Change | Tested how | Real Windows PC |
|---|---|---|
| 19 cause→effect rules (failing disk, faulty RAM, hardware errors, overheating, wrong clock, full drive, pending restart, malware, missing graphics driver, crashing driver, audio/DHCP/DNS/WLAN/print/update services, network layers) | Automated: every rule names only findings that really exist in the checks; ordering and grouping unit tests | **Not yet** (PC offline) |
| Cause repaired first; explained findings re-checked and reported "gone after its cause was repaired" instead of being repaired | Automated scenario: stopped DHCP service → no address → internet down | Not yet |
| Risky repairs held back while a hardware cause is present (e.g. no chkdsk / SFC / DISM / update reset on a failing disk) | Automated scenario: failing disk + file system errors | Not yet |
| A symptom that remains after its cause is fixed is repaired on its own | Automated scenario (DNS service + DNS failure) | Not yet |
| Root cause shown on result cards and in the technician report | GUI smoke (virtual display); report unit tests | Not yet |
| Repair journal: each step (starting, backed up, running, ran) saved before it happens; entry closed with the outcome | Automated | Not yet |
| On start (window and command line) interrupted repairs are offered for undo; nothing happens without an answer | Automated (simulated crash: journal entry left open by a dead process) | Not yet |
| Stale repair lock from a crashed process is cleared at once (was: after 3 hours) | Automated (POSIX process check); the Windows process check uses OpenProcess and is **untested on Windows** | Not yet |

Known risks of this phase:
- **Rules are general:** each rule is a general cause-and-effect pattern, not proof. A finding can have a different cause than the rule says. The app words these as "most likely caused by", and a symptom that stays after its cause is fixed is still repaired on its own.
- **Held back on purpose:** holding repairs back on a failing disk means file system errors stay unrepaired until the disk is replaced or the files are copied. This is deliberate, to protect data.
- **Admin repairs:** an interrupted repair that ran as administrator may still have been running in its own window when the app stopped. Undo is only offered after the app's own process has ended.

## Phase 3 (1.12.0): network fault locator, permission for network tests

| Change | Tested how | Real Windows PC |
|---|---|---|
| New check "Where the connection breaks": 20 rounds of parallel pings to router, provider's first hop (TTL-limited ping), 1.1.1.1 and 8.8.8.8; TCP fallback; DNS timing (your server vs 1.1.1.1); secure web timing | **Real script run in PowerShell 7 on Linux** with only the Windows network cmdlets stubbed: real pings, real TCP connect, real HTTPS request (blocked by this server's proxy, reported as such) | **Not yet** (PC offline; Windows PowerShell 5.1 not tried) |
| Blame by layer: loss before the router (this PC's Wi-Fi/cable), uneven delay to router, loss/slowness after the router (provider: marked as outside this PC), slow DNS | Automated: 11 analysis cases incl. routers that ignore ping and networks that block ping | Not yet |
| Layer-by-layer summary on the results ("✔ Wi-Fi to the router: 0% lost, 3 ms …") | Automated + real run above | Not yet |
| Slow DNS → public DNS repair, verified by the web probe and a new measurement; old DNS saved for undo | Automated scenario | Not yet |
| Root-cause rules: weak Wi-Fi → local loss → everything beyond the router | Automated | Not yet |
| Permission once per diagnosis for every check that sends traffic outside the PC (locator, connectivity test, Linux network check); refusal sends nothing | Automated | Not yet |
| `--allow-network` for the command line | Manual run of `--help` | Not yet |

Known risks of this phase:
- **Extra question:** the internet connectivity test, which used to run without asking, now needs permission too. If you refuse, hard failures (no gateway, DNS down) are found only from local data.
- **Measurement time:** one measurement takes 6–30 seconds (longer when targets do not answer, because each lost message waits 1 second).
- **Wi-Fi details need Location permission:** on Windows 11 24H2 and later, the Wi-Fi signal and channel come from `netsh` and need Location permission. Without it, the ladder simply shows no signal value.
- **Thresholds are generic:** 5% loss, 100 ms to the router, 150 ms to the internet and 30 ms jitter are reasonable defaults, not tuned to this PC (the "normal for this PC" baseline is a later roadmap item).

## Phase 4 (1.13.0): monitoring off by default, named start-up delays, change timeline

| Change | Tested how | Real Windows PC |
|---|---|---|
| Background monitoring off by default; turn on / pause 1 h / pause 24 h / pause until resumed / turn off; list of what is checked | Automated (state, timed pause end, saved choice, background watcher stops when off and skips rounds when paused, in-window monitor skips when paused) + **buttons clicked in the real app window** on a Linux virtual display | Not yet (PC offline) |
| Old settings migrate to "off" unless the person had chosen to keep watching after sign-in | Automated | Not yet |
| Start-up delay culprits from Windows' own start-up performance log (events 101–110), grouped over 30 days; startup-program culprits offered for reversible disabling, drivers/services get advice | Automated (5 cases) + script run in PowerShell 7 on Linux (log absent there, so no real events read) | Not yet: **no real start-up event has been read yet** |
| Change timeline (driver installs, Windows updates, Windows Installer programs, Uninstall dates) and "problems started soon after X" link | Automated (7 cases incl. engine run) + script run in PowerShell 7 on Linux (logs absent) | Not yet: **no real event log has been read yet** |
| Plural phrases understood ("blue screens", "bluescreens") | Automated | n/a |

Known risks of this phase:
- **Event fields not seen on a real PC:** the start-up delay and driver-install events are read by field name (`Name`, `FriendlyName`, `DegradationTime`, `DriverDescription`). These names follow Microsoft's event schema but have not been seen on a real PC in this project yet. If a name differs, that part shows nothing; it cannot report something false.
- **Log access without admin:** the Diagnostics-Performance log may need administrator rights on some PCs. Without them, the culprit list is simply empty.
- **A link in time is not proof:** the timeline can point at an innocent update that happened to arrive just before an unrelated fault. The text says so, and nothing is changed automatically.
- **Fewer health warnings for people who never turned monitoring on:** the Health page is still read once when the app opens.

## Phase 5 (1.14.0): driver rollback with confirmation, restore point, recorded state, independent check

| Change | Tested how | Real Windows PC |
|---|---|---|
| New check: devices with a problem code or a driver changed in 30 days, with older signed packages in the driver store (`pnputil /enum-devices /drivers`) | Automated (parsing: current/newer/unsigned/non-store/unreadable packages left out; when to offer) + scan script run in PowerShell 7 on Linux (no devices there) | **Not yet: pnputil output never read on a real PC** |
| Repair "Go back to the previous driver": explicit yes always (disruptive), restore point first, current driver recorded first, forced install of the older store package (`UpdateDriverForPlugAndPlayDevices`), undo puts the recorded driver back | Automated engine scenarios: order restore point → backup → change; refused without a yes; driver did not change → failed + undone; changed but device still broken → partial; restart needed | **Not yet: no driver has been rolled back on a real PC** |
| Safety checks in the script: package name must be `oemNN.inf` in the driver store; stops if the driver changed since the check | **Real script run in PowerShell 7 on Linux** with stubs: both refusals happen before anything is changed | Not yet |
| Independent verification: the device is re-read with a targeted query (new engine option: verify checks can be re-run for one device) and Windows' device API is asked | Automated | Not yet |

Known risks of this phase:
- **pnputil text is read by its English labels** ("Driver Name", "Driver Version", "Signer Name") and US date format. On Windows in another language, or with other date formats, no older driver is found and nothing is offered (safe, but the feature is missing there).
- **The older driver is installed for every device with the same hardware ID** (usually just one), the same way Windows installs drivers.
- **Windows Update may later reinstall the newer driver.** Stopping that (a driver update block) is not done, to stay away from sensitive settings.
- **Not tried on real hardware yet.** Until it has been tested on a PC that may be changed, treat it as unproven.

## Phase 6 (1.15.0): online research in official sources, with permission each time

| Change | Tested how | Real Windows PC |
|---|---|---|
| Permission before each research session, showing the words sent and the sites used; refusal or no answer sends nothing | Automated | Not yet (PC offline) |
| Search words from the diagnosis only; personal data removed (user/computer name, paths, IPs, MACs, e-mails, long numbers) | Automated | n/a |
| HTTPS only, allow-list (Microsoft + this computer's/devices' makers), redirects checked, 2 MB limit, 15 s timeout | Automated (incl. blocked redirect, look-alike host) | n/a |
| **Real searches of Microsoft Learn** from this server: results returned and all on allowed hosts; for "Windows Update fails to install" Microsoft's own article was read and led to the catalogue repairs SFC and DISM | **Real internet test** (`AICD_ONLINE=1`) from the development server | Not yet from your PC |
| Article text read (markup removed, scripts dropped) only to match known fixes in this app's catalogue; suggested fix runs through explain → yes → restore point → backup → independent check; declining changes nothing | Automated | Not yet |
| Results section with "Open" links and the maker's support search link | Drawn in the real app window (Linux virtual display) | Not yet |
| `--research` on the command line | Manual run of `--help` | Not yet |

Known risks and limits of this phase:
- **Search quality for home-user problems is limited.** The free Microsoft Learn search mostly covers technical documentation. For "DNS not responding", "no sound" and "Store will not open" it returned general pages with no matching fix, so often only links are shown. support.microsoft.com articles are only found when Learn links to them.
- **Matching is by phrases.** A general article may mention a fix (such as SFC) that is not the best one. That is why each suggestion is limited to this app's tested repairs, shown with its source, needs a yes, and is checked independently afterwards.
- **English only:** searches and phrase matching use English (en-us) pages.

## Phase 7 (1.16.0): optional local AI that explains but never repairs

| Change | Tested how | Real Windows PC |
|---|---|---|
| Local AI off by default (opt-in in Settings) | Automated | Not yet (PC offline) |
| Guard on all AI text: sentences with commands/code/scripts/registry/paths/web addresses removed; mostly-code answers dropped; length limit; normal words like "Wi-Fi", "start-up", "net effect", "format is NTFS" kept | Automated (20+ attack and normal-text cases) | n/a |
| AI may recommend only repairs already offered for this diagnosis, and never disruptive ones; other ids are ignored; nothing it writes is run | Automated (incl. "runs nothing on the computer") | Not yet |
| "Explain with local AI" results section (with guard details in technician mode); `--ai-explain` | Drawn in the real app window (Linux virtual display) | Not yet |
| **Real model:** Qwen2.5 0.5B (llama.cpp, CPU) behind an Ollama-compatible test server on the development server | **Real model test**: it explained "no sound" correctly from the facts; it mapped an unclear sentence to "no_sound"; a prompt-injection fact made it write commands 3 times out of 3, and the guard showed none of them | **Not with Ollama itself** (its download was blocked here), and not on your PC |

Known risks and limits of this phase:
- **Small models explain loosely** and did not use the "ACTION:" suggestions in the real test, so suggested repairs may often be empty. Larger models (for example 3B–8B) should do better but were not tested.
- **The guard is a pattern filter.** It is strict (it may remove an innocent sentence), and it is the last line, not the only one: the AI has no way to run anything, and suggestions are limited to the app's own tested repairs with your yes.
- **Ollama itself was not tested here,** only an Ollama-compatible server with a real model. The HTTP calls are the same.

## USB recovery batch (1.17.0)

| Change | Tested how | Real computer |
|---|---|---|
| START-HERE.txt / START.cmd on the stick (copied by the build and USB scripts) | Automated (contents, plain ASCII, helper changes nothing); USB script still parses in PowerShell | **Not yet: no stick has been made** |
| Fix everything with one YES (safe order, stops after a failed file-system repair, refused on hardware faults) | Simulated broken Windows: 3 problems repaired in order, boot configuration saved first, re-check clean; no YES = nothing runs | Not yet |
| Windows install only without Windows: refused when a Windows or a locked BitLocker drive exists; finds the installer; rescue offered first; disks and warning shown; Setup started only after YES | Simulated (incl. order "rescue, then setup" and "no YES = not started") | **Not yet: Windows Setup has never been started from it** |
| Split C: into C: + empty "Data" drive (Resize-Partition, then New-Partition piped to Format-Volume of the new partition only); limits; layout recorded; checked afterwards | Simulated storage commands | **Not yet: no real disk has been split.** Try it first on a PC whose files are backed up |
| Start-up menu entry (boot.wim ramdisk entry in the PC's boot store, Windows stays default), removal, BitLocker refusal | Simulated bcdedit | **Not yet: not started from a real boot menu** |
| Windows.old copy-back into a separate folder, no overwrite | Simulated, with real file copies in temporary folders | Not yet |
| Recovery menu built from what the PC has (install only without Windows, Windows.old only when present) | Automated | Not yet |

Known risks of this batch:
- **None of it has run on a real PC or in real Windows PE yet.** The commands follow Microsoft's documentation (Resize-Partition, New-Partition, Format-Volume, bcdedit ramdisk entries, Windows Setup), but only simulations were tested here.
- **Disk split:** shrinking can be limited by files Windows cannot move (the offered maximum comes from Windows' own "supported size"). A power cut during shrinking is the main risk; files should be backed up first, and the menu says so.
- **Start-up menu entry** uses about 0.5–1 GB on C:. Some PCs with unusual firmware may not start a RAM-disk entry; the stick still works then.
- **Windows Setup** is Microsoft's own program; once it is open, the choices made in it (such as deleting partitions) are outside this app's control. The warning says this before it opens.

## Real problems since 2015 (1.18.0) - details in REAL_PROBLEMS.md

| Change | Tested how | Real Windows PC |
|---|---|---|
| 23 new complaint types, 9 checks and 18 repairs for everyday problems no module covered | Automated (every finding, undo, refusals, 5 complaints end to end, each also with a repair that changes nothing) + sleep, USB and sharing scripts run in PowerShell 7 with realistic Windows answers | **Not yet** |
| Understanding measured on 159 real, sourced complaints from every year 2015-2026 | Automated | n/a |
| Wrong spelling corrections fixed ("causing" became "crashing", "hotspot" became "Wi-Fi"); "after the update" no longer hides what is broken | Automated | n/a |

Known risks: the new repairs change Windows settings that were only simulated here; try them first on a PC that may be changed. Activation retry and OneDrive use the internet.

## First tests on real Windows machines (1.18.1)

Run by `.github/workflows/windows-test.yml` on GitHub-hosted **Windows Server 2025** machines, as administrator. The
machines are deleted after each run. No personal computer was used.

| Test | Result |
|---|---|
| Automatic tests under Windows | 341 run, 37 of them skipped there (they need PowerShell 7 or Linux and run elsewhere) |
| Every Windows check for real | 75 of 75 run (1.18.0: 73) |
| Break a setting, let the doctor repair it, measure the setting separately, undo it | 10 settings: sleep, wake timers, Fast Startup, desktop icons, previews, smooth text, USB write protection, USB storage, game recording, Game Mode |
| Break something, repair it, diagnose again | print spooler, broken proxy, blocked camera, hijacked browser homepage |
| A USB repair pointed at the computer's own disk | Refused |
| Build; program opens and stays open; recovery program starts | Passed |

Faults that only the real machines showed, all fixed in 1.18.1:
- Leftover enrollment entries made an ordinary computer look like a company computer, so a hijacked browser was not repaired.
- The Defender check failed when no scan had ever been run.
- The check for suspicious programs failed when the app was started from PowerShell 7.
- Explorer wrote the old value back after "Show desktop icons". The repair now uses the desktop itself.
- A correct internet repair was called "partly fixed" when www.microsoft.com refused that network.

**Not shown by this:** Windows 11 Home/Pro (the machines run Windows Server), a standard user with permission prompts,
real sound, Wi-Fi, Bluetooth, brightness, battery, printers, cameras, USB sticks, driver rollback, the recovery USB stick,
disk split and Windows Setup.

## Recovery USB on a real virtual disk, and three Windows systems (1.19.0)

`.github/workflows/usb-test.yml` makes a real disk (GPT, EFI partition, NTFS) holding Microsoft's small Windows (Windows PE), breaks it,
and lets the recovery doctor repair it with Microsoft's own tools. All 13 tests pass:

- a working disk is not called broken;
- boot files deleted; start-up partition empty and without a drive letter; boot configuration damaged; Windows missing from the boot
  menu; "Fix everything" with one YES;
- file system repair; start-up menu entry added and removed; C: split with the files intact; files copied back from Windows.old;
  files rescued to another drive; drivers listed; Windows Setup refused because a Windows exists.

Faults it uncovered, all fixed: missing boot files could not be repaired; with two disks the wrong start-up partition could be chosen;
the recovery stick could be mistaken for the computer; a stray drive letter was left behind; the old boot configuration was not
really saved.

`windows-test.yml` now runs on **Windows 11** (ARM), Windows Server 2025 and Windows Server 2022 (same core as Windows 10 21H2): all tests,
all 75 Windows checks, and the break-and-repair tests, now with public DNS set and put back. The Windows 7 build opens on Windows Server
2022; it has never run on Windows 7.

A virtual PC (QEMU, UEFI) whose boot files were deleted was started from a virtual USB stick made by the shipped script. The doctor opened by
itself, found the cause, repaired it after "Fix everything" and YES typed on the keyboard, and the PC then started from its own disk.
This test found that the first PowerShell start can take longer than the old time limit in the recovery system; the start-up partition is
now found without PowerShell.

**Not shown yet:** a real computer started from a real stick, Secure Boot, half-installed updates, crashing drivers, damaged registry files, BitLocker, old BIOS
computers, and any real computer that does not start.

## USB stick with a double-click (1.20.0)

| Change | Tested how | Real computer |
|---|---|---|
| `MAKE USB STICK.cmd`: uses Windows' own recovery system (Windows RE); no installation or download | Run on a GitHub-hosted Windows Server 2025 with a 64 GB virtual stick. A virtual PC with deleted boot files was started from it, repaired by keyboard and started from its own disk again | **Not yet: no physical stick, no Windows 10 or 11 PC** |
| Files of the PC unchanged by the rescue | Four files compared byte for byte before and after, with both kinds of stick | Not yet |
| Without PowerShell on the stick "split C:" is hidden and the disk's health report is named as not read | Automated + seen in the virtual PC | Not yet |

Known risks: PCs whose recovery system was removed cannot make a stick this way (the tool says so). A stick made on an old Windows may not know the
storage of a very new PC. Older BIOS computers and Secure Boot were not tested.
