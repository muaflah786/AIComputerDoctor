# Architecture

## Technology choice

| Need | Choice | Why |
|---|---|---|
| Language / runtime | Python 3.10+ standard library only | Free, small, no dependency installs, easy to audit; packs into a standalone exe with PyInstaller |
| System access | Windows PowerShell 5.1 (ships with every Windows 10/11) via `subprocess` | Full access to CIM/WMI, event logs, services, PnP, Defender, networking cmdlets and .NET, without native extensions |
| Low-level APIs | Small C# classes compiled at runtime with `Add-Type` (Core Audio, display modes, accessibility, key events) | No binaries to ship or sign; compiled by Windows' own .NET Framework |
| UI | Tkinter (ttk) | Bundled with Python, light, no web engine |
| Storage | SQLite (history, backups) + JSON (settings) in `%LOCALAPPDATA%\AIComputerDoctor` | Built in, local |
| Language understanding | Rule-based classifier + JSON knowledge base; optional local Ollama | Instant, offline, predictable on any hardware |

## Components

```
ui/app.py ──► engine/engine.py ──► modules/* (Check, Repair definitions)
   │              │      │                 │
   │              │      └► core/executor.py (PowerShellRunner, elevation, OperationLock)
   │              ├► nlp/classifier.py + knowledge_base.json (+ nlp/llm.py optional)
   │              └► core/history.py (SQLite)
   ├► monitor/health.py (periodic snapshot → score + warnings), monitor/watch.py (early warnings)
   ├► core/report.py (technician report, PDF, medical record)   core/crashdump.py (dump reader)
   └► install.py (install / update)   sandbox.py (Windows Sandbox self-test)

core/executor.py ──► PowerShell scripts (Windows) │ core/shell.py ──► bash scripts marked Sh(...) (Linux)
platform.py: every Check/Repair lists its platforms; the engine selects only checks for the current OS.

rescue/ (USB Recovery Doctor, separate console program AIComputerDoctorPE.exe in Windows PE):
   menu.py (text menu) ──► offline.py (RescueDoctor: diagnosis and repairs of an offline Windows with
   bcdedit/bcdboot/dism/chkdsk/sfc/manage-bde/robocopy; backups and reports on the USB stick)
tools/make_recovery_usb.ps1: Windows ADK + Windows PE add-on → boot.wim with WMI/PowerShell/BitLocker
   support, startnet.cmd starts the doctor, program copied beside Windows PE → ISO, optionally a USB stick.
```

### Data model (`core/models.py`)

- **Check** — id, category, read-only PowerShell `script`, Python `analyze(data, ctx) -> [Finding]`,
  `quick` flag (fast checks used in broad scans), `needs_admin`, related symptoms, timeout.
- **Finding** — what is wrong: title, plain-language detail, severity (info/warning/critical),
  confidence, evidence, candidate `repairs`, `params` for them, `hardware` flag (not software-fixable),
  `advice`, and a stable `key` used for loop protection and history.
- **Repair** — id, script, `risk` (safe/moderate/disruptive), `admin` / `admin_if`, `backup_script`
  and `rollback_script`, `verify_checks` or custom `verify(results, params, output)`, `validate`,
  `choice` (ask the user to pick targets), `reboot_required`, `long_running`, `default_params`.

### Script envelope (`core/executor.py`)

Every script is wrapped before running:
- parameters arrive as base64-encoded JSON → `$P` (never string-interpolated into code, so a device
  or network name cannot inject commands); backup data → `$B`;
- `$ErrorActionPreference = 'Stop'`, UTF-8 output, `Get-AicdNative` helper for native tools that
  captures exit codes;
- the last object emitted is serialised as JSON after a `<<<AICD_JSON>>>` marker; errors are captured
  as structured results;
- scripts run with `-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand` in a hidden
  window with a timeout (long scripts go via a temporary `.ps1`);
- administrative repairs run through `ShellExecuteExW` with the `runas` verb (normal UAC prompt) and
  write their JSON result to a file in the data folder; UAC refusal (error 1223) becomes `declined`.

### Engine flow (`engine/engine.py`)

1. `understand()` — classify the complaint into symptoms and category scores; optional local LLM can
   add symptom ids (validated against the knowledge base).
2. Select checks — categories ≥ 0.5: all checks; 0.25–0.5: quick checks; plus any check linked to a
   detected symptom; unclear complaint (confidence < 0.34) or "Full check-up": all quick checks.
3. Run checks in a 4-thread pool; analyser exceptions become failed check runs, not crashes.
4. Rank findings by confidence × severity weight × relevance (main 1.0 / side 0.75 / other 0.4).
5. For each actionable finding, in rank order: order its repairs (penalising ones that failed before),
   skip repairs that failed twice for this finding in 24 h (loop guard), ask for a choice if needed,
   validate parameters, ask permission unless the repair is *safe* and auto-repair is on, create a
   restore point once (if elevated), run the backup script, run the repair (elevating if required).
6. Verify — re-run the finding's check (or the repair's `verify_checks`) and check the finding's key
   is gone; custom verifiers parse tool output (e.g. SFC's CBS.log). Outcome: resolved / partial /
   reboot_required / failed. On failure: rollback, then next strategy (max 3 attempts per problem).
   New problems revealed by re-inspection are queued (bounded budget of 5).
7. Record everything in history; produce an overall verdict and a plain-language explanation.

### Safety rails

- Whitelists: only services in `ALLOWED_SERVICES` can be started/changed; protected processes
  (`PROTECTED_PROCESSES`) can never be ended; process end checks PID **and** start time.
- `OperationLock` (thread lock + lock file, stale after 3 h) prevents concurrent repairs.
- Linux scripts receive parameters only as environment variables (`AICD_P_<NAME>`), never in the text.
- A diagnosis in which no check could run is reported as "could not be checked", never as healthy.
- The USB Recovery Doctor refuses to repair the running Windows, asks for a typed YES, saves what it
  changes to the stick first, re-checks after each repair and tries each repair at most twice.
- No repair formats, deletes user files, disables security or resets Windows. Cleanup repairs touch
  only temp folders, Windows' own cleanup and (with explicit permission) the Recycle Bin.

## Extending

Add a module in `aicd/modules/` with `CHECKS` and `REPAIRS` lists, register it in
`aicd/modules/__init__.py`, add symptoms/phrases to `nlp/knowledge_base.json`, add a healthy fixture
and fault cases in `tests/fakes.py` / `tests/test_analyzers.py`, run the test suite, then
`python tools/gen_catalogue.py` to refresh `docs/CATALOGUE.md`.
