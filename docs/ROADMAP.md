# Roadmap and honest status

This file maps the *Ultimate Master Development Prompt* (December 2026) to what is actually built.
"Built" means the code exists, is wired into the app and has automated tests. "Real PC" means it was
also run on a real Windows 11 computer. Anything else is labelled planned.

## Status by area (version 1.9.1)

| Area | Status | Notes |
|---|---|---|
| Problem-based (targeted) diagnosis | Built, real PC | Description → symptoms → only the checks for those areas. A full check-up runs only when asked (empty description, "full check up", or *Check everything*). Since 1.5.0 an unclear description that the person does not clarify checks only the likely areas, or nothing, never everything. |
| Natural language (typos, slang, follow-up questions) | Built, real PC | Local knowledge base and classifier; an optional local Ollama model only helps with wording. |
| Root-cause ranking with confidence | Built | Findings carry evidence and confidence; reports show confirmed / probable / possible / not enough evidence / hardware inspection recommended. |
| Repair engine (consent, backup, verify, rollback, loop guard) | Built | 85+ repairs. A repair counts as fixed only when the re-check confirms it. |
| Restore point before big repairs | Built (1.5.0) | Simulated in tests; not yet run on the real PC (needs administrator). |
| Undo center | Built (1.5.0) | One change or a whole session; Windows System Restore wizard button. |
| Technician report (HTML + PDF) | Built (1.5.0) | PDF is printed offline by Edge in headless mode with a throw-away profile. |
| Searchable history / medical history | Built (1.5.0) | Search, repeated-problem list, "found N times before, last fixed by …" in results, HTML/JSON export, delete with or without undo backups. |
| Early warnings and weekly report | Built, real PC | Disk-full prediction, disk health change, crash rate; notifications; background mode. |
| Software areas | Built (Windows) | Apps/crashes/runtimes/installer, services, drivers, updates, system files, shell, browser hijack, search, printer, time, keyboard. |
| Hardware areas | Built (1.5.0), not yet on the real PC | Hardware Doctor page: CPU/RAM/GPU/board/firmware identity, disks, battery, temperatures, WHEA hardware errors, memory test results; confirmed / suspected / unknown. Fans are shown when the computer reports them to Windows, otherwise "unknown" (1.9.1). Peripherals are covered by the Devices, Sound & Screen and Network doctors. |
| Security | Built (Windows) | Defender, firewall, suspicious processes, browser policies/shortcuts. Never claims a computer is clean. |
| Crash investigation | Built (1.7.0), dump reader not yet on a real dump | App crashes, BSOD/unexpected shutdown events, and a built-in reader for blue-screen dump files: stop code, parameters and the driver at the crash address (for stop codes that record it). Only tested on synthetic dumps. |
| Recovery centre | Built | Recycle Bin, Previous Versions, Office AutoRecover, System Restore. |
| Boot and startup | Built (1.9.1) | Inside Windows: startup programs, slow start-up, shell. A "won't start" complaint points to the USB Recovery Doctor, which handles a Windows that does not start (boot files, updates, drivers, disk) from Windows PE. |
| Cross-platform (Linux) | Early support (1.8.0), not yet on a Linux desktop | Bash runner (parameters only as environment variables, pkexec for administrator steps). Linux checks: network (adapters, Wi-Fi blocks, NetworkManager, address, gateway, DNS, internet), disk space / read-only / inodes, sound (PipeWire/PulseAudio, mute, volume, no output, no sound card), with 10 repairs. Health, hardware, early-warning and recovery pages stay Windows-only. |
| UI sections | Built (1.5.0) | Home with 8 doctors, Diagnose a Problem, Computer Health, Hardware Doctor, Reports, History & Undo, Settings. Screens checked with the GUI smoke test (Linux, virtual display). |
| Windows Sandbox test runs | Built (1.5.0), not yet run | 4 break → diagnose → repair → verify scenarios, refuses outside the sandbox. The test PC supports virtualization but Windows Sandbox is not turned on (needs administrator). |
| Installer, portable mode, USB update | Built (1.6.0), not yet on the real PC | Per-user install without admin (shortcuts, Apps entry, uninstall), automatic portable mode on a USB stick, update from a newer build on a USB stick. |
| USB Recovery Doctor (Windows PE) | Built (1.9.0), not yet run in Windows PE | Text-menu doctor for a Windows that does not start: BitLocker unlock, boot files, half-installed updates, Startup Repair log, crash driver, registry files, file system, failing disk; 5 repairs with backups on the stick and re-checks; file rescue; reports. Stick builder uses Microsoft's free ADK + Windows PE add-on. Tested on a simulated broken Windows only. |

## Development status

All planned development is complete as of version 1.9.1. What remains is testing (below); every
feature's test state is listed in [FEATURE_STATUS.md](FEATURE_STATUS.md).

## Order of the next work (testing only)

7. Full final test campaign (automated, real PC read-only, simulated) with a test report.
8. Real test of the USB Recovery Doctor: build the stick, start a test computer or virtual machine from it.
