"""Bluetooth: support service, adapter, radio state and paired devices."""
from __future__ import annotations

from ..core.models import Check, Finding
from .common import RADIOS_CHECK_SCRIPT, analyze_services, as_list, device_finding, services_script

CATEGORY = "bluetooth"
SYM = ("bluetooth_problem", "keyboard_problem", "mouse_problem", "headphones_not_detected")

ADAPTER_SCRIPT = r"""
$all = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Bluetooth'" -ErrorAction SilentlyContinue)
$radios = @()
$devices = @()
foreach ($d in $all) {
    $item = [pscustomobject]@{ name = [string]$d.Name; id = [string]$d.PNPDeviceID; code = [int]$d.ConfigManagerErrorCode; status = [string]$d.Status; cls = 'Bluetooth' }
    if ($d.PNPDeviceID -match '^(USB|PCI|ACPI|SD|UART|BTHUSB)\\' -and $d.Name -notmatch 'Enumerator') { $radios += $item }
    elseif ($d.PNPDeviceID -match '^BTHENUM\\|^BTHLE\\|^BTHLEDEVICE\\') { $devices += $item }
}
@{ adapters = $radios; devices = $devices; total = $all.Count }
"""


def _analyze_service(data, ctx):
    # bthserv is trigger-started (Manual); only a Disabled start type is a fault.
    return analyze_services(data, ctx, CATEGORY, ["bluetooth_problem"], {"bthserv": "Manual"}, confidence=0.9)


def _analyze_adapter(data, ctx):
    from ..nlp.classifier import load_kb
    kb = load_kb()
    if data is None:
        return []
    out: list[Finding] = []
    adapters = as_list(data.get("adapters"))
    if not adapters and "bluetooth_problem" in ctx.symptoms:
        out.append(Finding(
            id="bt.no_adapter", category=CATEGORY, severity="critical", confidence=0.85,
            title="No Bluetooth adapter was found",
            detail="Windows does not see Bluetooth hardware. The driver may be missing, the adapter switched off in the "
                   "firmware (BIOS/UEFI), or the computer may not have Bluetooth.",
            repairs=["device.rescan", "driver.windows_update"], symptoms=["bluetooth_problem"],
            advice="Desktop PCs often have no Bluetooth; a small USB Bluetooth adapter adds it."))
    for a in adapters:
        if int(a.get("code") or 0) not in (0, 45, 24):
            out.append(device_finding(a, CATEGORY, ["bluetooth_problem"], kb, confidence=0.93, what="Bluetooth adapter"))
    for d in as_list(data.get("devices")):
        code = int(d.get("code") or 0)
        if code not in (0, 45, 24) and code != 22:
            out.append(device_finding(d, CATEGORY, list(SYM), kb, confidence=0.7, what="Bluetooth device"))
    return out


def _analyze_radio(data, ctx):
    for r in as_list((data or {}).get("radios")):
        if r.get("kind") == "Bluetooth" and r.get("state") == "Off":
            return [Finding(
                id="bt.radio_off", category=CATEGORY, severity="critical", confidence=0.95,
                title="Bluetooth is switched off",
                detail="The Bluetooth radio is turned off (Bluetooth toggle or airplane mode).",
                repairs=["radio.on"], params={"kind": "Bluetooth", "_key": "bt"}, evidence=r, symptoms=list(SYM))]
    return []


CHECKS = [
    Check("bt.service", "Bluetooth support service", CATEGORY, services_script(["bthserv"]), _analyze_service, symptoms=SYM),
    Check("bt.adapter", "Bluetooth adapter and devices", CATEGORY, ADAPTER_SCRIPT, _analyze_adapter, symptoms=SYM),
    Check("bt.radio", "Bluetooth radio switch", CATEGORY, RADIOS_CHECK_SCRIPT, _analyze_radio, symptoms=SYM),
]

REPAIRS: list = []
