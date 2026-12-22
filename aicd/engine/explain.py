"""The explanation shown before every repair: suspected cause, proposed change, risk, recovery, verification."""
from __future__ import annotations

from dataclasses import dataclass

from ..core.models import RISK_DISRUPTIVE, RISK_MODERATE, RISK_SAFE, Finding, Repair
from . import verifier

RISK_WORDS = {
    RISK_SAFE: "Low: a small setting change that does not interrupt your work.",
    RISK_MODERATE: "Medium: the affected part (for example the network or a service) stops for a few seconds.",
    RISK_DISRUPTIVE: "High: this can close programs, take a long time or need a restart. Save your work first.",
}

# What is permanently lost by steps that cannot be undone.
NO_UNDO_NOTES = {
    "storage.empty_recycle_bin": "Items emptied from the Recycle Bin cannot be brought back.",
    "storage.clean_temp": "Only temporary files are deleted, never your documents.",
    "storage.clean_system": "Only Windows temporary and cache files are deleted, never your documents.",
    "storage.component_cleanup": "Afterwards, already installed Windows updates can no longer be uninstalled.",
    "perf.end_process": "Unsaved work in that program is lost.",
    "security.remove_threats": "Threats are moved to Defender's quarantine, where Windows Security can restore them.",
    "system.restart": "Unsaved work in open programs is lost.",
}


@dataclass
class RepairCard:
    cause: str
    change: str
    risk: str
    recovery: str
    verification: str

    def lines(self) -> list[tuple[str, str]]:
        return [("Suspected cause", self.cause), ("What will change", self.change), ("Risk", self.risk),
                ("If something goes wrong", self.recovery), ("How the result is checked", self.verification)]

    def text(self, sep: str = "\n") -> str:
        return sep.join(f"{k}: {v}" for k, v in self.lines())


def repair_card(f: Finding, repair: Repair, params: dict, needs_admin: bool) -> RepairCard:
    cause = f.title.rstrip(".") + "."
    if f.detail:
        cause += " " + f.detail.strip()
    change = repair.description.strip()
    risk = RISK_WORDS.get(repair.risk, repair.risk)
    extra = []
    if needs_admin:
        extra.append("Windows will ask for administrator permission for this step only.")
    if repair.reboot_required:
        extra.append("A restart is needed to finish it.")
    if repair.long_running:
        extra.append("It can take several minutes.")
    if extra:
        risk += " " + " ".join(extra)
    recovery = []
    if repair.rollback_script:
        recovery.append("Your current settings are saved first. If the check afterwards fails, they are put back "
                        "automatically, and you can undo it later from History.")
    if repair.risk == RISK_DISRUPTIVE and "windows" in repair.platforms:
        recovery.append("A System Restore point is made first where Windows allows it.")
    elif repair.risk == RISK_MODERATE and needs_admin and "windows" in repair.platforms:
        recovery.append("A System Restore point is made first when the app already has administrator rights.")
    if repair.id == "driver.rollback":
        recovery.append(f"The driver in use now ({params.get('current_version') or 'current version'}) is recorded and stays "
                        "on this computer, so it can be put back from History, or with 'Update driver' in Device Manager.")
    if not repair.rollback_script:
        recovery.append("This step has no automatic undo.")
        if repair.id in NO_UNDO_NOTES:
            recovery.append(NO_UNDO_NOTES[repair.id])
    return RepairCard(cause, change, risk, " ".join(recovery), verifier.method(f, repair, params))
