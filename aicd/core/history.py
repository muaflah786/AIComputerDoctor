"""Repair history and outcome learning (SQLite, stored locally)."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ..config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL, pid INTEGER, session_id INTEGER, repair_id TEXT, finding_id TEXT, finding_key TEXT, title TEXT,
    params TEXT, stage TEXT, backup TEXT, admin INTEGER, closed INTEGER DEFAULT 0, closed_ts REAL, note TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started REAL, finished REAL, complaint TEXT, categories TEXT,
    overall TEXT, summary TEXT
);
CREATE TABLE IF NOT EXISTS problems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER, finding_id TEXT, finding_key TEXT, title TEXT,
    category TEXT, severity TEXT, outcome TEXT, summary TEXT
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER, ts REAL, finding_id TEXT, finding_key TEXT, repair_id TEXT,
    outcome TEXT, message TEXT, duration REAL, rolled_back INTEGER
);
CREATE TABLE IF NOT EXISTS backups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL, repair_id TEXT, finding_key TEXT, params TEXT, data TEXT,
    restored INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL, session_id INTEGER, repair_id TEXT, ok INTEGER, note TEXT
);
"""

# columns added after 1.4.0; old databases get them on first open
MIGRATIONS = (("problems", "detail", "TEXT"), ("problems", "evidence", "TEXT"), ("problems", "confidence", "REAL"),
              ("problems", "hardware", "INTEGER"), ("problems", "advice", "TEXT"), ("sessions", "checks", "TEXT"),
              ("backups", "session_id", "INTEGER"), ("problems", "cause", "TEXT"))


def _cause_text(finding) -> str:
    if getattr(finding, "cause_note", ""):
        return finding.cause_note
    n = len(getattr(finding, "explains", []) or [])
    return f"Root cause of {n} other problem(s) found in this check." if n else ""


