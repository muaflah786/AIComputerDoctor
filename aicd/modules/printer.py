"""Printers: print spooler, stuck print queues, offline or paused printers, missing default printer."""
from __future__ import annotations

from ..core.models import RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from .common import analyze_services, as_list, num, services_script

CATEGORY = "printer"
SYM = ("printer_problem", "print_stuck")

# Win32_Printer: PrinterStatus 7 = offline; ExtendedPrinterStatus 7 = offline, 8 = paused; DetectedErrorState 4..12 = paper/toner/jam/door
PRINTERS_SCRIPT = r"""
$printers = @()
foreach ($p in @(Get-CimInstance Win32_Printer -ErrorAction SilentlyContinue)) {
    $jobs = @(Get-CimInstance Win32_PrintJob -ErrorAction SilentlyContinue | Where-Object { ([string]$_.Name).Split(',')[0] -eq $p.Name })
    $oldest = $null
    foreach ($j in $jobs) { if ($j.TimeSubmitted -and ($null -eq $oldest -or $j.TimeSubmitted -lt $oldest)) { $oldest = $j.TimeSubmitted } }
    $age = $null
    if ($oldest) { $age = [int]((Get-Date) - $oldest).TotalMinutes }
    $errJobs = @($jobs | Where-Object { [string]$_.JobStatus -match 'Error|Blocked|Offline|Paper|User Intervention' }).Count
    $printers += [pscustomobject]@{
        name = [string]$p.Name; driver = [string]$p.DriverName; port = [string]$p.PortName; default = [bool]$p.Default
        offline = [bool]$p.WorkOffline; status = [int]$p.PrinterStatus; ext = [int]$p.ExtendedPrinterStatus
        error_state = [int]$p.DetectedErrorState; network = [bool]$p.Network; local = [bool]$p.Local
        virtual = ([string]$p.PortName -match '^(PORTPROMPT|nul|FILE|SHRFAX|XPS|PDF|OneNote|Microsoft\.Office)' -or [string]$p.DriverName -match 'Microsoft (Print To PDF|XPS|Shared Fax)|OneNote|Fax')
        jobs = $jobs.Count; error_jobs = $errJobs; oldest_min = $age
    }
}
@{ printers = $printers }
"""

ERROR_STATES = {4: "out of paper", 5: "low on toner or ink", 6: "out of toner or ink", 7: "has a door open",
                8: "has a paper jam", 9: "is offline", 10: "needs attention (service requested)", 11: "output tray is full"}


def _real(printers):
    return [p for p in printers if not p.get("virtual")]


def _analyze_spooler(data, ctx):
    return analyze_services(data, ctx, CATEGORY, list(SYM), {"Spooler": "Auto"}, confidence=0.95)


