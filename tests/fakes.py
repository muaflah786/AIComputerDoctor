"""Simulated Windows backend for testing the engine without touching a real system.

The fake runner recognises the application's own scripts (checks, repairs, backups, rollbacks)
and answers from a mutable `state` dict. Repair effects are small Python functions that change
that state, so verification genuinely re-reads the (simulated) system.
"""
from __future__ import annotations

import copy
from typing import Any, Callable, Optional

from aicd.core.executor import PSResult
from aicd.modules import CHECKS, REPAIRS

SCRIPT_INDEX: dict[str, tuple[str, str]] = {}
for _c in CHECKS.values():
    SCRIPT_INDEX.setdefault(_c.script, ("check", _c.id))
for _r in REPAIRS.values():
    SCRIPT_INDEX.setdefault(_r.script, ("repair", _r.id))
    if _r.backup_script:
        SCRIPT_INDEX.setdefault(_r.backup_script, ("backup", _r.id))
    if _r.rollback_script:
        SCRIPT_INDEX.setdefault(_r.rollback_script, ("rollback", _r.id))

from aicd.engine import verifier as _verifier
for _rid, _p in _verifier.PROBES.items():
    SCRIPT_INDEX.setdefault(_p.script, ("probe", {_verifier.NETWORK_PROBE: "network", _verifier.SERVICE_PROBE: "service",
                                                  _verifier.DEVICE_PROBE: "device", _verifier.AUDIO_PROBE: "audio"}[_p.script]))


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def default_probe(state: dict, kind: str, params: dict):
    """What the independent probes would measure on the simulated system (derived from its state)."""
    if kind == "network":
        c = state.get("net.connectivity") or {}
        return {"dns": bool(c.get("dns_ok")), "https": bool(c.get("http_ok")), "status": 200 if c.get("http_ok") else 0}
    if kind == "service":
        name = str(params.get("name", "")).lower()
        for d in _walk(state):
            if str(d.get("name", "")).lower() == name and "state" in d and "start" in d:
                return {"samples": [d["state"], d["state"]]}
        return {"samples": []}
    if kind == "device":
        ident = params.get("instance_id")
        for d in _walk(state):
            if d.get("id") == ident and "code" in d:
                return {"code": int(d.get("code") or 0), "status": "OK" if not d.get("code") else "Error"}
        return {"code": None, "status": ""}
    if kind == "audio":
        for d in _walk(state):
            if d.get("flow") == "Playback" and d.get("is_default"):
                works = d.get("state") == "Active" and not d.get("muted") and int(d.get("volume") or 0) > 0
                return {"endpoint": d.get("id"), "before": 0.0, "during": 0.3 if works else 0.0, "muted": bool(d.get("muted"))}
        return {"endpoint": None, "before": 0.0, "during": 0.0, "muted": False}
    return {}


