"""Which operating system the doctor is running on, and what each one supports.

Every check and repair declares the platforms its script runs on (``platforms`` field, Windows by default).
The engine only selects checks for the current platform, so adding Linux support means adding Linux
checks/repairs (shell scripts run by a Linux runner) without touching the Windows ones.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Optional

WINDOWS, LINUX, MACOS = "windows", "linux", "macos"
LABELS = {WINDOWS: "Windows", LINUX: "Linux", MACOS: "macOS"}

# what the application itself can do on each platform today (shown in docs/COMPATIBILITY.md)
SUPPORT = {
    WINDOWS: "Windows 11 and Windows 10. Windows 7 SP1: experimental separate download, checks that need newer Windows "
             "are skipped there. What was really tested is listed in docs/FEATURE_STATUS.md.",
    LINUX: "Early support (not tested on a Linux desktop yet): network, disk space and sound checks and repairs. "
             "The window, reports and history work as on Windows; areas without Linux checks say they could not be checked.",
    MACOS: "Not planned yet.",
}


# PowerShell commands that exist only in Windows 8 and later. On Windows 7 they are missing, and a script that asks
# them quietly would answer "nothing found", which would be a false diagnosis. So such scripts are not run there.
_WINDOWS_8 = re.compile(
    r"\b(?:Get|Set|New|Add|Remove|Clear|Enable|Disable|Restart|Resolve|Repair|Optimize|Resize|Update|Start|Test)-(?:"
    r"Disk|Partition\w*|Volume|PhysicalDisk|StorageReliabilityCounter|Net(?:Adapter|IP|Route|Connection|Firewall|TCP)\w*|PnpDevice\w*|"
    r"Mp(?:ComputerStatus|Threat|Preference|Signature|Scan|WDOScan)\w*|Appx\w+|Dns\w+|Print(?:er|Job)\w*|Win\w*(?:Language|InputMethod)\w*|"
    r"ScheduledTask\w*|WindowsImage|TimeZone)\b", re.I)


def windows_version() -> tuple:
    """(major, minor) of the running Windows; (10, 0) when unknown. AICD_WINDOWS_VERSION=6.1 simulates Windows 7."""
    forced = os.environ.get("AICD_WINDOWS_VERSION")
    if forced:
        return tuple(int(x) for x in forced.split(".")[:2])
    if hasattr(sys, "getwindowsversion"):
        v = sys.getwindowsversion()
        return v.major, v.minor
    return 10, 0


def too_new_for_this_windows(*scripts: Optional[str]) -> bool:
    """True on Windows 7 when a script needs commands that only newer Windows has."""
    return windows_version() < (6, 2) and any(s and _WINDOWS_8.search(str(s)) for s in scripts)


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
