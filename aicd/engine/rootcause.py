"""Root cause across findings: one fault often explains several others.

A failing disk makes the PC slow, breaks updates and corrupts files; a stopped DHCP service leaves no
IP address, so DNS and the internet fail too. Treating those as separate problems repairs symptoms
(sometimes harmfully: chkdsk or SFC on a dying disk) and hides the real cause.

Each rule says: when finding C is present, it most likely explains findings E1, E2…; some of those
must NOT be repaired while C is present, because the repair could cause harm. The engine repairs the
cause first, then re-checks the explained findings instead of repairing them blindly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from ..core.models import Finding

DISK = ("storage.disk_failing", "storage.smart_failure", "storage.bad_blocks", "storage.io_errors")
RAM = ("sys.ram_faulty", "hw.memory_faulty")
LINK_DOWN = ("net.adapter_disabled", "net.no_adapter", "net.cable_unplugged", "net.wifi_radio_off",
             "net.wifi_disconnected", "net.wifi_no_known")
NET_UPPER = ("net.offline", "net.no_gateway", "net.apipa", "net.dns_failure", "net.gateway_unreachable",
             "net.upstream_down", "net.captive_portal")


def _service(*names: str) -> Callable[[Finding], bool]:
    wanted = {n.lower() for n in names}
    return lambda f: str(f.params.get("name", "")).lower() in wanted


@dataclass
class Rule:
    causes: tuple[str, ...]
    explains: tuple[str, ...]
    why: str
    block: tuple[str, ...] = ()            # explained findings that must not be repaired while the cause is present
    when: Optional[Callable[[Finding], bool]] = None
    name: str = field(default="")


RULES: list[Rule] = [
    # hardware first: software repairs on failing hardware can destroy data
    Rule(DISK, ("perf.disk_saturated", "perf.not_responding", "storage.fs_errors", "sys.unrepaired_files",
                "sys.component_store", "update.failures", "update.search_broken", "apps.crashing", "sys.bsod",
                "sys.crash_unknown", "sys.shell_crashes", "search.index_broken", "sys.integrity_unverified"),
         "A failing disk loses data, slows everything down and makes Windows files, updates and programs fail.",
         block=("storage.fs_errors", "sys.unrepaired_files", "sys.component_store", "update.failures",
                "update.search_broken", "search.index_broken", "sys.integrity_unverified"),
         name="failing disk"),
    Rule(RAM, ("sys.bsod", "sys.crash_unknown", "sys.crash_core", "apps.crashing", "sys.unrepaired_files",
               "storage.fs_errors", "sys.shell_crashes", "sys.component_store"),
         "Faulty memory (RAM) corrupts whatever passes through it: crashes, blue screens and damaged files follow.",
         block=("storage.fs_errors", "sys.unrepaired_files", "sys.component_store"), name="faulty memory"),
    Rule(("hw.fatal_errors", "sys.hardware_errors"), ("sys.bsod", "sys.crash_unknown", "sys.crash_core", "sys.power_loss"),
         "Windows recorded serious hardware errors; blue screens and sudden restarts are the usual result.",
         name="hardware errors"),
    Rule(("power.high_temperature", "power.throttling"), ("hw.cpu_slowed", "perf.not_responding", "sys.power_loss",
                                                          "perf.cpu_saturated"),
         "An overheating processor slows itself down, and very high temperatures switch the computer off.",
         name="overheating"),
    # Windows state
    Rule(("time.wrong",), ("update.search_broken", "update.failures", "net.captive_portal"),
         "A wrong clock makes secure connections fail, so Windows Update and many websites stop working.",
         name="wrong clock"),
    Rule(("storage.low_space",), ("update.low_space", "update.failures", "perf.no_pagefile", "perf.memory_pressure",
                                  "recovery.no_restore_points", "search.index_broken"),
         "With the system drive full, updates cannot download, memory cannot grow onto the disk and restore points "
         "cannot be saved.", name="full drive"),
    Rule(("sys.reboot_pending",), ("update.failures", "apps.msi_failures", "sys.unrepaired_files"),
         "Windows is waiting for a restart; until then, updates and installers fail.", name="pending restart"),
    Rule(("security.active_threat",), ("browser.hijack_policies", "browser.hijacked_shortcuts", "security.hosts_hijack",
                                       "security.realtime_off", "security.suspicious_process", "security.suspicious_startup"),
         "Malware changes browser and security settings; removing it first stops it from changing them back.",
         name="malware"),
    Rule(("display.basic_driver",), ("display.brightness_unsupported", "display.brightness_control", "display.low_resolution",
                                     "display.second_not_detected", "display.low_refresh"),
         "Without the real graphics driver, Windows cannot control brightness, resolution or extra monitors.",
         name="missing graphics driver"),
    Rule(("sys.changed_before_problem",), ("sys.bsod", "sys.power_loss", "sys.crash_unknown", "sys.crash_core", "apps.crashing"),
         "These problems began right after a driver, update or program was installed.",
         name="change before problem"),
    Rule(("perf.boot_culprits",), ("perf.startup_load",),
         "Windows measured which programs, drivers or services slow start-up; those are dealt with first.",
         name="measured start-up delays"),
    Rule(("sys.crash_driver",), ("sys.bsod", "sys.crash_unknown"),
         "The crash dumps name the driver behind the blue screens.", name="crashing driver"),
    # services whose absence produces other findings
    Rule(("service.stopped", "service.disabled"), ("audio.no_device", "audio.endpoint_disabled", "audio.no_sound_card",
                                                   "audio.default_device"),
         "With the Windows audio service stopped, sound devices cannot be found or used.",
         when=_service("Audiosrv", "AudioEndpointBuilder"), name="audio service"),
    Rule(("service.stopped", "service.disabled"), ("net.apipa", "net.no_gateway", "net.dns_failure", "net.offline"),
         "Without the DHCP service the computer gets no address from the router, so nothing else on the network works.",
         when=_service("Dhcp"), name="DHCP service"),
    Rule(("service.stopped", "service.disabled"), ("net.dns_failure",),
         "Without the DNS Client service, website names cannot be looked up.", when=_service("Dnscache"), name="DNS service"),
    Rule(("service.stopped", "service.disabled"), ("net.wifi_disconnected", "net.wifi_no_known", "net.offline"),
         "Without the WLAN service, Wi-Fi cannot connect.", when=_service("WlanSvc"), name="Wi-Fi service"),
    Rule(("service.stopped", "service.disabled"), ("printer.stuck_queue", "printer.none", "printer.no_default",
                                                   "printer.offline"),
         "Without the Print Spooler service nothing can be printed and printers seem to vanish.",
         when=_service("Spooler"), name="print service"),
    Rule(("service.stopped", "service.disabled"), ("update.search_broken", "update.failures"),
         "Windows Update cannot work while its services are stopped or disabled.",
         when=_service("wuauserv", "BITS", "CryptSvc", "TrustedInstaller"), name="update services"),
    # the network stack, from the bottom layer up
    Rule(LINK_DOWN, NET_UPPER, "There is no working connection to the router, so everything above it fails too.",
         name="no network link"),
    Rule(("net.apipa",), ("net.no_gateway", "net.dns_failure", "net.offline", "net.gateway_unreachable", "net.upstream_down"),
         "The router did not give this computer an address, so it cannot reach the router or the internet.",
         name="no address from the router"),
    Rule(("net.wifi_weak",), ("net.local_loss", "net.local_lag"),
         "A weak Wi-Fi signal makes messages get lost or delayed on the way to the router.", name="weak Wi-Fi"),
    Rule(("net.local_loss", "net.local_lag"), ("net.upstream_loss", "net.upstream_slow", "net.dns_slow"),
         "When the link to the router itself is bad, everything beyond it looks bad too.", name="bad link to the router"),
    Rule(("net.gateway_unreachable",), ("net.dns_failure", "net.offline", "net.upstream_down"),
         "The router does not answer, so names cannot be looked up and the internet cannot be reached.",
         name="router not answering"),
]


def _rule_for_cause(f: Finding) -> list[Rule]:
    return [r for r in RULES if f.id in r.causes and (r.when is None or r.when(f))]


def correlate(findings: list[Finding]) -> list[Finding]:
    """Link explained findings to their most likely cause and put causes first. Returns the new order.

    Sets on each explained finding: explained_by (cause key), cause_note (why) and block_repair (True when its
    repairs must wait for the cause). The cause gets explains = [keys]."""
    for f in findings:
        f.explained_by, f.cause_note, f.block_repair, f.explains = "", "", False, []
    by_id: dict[str, list[Finding]] = {}
    for f in findings:
        by_id.setdefault(f.id, []).append(f)
    for rule in RULES:                     # rule order = priority: hardware before software, lower layers first
        causes = [c for cid in rule.causes for c in by_id.get(cid, []) if rule.when is None or rule.when(c)]
        if not causes:
            continue
        cause = causes[0]
        for eid in rule.explains:
            for e in by_id.get(eid, []):
                if e is cause or e.explained_by or cause.explained_by == e.key:
                    continue
                e.explained_by = cause.key
                e.cause_note = f"Most likely caused by: {cause.title} ({rule.name}). {rule.why}"
                e.block_repair = eid in rule.block
                cause.explains.append(e.key)
    # order: each cause with the findings it explains right after it; groups keep the best rank of any member
    position = {f.key: i for i, f in enumerate(findings)}
    keyed = {f.key: f for f in findings}

    def chain(f: Finding) -> list[Finding]:
        out, seen = [f], {f.key}
        while out[-1].explained_by in keyed and out[-1].explained_by not in seen:
            seen.add(out[-1].explained_by)
            out.append(keyed[out[-1].explained_by])
        return out                     # f, its cause, the cause's cause, … root last

    group_pos: dict[str, int] = {}
    for f in findings:
        root = chain(f)[-1]
        group_pos[root.key] = min(group_pos.get(root.key, position[f.key]), position[f.key])
    return sorted(findings, key=lambda f: (group_pos[chain(f)[-1].key], len(chain(f)), position[f.key]))
