"""A plain HTML report of one repair session for a technician: what was wrong, what was checked, what was
changed and what can still be undone. Written on this computer; personal names are hidden by default."""
from __future__ import annotations

import getpass
import html
import json
import os
import socket
import time
from pathlib import Path
from typing import Optional

from .. import APP_NAME, __version__
from ..config import data_dir
from .history import History

GB = 1024 ** 3


def _private_words() -> list[tuple[str, str]]:
    """User name, computer name and profile folder, longest first, with what replaces them."""
    pairs = []
    for value, label in ((os.environ.get("USERPROFILE", ""), "%USERPROFILE%"),
                         (os.environ.get("COMPUTERNAME", ""), "[computer]"),
                         (socket.gethostname(), "[computer]"),
                         (os.environ.get("USERNAME", ""), "[user]")):
        if value and len(value) >= 3:
            pairs.append((value, label))
    try:
        user = getpass.getuser()
        if user and len(user) >= 3:
            pairs.append((user, "[user]"))
    except Exception:
        pass
    return sorted(set(pairs), key=lambda p: -len(p[0]))


def make_redactor(enabled: bool = True, words: Optional[list[tuple[str, str]]] = None):
    pairs = (words if words is not None else _private_words()) if enabled else []

    def redact(text) -> str:
        out = "" if text is None else str(text)
        for value, label in pairs:
            idx = out.lower().find(value.lower())
            while idx >= 0:
                out = out[:idx] + label + out[idx + len(value):]
                idx = out.lower().find(value.lower(), idx + len(label))
        return out
    return redact


STATUS_TEXT = {
    "resolved": "Repaired and independently confirmed", "reboot_required": "Restart needed to finish the repair",
    "unverified": "Changed, but not confirmed as fixed",
    "partial": "Partially repaired", "failed": "Not repaired", "declined": "Not repaired (you chose not to)",
    "manual": "Needs a manual step", "skipped": "No repair needed",
}


def certainty(confidence: float, hardware: bool) -> str:
    """How sure the diagnosis is, in words - never stronger than the evidence."""
    if hardware:
        return "Hardware inspection recommended"
    c = float(confidence or 0)
    if c >= 0.9:
        return f"Confirmed cause ({c:.0%})"
    if c >= 0.7:
        return f"Probable cause ({c:.0%})"
    if c >= 0.4:
        return f"Possible cause ({c:.0%})"
    return "Not enough evidence to be sure"


def status_text(outcome: str, hardware: bool = False) -> str:
    if hardware and outcome in ("manual", "skipped", "failed"):
        return "Hardware inspection recommended"
    return STATUS_TEXT.get(outcome or "", outcome or "Unable to verify")


def next_step(p: dict) -> str:
    o = p.get("outcome")
    if p.get("hardware"):
        return p.get("advice") or "Have the part checked by a technician; software cannot repair physical damage."
    if o in ("resolved", "skipped"):
        return "Nothing more to do. If it comes back, run the doctor again - it remembers this case."
    if o == "reboot_required":
        return "Restart the computer to finish the repair."
    if o == "partial":
        return "Part of the problem remains; run the doctor again or follow the advice below."
    if o == "unverified":
        return "Check whether the problem is gone. If it is not, run the doctor again; the change can be undone from History."
    if o == "declined":
        return "Run the repair later when you are ready."
    return p.get("advice") or "Repairs did not fix this. A technician should look at the evidence in this report."


def _when(ts) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "—"