def healthy_state() -> dict[str, Any]:
    svc = lambda n, st="Running", start="Auto": {"name": n, "display": n, "state": st, "start": start, "exit": 0}
    return {
        "audio.services": {"services": [svc("Audiosrv"), svc("AudioEndpointBuilder")]},
        "audio.endpoints": {"endpoints": [
            {"id": "{spk}", "name": "Speakers (Realtek)", "flow": "Playback", "state": "Active", "is_default": True, "muted": False, "volume": 55},
            {"id": "{mic}", "name": "Microphone Array", "flow": "Recording", "state": "Active", "is_default": True, "muted": False, "volume": 70}]},
        "audio.devices": {"devices": [{"name": "Realtek Audio", "id": "HDAUDIO\\X", "cls": "MEDIA", "code": 0}], "problems": [], "total": 1},
        "audio.mic_privacy": {"user": "Allow", "machine": "Allow", "desktop_apps": "Allow", "policy": None},
        "net.adapters": {"adapters": [{"name": "Wi-Fi", "desc": "Intel Wi-Fi 6", "status": "Up", "admin": "Up", "wifi": True, "virtual": False}], "problems": []},
        "net.ipconfig": {"configs": [{"alias": "Wi-Fi", "ifindex": 5, "ipv4": ["192.168.1.20"], "gateway": ["192.168.1.1"], "dns": ["192.168.1.1"], "dhcp": "Enabled", "virtual": False}]},
        "net.connectivity": {"gateway": "192.168.1.1", "gateway_ok": True, "internet_ip_ok": True, "dns_ok": True, "public_dns_ok": True, "http_ok": True, "captive_portal": False},
        "net.proxy": {"enabled": 0, "server": "", "reachable": None},
        "net.locate": {"gateway": "192.168.1.1", "alias": "Wi-Fi", "hop": "100.64.0.1", "signal": 88, "channel": 44,
                       "radio": "802.11ax",
                       "adapter": {"name": "Wi-Fi", "desc": "Intel Wi-Fi 6", "speed": "866.7 Mbps", "wifi": True},
                       "series": {"router": {"address": "192.168.1.1", "rtt": [3, 4, 3, 5, 3, 4, 3, 3, 4, 3], "lost": 0},
                                  "provider": {"address": "100.64.0.1", "rtt": [9, 10, 9, 11, 9, 10, 9, 9, 10, 9], "lost": 0},
                                  "internet_a": {"address": "1.1.1.1", "rtt": [18, 19, 18, 20, 18, 19, 18, 18, 19, 18], "lost": 0},
                                  "internet_b": {"address": "8.8.8.8", "rtt": [21, 22, 21, 23, 21, 22, 21, 21, 22, 21], "lost": 0}},
                       "tcp": [20, 19, 21],
                       "dns": {"system": {"server": "192.168.1.1", "times": [24, 30, 22]},
                               "public": {"server": "1.1.1.1", "times": [20, 21, 19]}},
                       "web": {"ok": True, "ms": 140, "status": 200, "error": ""}},
        "net.wifi": {"state": "connected", "ssid": "Home", "signal": "88%", "profiles": ["Home"], "visible": ["Home"], "radios": [{"name": "Wi-Fi", "kind": "WiFi", "state": "On"}]},
        "net.services": {"services": [svc("Dhcp"), svc("Dnscache"), svc("NlaSvc"), svc("WlanSvc"), svc("netprofm", "Running", "Manual")]},
        "bt.service": {"services": [svc("bthserv", "Running", "Manual")]},
        "bt.adapter": {"adapters": [{"name": "Intel Wireless Bluetooth", "id": "USB\\VID_8087", "code": 0}], "devices": []},
        "bt.radio": {"radios": [{"name": "Bluetooth", "kind": "Bluetooth", "state": "On"}]},
        "drv.problems": {"devices": [], "problems": [], "total": 120},
        "hw.inventory": {"maker": "Contoso", "model": "Laptop 14", "kind": 2,
                         "cpus": [{"name": "Intel Core i5-1235U", "cores": 10, "threads": 12, "max_mhz": 1300,
                                   "current_mhz": 1300, "load": 8}],
                         "ram": [{"size": 8 * 1024 ** 3, "speed": 3200, "slot": "DIMM0", "maker": "Samsung"},
                                 {"size": 8 * 1024 ** 3, "speed": 3200, "slot": "DIMM1", "maker": "Samsung"}],
                         "ram_slots": 2, "ram_total": 16 * 1024 ** 3, "ram_free": 9 * 1024 ** 3,
                         "gpus": [{"name": "Intel Iris Xe Graphics", "driver": "31.0.101.4502", "code": 0, "status": "OK",
                                   "vram": 1073741824}],
                         "bios": {"maker": "Contoso", "version": "1.20.0", "date": "2025-03-01"},
                         "board": {"maker": "Contoso", "product": "0X1234"}, "firmware": "UEFI", "secure_boot": 1},
        "hw.errors": {"whea": [], "memory_tests": []},
        "drv.outdated": {"old": []},
        "perf.cpu": {"cores": 8, "load": 12, "top": [{"name": "chrome", "pid": 100, "cpu": 6.0, "mem_mb": 400}]},
        "perf.memory": {"total_mb": 16000, "free_mb": 8000, "commit": 8e9, "commit_limit": 2.4e10, "top": [], "pagefiles": [{"name": "C:\\pagefile.sys"}]},
        "perf.disk": {"samples": [{"idle": 95}, {"idle": 96}, {"idle": 97}], "top": []},
        "perf.startup": {"items": [{"name": "OneDrive", "command": "onedrive.exe", "hive": "HKCU", "sub": "Run", "enabled": True}], "boot_ms": [30000]},
        "drv.rollback": {"devices": [], "pnputil": True},
        "signin.state": {"temp_profile": False, "bak_profiles": 0, "bitlocker": 2, "services": [
            {"name": "NgcSvc", "display": "Microsoft Passport", "state": "Stopped", "start": "Manual", "exit": 0}]},
        "power.sleep": {"fast_startup": 0, "sleep": {"ac": 1800, "dc": 900}, "wake_timers": {"ac": 0, "dc": 0}, "armed": [], "wakes": []},
        "usb.drives": {"disks": [{"number": 1, "name": "SanDisk Ultra", "bus": "USB", "size": 32e9, "offline": False, "readonly": False,
                                  "health": "Healthy", "parts": [{"number": 1, "letter": "E", "type": "Basic", "hidden": False, "size": 32e9, "fs": "FAT32"}]}],
                       "write_protect": None, "usbstor": 3, "phones": ["Galaxy S24"], "managed": False},
        "desktop.state": {"hide_icons": 0, "icons_only": 0, "font_smoothing": "2", "wallpaper": "x.jpg", "wallpaper_ok": True, "cache_files": 0,
                          "cache_mb": 0, "browser": "MSEdgeHTM", "desktop_in_onedrive": False},
        "system.activation": {"found": True, "status": 1, "name": "Windows", "reason": "0x00000000"},
        "game.settings": {"background_recording": 0, "game_mode": 1, "gpus": [{"name": "GeForce", "hz": 144, "max_hz": 144}]},
        "cloud.onedrive": {"installed": True, "running": True, "signed_in": True},
        "net.sharing": {"services": [], "profiles": [{"name": "Home", "index": 5, "category": "Private"}]},
        "files.locked": None,
        "sys.timeline": {"days": 30, "now": "2026-12-20T12:00:00", "problems": [],
                         "changes": [{"time": "2026-12-10T09:00:00", "kind": "update", "name": "2026-12 Security Update (KB5099999)"},
                                     {"time": "2026-12-12T00:00:00", "kind": "program_day", "name": "VLC media player"}]},
        "perf.state": {"uptime_hours": 20, "not_responding": [], "power_scheme": "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)"},
        "power.thermal": {"zones": [{"name": "TZ0", "celsius": 48, "passive_limit": 100}], "perf": [{"util": 10, "perf": 100}], "max_state_ac": 100, "max_state_dc": 100},
        "power.battery": {"present": False},
        "display.modes": {"displays": [{"device": "\\\\.\\DISPLAY1", "name": "Intel UHD", "primary": True, "width": 1920, "height": 1080, "hz": 60, "max_width": 1920, "max_height": 1080, "max_hz": 60}], "connected_monitors": 1},
        "display.adapters": {"gpus": [{"name": "Intel UHD Graphics", "id": "PCI\\VEN_8086", "code": 0, "driver": "31.0", "date": "2024-01-01"}], "tdr_events": []},
        "display.colour": {"filter_active": 0, "filter_type": 0, "hotkey": 0, "high_contrast": False, "night_light": False, "magnifier": False, "magnifier_invert": 0},
        "sys.crashes": {"bsod": [], "unexpected": [], "whea": [], "memdiag": [], "dumps": []},
        "lx.net": {"links": "1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 state UNKNOWN\n2: wlp2s0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DORMANT",
                   "addr": "2: wlp2s0    inet 192.168.1.20/24 brd 192.168.1.255 scope global dynamic wlp2s0",
                   "route": "default via 192.168.1.1 dev wlp2s0 proto dhcp", "rfkill": "0: phy0: Wireless LAN\n\tSoft blocked: no\n\tHard blocked: no",
                   "nm": "running:connected:full:enabled:enabled", "ping": "ok", "resolve": "ok", "resolved": "present"},
        "lx.storage": {"df": "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/nvme0n1p2 487000000 200000000 262000000 44% /\n/dev/nvme0n1p1 523248 6220 517028 2% /boot/efi",
                       "inodes": "Filesystem Inodes IUsed IFree IUse% Mounted on\n/dev/nvme0n1p2 30000000 900000 29100000 3% /",
                       "mounts": "/ rw,relatime\n/boot/efi rw,relatime", "thumbs": "20480", "trash": "0",
                       "journal": "Archived and active journals take up 120.0M in the file system.", "pkgcache": "102400"},
        "lx.audio": {"server": "Server Name: PulseAudio (on PipeWire 1.0.5)\nDefault Sink: alsa_output.pci-0000_00_1f.3.analog-stereo\nDefault Source: alsa_input.pci-0000_00_1f.3.analog-stereo",
                     "sinks": "52\talsa_output.pci-0000_00_1f.3.analog-stereo\tPipeWire\ts32le 2ch 48000Hz\tSUSPENDED",
                     "mute": "Mute: no", "volume": "Volume: front-left: 39321 /  60% / -13.31 dB,   front-right: 39321 /  60% / -13.31 dB",
                     "cards": " 0 [PCH            ]: HDA-Intel - HDA Intel PCH"},
        "sys.crash_dumps": {"dumps": [], "denied": False, "folder": "C:\\Windows\\Minidump"},
        "sys.integrity": {"pending": [], "image_health": "Healthy", "image_error": "", "sfc": {"cannot_repair": 0}},
        "sys.services": {"services": [svc(n) for n in ("EventLog", "Winmgmt", "RpcSs", "Schedule", "ProfSvc", "Themes", "SENS", "Power",
                                                         "LanmanWorkstation", "ShellHWDetection", "FontCache", "WpnService", "CryptSvc",
                                                         "BFE", "mpssvc", "WSearch", "Spooler")]},
        "sys.service_events": {"failures": []},
        "sys.shell": {"processes": [{"name": "explorer", "running": True, "responding": True},
                                    {"name": "StartMenuExperienceHost", "running": True, "responding": True}], "shell_crashes": 0},
        "update.services": {"services": [svc("wuauserv", "Stopped", "Manual"), svc("BITS", "Stopped", "Manual"), svc("CryptSvc"),
                                         svc("TrustedInstaller", "Stopped", "Manual"), svc("UsoSvc")]},
        "update.history": {"history": [{"title": "KB1", "result": 2, "hresult": "0x00000000"}], "cache_bytes": 1e8, "free_bytes": 200e9},
        "update.search": {"ok": True, "error": "", "available": 0},
        "apps.crashes": {"apps": [], "sidebyside_errors": 0},
        "apps.runtimes": {"vc_x64": {"installed": True}, "vc_x86": {"installed": True}, "dotnet_release": 533320, "os64": True},
        "apps.installer": {"msi_failures": [], "store": {"status": "Ok", "version": "1"}},
        "apps.services": {"services": [svc("msiserver", "Stopped", "Manual"), svc("AppXSvc", "Stopped", "Manual"), svc("ClipSVC", "Stopped", "Manual")]},
        "storage.volumes": {"volumes": [{"letter": "C:", "size": 512e9, "free": 200e9, "fs": "NTFS", "system": True}],
                            "junk": {"user_temp": 2e8, "windows_temp": 1e8}, "windows_old": False},
        "storage.health": {"disks": [{"name": "NVMe SSD", "media": "SSD", "health": "Healthy", "wear": 3, "temp": 40, "read_errors": 0}],
                           "smart": [], "events": [], "trim": "NTFS DisableDeleteNotify = 0", "dirty": "Volume - C: is NOT Dirty"},
        "security.defender": {"products": [{"name": "Windows Defender"}], "available": True, "service": True, "antivirus": True,
                              "realtime": True, "sig_age": 0, "quick_age": 0, "full_age": 2, "tamper": True, "mode": "Normal", "threats": []},
        "security.firewall": {"profiles": [{"name": n, "enabled": "True"} for n in ("Domain", "Private", "Public")], "third_party": [], "uac": 1, "hosts": []},
        "security.processes": {"suspicious": [], "startup": []},
        "display.brightness": {"panels": [{"instance": "DISPLAY\\BOE0900\\4&1_0", "current": 40, "active": True}], "wmi": "ok",
                               "external": [], "monitors": [{"name": "Generic PnP Monitor", "id": "DISPLAY\\BOE0900\\4&1", "code": 0}],
                               "gpus": [{"name": "Intel(R) Iris(R) Xe Graphics", "id": "PCI\\VEN_8086&DEV_9A49\\3&1"}],
                               "adaptive_ac": 0, "adaptive_dc": 0, "battery": True},
        "recovery.recycle_bin": {"count": 0, "items": []},
        "recovery.previous_versions": {"shadows": [{"id": "{s1}", "created": "2026-12-15T09:00:00", "volume": "\\\\?\\Volume{c}\\"}],
                                       "access": "ok", "file_history": False, "onedrive": False,
                                       "folders": ["C:\\Users\\Sam\\Desktop", "C:\\Users\\Sam\\Documents"]},
        "printer.spooler": {"services": [svc("Spooler")]},
        "printer.printers": {"printers": [
            {"name": "HP LaserJet", "driver": "HP Universal", "port": "USB001", "default": True, "offline": False, "status": 3, "ext": 2,
             "error_state": 0, "network": False, "local": True, "virtual": False, "jobs": 0, "error_jobs": 0, "oldest_min": None},
            {"name": "Microsoft Print to PDF", "driver": "Microsoft Print To PDF", "port": "PORTPROMPT:", "default": False, "offline": False,
             "status": 3, "ext": 2, "error_state": 0, "network": False, "local": True, "virtual": True, "jobs": 0, "error_jobs": 0, "oldest_min": None}]},
        "camera.privacy": {"user": "Allow", "machine": "Allow", "desktop_apps": "Allow", "policy": None, "in_use": []},
        "camera.devices": {"devices": [{"name": "Integrated Webcam", "id": "USB\\VID_0C45&PID_6713\\1", "cls": "Camera", "code": 0}], "frame_server_mode": None},
        "camera.service": {"services": [svc("FrameServer", "Stopped", "Manual")]},
        "time.clock": {"tz": "GMT Standard Time", "tz_name": "(UTC+00:00) Dublin, Edinburgh, Lisbon, London", "auto_tz": 3, "sync_type": "NTP",
                       "w32time": "Running", "w32time_start": "Manual", "skew": 2, "source": "www.msftconnecttest.com", "now": "2026-12-17 10:00"},
        "keyboard.layouts": {"languages": [{"tag": "en-GB", "name": "English (United Kingdom)", "tips": ["0809:00000809"]}],
                             "override": "", "lang_hotkey": "1", "layout_hotkey": "2", "hotkey": "1"},
        "search.service": {"services": [svc("WSearch")]},
        "search.state": {"setup_ok": 1, "hosts": [{"pid": 4000, "responding": True}], "taskbar_mode": 2, "index_bytes": 5e7, "errors_7d": 0},
        "browser.policies": {"policies": [], "domain": False, "mdm": 0},
        "browser.shortcuts": {"shortcuts": [], "notifications": [{"browser": "Chrome", "profile": "Default", "site": "https://mail.google.com:443"}]},
        "recovery.unsaved": {"count": 0, "files": []},
        "recovery.restore_points": {"access": "ok", "points": [{"sequence": 12, "description": "Windows Update", "created": "2026-12-15T09:00:00"}]},
        "input.devices": {"devices": [{"name": "HID Keyboard", "cls": "Keyboard", "code": 0}, {"name": "HID Mouse", "cls": "Mouse", "code": 0}], "problems": []},
        "input.accessibility": {"filter_flags": 0, "sticky_flags": 0, "mouse_swapped": False, "touchpad_enabled": None, "layouts": ["en-US"]},
    }


