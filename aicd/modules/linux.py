"""First Linux checks and repairs: network, storage and sound.

Scripts are bash (see aicd/core/shell.py) and use only common tools (ip, df, findmnt, nmcli, rfkill,
pactl, systemctl, journalctl). A missing tool is reported as "not known", never as a problem.
"""
from __future__ import annotations

import re

from ..core.models import RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from ..core.shell import Sh
from .audio import AUDIO_SYMPTOMS
from .network import NET_SYMPTOMS
from .storage import SYM as STORAGE_SYMPTOMS

LINUX = ("linux",)
VIRTUAL_IF = re.compile(r"^(lo|docker|veth|br-|virbr|vmnet|vboxnet|tun|tap|wg|zt|tailscale|cni|flannel|kube)")

# ----------------------------------------------------------------------------------------------- network
NET_SCRIPT = Sh(r"""
have ip || fail "The 'ip' command is missing (package iproute2), so the network cannot be checked"
section links;   ip -o link show 2>/dev/null || true
section addr;    ip -o addr show 2>/dev/null || true
section route;   ip route show default 2>/dev/null || true
section rfkill;  if have rfkill; then rfkill list 2>/dev/null || true; else echo absent; fi
section nm;      if have nmcli; then nmcli -t -f RUNNING,STATE,CONNECTIVITY,WIFI-HW,WIFI general 2>/dev/null || echo "not running"; else echo absent; fi
section ping;    if have ping; then if ping -c1 -W2 1.1.1.1 >/dev/null 2>&1 || ping -c1 -W2 8.8.8.8 >/dev/null 2>&1; then echo ok; else echo fail; fi; else echo none; fi
section resolve; if have getent; then if timeout 6 getent hosts example.com >/dev/null 2>&1; then echo ok; else echo fail; fi; else echo none; fi
section resolved; if have resolvectl; then echo present; else echo absent; fi
""")


def _interfaces(data: dict) -> dict[str, dict]:
    ifs: dict[str, dict] = {}
    for line in (data.get("links") or "").splitlines():
        m = re.match(r"\d+:\s+([^:@\s]+)[^:]*:\s+<([^>]*)>.*?(?:state\s+(\S+))?", line)
        if not m or VIRTUAL_IF.match(m.group(1)):
            continue
        flags = m.group(2).split(",")
        state = re.search(r"state\s+(\S+)", line)
        ifs[m.group(1)] = {"up": "UP" in flags, "carrier": "LOWER_UP" in flags,
                           "state": state.group(1) if state else "", "wifi": m.group(1).startswith(("wl", "wlan")),
                           "v4": [], "v6": []}
    for line in (data.get("addr") or "").splitlines():
        m = re.match(r"\d+:\s+(\S+)\s+(inet6?)\s+(\S+)", line)
        if m and m.group(1) in ifs:
            addr = m.group(3).split("/")[0]
            if m.group(2) == "inet":
                ifs[m.group(1)]["v4"].append(addr)
            elif not addr.lower().startswith("fe80") and "scope global" in line:
                ifs[m.group(1)]["v6"].append(addr)
    return ifs


def _rfkill_wifi(text: str) -> dict:
    """{'soft': bool, 'hard': bool} for wireless LAN devices, or {} if unknown."""
    if not text or text.strip() == "absent":
        return {}
    res, current = {"soft": False, "hard": False}, None
    found = False
    for line in text.splitlines():
        m = re.match(r"\s*\d+:\s+[^:]+:\s+(.*)", line)
        if m:
            current = "wireless lan" in m.group(1).lower()
            found = found or current
            continue
        if current:
            if re.search(r"Soft blocked:\s*yes", line):
                res["soft"] = True
            if re.search(r"Hard blocked:\s*yes", line):
                res["hard"] = True
    return res if found else {}


