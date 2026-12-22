# Changelog

## [1.19.0] - 2026-12-22

First public release.

### New
- **Everyday problems:** PIN and password help, sleep and shut-down, USB drives and phones, desktop icons, blurry text, games, OneDrive, file sharing, activation.
- **Recovery USB stick:** fix everything with one YES, make a separate D: drive, start-up menu entry, files back from Windows.old, Windows installation only when none exists.
- **Windows 7 SP1 (experimental)** as a separate download.
- Finds where an internet connection breaks, names what slows start-up, shows what changed before a problem, and can go back to an earlier driver.
- Optional search in Microsoft's documentation (asks every time) and an optional local AI that only explains.

### Fixed after tests on real Windows machines
- Leftover enrollment entries no longer make a home PC look like a company computer, which stopped a browser hijack from being removed.
- The Defender check works when no scan was ever run.
- The check for suspicious programs works when the app is started from PowerShell 7.
- Desktop icons stay visible after the repair.

## Earlier versions
Versions up to 1.18 were development versions. See [FEATURE_STATUS.md](docs/FEATURE_STATUS.md).
