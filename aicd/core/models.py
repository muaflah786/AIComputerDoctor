"""Core data structures shared by diagnostics, repairs and the engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

SEVERITY_WEIGHT = {"info": 0.25, "warning": 0.65, "critical": 1.0}

# Risk levels decide whether a repair may run without asking.
RISK_SAFE = "safe"              # reversible, non-disruptive (e.g. unmute, flush DNS cache)
RISK_MODERATE = "moderate"      # briefly disruptive (restart a service/adapter) or needs admin
RISK_DISRUPTIVE = "disruptive"  # long-running, needs reboot, or closes programs

OUTCOME_RESOLVED = "resolved"
OUTCOME_PARTIAL = "partial"
OUTCOME_FAILED = "failed"
OUTCOME_REBOOT = "reboot_required"
OUTCOME_SKIPPED = "skipped"
OUTCOME_DECLINED = "declined"
OUTCOME_MANUAL = "manual"        # software cannot fix it (hardware / user action)
OUTCOME_UNVERIFIED = "unverified"  # the change was made but nothing independent confirmed it worked: never a success


@dataclass
class Finding:
    """A concrete, evidence-backed problem detected on this computer."""
    id: str                      # stable id, e.g. "audio.service_stopped"
    title: str
    detail: str
    category: str
    severity: str = "warning"    # info | warning | critical
    confidence: float = 0.7      # how likely this is a root cause of the complaint
    repairs: list[str] = field(default_factory=list)  # repair ids, preferred first
    params: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    symptoms: list[str] = field(default_factory=list)  # symptom tags this finding explains
    hardware: bool = False       # physical/hardware limitation, software can't fix
    advice: str = ""             # what the user can do when no automatic repair exists
    check_id: str = ""           # filled by the engine
    key: str = ""                # filled by the engine: id + identifying params
    # Some results can only be judged by a person (e.g. "did the screen really get darker?").
    # {"script": PowerShell that demonstrates the effect, "watch": what to look at, "question": ...}
    # When set, a repair only counts as fixed after the user confirms the visible effect.
    user_check: Optional[dict] = None
    # filled by the root-cause step (engine/rootcause.py)
    explained_by: str = ""        # key of the finding that most likely causes this one
    cause_note: str = ""          # why, in plain words
    block_repair: bool = False    # do not repair this while its cause is present (could cause harm)
    explains: list[str] = field(default_factory=list)

    def make_key(self) -> str:
        ident = self.params.get("_key")
        if ident is None:
            ident = "|".join(f"{k}={self.params[k]}" for k in sorted(self.params) if not k.startswith("_"))
        return f"{self.id}#{ident}"


@dataclass
class Check:
    """A read-only diagnostic: a PowerShell script producing JSON plus a Python analyser."""
    id: str
    title: str
    category: str
    script: str
    analyze: Callable[[Any, "CheckContext"], list[Finding]]
    timeout: int = 45
    needs_admin: bool = False     # read requires elevation; skipped (with a note) when not admin
    quick: bool = True            # included in broad health scans
    symptoms: tuple[str, ...] = ()  # symptoms that make this check relevant
    platforms: tuple[str, ...] = ("windows",)   # operating systems the script runs on (see aicd/platform.py)
    network_test: bool = False    # sends test traffic outside this PC: runs only after the person allows it
    params: dict = field(default_factory=dict)   # fixed parameters for the script ($P)


@dataclass
class Repair:
    id: str
    title: str
    description: str
    category: str
    script: str                   # PowerShell; receives $P (params object)
    risk: str = RISK_SAFE
    admin: bool = False
    reboot_required: bool = False
    timeout: int = 120
    backup_script: Optional[str] = None     # captures state before the change; receives $P
    rollback_script: Optional[str] = None   # receives $P and $B (backup data)
    verify_checks: tuple[str, ...] = ()     # checks to re-run; defaults to the finding's check
    success_hint: str = ""                  # text shown on success
    long_running: bool = False
    validate: Optional[Callable[[dict], bool]] = None   # extra safety check on parameters
    default_params: dict = field(default_factory=dict)
    # custom verification: (results by check id, params, repair output) -> (outcome, message); default = "finding gone"
    verify: Optional[Callable[..., tuple]] = None
    admin_if: Optional[Callable[[dict], bool]] = None   # needs admin only for some parameters
    choice: Optional[dict] = None   # {"param": name, "prompt": text, "multiple": bool}: user picks a target
    verify_params: Optional[Callable[[dict], dict]] = None   # params for re-running verify_checks (e.g. one device)
    platforms: tuple[str, ...] = ("windows",)


@dataclass
class CheckContext:
    is_admin: bool = False
    symptoms: set[str] = field(default_factory=set)
    text: str = ""


@dataclass
class CheckRun:
    check_id: str
    ok: bool
    data: Any = None
    error: str = ""
    skipped: bool = False
    duration: float = 0.0
    findings: list[Finding] = field(default_factory=list)


@dataclass
class RepairAttempt:
    repair_id: str
    finding_key: str
    outcome: str
    message: str
    duration: float = 0.0
    output: Any = None
    rolled_back: bool = False
    # what confirmed the outcome: probe_passed | probe_failed | self | user_check | user_yes | user_no | none
    verified_by: str = ""


@dataclass
class ProblemReport:
    finding: Finding
    outcome: str = OUTCOME_SKIPPED
    attempts: list[RepairAttempt] = field(default_factory=list)
    summary: str = ""


@dataclass
class DiagnosisSession:
    complaint: str
    categories: list[tuple[str, float]] = field(default_factory=list)
    symptoms: list[str] = field(default_factory=list)
    check_runs: list[CheckRun] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    problems: list[ProblemReport] = field(default_factory=list)
    started: float = 0.0
    finished: float = 0.0
    overall: str = ""
    explanation: str = ""
    broad_scan: bool = False
    history_id: Optional[int] = None      # the History session these results were recorded under