def _svc_effect(state, params, startup="Running"):
    name = params["name"]
    for key, val in state.items():
        if isinstance(val, dict) and "services" in val:
            for s in val["services"]:
                if s["name"] == name:
                    s["state"] = "Running"
                    if s["start"] == "Disabled":
                        s["start"] = "Auto" if params.get("startup") == "Auto" else "Manual"
    return {"status": "Running"}


def _set_endpoint(state, params, **changes):
    for e in state["audio.endpoints"]["endpoints"]:
        if e["id"] == params.get("endpoint_id"):
            e.update(changes)
    return {"done": True}


# Default simulated effects of repairs on the fake system.
EFFECTS: dict[str, Callable[[dict, dict], Any]] = {
    "service.start": _svc_effect,
    "audio.unmute": lambda s, p: _set_endpoint(s, p, muted=False),
    "audio.set_volume": lambda s, p: _set_endpoint(s, p, volume=p.get("level", 60)),
    "audio.enable_endpoint": lambda s, p: _set_endpoint(s, p, state="Active"),
    "net.flush_dns": lambda s, p: {"code": 0},
    "input.disable_filter_keys": lambda s, p: s["input.accessibility"].update(filter_flags=0) or {"ok": True},
    "display.color_filter_off": lambda s, p: s["display.colour"].update(filter_active=0) or {"signout": False},
    "perf.balanced_plan": lambda s, p: s["perf.state"].update(power_scheme="Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e") or {"ok": True},
    "storage.clean_temp": lambda s, p: {"freed": 2e8},
    "display.set_brightness": lambda s, p: _set_brightness(s, p),
    "display.adaptive_brightness_off": lambda s, p: s["display.brightness"].update(adaptive_ac=0, adaptive_dc=0) or {"done": True},
    "recovery.restore_recycle": lambda s, p: _restore_recycle(s, p),
    "printer.clear_queue": lambda s, p: [q.update(jobs=0, error_jobs=0, oldest_min=None) for q in s["printer.printers"]["printers"]] and {"removed": 2},
    "printer.set_online": lambda s, p: [q.update(offline=False) for q in s["printer.printers"]["printers"] if q["name"] == p["printer"]] and {"offline": False},
    "camera.allow": lambda s, p: s["camera.privacy"].update(user="Allow", machine="Allow", desktop_apps="Allow") or {"done": True},
    "time.sync_now": lambda s, p: s["time.clock"].update(skew=1, sync_type="NTP") or {"code": 0},
    "keyboard.fix_layout": lambda s, p: s["keyboard.layouts"].update(override=p["tip"]) or {"override": p["tip"]},
    "browser.remove_hijack_policies": lambda s, p: s["browser.policies"].update(policies=[]) or {"removed": len(p["items"])},
    "browser.clean_shortcuts": lambda s, p: s["browser.shortcuts"].update(shortcuts=[]) or {"fixed": len(p["items"])},
}


