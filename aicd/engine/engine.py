"""Diagnosis and repair engine.

complaint -> symptoms -> relevant subsystems -> evidence collection (real system checks)
-> ranked root causes -> repair plan -> (permission) -> backup -> repair -> re-inspection
-> outcome; on failure: rollback and next strategy, bounded to avoid repair loops.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional, Protocol

from ..config import Settings
from ..core.executor import OperationLock, PowerShellRunner
from ..core.history import History
from ..core.logger import get_logger
from ..core.models import (RISK_DISRUPTIVE, OUTCOME_DECLINED, OUTCOME_FAILED, OUTCOME_MANUAL, OUTCOME_PARTIAL, OUTCOME_REBOOT,
                           OUTCOME_RESOLVED, OUTCOME_SKIPPED, OUTCOME_UNVERIFIED, RISK_SAFE, SEVERITY_WEIGHT, Check, CheckContext, CheckRun,
                           DiagnosisSession, Finding, ProblemReport, Repair, RepairAttempt)
from ..modules import CHECKS, REPAIRS, checks_for
from ..platform import current as current_platform, too_new_for_this_windows
from ..nlp.classifier import SymptomClassifier
from . import rootcause, verifier
from .explain import repair_card

log = get_logger("engine")

OUTCOME_TEXT = {
    OUTCOME_RESOLVED: "Fixed", OUTCOME_PARTIAL: "Partly fixed", OUTCOME_FAILED: "Not fixed",
    OUTCOME_REBOOT: "Restart needed to finish", OUTCOME_SKIPPED: "No action needed", OUTCOME_DECLINED: "Not repaired (declined)",
    OUTCOME_MANUAL: "Needs your attention", OUTCOME_UNVERIFIED: "Changed, not yet confirmed",
}

NETWORK_TEST_QUESTION = (
    "May the doctor test your connection? For up to half a minute it sends small test messages to your router, your "
    "internet provider's first server and public servers (Microsoft, Cloudflare 1.1.1.1, Google 8.8.8.8), and looks up "
    "a few website names. Nothing personal is sent.")
NET_ALLOW = "Allow the network test"
NET_SKIP = "Skip it"
CONFIRM_YES = "Yes, it is fixed"
CONFIRM_NO = "No, still a problem"
CONFIRM_UNSURE = "I cannot tell yet"



# Follow-up questions for unclear descriptions: label -> words added to the description,
# or (next question, its options) for a second, more precise question. "Check everything" = full check-up.
FOLLOW_UP = [
    ("Sound or microphone", ("What is wrong with the sound?", [
        ("No sound", "no sound"), ("Microphone", "microphone not working"), ("Headphones", "headphones not detected"),
        ("Bad or crackling sound", "sound crackling"), ("Wrong speaker", "sound plays on the wrong device")])),
    ("Internet or Wi-Fi", ("What is wrong with the internet?", [
        ("No internet", "internet not working"), ("Wi-Fi", "wifi not connecting"), ("Very slow", "internet very slow"),
        ("Some sites do not open", "dns error some websites do not open")])),
    ("Screen", ("What is wrong with the screen?", [
        ("Brightness", "brightness not changing"), ("Colours", "strange colours on display"),
        ("Flickering", "screen flickering"), ("Black screen", "black screen"), ("Size or resolution", "resolution wrong"),
        ("Second monitor", "second monitor not detected")])),
    ("Slow or freezing", "pc is very slow and freezing"),
    ("Crashes or restarts", "windows crashes with blue screen and restarts"),
    ("Starting up", "computer does not start and slow startup"),
    ("Printer", "printer not working"),
    ("Camera", "camera not working"),
    ("Keyboard or mouse", "keyboard or mouse not working"),
    ("Bluetooth", "bluetooth not working"),
    ("Virus or pop-ups", "virus and pop ups"),
    ("Lost files", "files lost"),
    ("Apps or updates", ("What is the problem?", [
        ("App does not open", "app not opening"), ("App crashes", "app keeps crashing"),
        ("Cannot install", "cannot install program"), ("Windows Update", "windows update failed")])),
    ("Storage full", "disk full"),
    ("Check everything", "full check up"),
]

class UI(Protocol):
    def status(self, message: str, progress: Optional[float] = None) -> None: ...
    def confirm(self, finding: Finding, repair: Repair, needs_admin: bool) -> bool: ...
    def choose(self, finding: Finding, repair: Repair, options: list[dict], multiple: bool) -> Any: ...
    def cancelled(self) -> bool: ...
    def ask(self, question: str, options: list[str]) -> Optional[str]: ...


USER_YES, USER_NO, USER_AGAIN = "Yes, it changed", "No change", "Show me again"
SNAPSHOT_CONTINUE, SNAPSHOT_STOP = "Continue without it", "Stop"
RESEARCH_QUESTION = ("Search official help online? The doctor would look up this problem in Microsoft's documentation "
                     "(and only offer fixes that already exist in this app). Nothing is downloaded or run from the "
                     "internet, and no personal information is sent.")
RESEARCH_ALLOW, RESEARCH_SKIP = "Search official help", "Not now"


class SilentUI:
    """Non-interactive UI: runs only safe repairs (used by tests and command-line mode)."""

    def __init__(self, allow_all: bool = False):
        self.allow_all = allow_all
        self.messages: list[str] = []

    def status(self, message, progress=None):
        self.messages.append(message)

    def confirm(self, finding, repair, needs_admin):
        return self.allow_all

    def choose(self, finding, repair, options, multiple):
        if not self.allow_all or not options:
            return None
        return [options[0]["value"]] if multiple else options[0]["value"]

    def cancelled(self):
        return False

    def ask(self, question, options):
        return None          # nobody to ask: visible results stay unconfirmed


class Engine:
    def __init__(self, runner: Optional[PowerShellRunner] = None, history: Optional[History] = None,
                 settings: Optional[Settings] = None, classifier: Optional[SymptomClassifier] = None, llm=None):
        self.runner = runner or PowerShellRunner()
        self.history = history or History()
        self.settings = settings or Settings()
        self.classifier = classifier or SymptomClassifier()
        self.llm = llm
        self.lock = OperationLock()
        self._restore_point_done = False

    # ------------------------------------------------------------------ checks
    def run_check(self, check: Check, ctx: CheckContext, params: Optional[dict] = None) -> CheckRun:
        if check.needs_admin and not self.runner.admin:
            return CheckRun(check.id, ok=False, skipped=True, error="Needs administrator rights")
        if "windows" in check.platforms and too_new_for_this_windows(check.script):
            return CheckRun(check.id, ok=False, skipped=True, error="Not available on Windows 7")
        res = self.runner.run(check.script, {**check.params, **(params or {})} or None, timeout=check.timeout)
        run = CheckRun(check.id, ok=res.ok, data=res.data, error=res.error, duration=res.duration)
        if res.ok:
            try:
                findings = check.analyze(res.data, ctx) or []
            except Exception as exc:  # analyser bug must never crash a session
                log.exception("analyser %s failed", check.id)
                run.ok, run.error = False, f"Analysis error: {exc}"
                findings = []
            for f in findings:
                f.check_id = check.id
                f.key = f.make_key()
            run.findings = findings
        else:
            log.info("check %s failed: %s", check.id, res.error)
        return run

    def run_checks(self, checks: list[Check], ctx: CheckContext, ui: UI, base: float = 0.05, span: float = 0.45,
                   workers: int = 4) -> list[CheckRun]:
        runs: list[CheckRun] = []
        if not checks:
            return runs
        if any(c.network_test for c in checks):
            ask = getattr(ui, "ask", None)
            answer = ask(NETWORK_TEST_QUESTION, [NET_ALLOW, NET_SKIP]) if ask else None
            if answer != NET_ALLOW:
                for c in checks:
                    if c.network_test:
                        runs.append(CheckRun(c.id, ok=False, skipped=True,
                                             error="Not run: you did not allow the network test this time"))
                checks = [c for c in checks if not c.network_test]
                ui.status("Network test skipped: nothing was sent outside this computer.")
                if not checks:
                    return runs
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(self.run_check, c, ctx): c for c in checks}
            for i, fut in enumerate(as_completed(futures), 1):
                c = futures[fut]
                try:
                    run = fut.result()
                except Exception as exc:
                    run = CheckRun(c.id, ok=False, error=str(exc))
                runs.append(run)
                state = "skipped" if run.skipped else ("ok" if run.ok else "could not run")
                note = f" — {len(run.findings)} issue(s)" if run.findings else ""
                ui.status(f"Checked: {c.title} ({state}){note}", base + span * i / len(checks))
                if ui.cancelled():
                    break
        return runs

    # ------------------------------------------------------------- diagnosis
    def understand(self, text: str):
        cls = self.classifier.classify(text or "")
        symptoms = cls.symptom_ids()
        if cls.unclear and text.strip() and self.llm is not None and self.settings.get("use_local_llm"):
            extra = self.llm.map_symptoms(text, [s["id"] for s in self.classifier.symptoms])
            if extra:
                by_id = {s["id"]: s for s in self.classifier.symptoms}
                symptoms = list(dict.fromkeys(extra + symptoms))
                cats: dict[str, float] = {}
                for i, sid in enumerate(symptoms):
                    cat = by_id[sid]["category"]
                    cats[cat] = max(cats.get(cat, 0.0), round(1.0 - 0.2 * i, 2))
                cls.categories = sorted(cats.items(), key=lambda kv: -kv[1])
                cls.symptoms = [(sid, 5.0) for sid in symptoms]
                cls.confidence = 0.5
        return cls, symptoms

    def score(self, f: Finding, symptoms: set[str], main_categories: set[str]) -> float:
        if set(f.symptoms) & symptoms:
            rel = 1.0
        elif f.category in main_categories:
            rel = 0.75
        else:
            rel = 0.4
        return f.confidence * SEVERITY_WEIGHT.get(f.severity, 0.5) * rel

    def clarify(self, text: str, cls, ui: UI) -> str:
        """When the description is too unclear, ask the person one or two simple questions instead of guessing.

        Returns extra words to add to the description ("" = no answer). A full check-up only runs when the person
        asks for it ("Check everything", "full check up" or an empty description)."""
        if not cls.unclear or "checkup" in cls.tokens or not text.strip():
            return ""
        options: list = FOLLOW_UP
        question = "I am not sure what the problem is. Which part of the computer is it about?"
        extra = ""
        for _ in range(2):
            answer = ui.ask(question, [label for label, _ in options])
            value = dict(options).get(answer) if answer else None
            if value is None:
                return extra
            if isinstance(value, tuple):
                question, options = value
                continue
            return (extra + " " + value).strip()
        return extra

    def diagnose_areas(self, title: str, areas: list[str], ui: UI) -> DiagnosisSession:
        """Examine chosen areas (e.g. the Security Doctor): every check of those areas, nothing else."""
        session = DiagnosisSession(complaint=title, started=time.time())
        session.categories = [(a, 1.0) for a in areas]
        plat = current_platform()
        checks = [c for c in CHECKS.values() if plat in c.platforms and c.category in areas]
        ui.status("Checking: " + ", ".join(self.classifier.category_label(a) for a in areas), 0.04)
        ctx = CheckContext(is_admin=self.runner.admin, symptoms=set(), text=title)
        session.check_runs = self.run_checks(checks, ctx, ui)
        findings: dict[str, Finding] = {}
        for run in session.check_runs:
            for f in run.findings:
                findings.setdefault(f.key, f)
        session.findings = rootcause.correlate(sorted(findings.values(), key=lambda f: -self.score(f, set(), set(areas))))
        ui.status(f"Examination complete: {len(session.findings)} issue(s) found.", 0.5)
        return session

    def diagnose(self, text: str, ui: UI) -> DiagnosisSession:
        session = DiagnosisSession(complaint=text, started=time.time())
        ui.status("Understanding the problem…", 0.02)
        cls, symptoms = self.understand(text)
        extra = self.clarify(text, cls, ui)
        if extra:
            ui.status(f"Thanks — looking at: {extra}", 0.03)
            cls, symptoms = self.understand(f"{text}. {extra}")
        session.symptoms = symptoms
        session.categories = cls.categories
        deliberate_full = not text.strip() or "checkup" in cls.tokens or "full check up" in extra
        session.broad_scan = cls.unclear and deliberate_full
        main = [c for c, s in cls.categories if s >= 0.5]
        side = [c for c, s in cls.categories if 0.25 <= s < 0.5]
        if cls.unclear and not deliberate_full:
            # problem-based rule: never scan everything unasked. Look only at the likely areas, if any.
            main = [c for c, s in cls.categories if s >= 0.25][:3]
            side = []
            if not main:
                session.overall = "unclear"
                session.explanation = ("I could not tell which part of the computer the problem is about, so nothing "
                                       "was checked. Please describe what happens (for example 'no sound', 'internet "
                                       "is slow', 'screen is black'), or choose 'Full check-up' to check everything.")
                session.finished = time.time()
                ui.status(session.explanation, 1.0)
                return session
        if session.broad_scan:
            ui.status("The description does not point to one area, so a full health check of all areas will run.", 0.04)
        else:
            labels = ", ".join(self.classifier.category_label(c) for c in main)
            ui.status(f"Focusing on: {labels}", 0.04)
        sym = set(symptoms)
        if session.broad_scan:
            checks = checks_for([], sym, broad=True)
        else:
            plat = current_platform()
            checks = [c for c in CHECKS.values() if plat in c.platforms and
                      (c.category in main or (c.category in side and c.quick) or (sym & set(c.symptoms) and c.quick))]
        ctx = CheckContext(is_admin=self.runner.admin, symptoms=sym, text=text)
        session.check_runs = self.run_checks(checks, ctx, ui)
        findings: dict[str, Finding] = {}
        for run in session.check_runs:
            for f in run.findings:
                findings.setdefault(f.key, f)
        main_set = set(main) | ({c for c, _ in cls.categories} if session.broad_scan else set())
        ranked = rootcause.correlate(sorted(findings.values(), key=lambda f: -self.score(f, sym, main_set)))
        session.findings = ranked
        ui.status(f"Diagnosis complete: {len(ranked)} issue(s) found.", 0.5)
        return session

    # ---------------------------------------------------------------- repair
    def _actionable(self, f: Finding, session: DiagnosisSession, _depth: int = 0) -> bool:
        if f.explains and _depth < 5 and any(self._actionable(e, session, _depth + 1)
                                             for e in session.findings if e.key in f.explains):
            return True          # the cause of a relevant problem is relevant too
        sym = set(session.symptoms)
        if f.severity == "info" and not (set(f.symptoms) & sym):
            return False
        if session.broad_scan:
            return f.severity in ("warning", "critical")
        main = {c for c, s in session.categories if s >= 0.5}
        return self.score(f, sym, main) >= 0.22

    def _order_repairs(self, f: Finding) -> list[str]:
        ordered = []
        for rid in f.repairs:
            if rid not in REPAIRS or rid in ordered:
                continue
            if too_new_for_this_windows(REPAIRS[rid].script, REPAIRS[rid].backup_script, REPAIRS[rid].rollback_script):
                continue                    # its commands do not exist on Windows 7
            ordered.append(rid)

        def penalty(rid: str) -> int:
            s, n = self.history.repair_stats(f.id, rid)
            return 1 if n >= 3 and s / n < 0.2 else 0
        return sorted(ordered, key=penalty)

    def needs_admin(self, repair: Repair, params: dict) -> bool:
        return repair.admin or bool(repair.admin_if and repair.admin_if(params))

    def _verify(self, f: Finding, repair: Repair, params: dict, output: Any, ctx: CheckContext,
                ui: UI) -> tuple[str, str, list[Finding]]:
        """Re-inspect the affected component and decide the real outcome."""
        check_ids = list(repair.verify_checks)
        if not repair.verify and f.check_id and f.check_id not in check_ids:
            check_ids.append(f.check_id)
        results: dict[str, Any] = {}
        new_findings: list[Finding] = []
        still_there: Optional[Finding] = None
        for cid in check_ids:
            check = CHECKS.get(cid)
            if not check:
                continue
            ui.status(f"Verifying: {check.title}…")
            run = self.run_check(check, ctx, repair.verify_params(params) if repair.verify_params else None)
            if run.ok:
                results[cid] = run.data
                for nf in run.findings:
                    if nf.key == f.key:
                        still_there = nf
                    else:
                        new_findings.append(nf)
        message = ""
        if repair.verify:
            try:
                outcome, message = repair.verify(results, params, output)
            except Exception as exc:
                log.exception("verify %s failed", repair.id)
                outcome, message = OUTCOME_FAILED, f"Verification error: {exc}"
            if outcome is not None:
                return outcome, message, new_findings
            if f.check_id and f.check_id not in results and f.check_id in CHECKS:
                run = self.run_check(CHECKS[f.check_id], ctx)
                if run.ok:
                    results[f.check_id] = run.data
                    still_there = next((nf for nf in run.findings if nf.key == f.key), None)
        if f.user_check:
            # the complaint itself is not measurable; the person confirms the visible result afterwards
            results.setdefault(f.check_id, None)
            still_there = None
        if f.check_id not in results:
            return OUTCOME_FAILED, (message + " The result could not be verified, so it is not reported as fixed.").strip(), new_findings
        if still_there is None:
            if repair.reboot_required:
                return OUTCOME_REBOOT, (message or "The change is applied and takes full effect after a restart."), new_findings
            return OUTCOME_RESOLVED, (message or "Re-inspection confirms the problem is gone."), new_findings
        if repair.reboot_required or (isinstance(output, dict) and output.get("reboot")):
            return OUTCOME_REBOOT, (message or "The repair was applied; a restart is required to finish it."), new_findings
        if still_there.title != f.title:
            return OUTCOME_PARTIAL, (message + f" Improved, but not fully resolved: {still_there.title}").strip(), new_findings
        return OUTCOME_FAILED, (message + " Re-inspection shows the problem is still present.").strip(), new_findings

    # repairs that are themselves about restore points get no extra one
    NO_SNAPSHOT = ("sys.restore_point", "recovery.system_restore")

    def _snapshot(self, session_id: Optional[int], repair: Repair, admin: bool, ui: UI) -> Optional[str]:
        """Make a System Restore point before a system change. Returns None to go on, or a reason to stop.

        Big (disruptive) repairs always get one, asking for administrator permission if needed; if none can be
        made the person decides whether to go on. Moderate repairs get one only when already running as
        administrator, so no extra permission prompt appears for small changes."""
        from ..modules.system import SNAPSHOT_SCRIPT
        if (repair.risk == RISK_SAFE or not admin or self._restore_point_done or repair.id in self.NO_SNAPSHOT
                or "windows" not in repair.platforms):
            return None     # System Restore exists only on Windows
        big = repair.risk == RISK_DISRUPTIVE
        if not big and not self.runner.admin:
            return None
        ui.status("Saving a System Restore point first, so this change can be undone from Windows if needed…")
        res = self.runner.run(SNAPSHOT_SCRIPT, {"repair": repair.title}, timeout=600, elevate=True)
        if res.declined:
            return "Administrator permission was not given."
        data = res.data if res.ok and isinstance(res.data, dict) else {}
        if data.get("created") or data.get("recent"):
            self._restore_point_done = True
            note = (f"Restore point created {data.get('when', '')}" if data.get("created")
                    else f"Using the restore point from {data.get('when', 'today')} (Windows makes one per day)")
            self.history.record_snapshot(session_id, repair.id, True, note.strip())
            ui.status(note.strip() + ".")
            return None
        reason = data.get("error") or res.error or "unknown reason"
        self.history.record_snapshot(session_id, repair.id, False, f"No restore point: {reason}")
        if not big:
            ui.status("A restore point could not be made. Continuing - the changed settings are still backed up first.")
            return None
        ask = getattr(ui, "ask", None)
        answer = ask(f"A System Restore point could not be made before \"{repair.title}\" ({reason}). "
                     "Do you want to continue without it?", [SNAPSHOT_CONTINUE, SNAPSHOT_STOP]) if ask else None
        if answer == SNAPSHOT_CONTINUE:
            return None
        return "Stopped because no restore point could be made first."

    def attempt_repair(self, session_id: int, f: Finding, repair: Repair, ctx: CheckContext, ui: UI) -> tuple[RepairAttempt, list[Finding]]:
        params = {**repair.default_params, **{k: v for k, v in f.params.items() if not k.startswith("_")}}
        start = time.monotonic()
        # 1. user choice of target (e.g. which programs to disable)
        choices = (f.params.get("_choices") or {})
        if repair.choice and repair.choice.get("param") in choices:
            options = choices[repair.choice["param"]]
            picked = ui.choose(f, repair, options, bool(repair.choice.get("multiple")))
            if picked in (None, [], ""):
                return RepairAttempt(repair.id, f.key, OUTCOME_DECLINED, "No option was chosen."), []
            params[repair.choice["param"]] = picked
        if repair.validate and not repair.validate(params):
            return RepairAttempt(repair.id, f.key, OUTCOME_SKIPPED, "Safety check rejected the repair parameters."), []
        admin = self.needs_admin(repair, params)
        card = repair_card(f, repair, params, admin)
        ui.status(f"About to repair: {repair.title} · {card.text(' · ')}")
        # 2. permission
        needs_confirm = (repair.risk != RISK_SAFE or repair.long_running or not self.settings.get("auto_repair_safe"))
        if needs_confirm and not ui.confirm(f, repair, admin and not self.runner.admin):
            return RepairAttempt(repair.id, f.key, OUTCOME_DECLINED, "You chose not to run this repair."), []
        stop = self._snapshot(session_id, repair, admin, ui)
        if stop:
            return RepairAttempt(repair.id, f.key, OUTCOME_DECLINED, stop, time.monotonic() - start), []
        jid = self.history.journal_open(session_id, repair.id, f, params, admin)
        try:
            att, new = self._run_repair(session_id, f, repair, params, admin, ctx, ui, start, jid)
        except Exception:
            self.history.journal_close(jid, "error: the app hit an internal error during this repair")
            raise
        self.history.journal_close(jid, f"{att.outcome}{' (rolled back)' if att.rolled_back else ''}")
        return att, new

    def _run_repair(self, session_id, f: Finding, repair: Repair, params: dict, admin: bool, ctx: CheckContext,
                    ui: UI, start: float, jid: int) -> tuple[RepairAttempt, list[Finding]]:
        # 3. backup
        backup_data = None
        if repair.backup_script:
            b = self.runner.run(repair.backup_script, params, timeout=60)
            if not b.ok and repair.rollback_script:
                return RepairAttempt(repair.id, f.key, OUTCOME_SKIPPED,
                                     f"Skipped: the current settings could not be backed up ({b.error})."), []
            backup_data = b.data
            self.history.journal_stage(jid, "backed_up", backup_data)
        # 4. execute
        self.history.journal_stage(jid, "running")
        ui.status(f"Repairing: {repair.title}…" + (" (Windows will ask for permission)" if admin and not self.runner.admin else ""))
        res = self.runner.run(repair.script, params, timeout=repair.timeout, elevate=admin)
        self.history.journal_stage(jid, "ran", None if repair.backup_script or not res.ok else res.data)
        if res.declined:
            return RepairAttempt(repair.id, f.key, OUTCOME_DECLINED, "Administrator permission was not given.",
                                 time.monotonic() - start), []
        if not res.ok:
            att = RepairAttempt(repair.id, f.key, OUTCOME_FAILED, f"The repair could not be completed: {res.error}",
                                time.monotonic() - start)
            if repair.rollback_script and backup_data is not None:
                att.rolled_back = self._rollback(repair, params, backup_data, admin)
            return att, []
        if repair.rollback_script:
            data = backup_data if repair.backup_script else res.data
            self.history.save_backup(repair.id, f.key, params, data, session_id)
        # 5. verify
        outcome, message, new = self._verify(f, repair, params, res.data, ctx, ui)
        hint = res.data.get("message") if isinstance(res.data, dict) and res.data.get("message") else ""
        if hint and hint not in message:
            message = f"{message} {hint}".strip()
        if f.user_check and outcome in (OUTCOME_RESOLVED, OUTCOME_PARTIAL):
            outcome, message = self._user_check(f, outcome, message, ui)
        outcome, message, verified_by = self._independent(f, repair, params, outcome, message, ui)
        att = RepairAttempt(repair.id, f.key, outcome, message, time.monotonic() - start, output=res.data,
                            verified_by=verified_by)
        if outcome == OUTCOME_FAILED and repair.rollback_script:
            data = backup_data if repair.backup_script else res.data
            att.rolled_back = self._rollback(repair, params, data, admin)
            if att.rolled_back:
                att.message += " The change was undone to keep your previous settings."
        return att, new

    def _independent(self, f: Finding, repair: Repair, params: dict, outcome: str, message: str,
                     ui: UI) -> tuple[str, str, str]:
        """A "fixed" result needs evidence that does not come from the check that found the problem."""
        if outcome != OUTCOME_RESOLVED:
            return outcome, message, ""
        if f.user_check:
            return outcome, message, "user_check"
        if repair.id in verifier.SELF_VERIFYING:
            return outcome, message, "self"
        probe = verifier.probe_for(f, repair, params)
        if probe:
            ui.status(f"Independent test: {probe.name}…")
            res = self.runner.run(probe.script, params, timeout=probe.timeout)
            if res.ok:
                try:
                    passed, note = probe.judge(res.data, params)
                except Exception as exc:
                    passed, note = None, f"its result could not be read ({exc})"
            else:
                passed, note = None, f"it could not run ({res.error})"
            if passed is True:
                return OUTCOME_RESOLVED, f"{message} Independent test: {note}".strip(), "probe_passed"
            if passed is False:
                return OUTCOME_PARTIAL, f"{message} But an independent test still fails: {note}".strip(), "probe_failed"
            message = f"{message} The independent test could not decide: {note}".strip()
        ask = getattr(ui, "ask", None)
        answer = ask(f"Is this problem gone now?\n{f.title}", [CONFIRM_YES, CONFIRM_NO, CONFIRM_UNSURE]) if ask else None
        if answer == CONFIRM_YES:
            return OUTCOME_RESOLVED, f"{message} You confirmed the problem is gone.".strip(), "user_yes"
        if answer == CONFIRM_NO:
            return OUTCOME_FAILED, "You still see the problem, so it is not reported as fixed.", "user_no"
        return OUTCOME_UNVERIFIED, (f"{message} Not confirmed yet: the check no longer finds the fault, but no independent "
                                    "test or person has confirmed that it works.").strip(), "none"

    def _user_check(self, f: Finding, outcome: str, message: str, ui: UI) -> tuple[str, str]:
        """Show the person the effect (e.g. dim and brighten the screen) and let them judge it."""
        uc = f.user_check or {}
        ask = getattr(ui, "ask", None)
        for _ in range(3):
            ui.status(uc.get("watch") or "Watch your screen…")
            res = self.runner.run(uc["script"], {k: v for k, v in f.params.items() if not k.startswith("_")}, timeout=60)
            if not res.ok:
                return OUTCOME_FAILED, f"{message} The visible test could not run ({res.error}), so it is not reported as fixed.".strip()
            answer = ask(uc["question"], [USER_YES, USER_NO, USER_AGAIN]) if ask else None
            if answer != USER_AGAIN:
                break
        if answer == USER_YES:
            return outcome, f"{message} You confirmed that the screen visibly changes.".strip()
        if answer == USER_NO:
            return OUTCOME_FAILED, "You saw no change on the screen, so this is not reported as fixed."
        return OUTCOME_PARTIAL, (f"{message} Windows accepted the change, but nobody confirmed that the screen itself "
                                 "changed, so it is not reported as fixed.").strip()

    def _rollback(self, repair: Repair, params: dict, data: Any, admin: bool) -> bool:
        res = self.runner.run(repair.rollback_script, params, timeout=120, elevate=admin, backup=data)
        if not res.ok:
            log.warning("rollback of %s failed: %s", repair.id, res.error)
        return res.ok

    def repair(self, session: DiagnosisSession, ui: UI, session_id: Optional[int] = None) -> DiagnosisSession:
        if session.overall == "unclear":        # nothing was diagnosed; nothing to repair or record
            return session
        if session_id is None:
            session_id = self.history.start_session(session.complaint, session.categories)
        session.history_id = session_id
        if not self.lock.acquire():
            ui.status("Another repair is already running. Please wait for it to finish.")
            session.overall = "busy"
            return session
        try:
            ctx = CheckContext(is_admin=self.runner.admin, symptoms=set(session.symptoms), text=session.complaint)
            max_attempts = int(self.settings.get("max_attempts_per_problem") or 3)
            queue = list(session.findings)
            seen_keys = {f.key for f in queue}
            extra_budget = 5
            reports: dict[str, ProblemReport] = {}
            done = 0
            actionable_total = max(1, sum(1 for f in queue if self._actionable(f, session)))
            while queue:
                if ui.cancelled():
                    ui.status("Stopped by user.")
                    break
                f = queue.pop(0)
                report = ProblemReport(finding=f)
                session.problems.append(report)
                reports[f.key] = report
                if not self._actionable(f, session):
                    report.outcome = OUTCOME_SKIPPED
                    report.summary = "Noted; not related to the problem you described." if not f.hardware else (f.advice or "")
                    continue
                if f.explained_by and self._handled_by_cause(f, report, reports, ctx, session_id):
                    continue
                repairs = self._order_repairs(f)
                if not repairs:
                    report.outcome = OUTCOME_MANUAL
                    report.summary = self._with_history(f, session, f.advice or "This needs a manual step; see the advice.")
                    self.history.record_problem(session_id, f, report.outcome, report.summary)
                    continue
                done += 1
                ui.status(f"Problem {done}: {f.title}", 0.5 + 0.45 * done / actionable_total)
                tried = 0
                for rid in repairs:
                    if tried >= max_attempts:
                        break
                    repair = REPAIRS[rid]
                    if self.history.recent_failures(f.key, rid) >= 2:
                        report.attempts.append(RepairAttempt(rid, f.key, OUTCOME_SKIPPED,
                                                             "Skipped: this repair already failed twice today for this problem."))
                        continue
                    tried += 1
                    att, new = self.attempt_repair(session_id, f, repair, ctx, ui)
                    report.attempts.append(att)
                    self.history.record_attempt(session_id, f.id, att)
                    ui.status(f"{repair.title}: {OUTCOME_TEXT.get(att.outcome, att.outcome)}. {att.message}")
                    for nf in new:
                        if nf.key not in seen_keys and extra_budget > 0 and nf.severity != "info":
                            seen_keys.add(nf.key)
                            extra_budget -= 1
                            queue.append(nf)
                            ui.status(f"New evidence found: {nf.title}")
                    if att.outcome == OUTCOME_PARTIAL and att.verified_by == "probe_failed":
                        continue        # the fault the check saw is gone but it still does not work: try the next repair
                    if att.outcome in (OUTCOME_RESOLVED, OUTCOME_REBOOT, OUTCOME_PARTIAL, OUTCOME_UNVERIFIED):
                        break
                    if att.outcome == OUTCOME_DECLINED:
                        break
                report.outcome = self._problem_outcome(report)
                report.summary = self._with_history(f, session, self._problem_summary(report))
                self.history.record_problem(session_id, f, report.outcome, report.summary)
            session.finished = time.time()
            session.overall = self._overall(session)
            session.explanation = self._explain(session)
            if session.overall == "not_checked":
                why = "; ".join(sorted({(r.error or "could not run")[:120] for r in session.check_runs})) or \
                    "this area has no checks on this operating system yet"
                session.explanation = ("None of the checks for this problem could run, so I cannot say whether "
                                       f"anything is wrong. Reason: {why}")
            self.history.finish_session(session_id, session.overall, session.explanation, self._checks_record(session))
            ui.status("Finished.", 1.0)
            return session
        finally:
            self.lock.release()

    def diagnose_and_repair(self, text: str, ui: UI, areas: Optional[list[str]] = None) -> DiagnosisSession:
        session = self.diagnose_areas(text, areas, ui) if areas else self.diagnose(text, ui)
        if ui.cancelled():
            return session
        return self.repair(session, ui)

    # --------------------------------------------------------------- online research (official sources)
    def research(self, session: DiagnosisSession, ui: UI, search=None, reader=None) -> "ResearchResult":
        """Search official sources for problems that are still not solved, only with permission, and offer
        matching repairs from this app's own catalogue through the normal safety path."""
        import dataclasses
        from urllib.parse import urlsplit
        from ..nlp.classifier import load_kb
        from . import research as rs
        kb = load_kb()
        todo = [p for p in session.problems if p.outcome in rs.UNSOLVED and not p.finding.hardware][:2]
        if not todo and session.symptoms and session.overall in ("healthy", "attention"):
            cat = session.categories[0][0] if session.categories else "system"
            todo = [ProblemReport(finding=Finding(id="research.general", title="The problem you described",
                                                  detail="", category=cat, symptoms=list(session.symptoms)))]
        if not todo:
            return rs.ResearchResult(query="", error="There is no unsolved problem to research.")
        queries = []
        for p in todo:
            q = rs.build_query(p.finding, session.symptoms, kb)
            if q and q not in queries:
                queries.append(q)
        makers = self._makers(session)
        result = rs.ResearchResult(query=" | ".join(queries), asked=True)
        sites = ", ".join(sorted(rs.allowed_hosts(makers)))
        ask = getattr(ui, "ask", None)
        answer = ask(RESEARCH_QUESTION + "\n\nWords that will be sent: " + " | ".join(f'"{q}"' for q in queries)
                     + f"\nOnly these official sites are used: {sites}.", [RESEARCH_ALLOW, RESEARCH_SKIP]) if ask else None
        if answer != RESEARCH_ALLOW:
            ui.status("Online research skipped: nothing was sent.")
            return result
        result.allowed = True
        search = search or rs.search_microsoft
        ui.status("Searching Microsoft's official documentation…")
        for q in queries:
            try:
                result.articles += [a for a in search(q) if a.url not in {x.url for x in result.articles}]
            except rs.ResearchBlocked as exc:
                result.error = f"Blocked for safety: {exc}"
            except Exception as exc:      # offline, timeout, unexpected answer
                result.error = f"The search did not work ({type(exc).__name__}: {str(exc)[:120]})."
            result.maker_links += [x for x in rs.maker_links(q, makers) if x not in result.maker_links]
        if result.articles:
            ui.status("Reading the most relevant official troubleshooting articles…")
            (reader or rs.read_articles)(result.articles)
        for p in todo:
            if p.finding.id == "research.general":
                continue
            tried = {a.repair_id for a in p.attempts if a.outcome != OUTCOME_SKIPPED}
            result.suggestions += rs.suggestions_for(p.finding, result.articles, tried)
        ui.status(f"Found {len(result.articles)} official article(s) and {len(result.suggestions)} matching repair(s) "
                  "from this app's own list. Nothing from the articles is run.")
        if not result.suggestions or session.history_id is None:
            return result
        if not self.lock.acquire():
            ui.status("Another repair is already running. Please wait for it to finish.")
            return result
        try:
            ctx = CheckContext(is_admin=self.runner.admin, symptoms=set(session.symptoms), text=session.complaint)
            reports = {p.finding.key: p for p in session.problems}
            for sug in result.suggestions:
                report = reports.get(sug.finding.key)
                if report is None or report.outcome in (OUTCOME_RESOLVED, OUTCOME_REBOOT):
                    continue
                host = urlsplit(sug.article.url).hostname or ""
                f = dataclasses.replace(sug.finding, repairs=[sug.repair_id], detail=(
                    f"{sug.finding.detail} Microsoft's article \"{sug.article.title}\" ({host}) mentions "
                    f"\"{sug.phrase}\", which matches the repair below from this app's own tested list. "
                    "Nothing from the article itself is run.").strip())
                att, _ = self.attempt_repair(session.history_id, f, REPAIRS[sug.repair_id], ctx, ui)
                att.message = f"{att.message} (suggested by: {sug.article.title})"
                report.attempts.append(att)
                self.history.record_attempt(session.history_id, f.id, att)
                report.outcome = self._problem_outcome(report)
                report.summary = self._problem_summary(report)
                self.history.record_problem(session.history_id, report.finding, report.outcome, report.summary)
                ui.status(f"{REPAIRS[sug.repair_id].title}: {OUTCOME_TEXT.get(att.outcome, att.outcome)}. {att.message}")
            session.overall = self._overall(session)
            session.explanation = self._explain(session)
            self.history.finish_session(session.history_id, session.overall, session.explanation,
                                        self._checks_record(session))
        finally:
            self.lock.release()
        return result

    # --------------------------------------------------------------- optional local AI explanation
    def ai_actions(self, session: DiagnosisSession) -> dict[str, str]:
        """Repairs the AI may recommend: safe or moderate ones already offered for this diagnosis."""
        out: dict[str, str] = {}
        plat = current_platform()
        for f in session.findings:
            for rid in f.repairs:
                r = REPAIRS.get(rid)
                if r and r.risk != RISK_DISRUPTIVE and plat in r.platforms and rid not in out:
                    out[rid] = r.title
        return out

    def ai_explain(self, session: DiagnosisSession):
        """Ask the optional local AI to explain the results. Returns a GuardedAnswer, or None when it is off."""
        if self.llm is None or not self.settings.get("use_local_llm") or not self.llm.available():
            return None
        facts = []
        for f in session.findings:
            if f.severity == "info" and not f.explains:
                continue
            rep = next((p for p in session.problems if p.finding.key == f.key), None)
            line = f"{f.title}. {f.detail[:200]}"
            if f.cause_note:
                line += f" Likely cause: {f.cause_note}"
            if rep:
                line += f" Result: {OUTCOME_TEXT.get(rep.outcome, rep.outcome)}."
            facts.append(line)
        if not facts:
            facts = ["No problem was found in the areas that were checked."]
        return self.llm.explain(session.complaint, facts, self.ai_actions(session))

    @staticmethod
    def _makers(session: DiagnosisSession) -> list[str]:
        out = []
        for run in session.check_runs:
            d = run.data if isinstance(run.data, dict) else {}
            for key in ("maker", "manufacturer"):
                if d.get(key):
                    out.append(str(d[key]))
            items = d.get("devices") or d.get("problems") or []
            for dev in items if isinstance(items, list) else []:
                if isinstance(dev, dict):
                    out += [str(dev.get(k)) for k in ("provider", "manufacturer", "maker") if dev.get(k)]
        return out

    # --------------------------------------------------------------- results
    @staticmethod
    def _checks_record(session: DiagnosisSession) -> list[dict]:
        out = []
        for run in session.check_runs:
            c = CHECKS.get(run.check_id)
            out.append({"id": run.check_id, "title": c.title if c else run.check_id, "ok": run.ok,
                        "skipped": run.skipped, "error": run.error, "found": len(run.findings)})
        return out

    @staticmethod
    def _problem_outcome(report: ProblemReport) -> str:
        outs = [a.outcome for a in report.attempts]
        for o in (OUTCOME_RESOLVED, OUTCOME_REBOOT, OUTCOME_PARTIAL, OUTCOME_UNVERIFIED):
            if o in outs:
                return o
        if outs and all(o == OUTCOME_DECLINED for o in outs if o != OUTCOME_SKIPPED) and OUTCOME_DECLINED in outs:
            return OUTCOME_DECLINED
        if OUTCOME_FAILED in outs:
            return OUTCOME_MANUAL if report.finding.advice else OUTCOME_FAILED
        if outs and all(o == OUTCOME_SKIPPED for o in outs):
            return OUTCOME_FAILED
        return OUTCOME_DECLINED if OUTCOME_DECLINED in outs else OUTCOME_SKIPPED

    def _handled_by_cause(self, f: Finding, report: ProblemReport, reports: dict, ctx: CheckContext,
                          session_id: int) -> bool:
        """Deal with a finding that another finding most likely causes. True = handled, do not repair it."""
        cause = reports.get(f.explained_by)
        if cause is not None and cause.outcome in (OUTCOME_RESOLVED, OUTCOME_REBOOT):
            gone = self._recheck_gone(f, ctx)
            if gone:
                report.outcome = cause.outcome
                report.summary = (f"Gone after its cause was repaired ({cause.finding.title}); a new check confirms it."
                                  if cause.outcome == OUTCOME_RESOLVED else
                                  f"Gone after its cause was repaired ({cause.finding.title}); restart to finish.")
            elif gone is None and cause.outcome == OUTCOME_REBOOT:
                report.outcome = OUTCOME_REBOOT
                report.summary = (f"This should clear after the restart that finishes the repair of its cause "
                                  f"({cause.finding.title}). Run the doctor again after restarting.")
            else:
                return False          # still there although the cause is fixed: repair it on its own
            self.history.record_problem(session_id, f, report.outcome, report.summary)
            return True
        if f.block_repair:
            report.outcome = OUTCOME_MANUAL
            report.summary = (f"Not repaired on purpose. {f.cause_note} Repairing this while the cause is present could "
                              "make things worse, so deal with the cause first." + (f" {f.advice}" if f.advice else "")).strip()
            self.history.record_problem(session_id, f, report.outcome, report.summary)
            return True
        return False

    def _recheck_gone(self, f: Finding, ctx: CheckContext) -> Optional[bool]:
        check = CHECKS.get(f.check_id)
        if not check:
            return None
        run = self.run_check(check, ctx)
        if not run.ok:
            return None
        return not any(nf.key == f.key for nf in run.findings)

    def _with_history(self, f: Finding, session: DiagnosisSession, summary: str) -> str:
        """Add what this computer's medical history says about the same problem (only when it happened before)."""
        try:
            cases = self.history.past_cases(f.id, 180, before=session.started or None)
        except Exception:
            return summary
        if not cases:
            return summary
        last = time.strftime("%d %b %Y", time.localtime(cases[0]["when"]))
        note = f"This problem was found {len(cases)} time(s) before on this computer (last on {last})."
        fixed = next((c["fixed_by"] for c in cases if c["fixed_by"] in REPAIRS), None)
        if fixed:
            note += f" Last time \"{REPAIRS[fixed].title}\" fixed it."
        if len(cases) >= 2:
            note += (" Because it keeps coming back, something deeper may be causing it (a driver, a program that "
                     "changes the setting, or hardware).")
        return f"{summary} {note}".strip()

    @staticmethod
    def _problem_summary(report: ProblemReport) -> str:
        last = next((a for a in reversed(report.attempts) if a.outcome != OUTCOME_SKIPPED), None)
        text = last.message if last else ""
        if report.outcome in (OUTCOME_FAILED, OUTCOME_MANUAL) and report.finding.advice:
            text = f"{text} {report.finding.advice}".strip()
        return text

    @staticmethod
    def _overall(session: DiagnosisSession) -> str:
        acted = [p for p in session.problems if p.outcome not in (OUTCOME_SKIPPED,)]
        real = [f for f in session.findings if f.severity != "info"]
        if not acted and not real and not any(r.ok for r in session.check_runs):
            return "not_checked"     # nothing could be inspected: never claim the computer is fine
        if not acted:
            return "healthy" if not any(f.severity == "critical" for f in session.findings) else "attention"
        outs = {p.outcome for p in acted}
        if outs <= {OUTCOME_RESOLVED}:
            return OUTCOME_RESOLVED
        if outs <= {OUTCOME_RESOLVED, OUTCOME_REBOOT}:
            return OUTCOME_REBOOT
        if outs <= {OUTCOME_RESOLVED, OUTCOME_REBOOT, OUTCOME_UNVERIFIED}:
            return OUTCOME_UNVERIFIED
        if outs & {OUTCOME_RESOLVED, OUTCOME_REBOOT, OUTCOME_PARTIAL, OUTCOME_UNVERIFIED}:
            return OUTCOME_PARTIAL
        if outs <= {OUTCOME_DECLINED}:
            return OUTCOME_DECLINED
        return "attention"

    def _explain(self, session: DiagnosisSession) -> str:
        facts = []
        for p in session.problems:
            if p.outcome == OUTCOME_SKIPPED:
                continue
            facts.append(f"{p.finding.title}: {OUTCOME_TEXT.get(p.outcome, p.outcome)}. {p.summary}".strip())
        if not facts:
            if session.findings:
                return "No problems related to your description were found. Other observations are listed below."
            return "No problems were found in the areas that were checked."
        if self.llm is not None and self.settings.get("use_local_llm"):
            text = self.llm.summarise(session.complaint, facts)
            if text:
                return text
        return " ".join(facts[:4])

    # --------------------------------------------------- interrupted repairs
    RECOVER_UNDO = "Undo the change"
    RECOVER_KEEP = "Keep it as it is"
    RECOVER_OK = "OK"

    def interrupted(self) -> list[dict]:
        """Repairs whose app stopped in the middle (crash, power cut, killed). Running repairs are not listed."""
        from ..core.executor import pid_alive
        try:
            return [e for e in self.history.journal_open_entries() if not pid_alive(int(e.get("pid") or 0))]
        except Exception:
            log.exception("reading the repair journal failed")
            return []

    def describe_interrupted(self, entry: dict) -> tuple[str, list[str]]:
        """The question to show the person about one interrupted repair, and the answers to offer."""
        repair = REPAIRS.get(entry.get("repair_id") or "")
        title = repair.title if repair else entry.get("repair_id")
        when = time.strftime("%d %b %Y %H:%M", time.localtime(entry.get("ts") or 0))
        head = f"A repair was interrupted on {when}: \"{title}\" (for: {entry.get('title')})."
        if entry.get("stage") in ("starting", "backed_up"):
            return head + " It stopped before anything was changed.", [self.RECOVER_OK]
        if repair and repair.rollback_script and (entry.get("backup") is not None):
            return (head + " It may be only half done. The settings from before it started were saved, so it can be "
                    "undone. Undo it?"), [self.RECOVER_UNDO, self.RECOVER_KEEP]
        return (head + " It may be only half done, and this step has no automatic undo. Run the doctor again for the "
                "same problem to check the result."), [self.RECOVER_OK]

    def recover(self, entry: dict, answer: Optional[str]) -> str:
        """Act on the person's answer about an interrupted repair and close the journal entry."""
        repair = REPAIRS.get(entry.get("repair_id") or "")
        if entry.get("stage") in ("starting", "backed_up"):
            note = "Stopped before anything was changed."
        elif answer == self.RECOVER_UNDO and repair and repair.rollback_script and entry.get("backup") is not None:
            if not self.lock.acquire():
                return "Another repair is running; try again when it has finished."
            try:
                ok = self._rollback(repair, entry.get("params") or {}, entry["backup"], bool(entry.get("admin")))
            finally:
                self.lock.release()
            note = ("The interrupted change was undone; your earlier settings are back." if ok else
                    "Undoing the interrupted change failed. Use History & Undo or System Restore.")
        elif answer is None:
            return "Left open: you will be asked again next time."
        else:
            note = "Kept as it is. Run the doctor again for the same problem to check the result."
        self.history.record_attempt(entry.get("session_id") or 0, entry.get("finding_id") or "",
                                    RepairAttempt(entry.get("repair_id") or "", entry.get("finding_key") or "",
                                                  OUTCOME_FAILED, f"Interrupted before it finished. {note}"))
        self.history.journal_close(int(entry["id"]), "after interruption: " + note)
        return note

    # ----------------------------------------------------------------- undo
    def undo_session(self, session_id: int) -> tuple[int, list[str]]:
        """Undo every still-active change of one repair session, newest first. Returns (undone, messages)."""
        entries = [b for b in self.history.list_backups(1000) if b.get("session_id") == session_id and not b.get("restored")]
        done, messages = 0, []
        for b in entries:                       # list_backups is newest first
            ok, msg = self.undo(b["id"])
            done += ok
            messages.append(msg)
        if not entries:
            messages.append("Nothing from that session is left to undo.")
        return done, messages

    def undo(self, backup_id: int) -> tuple[bool, str]:
        entry = next((b for b in self.history.list_backups(500) if b["id"] == backup_id), None)
        if not entry:
            return False, "That backup no longer exists."
        if entry.get("restored"):
            return False, "This change was already undone."
        repair = REPAIRS.get(entry["repair_id"])
        if not repair or not repair.rollback_script:
            return False, "This repair cannot be undone automatically."
        if not self.lock.acquire():
            return False, "Another repair is running; try again when it has finished."
        try:
            admin = self.needs_admin(repair, entry["params"])
            res = self.runner.run(repair.rollback_script, entry["params"], timeout=180, elevate=admin, backup=entry["data"])
            if res.ok:
                self.history.mark_restored(backup_id)
                return True, f"Undone: {repair.title}."
            return False, f"Could not undo: {res.error}"
        finally:
            self.lock.release()
