"""Heat, throttling, battery health and power settings."""
from __future__ import annotations

from ..core.models import RISK_MODERATE, Check, Finding, Repair
from .common import as_list, num

CATEGORY = "power"
SYM = ("overheating", "battery_drain", "slow_pc")

THERMAL_SCRIPT = r"""
$zones = @()
foreach ($z in @(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction SilentlyContinue)) {
    $zones += [pscustomobject]@{ name = $z.Name; celsius = [math]::Round([double]$z.Temperature - 273.15, 1); passive_limit = [double]$z.PercentPassiveLimit; throttle = [double]$z.ThrottleReasons }
}
if ($zones.Count -eq 0) {
    foreach ($z in @(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue)) {
        $zones += [pscustomobject]@{ name = $z.InstanceName; celsius = [math]::Round($z.CurrentTemperature / 10 - 273.15, 1); passive_limit = 100; throttle = 0 }
    }
}
$perf = @()
for ($i = 0; $i -lt 3; $i++) {
    $p = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" -ErrorAction SilentlyContinue
    if ($p) { $perf += [pscustomobject]@{ util = [double]$p.PercentProcessorUtility; perf = [double]$p.PercentProcessorPerformance; maxfreq = [double]$p.PercentofMaximumFrequency } }
    Start-Sleep -Milliseconds 600
}
$q = Get-AicdNative 'powercfg.exe' @('/query', 'SCHEME_CURRENT', '54533251-82be-4824-96c1-47b60b740d00', 'bc5038f7-23e0-4960-96da-33abaf5935ec')
$ac = $null; $dc = $null
foreach ($line in ($q.output -split "`r?`n")) {
    if ($line -match 'AC.*:\s*0x([0-9a-fA-F]+)') { $ac = [Convert]::ToInt32($Matches[1], 16) }
    if ($line -match 'DC.*:\s*0x([0-9a-fA-F]+)') { $dc = [Convert]::ToInt32($Matches[1], 16) }
}
@{ zones = $zones; perf = $perf; max_state_ac = $ac; max_state_dc = $dc }
"""

BATTERY_SCRIPT = r"""
$b = @(Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue)
if ($b.Count -eq 0) { return @{ present = $false } }
$design = $null; $full = $null
try { $design = (Get-CimInstance -Namespace root/wmi -ClassName BatteryStaticData -ErrorAction Stop | Select-Object -First 1).DesignedCapacity } catch { }
try { $full = (Get-CimInstance -Namespace root/wmi -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object -First 1).FullChargedCapacity } catch { }
$scheme = Get-AicdNative 'powercfg.exe' @('/getactivescheme')
@{ present = $true; charge = $b[0].EstimatedChargeRemaining; status = $b[0].BatteryStatus; design = $design; full = $full; scheme = $scheme.output }
"""


def _analyze_thermal(data, ctx):
    if not data:
        return []
    out = []
    zones = [z for z in as_list(data.get("zones")) if 5 < num(z.get("celsius")) < 130]
    hottest = max((num(z.get("celsius")) for z in zones), default=None)
    limited = [z for z in as_list(data.get("zones")) if 0 < num(z.get("passive_limit"), 100) < 100]
    perf = as_list(data.get("perf"))
    avg_perf = sum(num(p.get("perf"), 100) for p in perf) / len(perf) if perf else 100
    avg_util = sum(num(p.get("util")) for p in perf) / len(perf) if perf else 0
    if hottest is not None and hottest >= 85:
        out.append(Finding(
            id="power.high_temperature", category=CATEGORY, severity="critical", confidence=0.85,
            title=f"The computer is running hot ({hottest:.0f} °C)",
            detail="A thermal sensor reports a high temperature. Sustained heat makes Windows slow the processor down and can shorten hardware life.",
            repairs=["power.cool_mode"], params={"_key": "temp"}, evidence=data, symptoms=["overheating", "slow_pc"],
            advice="Software can reduce heat but cannot clean dust: make sure the air vents are not blocked, use the laptop on a hard surface, and have the fans cleaned if they are loud."))
    if limited or (avg_util > 50 and avg_perf < 55):
        out.append(Finding(
            id="power.throttling", category=CATEGORY, severity="warning", confidence=0.75,
            title="The processor is being slowed down to protect it",
            detail=("Windows is limiting processor speed because of heat or power limits" +
                    (f" (running at {avg_perf:.0f}% of normal speed under load)." if perf else ".")),
            repairs=["power.cool_mode"], params={"_key": "throttle"}, evidence=data, symptoms=["overheating", "slow_pc"],
            advice="Check cooling (vents, fans). On laptops, plug in the charger for full performance."))
    ac = data.get("max_state_ac")
    if ac is not None and int(ac) < 60 and "slow_pc" in ctx.symptoms:
        out.append(Finding(
            id="power.max_state_low", category=CATEGORY, severity="warning", confidence=0.8,
            title=f"Processor speed is capped at {int(ac)}% in power settings",
            detail="The power plan limits the maximum processor state, which makes the computer slow.",
            repairs=["power.restore_max_state"], params={"_key": "maxstate"}, evidence=data, symptoms=["slow_pc"]))
    return out


