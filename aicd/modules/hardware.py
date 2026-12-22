"""Hardware doctor: what is inside the computer (processor, memory, graphics, board, firmware) and the
evidence Windows keeps about failing hardware: WHEA hardware-error events and Windows Memory Diagnostic
results. Software cannot repair physical faults, so findings here explain the evidence, say whether a
fault is confirmed or only suspected, and recommend what to check. Nothing is invented: a value Windows
does not report is shown as unknown."""
from __future__ import annotations

from ..core.models import Check, Finding
from .common import as_list, num

CATEGORY = "hardware"
SYM = ("hardware_problem",)
# hardware errors are also relevant when the computer crashes, restarts or freezes by itself
ERROR_SYM = SYM + ("bsod", "random_restart", "freezing", "black_screen", "app_crash")
GB = 1024 ** 3

INVENTORY_SCRIPT = r"""
$cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$cpus = @(Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ name = ([string]$_.Name).Trim(); cores = [int]$_.NumberOfCores; threads = [int]$_.NumberOfLogicalProcessors;
                       max_mhz = [int]$_.MaxClockSpeed; current_mhz = [int]$_.CurrentClockSpeed; load = $_.LoadPercentage } })
$ram = @(Get-CimInstance Win32_PhysicalMemory -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ size = [double]$_.Capacity; speed = [int]$_.Speed; slot = [string]$_.DeviceLocator; maker = ([string]$_.Manufacturer).Trim() } })
$slots = 0
try { $slots = [int]((Get-CimInstance Win32_PhysicalMemoryArray -ErrorAction Stop | Measure-Object -Property MemoryDevices -Sum).Sum) } catch { }
$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ name = [string]$_.Name; driver = [string]$_.DriverVersion; code = [int]$_.ConfigManagerErrorCode;
                       status = [string]$_.Status; vram = [double]$_.AdapterRAM } })
$bios = Get-CimInstance Win32_BIOS -ErrorAction SilentlyContinue
$board = Get-CimInstance Win32_BaseBoard -ErrorAction SilentlyContinue
$fw = 'unknown'
if (Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State') { $fw = 'UEFI' }
elseif ($env:firmware_type) { $fw = [string]$env:firmware_type }
$sb = $null
try { $sb = [int](Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State' -Name UEFISecureBootEnabled -ErrorAction Stop).UEFISecureBootEnabled } catch { }
$fans = @()
try { $fans = @(Get-CimInstance Win32_Fan -ErrorAction Stop | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; status = [string]$_.Status; active = $_.ActiveCooling } }) } catch { }
$biosDate = ''
if ($bios -and $bios.ReleaseDate) { $biosDate = ([datetime]$bios.ReleaseDate).ToString('yyyy-MM-dd') }
@{
    maker = [string]$cs.Manufacturer; model = [string]$cs.Model; kind = [int]$cs.PCSystemType
    cpus = $cpus; ram = $ram; ram_slots = $slots; ram_total = [double]$cs.TotalPhysicalMemory
    ram_free = [double]$os.FreePhysicalMemory * 1KB
    gpus = $gpus
    bios = @{ maker = [string]$bios.Manufacturer; version = [string]$bios.SMBIOSBIOSVersion; date = $biosDate }
    board = @{ maker = [string]$board.Manufacturer; product = [string]$board.Product }
    firmware = $fw; secure_boot = $sb; fans = $fans
}
"""

ERRORS_SCRIPT = r"""
$since = (Get-Date).AddDays(-30)
$whea = @()
try {
    $whea = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WHEA-Logger'; StartTime = $since } -MaxEvents 200 -ErrorAction Stop |
        ForEach-Object { [pscustomobject]@{ id = [int]$_.Id; level = [int]$_.Level; time = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm');
                                            text = ([string]$_.Message).Split([char]10)[0].Trim() } })
} catch { }
$mem = @()
try {
    $mem = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-MemoryDiagnostics-Results' } -MaxEvents 5 -ErrorAction Stop |
        ForEach-Object { [pscustomobject]@{ id = [int]$_.Id; time = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm');
                                            text = ([string]$_.Message).Trim() } })
} catch { }
@{ whea = $whea; memory_tests = $mem }
"""


