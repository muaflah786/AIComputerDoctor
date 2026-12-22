"""Background monitoring is off until the person turns it on; they can pause, resume or stop it at any time.

States: "off" (nothing runs in the background), "on" (a short health snapshot every N minutes while the
window is open, and after sign-in if they also chose that), "paused" (nothing runs until the pause ends
or they resume). Opening the app still reads health once to show the Health page; that is not monitoring.
"""
from __future__ import annotations

import time
from typing import Optional

OFF, ON, PAUSED = "off", "on", "paused"

# What one monitoring round looks at (see monitor/health.py SNAPSHOT_SCRIPT). Shown to the person.
WHAT_IS_MONITORED = [
    "Free space on each drive, and whether a drive is filling up fast",
    "The health status the disks report about themselves",
    "Programs that crashed in the last 24 hours, and unexpected shutdowns or blue screens in the last 7 days",
    "Devices that report an error in Device Manager",
    "Important Windows services that should be running but are stopped",
    "Whether Microsoft Defender real-time protection is on and its virus definitions are recent",
    "Processor load, memory use, time since the last restart and the last start-up time",
]
MONITORING_PRIVACY = ("Everything is read on this computer and kept on this computer. Monitoring sends nothing over "
                      "the internet and never changes anything by itself (except the weekly clean-up of temporary "
                      "files, if you turn that on).")


def state(settings, now: Optional[float] = None) -> str:
    value = settings.get("monitoring")
    if value == PAUSED:
        until = float(settings.get("monitoring_paused_until") or 0)
        if until and (now or time.time()) >= until:
            settings.set("monitoring", ON)          # a timed pause has ended
            settings.set("monitoring_paused_until", 0.0)
            return ON
        return PAUSED
    return ON if value == ON else OFF


def turn_on(settings):
    settings.set("monitoring", ON)
    settings.set("monitoring_paused_until", 0.0)


def pause(settings, hours: Optional[float] = None, now: Optional[float] = None):
    """Pause for some hours, or until the person resumes (hours=None)."""
    settings.set("monitoring", PAUSED)
    settings.set("monitoring_paused_until", ((now or time.time()) + hours * 3600) if hours else 0.0)


def resume(settings):
    turn_on(settings)


def turn_off(settings):
    """Stop monitoring completely. The caller also removes the start-at-sign-in entry."""
    settings.set("monitoring", OFF)
    settings.set("monitoring_paused_until", 0.0)
    settings.set("start_with_windows", False)


def describe(settings, now: Optional[float] = None) -> str:
    s = state(settings, now)
    minutes = int(settings.get("monitor_interval_minutes") or 15)
    if s == ON:
        where = " while this window is open" + (" and after you sign in" if settings.get("start_with_windows") else "")
        return f"On: a short health check every {minutes} minutes{where}."
    if s == PAUSED:
        until = float(settings.get("monitoring_paused_until") or 0)
        if until:
            return "Paused until " + time.strftime("%a %H:%M", time.localtime(until)) + ". Nothing is checked until then."
        return "Paused until you resume it. Nothing is checked."
    return "Off: nothing is watched in the background. The Health page is read once when you open the app."