def _analyze_net(data, ctx):
    if not data:
        return []
    out = []
    ifs = _interfaces(data)
    nm = (data.get("nm") or "").strip()
    nm_fields = nm.split(":") if ":" in nm else []
    rf = _rfkill_wifi(data.get("rfkill") or "")
    wired_ok = any(not i["wifi"] and i["carrier"] and (i["v4"] or i["v6"]) for i in ifs.values())
    radio_problem = False
    sym = list(NET_SYMPTOMS)
    if rf.get("hard"):
        radio_problem = True
        out.append(Finding(
            id="lx.net.wifi_hard_blocked", category="network", severity="critical", confidence=0.9,
            title="Wi-Fi is switched off by a hardware switch or key",
            detail="The wireless card reports a hardware block. Software cannot turn this on.",
            params={"_key": "rfhard"}, symptoms=["wifi_problem", "no_internet"], user_check=False,
            advice="Press the Wi-Fi key (often Fn + a key with an antenna symbol) or slide the wireless switch, then try again. Also check that flight mode is off in the BIOS/UEFI settings."))
    elif rf.get("soft"):
        radio_problem = True
        out.append(Finding(
            id="lx.net.wifi_blocked", category="network", severity="critical", confidence=0.9,
            title="Wi-Fi is turned off (flight mode or software block)",
            detail="The wireless card is blocked by software (rfkill), so it cannot connect.",
            repairs=["lx.net.rfkill_unblock"], params={"_key": "rfsoft"}, symptoms=["wifi_problem", "no_internet"]))
    if nm == "not running":
        out.append(Finding(
            id="lx.net.nm_stopped", category="network", severity="critical", confidence=0.85,
            title="The network service (NetworkManager) is not running",
            detail="NetworkManager manages Wi-Fi and wired connections; while it is stopped the computer will not connect.",
            repairs=["lx.net.restart_nm"], params={"_key": "nm"}, symptoms=sym))
    elif len(nm_fields) >= 5 and nm_fields[3] == "enabled" and nm_fields[4] == "disabled" and not wired_ok and not radio_problem:
        radio_problem = True
        out.append(Finding(
            id="lx.net.wifi_off", category="network", severity="critical", confidence=0.85,
            title="Wi-Fi is turned off in the network settings",
            detail="The Wi-Fi radio is switched off in NetworkManager.",
            repairs=["lx.net.wifi_on"], params={"_key": "nmwifi"}, symptoms=["wifi_problem", "no_internet"]))
    if radio_problem and not wired_ok:
        return out
    if not ifs:
        return out
    with_addr = [n for n, i in ifs.items() if i["v4"] or i["v6"]]
    real_v4 = [n for n, i in ifs.items() if any(not a.startswith("169.254.") for a in i["v4"]) or i["v6"]]
    restart = ["lx.net.restart_nm"] if nm_fields or nm == "not running" else []
    if not any(i["carrier"] for i in ifs.values()):
        out.append(Finding(
            id="lx.net.no_link", category="network", severity="critical", confidence=0.75,
            title="No network connection is active (no cable and no Wi-Fi network joined)",
            detail="None of the network adapters is connected: " + ", ".join(sorted(ifs)) + ".",
            repairs=restart, params={"_key": "nolink"}, symptoms=sym,
            advice="Plug in the network cable firmly, or choose a Wi-Fi network from the network menu and enter its password."))
        return out
    if not real_v4:
        out.append(Finding(
            id="lx.net.no_address", category="network", severity="critical", confidence=0.8,
            title="Connected, but the computer did not get a network address",
            detail="The adapter is connected but has no usable address (" + (", ".join(with_addr) or "none") +
                   "). The router's DHCP service did not answer.",
            repairs=restart, params={"_key": "noaddr"}, symptoms=sym,
            advice="Restart the router. If other devices work, reconnecting usually fixes it."))
        return out
    if not (data.get("route") or "").strip():
        out.append(Finding(
            id="lx.net.no_route", category="network", severity="critical", confidence=0.8,
            title="The computer has an address but no way out to the internet (no default gateway)",
            detail="There is no default route, so traffic cannot reach the router.",
            repairs=restart, params={"_key": "noroute"}, symptoms=sym))
        return out
    ping, resolve = (data.get("ping") or "").strip(), (data.get("resolve") or "").strip()
    if ping == "ok" and resolve == "fail":
        out.append(Finding(
            id="lx.net.dns", category="network", severity="critical", confidence=0.85,
            title="Websites' names cannot be looked up (DNS is failing)",
            detail="The internet is reachable by address, but name lookups fail, so websites do not open.",
            repairs=(["lx.net.restart_resolved"] if (data.get("resolved") or "").strip() == "present" else []) + restart,
            params={"_key": "dns"}, symptoms=["dns_error", "no_internet", "limited_connectivity"]))
    elif ping == "fail" and resolve == "fail":
        out.append(Finding(
            id="lx.net.no_internet", category="network", severity="critical", confidence=0.7,
            title="Connected to the network, but the internet cannot be reached",
            detail="The router is set, but neither internet addresses nor names answer. The problem is usually the router or the internet provider.",
            repairs=restart, params={"_key": "noinet"}, symptoms=sym,
            advice="Check whether other devices can use the internet. If not, restart the router or contact the provider."))
    return out