def _analyze_inventory(data, ctx):
    if not data:
        return []
    out = []
    total = num(data.get("ram_total"))
    free = num(data.get("ram_free"))
    if total and total < 4 * GB:
        out.append(Finding(
            id="hw.little_memory", category=CATEGORY, severity="warning", confidence=0.6, hardware=True,
            title=f"This computer has only {total / GB:.1f} GB of memory (RAM)",
            detail="Windows 11 needs at least 4 GB. With less, the computer swaps to the disk and feels slow; no setting can "
                   "add memory.",
            evidence={"ram_total_gb": round(total / GB, 1), "ram_free_gb": round(free / GB, 1),
                      "slots": data.get("ram_slots"), "modules": len(as_list(data.get("ram")))},
            symptoms=list(SYM) + ["slow_pc", "high_memory"],
            advice="Close programs you are not using. A technician can tell you whether more memory can be fitted "
                   f"({len(as_list(data.get('ram')))} of {data.get('ram_slots') or 'unknown'} memory slots are used)."))
    for cpu in as_list(data.get("cpus")):
        mx, cur, load = num(cpu.get("max_mhz")), num(cpu.get("current_mhz")), num(cpu.get("load"))
        if mx and cur and cur < 0.45 * mx and load >= 60:
            out.append(Finding(
                id="hw.cpu_slowed", category=CATEGORY, severity="warning", confidence=0.55,
                title="The processor is running much slower than its normal speed while busy",
                detail=f"{cpu.get('name')}: {cur:.0f} MHz of {mx:.0f} MHz at {load:.0f}% load. This usually means it is "
                       "held back to stay cool (overheating, blocked air vents, dust) or by a power-saving setting.",
                evidence={"cpu": cpu.get("name"), "current_mhz": cur, "max_mhz": mx, "load": load},
                symptoms=list(SYM) + ["slow_pc", "overheating"],
                advice="Plug the laptop in, choose a 'Balanced' or 'Best performance' power mode, keep the vents free and "
                       "have dust cleaned out if the fan is loud. Possible cause, not confirmed."))
    for gpu in as_list(data.get("gpus")):
        code = int(num(gpu.get("code")))
        if code not in (0, 22):   # 22 = disabled by the user; reported by the drivers check
            out.append(Finding(
                id="hw.gpu_error", category=CATEGORY, severity="critical", confidence=0.75,
                title=f"The graphics adapter reports a problem ({gpu.get('name')})",
                detail=f"Windows reports device error code {code} for the graphics adapter. This is usually a driver problem; "
                       "the drivers check offers to repair it.",
                evidence={"gpu": gpu.get("name"), "code": code, "driver": gpu.get("driver")},
                symptoms=list(SYM) + ["graphics_driver", "black_screen"],
                params={"_key": gpu.get("name")},
                advice="Run 'drivers not working' in the doctor to repair the driver. If the screen shows coloured lines or "
                       "artefacts even before Windows starts, the graphics hardware itself may be failing."))
    return out


def _wheatype(text: str) -> str:
    t = (text or "").lower()
    for word, part in (("memory", "memory (RAM)"), ("processor", "processor"), ("cache", "processor"),
                       ("pci express", "a PCI Express device (graphics card, SSD or adapter)"), ("pcie", "a PCI Express device")):
        if word in t:
            return part
    return "a hardware component"