def _analyze_printers(data, ctx):
    if data is None:
        return []
    printers = as_list(data.get("printers"))
    real = _real(printers)
    out: list[Finding] = []
    asked = bool(ctx.symptoms & set(SYM))
    if asked and not real:
        out.append(Finding(
            id="printer.none", category=CATEGORY, severity="critical", confidence=0.8,
            title="No printer is installed on this computer",
            detail="Windows only has virtual printers (like 'Print to PDF'), so a real printer cannot be used yet.",
            symptoms=list(SYM),
            advice="Turn the printer on and connect it (USB cable, or the same Wi-Fi). Then open Settings > Bluetooth & "
                   "devices > Printers & scanners > Add device. Windows downloads the driver by itself."))
        return out
    for p in real:
        name = p.get("name")
        jobs, age = int(num(p.get("jobs"))), p.get("oldest_min")
        stuck = jobs > 0 and (int(num(p.get("error_jobs"))) > 0 or (age is not None and num(age) >= 10))
        if stuck:
            out.append(Finding(
                id="printer.stuck_queue", category=CATEGORY, severity="critical", confidence=0.92,
                title=f"{jobs} print job(s) are stuck in the queue of '{name}'",
                detail="A stuck document blocks everything printed after it. Clearing the queue lets printing work again "
                       "(the documents themselves are not touched; print them again afterwards).",
                repairs=["printer.clear_queue"], params={"printer": name, "_key": name},
                evidence={"jobs": jobs, "oldest_minutes": age, "error_jobs": p.get("error_jobs")}, symptoms=list(SYM)))
        if p.get("offline"):
            out.append(Finding(
                id="printer.offline", category=CATEGORY, severity="critical", confidence=0.9,
                title=f"The printer '{name}' is set to 'Use printer offline'",
                detail="Windows is holding documents back instead of sending them to the printer.",
                repairs=["printer.set_online"], params={"printer": name, "_key": name}, symptoms=list(SYM)))
        elif int(num(p.get("ext"))) == 8:
            out.append(Finding(
                id="printer.paused", category=CATEGORY, severity="critical", confidence=0.9,
                title=f"Printing is paused on '{name}'",
                detail="The print queue has been paused, so nothing is sent to the printer.",
                repairs=["printer.resume"], params={"printer": name, "_key": name}, symptoms=list(SYM)))
        elif int(num(p.get("status"))) == 7 or int(num(p.get("ext"))) == 7:
            out.append(Finding(
                id="printer.unreachable", category=CATEGORY, severity="warning", confidence=0.75,
                title=f"Windows cannot reach the printer '{name}'",
                detail="The printer is switched off, asleep, disconnected, or (for a network printer) on a different network.",
                symptoms=list(SYM), hardware=True,
                advice="Switch the printer off and on, check the USB cable or that it is on the same Wi-Fi, then try again. "
                       "If it is a Wi-Fi printer whose address changed, remove it and add it again in Printers & scanners."))
        err = int(num(p.get("error_state")))
        if err in ERROR_STATES and err != 9:
            out.append(Finding(
                id="printer.hardware_state", category=CATEGORY, severity="warning", confidence=0.85,
                title=f"The printer '{name}' {ERROR_STATES[err]}",
                detail="The printer itself reports this problem; software cannot fix it.",
                symptoms=list(SYM), hardware=True, params={"_key": name},
                advice="Check the printer: paper, ink or toner, doors and any jammed paper. Then switch it off and on."))
    if asked and real and not any(p.get("default") for p in printers):
        choices = [{"value": p["name"], "label": p["name"]} for p in real]
        out.append(Finding(
            id="printer.no_default", category=CATEGORY, severity="warning", confidence=0.7,
            title="No default printer is set",
            detail="Programs print to the default printer; without one, Print may do nothing or ask every time.",
            repairs=["printer.set_default"], params={"_choices": {"printer": choices}}, symptoms=list(SYM)))
    elif asked and real:
        default = next((p for p in printers if p.get("default")), None)
        if default and default.get("virtual"):
            choices = [{"value": p["name"], "label": p["name"]} for p in real]
            out.append(Finding(
                id="printer.default_is_virtual", category=CATEGORY, severity="warning", confidence=0.75,
                title=f"The default printer is '{default.get('name')}', which is not a real printer",
                detail="Documents are saved as a file instead of being printed on paper.",
                repairs=["printer.set_default"], params={"_choices": {"printer": choices}, "previous": default.get("name")},
                symptoms=list(SYM)))
    return out


def _valid_printer(p):
    name = p.get("printer")
    return isinstance(name, str) and 0 < len(name) < 260 and "'" not in name


CHECKS = [
    Check("printer.spooler", "Print Spooler service", CATEGORY, services_script(["Spooler"]), _analyze_spooler, symptoms=SYM),
    Check("printer.printers", "Printers and print queues", CATEGORY, PRINTERS_SCRIPT, _analyze_printers, timeout=60, symptoms=SYM),
]

