"""Lightweight health monitoring: one short PowerShell snapshot every N minutes."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..core.executor import PowerShellRunner
from ..core.logger import get_logger
from ..modules.common import as_list, num

log = get_logger("monitor")

SNAPSHOT_SCRIPT = r"""
$os = Get-CimInstance Win32_OperatingSystem
$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
$cs = Get-CimInstance Win32_ComputerSystem
$disks = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { [pscustomobject]@{ letter = $_.DeviceID; size = [double]$_.Size; free = [double]$_.FreeSpace } })
$phys = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name = [string]$_.FriendlyName; health = [string]$_.HealthStatus; media = [string]$_.MediaType } })
$since = (Get-Date).AddHours(-24)
$crashes = 0; $bsod = 0
try { $crashes = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Id = 1000; StartTime = $since } -MaxEvents 100 -ErrorAction Stop).Count } catch { }
try { $bsod = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 41, 1001; StartTime = (Get-Date).AddDays(-7) } -MaxEvents 50 -ErrorAction Stop | Where-Object { $_.Id -eq 41 -or $_.ProviderName -eq 'Microsoft-Windows-WER-SystemErrorReporting' }).Count } catch { }
$devErr = @(Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0' -ErrorAction SilentlyContinue | Where-Object { @(24, 45) -notcontains $_.ConfigManagerErrorCode }).Count
$svc = @(Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State<>'Running'" -ErrorAction SilentlyContinue |
    Where-Object { @('Audiosrv','AudioEndpointBuilder','Dhcp','Dnscache','EventLog','Winmgmt','RpcSs','Schedule','ProfSvc','Themes','LanmanWorkstation','CryptSvc','BFE','mpssvc','Power','WlanSvc') -contains $_.Name } |
    ForEach-Object { [string]$_.DisplayName })
$def = $null
try { $m = Get-MpComputerStatus -ErrorAction Stop; $def = @{ realtime = [bool]$m.RealTimeProtectionEnabled; sig_age = [double]$m.AntivirusSignatureAge } } catch { }
$boot = $null
try { $boot = [int](Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-Diagnostics-Performance/Operational'; Id = 100 } -MaxEvents 1 -ErrorAction Stop).Properties[5].Value } catch { }
@{ computer = $cs.Model; maker = $cs.Manufacturer; os = $os.Caption; build = $os.BuildNumber; version = $os.Version;
   cpu = $cpu; mem_total = [double]$os.TotalVisibleMemorySize * 1KB; mem_free = [double]$os.FreePhysicalMemory * 1KB;
   uptime_h = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1); disks = $disks; physical = $phys;
   crashes_24h = $crashes; unexpected_7d = $bsod; device_errors = $devErr; stopped_services = $svc; defender = $def; boot_ms = $boot }
"""


@dataclass
class HealthReport:
    data: dict = field(default_factory=dict)
    warnings: list[tuple[str, str, str]] = field(default_factory=list)   # (level, area, message)
    timestamp: float = 0.0
    ok: bool = False
    error: str = ""

    @property
    def score(self) -> int:
        penalty = sum(25 if lvl == "critical" else 8 for lvl, _, _ in self.warnings)
        return max(0, 100 - penalty)


def evaluate(data: dict) -> list[tuple[str, str, str]]:
    w: list[tuple[str, str, str]] = []
    cpu = num(data.get("cpu"))
    if cpu >= 90:
        w.append(("warning", "performance", f"Processor usage is very high ({cpu:.0f}%)."))
    total, free = num(data.get("mem_total")), num(data.get("mem_free"))
    if total:
        used = 100 * (total - free) / total
        if used >= 90:
            w.append(("warning", "performance", f"Memory is almost full ({used:.0f}% used)."))
    for d in as_list(data.get("disks")):
        size, fr = num(d.get("size")), num(d.get("free"))
        if size and (fr < 5 * 1024 ** 3 or fr / size < 0.07):
            lvl = "critical" if fr < 2 * 1024 ** 3 else "warning"
            w.append((lvl, "storage", f"Drive {d.get('letter')} is almost full ({fr / 1024 ** 3:.1f} GB free)."))
    for p in as_list(data.get("physical")):
        if p.get("health") not in ("Healthy", "", None, "0"):
            w.append(("critical", "storage", f"Disk '{p.get('name')}' reports health '{p.get('health')}'. Back up your files."))
    if int(num(data.get("crashes_24h"))) >= 5:
        w.append(("warning", "apps", f"{int(num(data.get('crashes_24h')))} application crashes in the last 24 hours."))
    if int(num(data.get("unexpected_7d"))) >= 2:
        w.append(("critical", "system", f"{int(num(data.get('unexpected_7d')))} blue screens or unexpected shutdowns this week."))
    if int(num(data.get("device_errors"))) > 0:
        w.append(("warning", "drivers", f"{int(num(data.get('device_errors')))} device(s) have driver problems."))
    for s in as_list(data.get("stopped_services")):
        w.append(("warning", "system", f"The Windows service '{s}' is not running."))
    d = data.get("defender")
    if isinstance(d, dict):
        if not d.get("realtime"):
            w.append(("critical", "security", "Real-time virus protection is off."))
        elif int(num(d.get("sig_age"))) > 7:
            w.append(("warning", "security", f"Virus definitions are {int(num(d.get('sig_age')))} days old."))
    boot = num(data.get("boot_ms"))
    if boot > 120_000:
        w.append(("warning", "performance", f"The last startup took {boot / 1000:.0f} seconds."))
    if num(data.get("uptime_h")) > 24 * 14:
        w.append(("info", "performance", f"Windows has not been restarted for {num(data.get('uptime_h')) / 24:.0f} days."))
    return w


class HealthMonitor:
    def __init__(self, runner: PowerShellRunner, interval_minutes: int = 15,
                 on_report: Optional[Callable[[HealthReport], Any]] = None):
        self.runner = runner
        self.interval = max(5, interval_minutes) * 60
        self.on_report = on_report
        self.enrich: Optional[Callable[[HealthReport], Any]] = None   # adds history-based predictions
        self.gate: Optional[Callable[[], bool]] = None    # False = paused: skip this round
        self.last: Optional[HealthReport] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def snapshot(self) -> HealthReport:
        res = self.runner.run(SNAPSHOT_SCRIPT, timeout=60)
        rep = HealthReport(timestamp=time.time())
        if res.ok and isinstance(res.data, dict):
            rep.ok, rep.data = True, res.data
            rep.warnings = evaluate(res.data)
            if self.enrich:
                try:
                    self.enrich(rep)
                except Exception:
                    log.exception("health enrichment failed")
        else:
            rep.error = res.error
        self.last = rep
        return rep

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="health-monitor", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def refresh_now(self):
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                if self.gate is None or self.gate():
                    rep = self.snapshot()
                    if self.on_report:
                        self.on_report(rep)
            except Exception:
                log.exception("health snapshot failed")
            self._wake.wait(self.interval)
            self._wake.clear()