class History:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or (data_dir() / "history.db")
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript(SCHEMA)
            for table, column, kind in MIGRATIONS:
                have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:          # commit on success, roll back on error
                yield conn
        finally:
            conn.close()

    # ---- crash-safe repair journal ----------------------------------------
    # Written before each step of a repair. An entry that is still open after its process has ended means the
    # repair was interrupted (crash, power cut, the app was killed); the next start offers to undo it.
    STAGES = ("starting", "backed_up", "running", "ran")

    def journal_open(self, session_id: Optional[int], repair_id: str, finding, params: dict, admin: bool) -> int:
        import os
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO journal (ts, pid, session_id, repair_id, finding_id, finding_key, title, params, stage, admin)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (time.time(), os.getpid(), session_id, repair_id, finding.id, finding.key, finding.title,
                 json.dumps(params, default=str), "starting", int(admin)))
            return int(cur.lastrowid)

    def journal_stage(self, entry_id: int, stage: str, backup: Any = None):
        with self._lock, self._conn() as c:
            if backup is not None:
                c.execute("UPDATE journal SET stage=?, backup=? WHERE id=?", (stage, json.dumps(backup, default=str), entry_id))
            else:
                c.execute("UPDATE journal SET stage=? WHERE id=?", (stage, entry_id))

    def journal_close(self, entry_id: int, note: str):
        with self._lock, self._conn() as c:
            c.execute("UPDATE journal SET closed=1, closed_ts=?, note=? WHERE id=?", (time.time(), note, entry_id))

    def journal_open_entries(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM journal WHERE closed=0 ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("params", "backup"):
                try:
                    d[k] = json.loads(d[k]) if d[k] else None
                except ValueError:
                    d[k] = None
            out.append(d)
        return out

    # ---- sessions -------------------------------------------------------
    def start_session(self, complaint: str, categories: list) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO sessions(started, complaint, categories) VALUES (?,?,?)",
                (time.time(), complaint, json.dumps(categories)),
            )
            return int(cur.lastrowid)

    def finish_session(self, session_id: int, overall: str, summary: str, checks: Optional[list] = None):
        """checks: [{"id", "title", "ok", "error"}] - the diagnostic checks that ran, for the report."""
        with self._lock, self._conn() as c:
            c.execute("UPDATE sessions SET finished=?, overall=?, summary=?, checks=? WHERE id=?",
                      (time.time(), overall, summary, json.dumps(checks or [], default=str), session_id))

    def record_problem(self, session_id: int, finding, outcome: str, summary: str):
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT INTO problems(session_id, finding_id, finding_key, title, category, severity, outcome, summary,"
                " detail, evidence, confidence, hardware, advice, cause) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (session_id, finding.id, finding.key, finding.title, finding.category, finding.severity, outcome, summary,
                 getattr(finding, "detail", "") or "", json.dumps(getattr(finding, "evidence", {}) or {}, default=str)[:4000],
                 float(getattr(finding, "confidence", 0) or 0), int(bool(getattr(finding, "hardware", False))),
                 getattr(finding, "advice", "") or "", _cause_text(finding)),
            )

    def record_attempt(self, session_id: int, finding_id: str, attempt):
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT INTO attempts(session_id, ts, finding_id, finding_key, repair_id, outcome, message, duration,"
                " rolled_back) VALUES (?,?,?,?,?,?,?,?,?)",
                (session_id, time.time(), finding_id, attempt.finding_key, attempt.repair_id, attempt.outcome, attempt.message,
                 attempt.duration, int(attempt.rolled_back)),
            )

    # ---- learning -------------------------------------------------------
    def repair_stats(self, finding_id: str, repair_id: str) -> tuple[int, int]:
        """(successes, attempts) of this repair for this kind of problem on this computer."""
        with self._conn() as c:
            row = c.execute(
                "SELECT SUM(CASE WHEN outcome IN ('resolved','reboot_required') THEN 1 ELSE 0 END) s, COUNT(*) n"
                " FROM attempts WHERE finding_id=? AND repair_id=? AND outcome NOT IN ('declined','skipped')",
                (finding_id, repair_id),
            ).fetchone()
        return int(row["s"] or 0), int(row["n"] or 0)

    def recent_failures(self, finding_key: str, repair_id: str, within_hours: float = 24) -> int:
        """How many times this exact repair already failed for this exact problem recently (loop guard)."""
        with self._conn() as c:
            row = c.execute(
                "SELECT COUNT(*) n FROM attempts WHERE finding_key=? AND repair_id=? AND outcome='failed' AND ts>?",
                (finding_key, repair_id, time.time() - within_hours * 3600),
            ).fetchone()
        return int(row["n"] or 0)

    def past_cases(self, finding_id: str, days: int = 180, before: Optional[float] = None) -> list[dict]:
        """Earlier sessions that found this problem: when, outcome, and the repair that fixed it (if any)."""
        before = before or time.time()
        with self._conn() as c:
            rows = c.execute(
                "SELECT p.session_id, s.started, p.outcome, p.title FROM problems p JOIN sessions s ON s.id=p.session_id"
                " WHERE p.finding_id=? AND s.started>? AND s.started<? ORDER BY s.started DESC",
                (finding_id, time.time() - days * 86400, before)).fetchall()
            out = []
            for r in rows:
                fixed = c.execute(
                    "SELECT repair_id FROM attempts WHERE session_id=? AND finding_id=? AND outcome IN "
                    "('resolved','reboot_required') ORDER BY id DESC LIMIT 1", (r["session_id"], finding_id)).fetchone()
                out.append({"session_id": r["session_id"], "when": r["started"], "outcome": r["outcome"],
                            "title": r["title"], "fixed_by": fixed["repair_id"] if fixed else None})
        return out

    def recurring(self, days: int = 180, minimum: int = 2) -> list[dict]:
        """Problems found in at least `minimum` different sessions: the computer's repeated complaints."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT p.finding_id, MAX(p.title) title, MAX(p.category) category, COUNT(DISTINCT p.session_id) n,"
                " MAX(s.started) last FROM problems p JOIN sessions s ON s.id=p.session_id WHERE s.started>?"
                " GROUP BY p.finding_id HAVING n>=? ORDER BY n DESC, last DESC",
                (time.time() - days * 86400, minimum)).fetchall()
        return [dict(r) for r in rows]

    def recurrence(self, finding_id: str, days: int = 30) -> int:
        with self._conn() as c:
            row = c.execute(
                "SELECT COUNT(*) n FROM problems p JOIN sessions s ON s.id=p.session_id WHERE p.finding_id=? AND s.started>?",
                (finding_id, time.time() - days * 86400),
            ).fetchone()
        return int(row["n"] or 0)

    # ---- backups --------------------------------------------------------
    def save_backup(self, repair_id: str, finding_key: str, params: dict, data: Any,
                    session_id: Optional[int] = None) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO backups(ts, repair_id, finding_key, params, data, session_id) VALUES (?,?,?,?,?,?)",
                (time.time(), repair_id, finding_key, json.dumps(params, default=str), json.dumps(data, default=str),
                 session_id),
            )
            return int(cur.lastrowid)

    def list_backups(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM backups ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["params"] = json.loads(d["params"] or "{}")
            d["data"] = json.loads(d["data"] or "null")
            out.append(d)
        return out

    def mark_restored(self, backup_id: int):
        with self._lock, self._conn() as c:
            c.execute("UPDATE backups SET restored=1 WHERE id=?", (backup_id,))

    # ---- restore points made before big repairs ---------------------------
    def record_snapshot(self, session_id: Optional[int], repair_id: str, ok: bool, note: str) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute("INSERT INTO snapshots(ts, session_id, repair_id, ok, note) VALUES (?,?,?,?,?)",
                            (time.time(), session_id, repair_id, int(ok), note))
            return int(cur.lastrowid)

    def list_snapshots(self, limit: int = 50, session_id: Optional[int] = None) -> list[dict]:
        with self._conn() as c:
            if session_id is None:
                rows = c.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM snapshots WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---- UI queries -----------------------------------------------------
    def list_sessions(self, limit: int = 100) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["problems"] = [dict(p) for p in c.execute(
                    "SELECT * FROM problems WHERE session_id=? ORDER BY id", (d["id"],)).fetchall()]
                d["attempts"] = [dict(a) for a in c.execute(
                    "SELECT * FROM attempts WHERE session_id=? ORDER BY id", (d["id"],)).fetchall()]
                out.append(d)
        return out

    def get_session(self, session_id: int) -> Optional[dict]:
        with self._conn() as c:
            row = c.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["problems"] = [dict(p) for p in c.execute("SELECT * FROM problems WHERE session_id=? ORDER BY id", (session_id,))]
            d["attempts"] = [dict(a) for a in c.execute("SELECT * FROM attempts WHERE session_id=? ORDER BY id", (session_id,))]
        return d

    def search_sessions(self, text: str, limit: int = 200) -> list[dict]:
        """Sessions whose description, summary or problems mention the text (case ignored)."""
        t = (text or "").strip().lower()
        sessions = self.list_sessions(limit)
        if not t:
            return sessions
        def hit(s):
            blob = " ".join([s.get("complaint") or "", s.get("summary") or ""] +
                            [f"{p.get('title')} {p.get('summary')} {p.get('category')}" for p in s["problems"]])
            return t in blob.lower()
        return [s for s in sessions if hit(s)]

    def clear(self, everything: bool = False):
        """Delete the repair history. everything=True also deletes undo backups and restore-point notes."""
        with self._lock, self._conn() as c:
            c.executescript("DELETE FROM sessions; DELETE FROM problems; DELETE FROM attempts;")
            if everything:
                c.executescript("DELETE FROM backups; DELETE FROM snapshots;")
