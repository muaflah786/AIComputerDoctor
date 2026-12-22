"""Early warnings: health history and predictions, Windows notifications, background mode, weekly report
and the optional weekly clean-up. Everything stays on this computer."""
from __future__ import annotations

import html
import json
import re
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from ..config import Settings, data_dir
from ..core.executor import PowerShellRunner
from ..core.logger import get_logger
from ..modules.common import as_list, num
from .health import HealthMonitor, HealthReport

log = get_logger("watch")
GB = 1024 ** 3
DAY = 86400.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (ts REAL, data TEXT);
CREATE TABLE IF NOT EXISTS notified (key TEXT PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS events (name TEXT PRIMARY KEY, ts REAL, info TEXT);
"""


class WatchStore:
    """Health snapshots over time (kept 60 days) plus what was already notified."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path or (data_dir() / "history.db")
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.path), timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def add_snapshot(self, data: dict, ts: Optional[float] = None):
        keep = {k: data.get(k) for k in ("disks", "physical", "crashes_24h", "unexpected_7d", "cpu", "mem_total", "mem_free")}
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO snapshots VALUES (?, ?)", (ts or time.time(), json.dumps(keep, default=str)))
            c.execute("DELETE FROM snapshots WHERE ts < ?", (time.time() - 60 * DAY,))

    def snapshots(self, days: float = 30) -> list[tuple[float, dict]]:
        with self._conn() as c:
            rows = c.execute("SELECT ts, data FROM snapshots WHERE ts >= ? ORDER BY ts", (time.time() - days * DAY,)).fetchall()
        return [(ts, json.loads(d)) for ts, d in rows]

    def should_notify(self, key: str, every_hours: float) -> bool:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT ts FROM notified WHERE key = ?", (key,)).fetchone()
            if row and time.time() - row[0] < every_hours * 3600:
                return False
            c.execute("INSERT OR REPLACE INTO notified VALUES (?, ?)", (key, time.time()))
            return True

    def last_event(self, name: str) -> float:
        with self._conn() as c:
            row = c.execute("SELECT ts FROM events WHERE name = ?", (name,)).fetchone()
        return row[0] if row else 0.0

    def mark_event(self, name: str, info: str = ""):
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO events VALUES (?, ?, ?)", (name, time.time(), info))


# ---------------------------------------------------------------- predictions

def _slope(points: list[tuple[float, float]]) -> float:
    """Least-squares slope (units per second)."""
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    den = sum((p[0] - mx) ** 2 for p in points)
    return 0.0 if den == 0 else sum((p[0] - mx) * (p[1] - my) for p in points) / den


def predictions(history: list[tuple[float, dict]], now_data: dict) -> list[tuple[str, str, str]]:
    """Warnings about where things are heading, from at least two days of snapshots."""
    out: list[tuple[str, str, str]] = []
    if len(history) < 4 or history[-1][0] - history[0][0] < 2 * DAY:
        return out
    series: dict[str, list[tuple[float, float]]] = {}
    for ts, d in history:
        for disk in as_list(d.get("disks")):
            series.setdefault(str(disk.get("letter")), []).append((ts, num(disk.get("free"))))
    for disk in as_list(now_data.get("disks")):
        letter = str(disk.get("letter"))
        pts = series.get(letter, [])
        if len(pts) < 4:
            continue
        per_day = _slope(pts) * DAY
        free = num(disk.get("free"))
        if per_day < -0.2 * GB and free > 0:
            days = free / -per_day
            if days <= 30:
                out.append(("critical" if days <= 7 else "warning", "storage",
                            f"Drive {letter} is filling up by about {-per_day / GB:.1f} GB a day and will be full in about "
                            f"{max(1, round(days))} day(s) at this rate."))
    # a disk whose health got worse since earlier snapshots
    first_health = {str(p.get("name")): p.get("health") for p in as_list(history[0][1].get("physical"))}
    for p in as_list(now_data.get("physical")):
        before = first_health.get(str(p.get("name")))
        if before == "Healthy" and p.get("health") not in ("Healthy", None, ""):
            out.append(("critical", "storage", f"Disk '{p.get('name')}' changed from Healthy to '{p.get('health')}' "
                                               "recently. Copy your important files to another drive now."))
    crashes = [num(d.get("crashes_24h")) for _, d in history[-14:]]
    if len(crashes) >= 6 and sum(crashes[-3:]) / 3 >= max(3.0, 2 * (sum(crashes[:-3]) / max(1, len(crashes) - 3))):
        out.append(("warning", "apps", "Programs have been crashing much more often in the last few checks than before."))
    return out


