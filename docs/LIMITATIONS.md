# Compatibility and known limitations

## Compatibility

| Item | Status |
|---|---|
| Windows 11 (22H2, 23H2, 24H2) x64 | Target platform. Scripts use only Windows PowerShell 5.1, CIM/WMI and built-in tools present on every edition (Home and Pro). |
| Windows 10 1809+ | Designed to work (same APIs); some checks report "not available" on older builds. |
| Windows on ARM64 | Designed to work (no native binaries; embedded C# is compiled by Windows' own .NET Framework). Untested. |
| Python | 3.10 – 3.13 from python.org (Tkinter included). No third-party packages. |
| Hardware | Any PC that runs Windows 11. No GPU, no AI model, ~40 MB RAM for the app; checks use a few seconds of CPU on demand. |
| Language | English Windows display language fully supported. See localisation below. |

## Known limitations

1. **Real-world testing is incomplete.** Diagnosis, the brightness repairs and the early warnings ran on a
   real Windows 11 PC; most features added from version 1.5 on, every Linux repair and the USB Recovery
   Doctor have only been tested automatically or on simulated systems. The list is in FEATURE_STATUS.md.
2. **Localisation.** Parsing of `netsh wlan` output (Wi-Fi SSIDs and state) and a few textual tool
   outputs assumes English. On other display languages these specific checks may report less detail;
   CIM-based checks (most of the app) are language-independent.
3. **Wi-Fi details on Windows 11 24H2** may require Location Services to be on; `netsh wlan` returns
   nothing otherwise. The app reports this rather than guessing.
4. **Temperature sensors.** Many laptops do not expose temperatures to Windows
   (`MSAcpi_ThermalZoneTemperature` needs admin and is often missing). Overheating diagnosis then relies
   on throttling evidence and power settings; software cannot remove dust or fix a failing fan.
5. **Restore points.** Windows creates at most one restore point per 24 hours by default and only if
   System Protection is enabled on C:. If none can be created the app says so and continues; backups
   of the specific settings it changes are always kept regardless.
6. **Defender Tamper Protection** may block enabling real-time protection by script. The app then
   reports that the user must switch it on in Windows Security (it never weakens security itself).
   Third-party antivirus products replace Defender; the app recognises that Defender is passive.
7. **Driver updates** come only from Windows Update. Drivers distributed only by the manufacturer's
   site (some GPU, audio and laptop-specific drivers) are reported as needing the vendor tool.
8. **Hardware faults** (failing SSD/HDD, bad RAM, worn battery, broken ports, faulty router/ISP outage)
   are diagnosed and explained but cannot be repaired by software; the app says so.
9. **Repairs that need a restart** (network reset, memory test, some driver and SFC/DISM results) are
   reported as "Restart needed"; the doctor cannot verify them until after the restart — run the same
   diagnosis again afterwards.
10. **Long repairs:** SFC and DISM can take 10–30 minutes; Windows Update component reset and DISM
    need internet for best results.
11. **Natural-language understanding** is rule-based (fast, offline, predictable). Very unusual
    phrasing falls back to a broad scan, which still finds most problems. An optional local Ollama
    model improves mapping of unusual phrasing.
12. **Voice input** uses Windows' offline speech recogniser, which requires an installed speech
    language (English by default) and a working microphone.
13. **Executable size/SmartScreen.** The PyInstaller build is unsigned, so Windows SmartScreen may show
    "Windows protected your PC" on first run (More info → Run anyway). Running from source avoids this.
14. **Enterprise-managed PCs:** Group Policy can block service, Defender, firewall and Update changes;
    the app reports the failure honestly and rolls back.
15. **Virus removal** relies on Microsoft Defender's detections. Unknown malware may not be detected, files
    already encrypted by ransomware cannot be decrypted, and a computer with a third-party antivirus is left
    to that product (Defender scans then may be unavailable).
16. **File recovery** only finds files Windows kept: the Recycle Bin, System Protection snapshots (only if
    System Protection is on, which it is not on every PC; snapshots are deleted when space runs out), and
    Office AutoRecover copies (kept a limited time; the Windows 11 Notepad tab cache is not covered).
    Permanently deleted files on SSDs are usually gone for good; OneDrive and File History are pointed to,
    not restored automatically. Snapshot recovery needs administrator rights.
17. **System Restore** removes programs, drivers and updates installed after the restore point and restarts
    the PC. It does not bring back personal files. It is never run without your explicit choice and consent.
18. **Brightness:** laptop panels are controlled through the display driver (WMI); external monitors only if
    they support DDC/CI (often a setting in the monitor's menu; some monitors and docks don't pass it). Fn
    brightness keys depend on the maker's hotkey software, which the doctor cannot install. Software cannot
    measure the light coming from the screen, so brightness fixes are confirmed by you watching a short
    dim/brighten test; a failing backlight or panel cable is hardware and needs a repair shop.
19. **Blue-screen dumps** are read without Microsoft's debugger. The stop code is always read; a driver is
    named only for crash types that record the crash address and only when the driver list in the dump
    passes every check. Reading the dump folder needs administrator rights. Not yet tried on a real dump.
20. **Linux** support covers network, disk space and sound only, and needs `ip` and `pactl` installed.
    Health, Hardware Doctor, early warnings and recovery are Windows-only.
21. **USB Recovery Doctor** needs Microsoft's free Windows ADK and Windows PE add-on to make the stick, a
    computer that can start from USB (Secure Boot accepts Microsoft-signed Windows PE), and the BitLocker
    recovery key if the disk is encrypted. It can repair boot files, half-installed updates, file-system
    errors, system files and a crashing driver; it cannot repair failing hardware or a damaged registry
    (it advises System Restore). It has not yet been started on a real computer.