# ----------------------------------------------------------------------------------------------- storage
STORAGE_SCRIPT = Sh(r"""
section df;      df -P -k -x tmpfs -x devtmpfs -x squashfs -x efivarfs 2>/dev/null || df -P -k 2>/dev/null || true
section inodes;  df -P -i -x tmpfs -x devtmpfs -x squashfs -x efivarfs 2>/dev/null || true
section mounts;  findmnt -rn -o TARGET,OPTIONS 2>/dev/null || cut -d' ' -f2,4 /proc/mounts 2>/dev/null || true
section thumbs;  du -sk "$HOME/.cache/thumbnails" 2>/dev/null | cut -f1
section trash;   du -sk "$HOME/.local/share/Trash" 2>/dev/null | cut -f1
section journal; if have journalctl; then journalctl --disk-usage 2>/dev/null || true; fi
section pkgcache; du -skc /var/cache/apt/archives /var/cache/dnf /var/cache/pacman/pkg 2>/dev/null | tail -n1 | cut -f1
""")

MAIN_MOUNTS = ("/", "/home", "/var", "/boot", "/boot/efi")


def _size_kb(text: str) -> int:
    m = re.search(r"([\d.]+)\s*([KMGT])", text or "")
    if not m:
        return int(text) if (text or "").strip().isdigit() else 0
    return int(float(m.group(1)) * {"K": 1, "M": 1024, "G": 1024 ** 2, "T": 1024 ** 3}[m.group(2)])


def _df(text: str) -> dict[str, dict]:
    out = {}
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 6 and parts[1].isdigit():
            total, used, free = int(parts[1]), int(parts[2]), int(parts[3])
            out[" ".join(parts[5:])] = {"device": parts[0], "total": total, "used": used, "free": free}
    return out


def _gb(kb: int) -> str:
    return f"{kb / 1024 / 1024:.1f} GB"