def add_predictions(store: "WatchStore", rep: HealthReport) -> list:
    """Record this snapshot and add the predictions to the report's warnings."""
    store.add_snapshot(rep.data, rep.timestamp)
    preds = predictions(store.snapshots(30), rep.data)
    rep.warnings = rep.warnings + [p for p in preds if p not in rep.warnings]
    return preds


def warning_key(area: str, message: str) -> str:
    """Stable identity for a warning: numbers change between checks, the problem does not."""
    return area + ":" + re.sub(r"[\d.,]+", "#", message)[:120]


# ---------------------------------------------------------------- notifications

TOAST_SCRIPT = r"""
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$t = [Security.SecurityElement]::Escape([string]$P.title)
$b = [Security.SecurityElement]::Escape([string]$P.body)
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($toast)
@{ shown = $true }
"""


def notify(runner: PowerShellRunner, title: str, body: str) -> bool:
    res = runner.run(TOAST_SCRIPT, {"title": title[:80], "body": body[:240]}, timeout=30)
    if not res.ok:
        log.info("notification failed: %s", res.error)
    return res.ok


# ---------------------------------------------------------------- start with Windows

STARTUP_SCRIPT = r"""
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
if ($P.enable) { Set-ItemProperty -Path $key -Name 'AIComputerDoctor' -Value ([string]$P.command) }
else { Remove-ItemProperty -Path $key -Name 'AIComputerDoctor' -ErrorAction SilentlyContinue }
@{ value = [string](Get-ItemProperty -Path $key -Name 'AIComputerDoctor' -ErrorAction SilentlyContinue).AIComputerDoctor }
"""


def background_command() -> str:
    """The command Windows runs at sign-in: the built program, or pythonw for a source copy."""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}" --background'
    pyw = exe.with_name("pythonw.exe")
    launcher = Path(__file__).resolve().parents[2] / "run.pyw"
    return f'"{pyw if pyw.exists() else exe}" "{launcher}" --background'


def set_start_with_windows(runner: PowerShellRunner, enable: bool) -> bool:
    res = runner.run(STARTUP_SCRIPT, {"enable": enable, "command": background_command()}, timeout=30)
    return res.ok and (bool((res.data or {}).get("value")) == enable)


# ---------------------------------------------------------------- weekly report

