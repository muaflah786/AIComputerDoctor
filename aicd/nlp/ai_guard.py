"""Hard limits on what the optional local AI may produce (product decision 4).

The AI may analyse diagnostic results, explain likely causes and recommend safe actions. It must never
generate or execute repair code. So:
- its text is shown to the person only after every command, code block, script, registry path, file
  path and web address has been removed; if much had to be removed the whole answer is dropped;
- it can recommend actions only by naming a repair id from a list the app gives it (safe or moderate
  repairs already offered for this diagnosis); anything else is ignored;
- nothing it writes is ever run. A recommended action is only shown; doing it goes through the normal
  explain -> yes -> restore point -> backup -> verify path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_CHARS = 1200

# Things that look like a command, code or an address. Any sentence containing one is removed.
_COMMAND = re.compile(
    r"(```|`[^`]+`"                                                   # code blocks and inline code
    r"|(?-i:\b(Get|Set|New|Remove|Start|Stop|Restart|Invoke|Add|Clear|Enable|Disable|Install|Uninstall|Test|Reset|"
    r"Repair|Update|Import|Export|Write|Out|Register|Unregister|Copy|Move|Rename|Format|Mount|Dismount|Resize|"
    r"Initialize|Suspend|Resume|Select|Where|ForEach|Expand|Compress|Unblock|Grant|Revoke|Optimize|Checkpoint)"
    r"-[A-Z][A-Za-z]+\b)"                                               # PowerShell Verb-Noun (Get-Service), exact case
    r"|\b(get|set|new|remove|start|stop|restart|invoke|enable|disable|clear)-(service|process|item\w*|childitem|"
    r"content|netadapter\w*|pnpdevice|webrequest|restmethod|expression|wmiobject|ciminstance|computer\w*|"
    r"mppreference|executionpolicy|acl|disk|partition|volume)\b"   # common cmdlets in any case
    r"|\b(sfc|dism|netsh|ipconfig|regedit|bcdedit|diskpart|chkdsk|rmdir|sudo|powershell|pwsh|wmic|taskkill|"
    r"schtasks|icacls|takeown|vssadmin|wevtutil|curl|wget|msiexec|rundll32|regsvr32|certutil|bitsadmin|mshta|"
    r"cscript|wscript|iex|iwr|pnputil)\s+\S"                          # unmistakable command names
    r"|\b(net|format|del|erase|rd|rm|sc|reg|cmd|cipher|copy|move|attrib)\s+[/\-]\w"   # common words: only with a switch
    r"|\bnet\s+(start|stop|user|localgroup|use|share)\b|\breg\s+(add|delete|import|query)\b"
    r"|\bformat\s+[a-z]:|\bsc\s+(config|start|stop|delete)\b"
    r"|\b(HKLM|HKCU|HKEY_[A-Z_]+)\b"                                  # registry
    r"|[A-Za-z]:\\|\\\\[A-Za-z]|%[A-Za-z]+%|\$env:|\$[A-Za-z_]+\s*="  # paths, variables
    r"|\.(ps1|bat|cmd|vbs|exe|msi|reg|sh|py|js)\b"                    # script/program files
    r"|https?://|www\.\w"                                             # web addresses
    r"|\b(def |function |import )\w|(?-i:Invoke-|Start-Process|Set-ItemProperty|New-Item|Remove-Item)"
    r"|[;|&]\s*\w+\s*[-/]\w|>\s*\w+\.\w{2,4}\b)",                     # chained/redirected commands
    re.I)
_ACTION = re.compile(r"^\s*ACTION\s*:\s*([a-z0-9_.]+)\s*$", re.I | re.M)


@dataclass
class GuardedAnswer:
    text: str = ""
    actions: list[str] = field(default_factory=list)       # repair ids, all from the allowed list
    removed: int = 0                                        # sentences removed for looking like code/commands
    ignored_actions: list[str] = field(default_factory=list)
    dropped: bool = False                                   # whole answer discarded


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p and p.strip()]


def clean_text(raw: str) -> tuple[str, int, bool]:
    """Remove code-like sentences. Returns (text, removed, dropped)."""
    raw = re.sub(r"(?s)```.*?(```|$)", " CODEBLOCK``` ", raw or "")      # code blocks never survive
    raw = _ACTION.sub("", raw)
    kept, removed = [], 0
    for s in _sentences(raw):
        if _COMMAND.search(s):
            removed += 1
            continue
        kept.append(re.sub(r"[*_#>]+", "", s).strip())
    kept = [k for k in kept if k]
    if removed and removed >= max(2, len(kept)):          # mostly code: do not show any of it
        return "", removed, True
    text = " ".join(kept)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS].rsplit(" ", 1)[0] + "…"
    return text, removed, False


def guard(raw: str, allowed_actions: dict[str, str]) -> GuardedAnswer:
    """Apply all limits to a model answer. allowed_actions maps repair id -> title."""
    ids, ignored = [], []
    for m in _ACTION.finditer(raw or ""):
        rid = m.group(1).strip().lower()
        if rid in allowed_actions and rid not in ids:
            ids.append(rid)
        elif rid not in allowed_actions:
            ignored.append(rid)
    text, removed, dropped = clean_text(raw)
    return GuardedAnswer(text=text, actions=ids[:3], removed=removed, ignored_actions=ignored, dropped=dropped)