def _analyze_storage(data, ctx):
    if not data:
        return []
    out = []
    space, inodes = _df(data.get("df")), _df(data.get("inodes"))
    thumbs, journal = _size_kb(data.get("thumbs")), _size_kb(data.get("journal"))
    pkg, trash = _size_kb(data.get("pkgcache")), _size_kb(data.get("trash"))
    for mount, d in space.items():
        if mount not in MAIN_MOUNTS or d["total"] < 100 * 1024:
            continue
        pct = 100 * d["free"] / d["total"] if d["total"] else 100
        small = d["total"] < 4 * 1024 * 1024   # /boot-sized partitions: judge by percent only
        critical = pct < 3 or (not small and d["free"] < 512 * 1024)
        warning = pct < 10 and (small or d["free"] < 5 * 1024 * 1024)
        if not (critical or warning):
            continue
        repairs = []
        if mount in ("/home", "/") and thumbs > 50 * 1024:
            repairs.append("lx.storage.clean_thumbnails")
        if mount in ("/", "/var") and journal > 300 * 1024:
            repairs.append("lx.storage.vacuum_journal")
        if mount in ("/", "/var") and pkg > 200 * 1024:
            repairs.append("lx.storage.clean_packages")
        advice = "Move big files you no longer need to another drive, or uninstall programs you do not use."
        if trash > 100 * 1024:
            advice = f"The Trash holds {_gb(trash)}: empty it if nothing in it is needed (it is never emptied automatically). " + advice
        out.append(Finding(
            id="lx.disk_full", category="storage", severity="critical" if critical else "warning", confidence=0.95,
            title=f"The disk for {mount} is almost full ({_gb(d['free'])} free, {pct:.0f}%)",
            detail=f"{mount} ({d['device']}) has {_gb(d['free'])} free of {_gb(d['total'])}. A full disk makes programs fail, "
                   "updates stop and the computer slow.",
            repairs=repairs, params={"_key": mount, "mount": mount},
            evidence={"free_kb": d["free"], "total_kb": d["total"], "thumbnails_kb": thumbs, "journal_kb": journal,
                      "package_cache_kb": pkg, "trash_kb": trash},
            symptoms=["disk_full", "slow_pc"], advice=advice))
    for mount, d in inodes.items():
        if mount in MAIN_MOUNTS and d["total"] and d["used"] / d["total"] > 0.95:
            out.append(Finding(
                id="lx.inodes_full", category="storage", severity="critical", confidence=0.9,
                title=f"{mount} has run out of space for new files (too many small files)",
                detail=f"{d['used']} of {d['total']} file entries are used. New files cannot be created even if space is free.",
                params={"_key": "inodes" + mount}, symptoms=["disk_full", "disk_errors"],
                advice="Usually one folder holds millions of small files (a cache or a log folder). Deleting that cache frees them."))
    for line in (data.get("mounts") or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] in ("/", "/home") and "ro" in parts[1].split(","):
            out.append(Finding(
                id="lx.readonly", category="storage", severity="critical", confidence=0.85, hardware=True,
                title=f"{parts[0]} is read-only: nothing can be saved",
                detail="Linux switches a disk to read-only when it finds file system errors, often because the disk is failing.",
                params={"_key": "ro" + parts[0]}, symptoms=["disk_errors", "disk_full", "app_crash"],
                advice="Back up important files now. Then restart: most systems check and repair the file system at start-up "
                       "(or run fsck from a recovery/live USB). If it keeps happening, the disk should be replaced."))
    return out


# ----------------------------------------------------------------------------------------------- audio
AUDIO_SCRIPT = Sh(r"""
have pactl || fail "The 'pactl' command is missing (package pulseaudio-utils or pipewire-pulse), so sound cannot be checked"
section server;   pactl info 2>/dev/null | grep -E '^(Server Name|Default Sink|Default Source):' || echo "not running"
section sinks;    pactl list short sinks 2>/dev/null || true
section mute;     pactl get-sink-mute @DEFAULT_SINK@ 2>/dev/null || true
section volume;   pactl get-sink-volume @DEFAULT_SINK@ 2>/dev/null || true
section cards;    cat /proc/asound/cards 2>/dev/null || echo absent
""")