def _set_brightness(state, params):
    for panel in state["display.brightness"]["panels"]:
        panel["current"] = int(params["level"])
    return {"requested": params["level"], "now": [p["current"] for p in state["display.brightness"]["panels"]]}


def _restore_recycle(state, params):
    rb = state["recovery.recycle_bin"]
    results = []
    for info in params["items"]:
        item = next((i for i in rb["items"] if i["info"] == info), None)
        if item:
            rb["items"].remove(item)
            results.append({"item": info, "ok": True, "dest": item["original"]})
        else:
            results.append({"item": info, "ok": False, "error": "The item is no longer in the Recycle Bin."})
    rb["count"] = len(rb["items"])
    return {"results": results}


HEALTH_SNAPSHOT = {
    "computer": "ThinkPad T14", "maker": "LENOVO", "os": "Microsoft Windows 11 Pro", "build": "26100", "cpu": 23,
    "mem_total": 16e9, "mem_free": 5e9, "uptime_h": 52.0,
    "disks": [{"letter": "C:", "size": 512e9, "free": 21e9}, {"letter": "D:", "size": 1000e9, "free": 640e9}],
    "physical": [{"name": "NVMe SSD", "health": "Healthy", "media": "SSD"}], "crashes_24h": 1, "unexpected_7d": 0,
    "device_errors": 1, "stopped_services": [], "defender": {"realtime": True, "sig_age": 0}, "boot_ms": 41000,
}