def technician_report(history: History, session_id: int, health: Optional[dict] = None, redact_names: bool = True,
                      words: Optional[list[tuple[str, str]]] = None) -> str:
    from ..modules import REPAIRS
    s = history.get_session(session_id)
    if not s:
        raise ValueError("No such session")
    r = make_redactor(redact_names, words)
    e = lambda x: html.escape(r(x))          # noqa: E731 - escape after hiding names
    backups = [b for b in history.list_backups(1000) if b.get("session_id") == session_id]
    snaps = history.list_snapshots(session_id=session_id)

    sysrows = ""
    if health:
        mem_total = float(health.get("mem_total") or 0)
        facts = [("Windows", health.get("os")), ("Processor", health.get("cpu_name") or health.get("cpu")),
                 ("Memory", f"{mem_total / GB:.1f} GB" if mem_total else None),
                 ("Uptime", f"{float(health.get('uptime_h') or 0):.0f} hours"),
                 ("Crashes (24 h)", health.get("crashes_24h")), ("Unexpected shutdowns (7 days)", health.get("unexpected_7d"))]
        for d in health.get("disks") or []:
            facts.append((f"Drive {d.get('letter')}", f"{float(d.get('free') or 0) / GB:.1f} GB free of "
                                                     f"{float(d.get('size') or 0) / GB:.0f} GB"))
        for p in health.get("physical") or []:
            facts.append((f"Disk {p.get('name')}", p.get("health")))
        sysrows = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in facts if v not in (None, ""))

    problems = []
    for p in s["problems"]:
        attempts = [a for a in s["attempts"] if a["finding_id"] == p["finding_id"]
                    and a.get("finding_key") in (None, p.get("finding_key"))]
        rows = "".join(
            f"<tr><td>{_when(a['ts'])}</td><td>{e(REPAIRS[a['repair_id']].title if a['repair_id'] in REPAIRS else a['repair_id'])}"
            f"</td><td>{e(status_text(a['outcome']))}{' (change undone automatically)' if a.get('rolled_back') else ''}</td>"
            f"<td>{e(a['message'])}</td></tr>" for a in attempts)
        evidence = ""
        try:
            ev = json.loads(p.get("evidence") or "{}")
            if ev:
                evidence = f"<details><summary>Evidence collected</summary><pre>{e(json.dumps(ev, indent=1, default=str)[:3000])}</pre></details>"
        except ValueError:
            pass
        hw = bool(p.get("hardware"))
        problems.append(
            f"<section><h3 class='{e(p['severity'])}'>{e(p['title'])}</h3><table>"
            f"<tr><th>Affected part</th><td>{e(p['category'])}</td></tr>"
            f"<tr><th>What was found</th><td>{e(p.get('detail') or '')}</td></tr>"
            + (f"<tr><th>Root cause</th><td>{e(p.get('cause'))}</td></tr>" if p.get('cause') else "")
            + f"<tr><th>How sure</th><td>{e(certainty(p.get('confidence') or 0, hw))}</td></tr>"
            f"<tr><th>Final status</th><td><b>{e(status_text(p['outcome'], hw))}</b> – {e(p['summary'])}</td></tr>"
            f"<tr><th>Next step</th><td>{e(next_step(p))}</td></tr></table>{evidence}"
            + (f"<p><b>Actions performed and verification</b></p><table><tr><th>When</th><th>Repair</th><th>Result</th>"
               f"<th>What the re-check showed</th></tr>{rows}</table>" if rows else "<p>No repair was run for this.</p>")
            + "</section>")
    try:
        checks = json.loads(s.get("checks") or "[]")
    except ValueError:
        checks = []
    checkrows = "".join(
        f"<tr><td>{e(c.get('title'))}</td><td>{'Could not run: ' + e(c.get('error')) if not c.get('ok') and not c.get('skipped') else ('Skipped (needs administrator)' if c.get('skipped') else 'Done')}</td>"
        f"<td>{int(c.get('found') or 0)}</td></tr>" for c in checks)
    unresolved = [p for p in s["problems"] if p["outcome"] not in ("resolved", "reboot_required", "skipped")]
    risks = "".join(f"<li>{e(p['title'])}: {e(status_text(p['outcome'], bool(p.get('hardware'))))}</li>" for p in unresolved)
    changes = "".join(
        f"<tr><td>{_when(b['ts'])}</td><td>{e(REPAIRS[b['repair_id']].title if b['repair_id'] in REPAIRS else b['repair_id'])}</td>"
        f"<td>{'Undone' if b.get('restored') else 'Active — can be undone in History &amp; Undo'}</td></tr>" for b in backups)
    snaprows = "".join(f"<li>{_when(x['ts'])}: {e(x['note'])}</li>" for x in snaps)
    try:
        cats = ", ".join(json.loads(s.get("categories") or "[]"))
    except ValueError:
        cats = ""

    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{APP_NAME} – technician report #{session_id}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;max-width:900px;margin:28px auto;padding:0 16px;color:#1f2933}}