def _analyze_audio(data, ctx):
    if not data:
        return []
    server = (data.get("server") or "").strip()
    cards = (data.get("cards") or "").strip()
    no_cards = "no soundcards" in cards.lower()
    if server == "not running":
        return [Finding(
            id="lx.audio.server_down", category="audio", severity="critical", confidence=0.85,
            title="The sound service (PipeWire/PulseAudio) is not running",
            detail="Programs send sound to this service; while it is down there is no sound at all.",
            repairs=["lx.audio.restart_server"], params={"_key": "server"}, symptoms=list(AUDIO_SYMPTOMS))]
    sink = re.search(r"Default Sink:\s*(\S+)", server)
    sinks = [l for l in (data.get("sinks") or "").splitlines() if l.strip()]
    if not sinks or (sink and sink.group(1) == "auto_null"):
        if no_cards:
            return [Finding(
                id="lx.audio.no_card", category="audio", severity="critical", confidence=0.8, hardware=True,
                title="Linux does not see any sound card",
                detail="The kernel reports no sound cards, so there is nothing to play sound on.",
                params={"_key": "nocard"}, symptoms=["no_sound", "mic_not_working"],
                advice="Check that sound is enabled in the BIOS/UEFI. For newer laptops, install the 'sof-firmware' "
                       "(or 'firmware-sof-signed') package and restart.")]
        return [Finding(
            id="lx.audio.no_output", category="audio", severity="critical", confidence=0.75,
            title="The sound service has no speakers or headphones to play on",
            detail="Only a dummy output exists. The sound service often fixes this after a restart.",
            repairs=["lx.audio.restart_server"], params={"_key": "dummy"}, symptoms=["no_sound", "headphones_not_detected"])]
    out = []
    name = sink.group(1) if sink else "the default output"
    if re.search(r"Mute:\s*yes", data.get("mute") or ""):
        out.append(Finding(
            id="lx.audio.muted", category="audio", severity="critical", confidence=0.95,
            title="The sound output is muted", detail=f"{name} is muted.",
            repairs=["lx.audio.unmute"], params={"_key": "mute"}, symptoms=["no_sound"]))
    levels = [int(x) for x in re.findall(r"(\d+)%", data.get("volume") or "")]
    if levels and max(levels) < 5:
        out.append(Finding(
            id="lx.audio.volume_low", category="audio", severity="critical", confidence=0.9,
            title=f"The volume is at {max(levels)}%", detail=f"{name} is turned down to {max(levels)}%.",
            repairs=["lx.audio.set_volume"], params={"_key": "vol"}, symptoms=["no_sound", "audio_quality"]))
    return out


CHECKS = [
    Check("lx.net", "Network connection (Linux)", "network", NET_SCRIPT, _analyze_net, network_test=True, timeout=30,
          symptoms=NET_SYMPTOMS, platforms=LINUX),
    Check("lx.storage", "Disk space and file systems (Linux)", "storage", STORAGE_SCRIPT, _analyze_storage, timeout=60,
          symptoms=STORAGE_SYMPTOMS, platforms=LINUX),
    Check("lx.audio", "Sound output (Linux)", "audio", AUDIO_SCRIPT, _analyze_audio, timeout=20,
          symptoms=AUDIO_SYMPTOMS, platforms=LINUX),
]


def _level_ok(p: dict) -> bool:
    try:
        return 1 <= int(p.get("level", 0)) <= 100
    except (TypeError, ValueError):
        return False


