# Changelog

## [1.20.0] - 2026-12-23

### New
- **MAKE USB STICK:** make the recovery stick with a double-click. Nothing has to be installed or downloaded: it uses the recovery system that Windows 10 and 11 already have. Sticks larger than 32 GB work too. Only USB drives are offered, and the stick is erased only after you type ERASE.
- The recovery menu shows only what the stick can do, and says when the disk's own health report could not be read.

### Tests
- The rescue of a PC that does not start is now also tested with a stick made this way, and the files on the PC are compared before and after, byte for byte.

## [1.19.0] - 2026-12-23

First public release.

### New
- **Everyday problems:** PIN and password help, sleep and shut-down, USB drives and phones, desktop icons, blurry text, games, OneDrive, file sharing, activation.
- **Recovery USB stick:** fix everything with one YES, make a separate D: drive, start-up menu entry, files back from Windows.old, Windows installation only when none exists.
- **Windows 7 SP1 (experimental)** as a separate download.
- Finds where an internet connection breaks, names what slows start-up, shows what changed before a problem, and can go back to an earlier driver.
- Optional search in Microsoft's documentation (asks every time) and an optional local AI that only explains.

### Fixed after tests on real Windows machines
- **Recovery USB:** rebuilds boot files even when they are completely gone, never touches the start-up partition of another disk or of the stick itself, and really saves the old boot configuration.
- The recovery menu changes nothing at all, not even a drive letter, when it is opened inside a running Windows. The automatic tests never touch the disks of the computer they run on.
- The network check no longer fails on computers with several virtual adapters.
- Scripts can no longer run past their time limit.
- Leftover enrollment entries no longer make a home PC look like a company computer, which stopped a browser hijack from being removed.
- The Defender check works when no scan was ever run.
- The check for suspicious programs works when the app is started from PowerShell 7.
- Desktop icons stay visible after the repair.

## Earlier versions
Versions up to 1.18 were development versions. See [FEATURE_STATUS.md](docs/FEATURE_STATUS.md).