class FakeRunner:
    def __init__(self, state: Optional[dict] = None, admin: bool = True, effects: Optional[dict] = None,
                 fail_checks: tuple = (), decline_elevation: bool = False):
        self.state = state if state is not None else healthy_state()
        self.admin_flag = admin
        self.effects = dict(EFFECTS)
        if effects:
            self.effects.update(effects)
        self.fail_checks = set(fail_checks)
        self.decline_elevation = decline_elevation
        self.calls: list[tuple[str, str, dict]] = []
        self.probes: dict[str, Any] = {}     # probe kind -> data, PSResult or callable(state, params)

    available = True

    @property
    def admin(self):
        return self.admin_flag

    def run(self, body, params=None, timeout=60, elevate=False, backup=None):
        kind, ident = SCRIPT_INDEX.get(body, ("other", "?"))
        self.calls.append((kind, ident, dict(params or {})))
        if elevate and not self.admin_flag and self.decline_elevation:
            return PSResult(False, error="Administrator permission was declined.", declined=True)
        if kind == "check":
            if ident in self.fail_checks:
                return PSResult(False, error="simulated failure")
            return PSResult(True, copy.deepcopy(self.state.get(ident)))
        if kind == "repair":
            eff = self.effects.get(ident)
            if eff is None:
                return PSResult(True, {"done": True})       # command "succeeds" but changes nothing
            try:
                out = eff(self.state, dict(params or {}))
            except Exception as exc:
                return PSResult(False, error=str(exc))
            return PSResult(True, out)
        if kind == "probe":
            override = self.probes.get(ident)
            if override is not None:
                data = override(self.state, dict(params or {})) if callable(override) else override
                return data if isinstance(data, PSResult) else PSResult(True, copy.deepcopy(data))
            return PSResult(True, default_probe(self.state, ident, dict(params or {})))
        if kind == "backup":
            return PSResult(True, {"snapshot": ident})
        if kind == "rollback":
            return PSResult(True, {"restored": True})
        if "Get-MpComputerStatus" in body and "mem_total" in body:      # health monitor snapshot
            return PSResult(True, copy.deepcopy(HEALTH_SNAPSHOT))
        if "Checkpoint-Computer" in body:
            self.calls[-1] = ("snapshot", "restore_point", dict(params or {}))
            if elevate and not self.admin_flag and self.decline_elevation:
                return PSResult(False, error="Administrator permission was declined.", declined=True)
            return PSResult(True, copy.deepcopy(getattr(self, "snapshot_result", {"created": True, "when": "2026-12-18 10:00"})))
        return PSResult(True, {})