REPAIRS = [
    Repair("lx.net.rfkill_unblock", "Turn Wi-Fi back on (remove the software block)",
           "Removes the software block from the wireless card.", "network",
           Sh("rfkill unblock wifi 2>/dev/null || nmcli radio wifi on 2>/dev/null || fail 'Wi-Fi could not be unblocked'\nsleep 4\nsection done\necho 1"),
           rollback_script=Sh("rfkill block wifi 2>/dev/null || nmcli radio wifi off\nsection restored\necho 1"),
           verify_checks=("lx.net",), platforms=LINUX),
    Repair("lx.net.wifi_on", "Turn Wi-Fi on", "Switches the Wi-Fi radio on in NetworkManager.", "network",
           Sh("nmcli radio wifi on || fail 'NetworkManager refused to turn Wi-Fi on'\nsleep 6\nsection done\necho 1"),
           rollback_script=Sh("nmcli radio wifi off\nsection restored\necho 1"), verify_checks=("lx.net",), platforms=LINUX),
    Repair("lx.net.restart_nm", "Restart the network service",
           "Restarts NetworkManager. Connections drop for a few seconds and reconnect.", "network",
           Sh("systemctl restart NetworkManager || fail 'NetworkManager could not be restarted'\nsleep 8\nsection done\necho 1"),
           risk=RISK_MODERATE, admin=True, verify_checks=("lx.net",), platforms=LINUX),
    Repair("lx.net.restart_resolved", "Restart the name lookup service (DNS)",
           "Restarts systemd-resolved, which turns website names into addresses.", "network",
           Sh("systemctl restart systemd-resolved || fail 'systemd-resolved could not be restarted'\nsleep 3\nsection done\necho 1"),
           risk=RISK_MODERATE, admin=True, verify_checks=("lx.net",), platforms=LINUX),
    Repair("lx.storage.clean_thumbnails", "Delete the picture preview cache",
           "Deletes saved thumbnail previews. They are rebuilt automatically; no pictures or personal files are touched.",
           "storage", Sh('rm -rf -- "$HOME/.cache/thumbnails" || fail "The thumbnail cache could not be deleted"\nsection done\necho 1'),
           verify_checks=("lx.storage",), platforms=LINUX),
    Repair("lx.storage.vacuum_journal", "Shrink the system log to 200 MB",
           "Deletes the oldest system log entries until the log uses 200 MB.", "storage",
           Sh("journalctl --vacuum-size=200M || fail 'The system log could not be shrunk'\nsection done\necho 1"),
           risk=RISK_MODERATE, admin=True, verify_checks=("lx.storage",), platforms=LINUX),
    Repair("lx.storage.clean_packages", "Delete downloaded installation packages",
           "Deletes cached package downloads (already installed; they can be downloaded again).", "storage",
           Sh("if have apt-get; then apt-get clean\nelif have dnf; then dnf clean packages\nelif have pacman; then pacman -Sc --noconfirm\n"
              "else fail 'No supported package manager found'; fi\nsection done\necho 1"),
           risk=RISK_MODERATE, admin=True, verify_checks=("lx.storage",), platforms=LINUX),
    Repair("lx.audio.unmute", "Unmute the sound output", "Turns mute off.", "audio",
           Sh("pactl set-sink-mute @DEFAULT_SINK@ 0 || fail 'Could not unmute'\nsection done\necho 1"),
           rollback_script=Sh("pactl set-sink-mute @DEFAULT_SINK@ 1\nsection restored\necho 1"),
           verify_checks=("lx.audio",), platforms=LINUX),
    Repair("lx.audio.set_volume", "Raise the volume", "Sets the volume to a normal level (50%).", "audio",
           Sh('case "$AICD_P_LEVEL" in ""|*[!0-9]*) fail "bad level";; esac\n'
              'pactl set-sink-volume @DEFAULT_SINK@ "${AICD_P_LEVEL}%" || fail "Could not set the volume"\nsection done\necho 1'),
           default_params={"level": 50}, validate=_level_ok, verify_checks=("lx.audio",), platforms=LINUX),
    Repair("lx.audio.restart_server", "Restart the sound service",
           "Restarts PipeWire or PulseAudio. Sound that is playing stops for a moment.", "audio",
           Sh("if systemctl --user cat pipewire.service >/dev/null 2>&1; then\n"
              "  systemctl --user restart pipewire pipewire-pulse wireplumber 2>/dev/null || systemctl --user restart pipewire pipewire-pulse || fail 'PipeWire could not be restarted'\n"
              "elif have pulseaudio; then pulseaudio -k 2>/dev/null; sleep 1; pulseaudio --start || fail 'PulseAudio could not be started'\n"
              "else fail 'No PipeWire or PulseAudio found'; fi\nsleep 3\nsection done\necho 1"),
           risk=RISK_MODERATE, verify_checks=("lx.audio",), platforms=LINUX),
]