REPAIRS = [
    Repair("printer.clear_queue", "Clear the stuck print queue",
           "Stops the Print Spooler, removes the stuck print jobs, and starts it again. Your documents are not "
           "touched; print them again afterwards.", CATEGORY, r"""
$spool = Join-Path $env:SystemRoot 'System32\spool\PRINTERS'
Stop-Service -Name Spooler -Force -ErrorAction Stop
$deadline = (Get-Date).AddSeconds(15)
while ((Get-Service Spooler).Status -ne 'Stopped' -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
$removed = 0
foreach ($f in @(Get-ChildItem -LiteralPath $spool -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.Extension -in '.SPL', '.SHD', '.spl', '.shd', '.TMP', '.tmp' })) {
    try { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction Stop; $removed++ } catch { }
}
Start-Service -Name Spooler -ErrorAction Stop
Start-Sleep -Seconds 3
@{ removed = $removed; spooler = [string](Get-Service Spooler).Status }
""", risk=RISK_MODERATE, admin=True, timeout=120, validate=_valid_printer,
           verify_checks=("printer.printers",), success_hint="Print your document again."),
    Repair("printer.set_online", "Switch the printer back online",
           "Turns off 'Use printer offline' so documents are sent to the printer again.", CATEGORY, r"""
$p = Get-CimInstance Win32_Printer -Filter ("Name='" + ([string]$P.printer).Replace('\', '\\') + "'") -ErrorAction Stop
Set-CimInstance -InputObject $p -Property @{ WorkOffline = $false } -ErrorAction Stop
@{ offline = [bool](Get-CimInstance Win32_Printer -Filter ("Name='" + ([string]$P.printer).Replace('\', '\\') + "'")).WorkOffline }
""", risk=RISK_SAFE, timeout=60, validate=_valid_printer, rollback_script=r"""
$p = Get-CimInstance Win32_Printer -Filter ("Name='" + ([string]$P.printer).Replace('\', '\\') + "'")
if ($p) { Set-CimInstance -InputObject $p -Property @{ WorkOffline = $true } }
@{ restored = $true }
"""),
    Repair("printer.resume", "Resume the paused printer",
           "Un-pauses the print queue so waiting documents are printed.", CATEGORY, r"""
$p = Get-CimInstance Win32_Printer -Filter ("Name='" + ([string]$P.printer).Replace('\', '\\') + "'") -ErrorAction Stop
$r = Invoke-CimMethod -InputObject $p -MethodName Resume -ErrorAction Stop
@{ code = [int]$r.ReturnValue }
""", risk=RISK_SAFE, timeout=60, validate=_valid_printer),
    Repair("printer.set_default", "Choose the default printer",
           "Makes the printer you choose the one programs print to. Windows' 'manage default printer for me' "
           "setting is turned off so it stays your choice.", CATEGORY, r"""
$key = 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\Windows'
Set-ItemProperty -Path $key -Name LegacyDefaultPrinterMode -Value 1 -Type DWord
$p = Get-CimInstance Win32_Printer -Filter ("Name='" + ([string]$P.printer).Replace('\', '\\') + "'") -ErrorAction Stop
$r = Invoke-CimMethod -InputObject $p -MethodName SetDefaultPrinter -ErrorAction Stop
@{ code = [int]$r.ReturnValue }
""", risk=RISK_SAFE, timeout=60, validate=_valid_printer,
           choice={"param": "printer", "prompt": "Which printer should be the default?", "multiple": False},
           backup_script=r"""
$key = 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\Windows'
$mode = (Get-ItemProperty -Path $key -Name LegacyDefaultPrinterMode -ErrorAction SilentlyContinue).LegacyDefaultPrinterMode
$d = Get-CimInstance Win32_Printer -Filter 'Default=TRUE' -ErrorAction SilentlyContinue | Select-Object -First 1
@{ mode = $mode; previous = $(if ($d) { [string]$d.Name } else { $null }) }
""", rollback_script=r"""
$key = 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\Windows'
if ($null -eq $B.mode) { Remove-ItemProperty -Path $key -Name LegacyDefaultPrinterMode -ErrorAction SilentlyContinue }
else { Set-ItemProperty -Path $key -Name LegacyDefaultPrinterMode -Value ([int]$B.mode) -Type DWord }
if ($B.previous) {
    $p = Get-CimInstance Win32_Printer -Filter ("Name='" + ([string]$B.previous).Replace('\', '\\') + "'") -ErrorAction SilentlyContinue
    if ($p) { Invoke-CimMethod -InputObject $p -MethodName SetDefaultPrinter | Out-Null }
}
@{ restored = $true }
"""),
]