def _analyze_errors(data, ctx):
    if not data:
        return []
    out = []
    whea = as_list(data.get("whea"))
    fatal = [e for e in whea if int(num(e.get("level"))) in (1, 2) or int(num(e.get("id"))) in (1, 18, 20)]
    corrected = [e for e in whea if e not in fatal]
    if fatal:
        part = _wheatype(fatal[0].get("text"))
        out.append(Finding(
            id="hw.fatal_errors", category=CATEGORY, severity="critical", confidence=0.85, hardware=True,
            title=f"Windows recorded {len(fatal)} serious hardware error(s) in the last 30 days",
            detail=f"The hardware itself reported an uncorrectable error, most likely in {part}. Errors like this cause "
                   "blue screens and sudden restarts. Suspected hardware fault - software cannot repair it.",
            evidence={"count": len(fatal), "latest": fatal[0].get("time"), "message": fatal[0].get("text"),
                      "part": part},
            symptoms=list(ERROR_SYM), params={"_key": "fatal"},
            advice="Save your work often and back up important files now. Have the computer checked by a technician; "
                   "mention 'WHEA hardware errors' and the part above. Overheating and overclocking can also cause it."))
    if len(corrected) >= 5:
        part = _wheatype(corrected[0].get("text"))
        out.append(Finding(
            id="hw.corrected_errors", category=CATEGORY, severity="warning", confidence=0.6, hardware=True,
            title=f"The hardware corrected {len(corrected)} errors in the last 30 days",
            detail=f"The hardware fixed these errors itself (mostly {part}), so nothing was lost yet. Many of them can be an "
                   "early sign of a failing part, a loose connection or overheating. Possible hardware problem.",
            evidence={"count": len(corrected), "latest": corrected[0].get("time"), "message": corrected[0].get("text")},
            symptoms=list(ERROR_SYM), params={"_key": "corrected"},
            advice="Keep the computer cool and back up important files. If it also freezes or restarts, have it checked."))
    tests = as_list(data.get("memory_tests"))
    if tests:
        latest = tests[0]
        text = str(latest.get("text") or "").lower()
        if "no errors" in text or int(num(latest.get("id"))) == 1201:
            if ctx.symptoms & set(ERROR_SYM):
                out.append(Finding(
                    id="hw.memory_ok", category=CATEGORY, severity="info", confidence=0.3,
                    title=f"The last Windows memory test ({latest.get('time')}) found no errors",
                    detail="Memory (RAM) faults are therefore unlikely, although a single test pass cannot rule them out.",
                    evidence={"time": latest.get("time")}, symptoms=list(SYM)))
        elif "hardware" in text or "error" in text or int(num(latest.get("id"))) == 1202:
            out.append(Finding(
                id="hw.memory_faulty", category=CATEGORY, severity="critical", confidence=0.95, hardware=True,
                title="Windows Memory Diagnostic found errors in the memory (RAM)",
                detail=f"The memory test on {latest.get('time')} detected hardware errors. Faulty memory causes crashes, "
                       "freezes and damaged files. Confirmed by the memory test - software cannot repair it.",
                evidence={"time": latest.get("time"), "message": latest.get("text")[:300]},
                symptoms=list(ERROR_SYM),
                advice="Back up your files. Memory modules usually have to be replaced; a technician can test each module."))
    elif ctx.symptoms & {"bsod", "random_restart", "freezing", "hardware_problem"}:
        out.append(Finding(
            id="hw.memory_untested", category=CATEGORY, severity="info", confidence=0.3,
            title="The memory (RAM) has never been tested on this computer",
            detail="Crashes and freezes are sometimes caused by faulty memory. Windows has a free memory test.",
            symptoms=list(SYM),
            advice="Save your work, press Start, type 'Windows Memory Diagnostic', choose 'Restart now and check for "
                   "problems'. The result appears after the restart; run the doctor again to read it."))
    return out


CHECKS = [
    Check("hw.inventory", "Processor, memory, graphics and firmware", CATEGORY, INVENTORY_SCRIPT, _analyze_inventory,
          timeout=60, symptoms=SYM + ("slow_pc", "graphics_driver")),
    Check("hw.errors", "Hardware error reports and memory test results", CATEGORY, ERRORS_SCRIPT, _analyze_errors,
          timeout=60, symptoms=ERROR_SYM),
]
REPAIRS: list = []


def component_summary(inventory: dict | None, errors: dict | None) -> list[dict]:
    """Rows for the Hardware Doctor page: part, what Windows reports, and an honest status."""
    rows = []
    inv = inventory or {}
    if not inv:
        return [{"part": "Hardware details", "info": "Not available (the hardware query did not run).", "status": "Unknown"}]
    whea = as_list((errors or {}).get("whea"))
    whea_text = " ".join(str(e.get("text") or "").lower() for e in whea)
    model = " ".join(x for x in (str(inv.get("maker") or "").strip(), str(inv.get("model") or "").strip()) if x)
    rows.append({"part": "Computer", "info": model or "Not reported", "status": "Info"})
    for cpu in as_list(inv.get("cpus")):
        st = "Errors reported" if ("processor" in whea_text or "cache" in whea_text) else "No errors reported"
        rows.append({"part": "Processor", "info": f"{cpu.get('name')} · {cpu.get('cores')} cores / {cpu.get('threads')} threads"
                                                   f" · {num(cpu.get('max_mhz')) / 1000:.1f} GHz", "status": st})
    total = num(inv.get("ram_total"))
    mods = as_list(inv.get("ram"))
    speed = max((int(num(m.get("speed"))) for m in mods), default=0)
    mem_status = "Errors reported" if "memory" in whea_text else "No errors reported"
    for t in as_list((errors or {}).get("memory_tests"))[:1]:
        txt = str(t.get("text") or "").lower()
        mem_status = "Memory test: no errors" if "no errors" in txt else ("Memory test found errors" if "error" in txt else mem_status)
    rows.append({"part": "Memory (RAM)", "info": f"{total / GB:.1f} GB in {len(mods)} module(s)"
                                                + (f" of {inv.get('ram_slots')} slots" if inv.get("ram_slots") else "")
                                                + (f" · {speed} MHz" if speed else ""), "status": mem_status})
    for g in as_list(inv.get("gpus")):
        code = int(num(g.get("code")))
        rows.append({"part": "Graphics", "info": f"{g.get('name')} · driver {g.get('driver') or 'unknown'}",
                     "status": "No errors reported" if code == 0 else f"Device error {code}"})
    b = inv.get("bios") or {}
    rows.append({"part": "Firmware (BIOS/UEFI)", "info": f"{inv.get('firmware', 'unknown')} · {b.get('maker') or ''} "
                                                         f"{b.get('version') or ''} ({b.get('date') or 'date unknown'})".strip(),
                 "status": {1: "Secure Boot on", 0: "Secure Boot off"}.get(inv.get("secure_boot"), "Secure Boot unknown")})
    bd = inv.get("board") or {}
    if bd.get("product"):
        rows.append({"part": "Motherboard", "info": f"{bd.get('maker') or ''} {bd.get('product')}".strip(), "status": "Info"})
    fans = [f for f in as_list(inv.get("fans")) if isinstance(f, dict)]
    if fans:
        bad = [f for f in fans if (f.get("status") or "OK") not in ("OK", "")]
        rows.append({"part": "Fans", "info": f"{len(fans)} reported" + (f" · {', '.join(str(f.get('name')) for f in bad)} not OK" if bad else ""),
                     "status": "Problem reported" if bad else "No errors reported"})
    else:
        rows.append({"part": "Fans", "info": "This computer does not report its fans to Windows (common); listen for a loud "
                                             "or silent fan and check temperatures instead", "status": "Unknown"})
    return rows