def _analyze_battery(data, ctx):
    if not data or not data.get("present"):
        return []
    out = []
    design, full = num(data.get("design")), num(data.get("full"))
    if design > 0 and full > 0:
        health = 100 * full / design
        if health < 60:
            out.append(Finding(
                id="power.battery_worn", category=CATEGORY, severity="warning", confidence=0.85, hardware=True,
                title=f"The battery has worn down to {health:.0f}% of its original capacity",
                detail=f"It can hold {full / 1000:.1f} Wh instead of the original {design / 1000:.1f} Wh. This is physical wear; software cannot restore it.",
                params={"_key": "battery"}, evidence=data, symptoms=["battery_drain"],
                advice="Replacing the battery is the only real fix. Lower screen brightness and use the Balanced plan to stretch what is left."))
    if "battery_drain" in ctx.symptoms and "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c" in (data.get("scheme") or "").lower():
        out.append(Finding(
            id="power.high_performance_on_battery", category=CATEGORY, severity="warning", confidence=0.6,
            title="The 'High performance' power plan drains the battery",
            detail="This plan keeps the processor at high speed even when idle.",
            repairs=["perf.balanced_plan"], params={"_key": "plan"}, symptoms=["battery_drain", "overheating"]))
    return out


CHECKS = [
    Check("power.thermal", "Temperature and processor throttling", CATEGORY, THERMAL_SCRIPT, _analyze_thermal,
          symptoms=SYM + ("high_cpu", "random_restart")),
    Check("power.battery", "Battery health", CATEGORY, BATTERY_SCRIPT, _analyze_battery, symptoms=("battery_drain",)),
]

_SET_MAX = r"""
$sub = '54533251-82be-4824-96c1-47b60b740d00'; $set = 'bc5038f7-23e0-4960-96da-33abaf5935ec'
$a = Get-AicdNative 'powercfg.exe' @('/setacvalueindex', 'SCHEME_CURRENT', $sub, $set, [string][int]$P.value)
$d = Get-AicdNative 'powercfg.exe' @('/setdcvalueindex', 'SCHEME_CURRENT', $sub, $set, [string][int]$P.value)
$s = Get-AicdNative 'powercfg.exe' @('/setactive', 'SCHEME_CURRENT')
if ($a.code -ne 0) { throw ('powercfg failed: ' + $a.output) }
@{ ok = $true }
"""
_BACKUP_MAX = r"""
$q = Get-AicdNative 'powercfg.exe' @('/query', 'SCHEME_CURRENT', '54533251-82be-4824-96c1-47b60b740d00', 'bc5038f7-23e0-4960-96da-33abaf5935ec')
$ac = 100; $dc = 100
foreach ($line in ($q.output -split "`r?`n")) {
    if ($line -match 'AC.*:\s*0x([0-9a-fA-F]+)') { $ac = [Convert]::ToInt32($Matches[1], 16) }
    if ($line -match 'DC.*:\s*0x([0-9a-fA-F]+)') { $dc = [Convert]::ToInt32($Matches[1], 16) }
}
@{ ac = $ac; dc = $dc }
"""
_ROLLBACK_MAX = r"""
$sub = '54533251-82be-4824-96c1-47b60b740d00'; $set = 'bc5038f7-23e0-4960-96da-33abaf5935ec'
[void](Get-AicdNative 'powercfg.exe' @('/setacvalueindex', 'SCHEME_CURRENT', $sub, $set, [string][int]$B.ac))
[void](Get-AicdNative 'powercfg.exe' @('/setdcvalueindex', 'SCHEME_CURRENT', $sub, $set, [string][int]$B.dc))
[void](Get-AicdNative 'powercfg.exe' @('/setactive', 'SCHEME_CURRENT'))
@{ restored = $true }
"""

def _verify_max(expected: int):
    def check(results: dict, params: dict, output=None):
        from ..core.models import OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_RESOLVED
        data = results.get("power.thermal") or {}
        ac = data.get("max_state_ac")
        if ac is None:
            return OUTCOME_FAILED, "The power setting could not be read back."
        if int(ac) != expected:
            return OUTCOME_FAILED, f"The processor limit is still {ac}%."
        if expected < 100:
            return OUTCOME_PARTIAL, ("Turbo boost is now capped (confirmed). Temperatures drop over the next few minutes; "
                                     "dust or blocked vents still need physical cleaning.")
        return OUTCOME_RESOLVED, "The processor can run at full speed again (confirmed)."
    return check


REPAIRS = [
    Repair("power.cool_mode", "Reduce heat by capping turbo boost",
           "Sets the maximum processor state to 99%, which disables turbo boost. The computer runs noticeably cooler "
           "and quieter with a small loss of peak speed. Reversible from History > Undo.", CATEGORY,
           _SET_MAX, risk=RISK_MODERATE, admin=True, backup_script=_BACKUP_MAX, rollback_script=_ROLLBACK_MAX,
           verify_checks=("power.thermal",), default_params={"value": 99}, verify=_verify_max(99)),
    Repair("power.restore_max_state", "Remove the processor speed cap",
           "Sets the maximum processor state back to 100% so the processor can run at full speed.", CATEGORY,
           _SET_MAX, risk=RISK_MODERATE, admin=True, backup_script=_BACKUP_MAX, rollback_script=_ROLLBACK_MAX,
           verify_checks=("power.thermal",), default_params={"value": 100}, verify=_verify_max(100)),
]