h1{{font-size:24px}} h2{{margin-top:28px;border-bottom:1px solid #d0d5dd}} h3 small{{color:#667085;font-weight:400}}
table{{border-collapse:collapse;width:100%;margin:6px 0}} td,th{{border:1px solid #d0d5dd;padding:5px 8px;text-align:left;vertical-align:top}}
.critical{{color:#b42318}} .warning{{color:#b54708}} pre{{white-space:pre-wrap;font-size:12px;background:#f5f7fa;padding:8px}}
.muted{{color:#667085}}</style></head><body>
<h1>{APP_NAME} — report for a technician</h1>
<p class="muted">Session #{session_id} · started {_when(s['started'])} · finished {_when(s.get('finished'))} ·
{APP_NAME} {__version__}{' · user and computer names hidden' if redact_names else ''}</p>
<h2>What the person said</h2><p>{e(s['complaint'] or 'Full check-up (no description)')}</p>
<p><b>Understood as:</b> {e(cats or '—')}<br><b>Overall result:</b> {e(status_text(s.get('overall') or '') if s.get('overall') in STATUS_TEXT else (s.get('overall') or '—'))}<br>
<b>Summary:</b> {e(s.get('summary') or '')}</p>
<h2>Computer</h2>{f'<table>{sysrows}</table>' if sysrows else '<p>No health snapshot was available.</p>'}
<h2>Checks performed</h2>{f'<table><tr><th>Check</th><th>Result</th><th>Findings</th></tr>{checkrows}</table>' if checkrows else '<p>Not recorded for this session.</p>'}
<h2>Problems found and repairs tried</h2>{''.join(problems) or '<p>No problem was detected by the checks above.</p>'}
<h2>Remaining risks</h2>{f'<ul>{risks}</ul>' if risks else '<p>None found.</p>'}
<h2>Changes made (backed up before changing)</h2>
{f'<table><tr><th>When</th><th>Change</th><th>State</th></tr>{changes}</table>' if changes else '<p>No reversible settings were changed.</p>'}
<h2>System Restore points</h2>{f'<ul>{snaprows}</ul>' if snaprows else '<p>None needed for this session.</p>'}
<p class="muted">A repair is only reported as fixed when independent evidence confirms it: a separate functional test,
the repair's own measurement, or the person confirming the result. Otherwise it is marked "not confirmed".
Nothing in this report was sent anywhere.</p></body></html>"""


def save_technician_report(history: History, session_id: int, health: Optional[dict] = None,
                           redact_names: bool = True, folder: Optional[Path] = None) -> Path:
    folder = folder or (data_dir() / "reports")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"technician-report-{session_id}-{time.strftime('%Y-%m-%d')}.html"
    path.write_text(technician_report(history, session_id, health, redact_names), encoding="utf-8")
    return path


def _pdf_browser() -> Optional[str]:
    """Microsoft Edge (part of Windows 10/11) or Chrome, used offline in headless mode to print the page to PDF."""
    override = os.environ.get("AICD_PDF_BROWSER")
    if override:
        return override if Path(override).exists() else None
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = Path(base) / rel
            if p.exists():
                return str(p)
    return None


def export_pdf(html_path: Path, timeout: int = 90) -> tuple[Optional[Path], str]:
    """Print a saved HTML report to PDF next to it. Returns (pdf path, "") or (None, reason)."""
    import subprocess
    import tempfile
    browser = _pdf_browser()
    if not browser:
        return None, "Microsoft Edge was not found, so the PDF could not be made. The HTML report can be printed instead."
    pdf = Path(html_path).with_suffix(".pdf")
    try:
        pdf.unlink()
    except OSError:
        pass
    profile = tempfile.mkdtemp(prefix="aicd_pdf_")      # separate profile: never touches the person's browser data
    cmd = [browser, "--headless", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
           f"--user-data-dir={profile}", f"--print-to-pdf={pdf}", Path(html_path).resolve().as_uri()]
    try:
        subprocess.run(cmd, timeout=timeout, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"The PDF could not be made: {exc}"
    finally:
        import shutil
        shutil.rmtree(profile, ignore_errors=True)
    try:
        ok = pdf.exists() and pdf.read_bytes()[:5] == b"%PDF-"
    except OSError:
        ok = False
    return (pdf, "") if ok else (None, "The browser did not produce a PDF file.")


def medical_record(history: History, redact_names: bool = True, words: Optional[list[tuple[str, str]]] = None) -> str:
    """The computer's whole medical history as one HTML page: repeated problems, every session, changes."""
    from ..modules import REPAIRS
    r = make_redactor(redact_names, words)
    e = lambda x: html.escape(r(x))          # noqa: E731
    rec = history.recurring(3650)
    rec_rows = "".join(f"<tr><td>{e(x['title'])}</td><td>{e(x['category'])}</td><td>{x['n']}</td><td>{_when(x['last'])}</td></tr>"
                       for x in rec)
    sessions = history.list_sessions(5000)
    srows = []
    for s in sessions:
        probs = "; ".join(f"{p['title']} ({status_text(p['outcome'], bool(p.get('hardware')))})" for p in s["problems"])
        srows.append(f"<tr><td>{_when(s['started'])}</td><td>{e(s['complaint'] or 'Full check-up')}</td>"
                     f"<td>{e(status_text(s.get('overall') or '') if s.get('overall') in STATUS_TEXT else (s.get('overall') or '—'))}</td>"
                     f"<td>{e(probs or 'No problem found')}</td></tr>")
    changes = "".join(
        f"<tr><td>{_when(b['ts'])}</td><td>{e(REPAIRS[b['repair_id']].title if b['repair_id'] in REPAIRS else b['repair_id'])}</td>"
        f"<td>{'Undone' if b.get('restored') else 'Active'}</td></tr>" for b in history.list_backups(5000))
    snaps = "".join(f"<li>{_when(x['ts'])}: {e(x['note'])}</li>" for x in history.list_snapshots(500))
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{APP_NAME} – medical history</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;max-width:960px;margin:28px auto;padding:0 16px;color:#1f2933}}
h2{{margin-top:28px;border-bottom:1px solid #d0d5dd}} table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #d0d5dd;padding:5px 8px;text-align:left;vertical-align:top}} .muted{{color:#667085}}</style></head><body>
<h1>{APP_NAME} — computer medical history</h1>
<p class="muted">Exported {time.strftime('%Y-%m-%d %H:%M')} · {APP_NAME} {__version__} · {len(sessions)} session(s)
{' · user and computer names hidden' if redact_names else ''}</p>
<h2>Problems that came back</h2>
{f'<table><tr><th>Problem</th><th>Area</th><th>Times found</th><th>Last</th></tr>{rec_rows}</table>' if rec_rows else '<p>No problem has been found more than once.</p>'}
<h2>All sessions</h2>
{f'<table><tr><th>When</th><th>Problem described</th><th>Result</th><th>Findings</th></tr>{"".join(srows)}</table>' if srows else '<p>No sessions recorded.</p>'}
<h2>Changes made</h2>
{f'<table><tr><th>When</th><th>Change</th><th>State</th></tr>{changes}</table>' if changes else '<p>None.</p>'}
<h2>Restore points</h2>{f'<ul>{snaps}</ul>' if snaps else '<p>None.</p>'}
<p class="muted">This record is stored only on this computer and can be deleted in History &amp; Undo.</p></body></html>"""


def export_medical_record(history: History, folder: Optional[Path] = None, redact_names: bool = True) -> tuple[Path, Path]:
    """Save the medical history as HTML (to read) and JSON (complete data, for a technician or a new PC)."""
    folder = folder or (data_dir() / "reports")
    folder.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d")
    page = folder / f"medical-history-{day}.html"
    page.write_text(medical_record(history, redact_names), encoding="utf-8")
    r = make_redactor(redact_names)
    data = {"app": APP_NAME, "version": __version__, "exported": time.time(),
            "sessions": history.list_sessions(5000), "changes": history.list_backups(5000),
            "restore_points": history.list_snapshots(500)}
    raw = folder / f"medical-history-{day}.json"
    raw.write_text(r(json.dumps(data, indent=1, default=str)), encoding="utf-8")
    return page, raw


def list_reports(folder: Optional[Path] = None) -> list[dict]:
    """Saved report files, newest first: weekly health, technician and medical-history reports."""
    folder = folder or (data_dir() / "reports")
    kinds = (("technician-report", "Technician report"), ("health-", "Weekly health report"),
             ("medical-history", "Medical history"))
    out = []
    for p in folder.glob("*.*") if folder.exists() else []:
        if p.suffix.lower() not in (".html", ".pdf", ".json"):
            continue
        kind = next((label for prefix, label in kinds if p.name.startswith(prefix)), "Report")
        out.append({"path": p, "kind": kind, "when": p.stat().st_mtime, "format": p.suffix[1:].upper()})
    return sorted(out, key=lambda x: -x["when"])