OVERVIEW_CHECKS = ("hw.inventory", "hw.errors", "storage.health", "power.battery", "power.thermal")


def hardware_overview(runner) -> tuple[list[dict], list[Finding]]:
    """Read-only Hardware Doctor scan: component rows plus any hardware findings. Runs only the hardware checks."""
    from concurrent.futures import ThreadPoolExecutor
    from . import CHECKS
    ctx_symptoms = {"hardware_problem"}
    from ..core.models import CheckContext
    ctx = CheckContext(is_admin=bool(getattr(runner, "admin", False)), symptoms=ctx_symptoms)

    def one(cid):
        c = CHECKS[cid]
        res = runner.run(c.script, timeout=c.timeout)
        return cid, (res.data if res.ok else None)
    with ThreadPoolExecutor(max_workers=5) as pool:
        data = dict(pool.map(one, OVERVIEW_CHECKS))
    rows = component_summary(data.get("hw.inventory"), data.get("hw.errors"))
    health = data.get("storage.health")
    if health is None:
        rows.append({"part": "Disks", "info": "Not available", "status": "Unknown"})
    for d in as_list((health or {}).get("disks")):
        extra = []
        if d.get("wear") not in (None, ""):
            extra.append(f"{num(d.get('wear')):.0f}% worn")
        if num(d.get("temp")) > 0:
            extra.append(f"{num(d.get('temp')):.0f} °C")
        rows.append({"part": f"Disk ({d.get('media') or 'type unknown'})", "info": " · ".join([str(d.get("name"))] + extra),
                     "status": str(d.get("health") or "Unknown")})
    bat = data.get("power.battery")
    if bat and bat.get("present"):
        design, full = num(bat.get("design")), num(bat.get("full"))
        cap = f"{full / design:.0%} of its original capacity" if design and full else "capacity not reported"
        rows.append({"part": "Battery", "info": cap, "status": "Worn" if design and full and full / design < 0.6 else "OK"})
    elif bat is not None:
        rows.append({"part": "Battery", "info": "No battery (desktop or not reported)", "status": "Info"})
    therm = data.get("power.thermal") or {}
    temps = [num(z.get("celsius")) for z in as_list(therm.get("zones")) if 5 < num(z.get("celsius")) < 130]
    rows.append({"part": "Temperature", "info": (f"Highest sensor {max(temps):.0f} °C" if temps
                                                 else "This computer does not report temperatures to Windows"),
                 "status": ("Hot" if temps and max(temps) >= 90 else "OK") if temps else "Unknown"})
    findings: list[Finding] = []
    for cid in OVERVIEW_CHECKS:
        if data.get(cid) is not None:
            try:
                findings += [f for f in CHECKS[cid].analyze(data[cid], ctx) if f.severity != "info" or f.hardware]
            except Exception:       # one bad reading must not hide the rest of the page
                pass
    return rows, findings
