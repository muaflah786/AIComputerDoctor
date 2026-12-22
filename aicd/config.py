"""Application paths and settings."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"


def portable_root() -> Path | None:
    """Folder of the program when it runs in portable mode: a portable.txt file next to it, or the built
    program running from a USB stick. History and reports then stay on the stick."""
    frozen = getattr(sys, "frozen", False)
    here = Path(sys.executable).parent if frozen else Path(__file__).resolve().parents[1]
    if (here / "portable.txt").exists() or (frozen and _on_removable_drive(here)):
        return here
    return None


def _on_removable_drive(path: Path) -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) == 2      # 2 = DRIVE_REMOVABLE
    except Exception:
        return False


def data_dir() -> Path:
    override = os.environ.get("AICD_DATA_DIR")
    portable = None if override else portable_root()
    if override:
        base = Path(override)
    elif portable:
        base = portable / "data"          # history and reports travel with the USB stick
    elif IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "AIComputerDoctor"
    else:
        base = Path.home() / ".ai_computer_doctor"
    base.mkdir(parents=True, exist_ok=True)
    return base


def resource_path(*parts: str) -> Path:
    """Locate bundled resources both from source and inside a PyInstaller build."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return root.joinpath(*parts)


DEFAULT_SETTINGS = {
    "monitor_enabled": False,          # replaced by "monitoring" (kept so old settings files still load)
    "monitoring": "off",               # off | on | paused: background monitoring only after the person turns it on
    "monitoring_paused_until": 0.0,    # end of a timed pause (0 = until resumed)
    "monitor_interval_minutes": 15,
    "auto_repair_safe": True,          # safe, reversible repairs run without a prompt
    "use_local_llm": False,            # optional: only after the person turns it on, and only if Ollama runs on this PC
    "llm_model": "",                   # empty = first installed model
    "max_attempts_per_problem": 3,
    "notifications": True,             # Windows notifications for new warnings (never more than once a day each)
    "start_with_windows": False,       # keep watching in the background after sign-in
    "weekly_report": True,             # save a health report page once a week
    "weekly_cleanup": False,           # delete old temporary files once a week (opt-in)
    "technician_mode": False,          # show repair ids, raw evidence and how each result was verified
}


class Settings:
    _lock = threading.Lock()

    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "settings.json")
        self.values = dict(DEFAULT_SETTINGS)
        try:
            if self.path.exists():
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k, v in loaded.items():
                        if k in DEFAULT_SETTINGS and type(v) is type(DEFAULT_SETTINGS[k]):
                            self.values[k] = v
                    if "monitoring" not in loaded:
                        # before 1.13 monitoring was on by default. Only a person who chose to keep watching
                        # after sign-in had asked for it; everyone else starts with it off.
                        self.values["monitoring"] = "on" if loaded.get("start_with_windows") is True else "off"
        except (OSError, ValueError):
            pass

    def get(self, key):
        return self.values.get(key, DEFAULT_SETTINGS.get(key))

    def set(self, key, value):
        with self._lock:
            self.values[key] = float(value) if isinstance(DEFAULT_SETTINGS.get(key), float) and isinstance(value, int) else value
            try:
                self.path.write_text(json.dumps(self.values, indent=2), encoding="utf-8")
            except OSError:
                pass
