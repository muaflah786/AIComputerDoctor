# Development notes and status

> Historical notes from version 1.2. Current status: [FEATURE_STATUS.md](FEATURE_STATUS.md) and [ROADMAP.md](ROADMAP.md).

## Status (2026-12-17, version 1.2.0)

Complete:
- Desktop app (diagnose & repair, health, history & undo, settings, voice input, admin relaunch).
- 14 diagnostic/repair modules: 49 checks, 72 repairs (see CATALOGUE.md), including virus full/offline
  scans, brightness control and a lost-files recovery module.
- Engine with ranking, permission, backup, elevation, verification, rollback, fallback strategies,
  loop guard, follow-up findings, history and undo.
- Offline classifier + knowledge base; optional local Ollama bridge.
- Background health monitor.
- Launcher, installer, build script, PyInstaller spec, GitHub Actions Windows workflow.
- 74 automated tests passing; GUI smoke test; documentation.

## Remaining work (needs a real Windows PC)

1. Run the GitHub workflow or `python -m aicd --diagnose ""` on real Windows 11 machines; fix any
   check that reports "not run" and any false finding. Priority: audio endpoints (C# Core Audio),
   display modes, Wi-Fi parsing, Defender, update history.
2. Exercise each repair on a test machine or VM (never on a machine you cannot restore): create the
   fault, run the doctor, confirm verification and undo. Suggested order: audio, network, Bluetooth,
   input, display, storage cleanup, startup apps, services, update reset, SFC/DISM.
3. Build the executable with `build_exe.bat` and check it on a clean Windows 11 install.
4. Localisation of the few English-text parsers (`netsh wlan`, CBS log markers).

## Restart procedure (for a new development session)

```bash
cd AIComputerDoctor
python -m unittest discover -s tests            # engine/analyser/classifier tests (any OS)
# Optional, any OS with PowerShell 7 installed:
AICD_PWSH=/path/to/pwsh python -m unittest discover -s tests -t .
# GUI smoke test (Linux needs xvfb + python3-tk):
xvfb-run -s "-screen 0 1280x900x24" python3 tools/gui_smoke.py /tmp/shots
python tools/gen_catalogue.py                   # after changing checks/repairs
```

Key entry points: `aicd/engine/engine.py` (orchestration), `aicd/modules/*.py` (what is checked and
repaired), `aicd/nlp/knowledge_base.json` (understanding), `tests/fakes.py` (simulated Windows).

## Design decisions worth knowing

- **Honest outcomes over optimistic ones.** `storage.optimize` defers verification; Store app
  re-registration reports *partial*; a successful command never counts as a fix without re-inspection.
- **No free-form commands.** Even the optional LLM can only pick symptom ids from the knowledge base.
- **Parameters as data.** All values reach PowerShell as decoded JSON, never as concatenated code.
- **SQLite connections are closed after every operation** (Windows locks open files).
