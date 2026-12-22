"""Which operating system the doctor is running on, and what each one supports.

Every check and repair declares the platforms its script runs on (``platforms`` field, Windows by default).
The engine only selects checks for the current platform, so adding Linux support means adding Linux
checks/repairs (shell scripts run by a Linux runner) without touching the Windows ones.
"""
from __future__ import annotations

import os
import sys

WINDOWS, LINUX, MACOS = "windows", "linux", "macos"
LABELS = {WINDOWS: "Windows", LINUX: "Linux", MACOS: "macOS"}

# what the application itself can do on each platform today (shown in docs/COMPATIBILITY.md)
SUPPORT = {
    WINDOWS: "Supported: Windows 11 (tested on a real PC). Windows 10 22H2 should work (same PowerShell 5.1) "
             "but has not been tested.",
    LINUX: "Early support (not tested on a Linux desktop yet): network, disk space and sound checks and repairs. "
             "The window, reports and history work as on Windows; areas without Linux checks say they could not be checked.",
    MACOS: "Not planned yet.",
}


def current() -> str:
    """The platform checks are selected for. AICD_PLATFORM overrides it (tests, Windows PE)."""
    forced = os.environ.get("AICD_PLATFORM")
    if forced:
        return forced
    if sys.platform == "win32":
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS
    return LINUX