def write_report(report: HealthReport, preds: list, folder: Optional[Path] = None) -> Path:
    folder = folder or (data_dir() / "reports")
    folder.mkdir(parents=True, exist_ok=True)
    d = report.data or {}
    day = time.strftime("%Y-%m-%d", time.localtime(report.timestamp or time.time()))
    rows = "".join(
        f"<tr><td>{html.escape(str(x.get('letter')))}</td><td>{num(x.get('free')) / GB:.1f} GB</td>"
        f"<td>{num(x.get('size')) / GB:.0f} GB</td></tr>" for x in as_list(d.get("disks")))
    disks = "".join(f"<li>{html.escape(str(p.get('name')))}: {html.escape(str(p.get('health')))}</li>"
                    for p in as_list(d.get("physical")))
    warns = report.warnings + [w for w in preds if w not in report.warnings]
    items = "".join(f"<li class='{html.escape(lvl)}'><b>{html.escape(area)}</b>: {html.escape(msg)}</li>"
                    for lvl, area, msg in warns) or "<li class='ok'>Everything checked looks healthy.</li>"
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Health report {day}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;max-width:760px;margin:32px auto;color:#1f2933;padding:0 16px}}
h1{{font-size:24px}} .score{{font-size:40px;font-weight:700}} li{{margin:6px 0}} .critical{{color:#b42318}}
.warning{{color:#b54708}} .info,.ok{{color:#1f6f43}} table{{border-collapse:collapse}} td,th{{border:1px solid #d0d5dd;padding:6px 12px}}</style>
</head><body><h1>AI Computer Doctor — weekly health report</h1><p>{html.escape(str(d.get('os', '')))} · {day}</p>
<p class="score">{report.score}/100</p><h2>Things to look at</h2><ul>{items}</ul>
<h2>Drives</h2><table><tr><th>Drive</th><th>Free</th><th>Size</th></tr>{rows}</table><ul>{disks}</ul>
<p>Uptime: {num(d.get('uptime_h')):.0f} hours · Crashes in the last day: {int(num(d.get('crashes_24h')))} ·
Unexpected shutdowns this week: {int(num(d.get('unexpected_7d')))}</p></body></html>"""
    path = folder / f"health-{day}.html"
    path.write_text(page, encoding="utf-8")
    return path


# ---------------------------------------------------------------- background loop

class Watcher:
    """Runs one health round: record, predict, notify, and do the weekly jobs when they are due."""

    def __init__(self, runner: PowerShellRunner, settings: Settings, store: Optional[WatchStore] = None):
        self.runner, self.settings = runner, settings
        self.store = store or WatchStore()
        self.monitor = HealthMonitor(runner, int(settings.get("monitor_interval_minutes")))

    def round(self) -> HealthReport:
        rep = self.monitor.snapshot()
        if not rep.ok:
            return rep
        preds = add_predictions(self.store, rep)
        if self.settings.get("notifications"):
            for lvl, area, msg in rep.warnings:
                if lvl == "info":
                    continue
                if self.store.should_notify(warning_key(area, msg), 24 if lvl == "critical" else 24 * 7):
                    notify(self.runner, "AI Computer Doctor: " + ("Problem found" if lvl == "critical" else "Early warning"),
                           msg + " Open AI Computer Doctor to fix it.")
        self.weekly_jobs(rep, preds)
        return rep

    def weekly_jobs(self, rep: HealthReport, preds: list):
        week = 7 * DAY
        if self.settings.get("weekly_report") and time.time() - self.store.last_event("weekly_report") >= week:
            path = write_report(rep, preds)
            self.store.mark_event("weekly_report", str(path))
            if self.settings.get("notifications"):
                notify(self.runner, "Weekly health report ready", f"Health score {rep.score}/100. Report saved in {path.parent}.")
        if self.settings.get("weekly_cleanup") and time.time() - self.store.last_event("weekly_cleanup") >= week:
            from ..modules import REPAIRS
            res = self.runner.run(REPAIRS["storage.clean_temp"].script, timeout=600)
            freed = num((res.data or {}).get("freed")) if res.ok else 0
            self.store.mark_event("weekly_cleanup", f"{freed:.0f}")
            log.info("weekly clean-up: ok=%s freed=%s", res.ok, freed)


def single_instance(name: str = "Local\\AIComputerDoctorBackground"):
    """Windows named mutex so only one background watcher runs; returns a handle or None if one already runs."""
    if sys.platform != "win32":
        return object()
    import ctypes
    k32 = ctypes.windll.kernel32
    handle = k32.CreateMutexW(None, False, name)
    if k32.GetLastError() == 183:      # ERROR_ALREADY_EXISTS
        return None
    return handle


def run_background(settings: Optional[Settings] = None) -> int:
    lock = single_instance()
    if lock is None:
        log.info("background watcher already running")
        return 0
    settings = settings or Settings()
    runner = PowerShellRunner()
    if not runner.available:
        return 2
    w = Watcher(runner, settings)
    log.info("background watcher started")
    while True:
        settings = Settings(settings.path)          # the window may have paused or stopped monitoring meanwhile
        w.settings = settings
        st = background_step(w, settings)
        if st == "stop":
            log.info("monitoring is off: background watcher ends")
            return 0
        time.sleep(max(5, int(settings.get("monitor_interval_minutes"))) * 60)


def background_step(w: "Watcher", settings) -> str:
    """One background round, respecting the person's choice. Returns "ran", "paused" or "stop"."""
    from . import control
    st = control.state(settings)
    if st == control.OFF:
        return "stop"
    if st == control.PAUSED:
        return "paused"
    try:
        w.round()
    except Exception:
        log.exception("background round failed")
    return "ran"
