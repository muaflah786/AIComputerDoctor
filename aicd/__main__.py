"""Entry point.

    python -m aicd                         open the desktop application
    python -m aicd --diagnose "no sound"   diagnose only (read-only), print the report
    python -m aicd --repair "no sound"     diagnose and run safe repairs only (no prompts)
    python -m aicd --health                print a health snapshot
    python -m aicd --list                  list all checks and repairs
    python -m aicd --report [N]            save the technician report of session N (default latest)
    python -m aicd --make-sandbox          write a Windows Sandbox file that tests real repairs safely
    AIComputerDoctor.exe --install          install for this user (Start menu, Apps list); --uninstall removes it
    AIComputerDoctor.exe --update-from E:\\AIComputerDoctor   update from a newer build, e.g. on a USB stick
    python -m aicd --crash-dumps [FOLDER]   which driver crashed (reads blue-screen dump files)
    python -m aicd --background            watch health without a window and warn early
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _print_session(s):
    from .engine.engine import OUTCOME_TEXT
    print(f"\nComplaint : {s.complaint or '(full check-up)'}")
    print(f"Symptoms  : {', '.join(s.symptoms) or '-'}")
    print(f"Areas     : {', '.join(f'{c} ({v:.2f})' for c, v in s.categories[:5]) or 'all (broad scan)'}")
    print(f"Checks    : {sum(1 for r in s.check_runs if r.ok)} ok, {sum(1 for r in s.check_runs if not r.ok)} not run")
    for r in s.check_runs:
        if not r.ok:
            print(f"    - {r.check_id}: {r.error[:120]}")
    print("\nFindings (most likely cause first):")
    if not s.findings:
        print("    none")
    for f in s.findings:
        print(f"  [{f.severity:8}] {f.title}")
        print(f"             {f.detail}")
        if f.repairs:
            print(f"             repairs: {', '.join(f.repairs)}")
        if f.advice:
            print(f"             advice: {f.advice}")
    if s.problems:
        print("\nRepairs:")
        for p in s.problems:
            if p.outcome == "skipped":
                continue
            print(f"  {p.finding.title}: {OUTCOME_TEXT.get(p.outcome, p.outcome)}")
            for a in p.attempts:
                print(f"      - {a.repair_id}: {a.outcome} — {a.message}")
    if s.overall:
        print(f"\nOverall: {s.overall}. {s.explanation}")


def _tell(text: str, ask: bool = False):
    """Message for setup actions: a window in the built program (it has no console), else the console."""
    print(text)
    if not getattr(sys, "frozen", False):
        return True if ask else None
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        try:
            return messagebox.askyesnocancel("AI Computer Doctor", text) if ask else messagebox.showinfo("AI Computer Doctor", text)
        finally:
            root.destroy()
    except Exception:
        return True if ask else None


def _crash_dumps(folder: str) -> int:
    import os
    from .core.crashdump import find_dumps, parse_file, text_summary
    from .nlp.classifier import load_kb
    path = Path(folder) if folder else Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Minidump"
    try:
        files = find_dumps(path) if path.is_dir() else ([path] if path.is_file() else [])
    except PermissionError:
        files = []
    if not files:
        print(f"No .dmp files found in {path} (the Windows Minidump folder needs administrator rights).")
        return 1
    print(text_summary([parse_file(f) for f in files], load_kb().get("bugchecks", {})))
    return 0


def _setup(args) -> int:
    from .core.executor import PowerShellRunner
    from . import install as inst
    runner = PowerShellRunner()
    if args.install:
        ok, msg = inst.install(runner)
    elif args.uninstall:
        answer = _tell("Remove AI Computer Doctor from this computer?\n\nYes = remove it but keep your history and "
                       "reports\nNo = remove it and delete your history and reports too\nCancel = keep everything", ask=True)
        if answer is None:
            return 0
        ok, msg = inst.uninstall(runner, delete_data=(answer is False))
    else:
        ok, msg = inst.update_from(Path(args.update_from))
    _tell(msg)
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aicd", description="AI Computer Doctor")
    ap.add_argument("--diagnose", metavar="TEXT", help="diagnose only (no changes)")
    ap.add_argument("--repair", metavar="TEXT", help="diagnose and apply safe repairs (no prompts)")
    ap.add_argument("--research", action="store_true",
                    help="with --diagnose/--repair: if a problem is not solved, search Microsoft's official documentation "
                         "(you are asked first; --research --allow-network answers yes)")
    ap.add_argument("--ai-explain", action="store_true",
                    help="with --diagnose/--repair: ask the optional local AI model (Ollama on this PC) to explain the results")
    ap.add_argument("--allow-network", action="store_true",
                    help="with --diagnose/--repair: allow the network test (test messages to the router and public servers)")
    ap.add_argument("--health", action="store_true", help="print a health snapshot")
    ap.add_argument("--list", action="store_true", help="list checks and repairs")
    ap.add_argument("--report", metavar="SESSION", nargs="?", const=0, type=int,
                    help="save the technician report of a repair session (default: the latest) and print its path")
    ap.add_argument("--pdf", action="store_true", help="with --report: also save the report as PDF")
    ap.add_argument("--make-sandbox", action="store_true",
                    help="write a Windows Sandbox file that tests real repairs on a throw-away Windows")
    ap.add_argument("--sandbox-selftest", metavar="DIR", help=argparse.SUPPRESS)
    ap.add_argument("--crash-dumps", nargs="?", const="", metavar="FOLDER",
                    help="summarise blue-screen dump files (default: the Windows Minidump folder; needs administrator)")
    ap.add_argument("--recovery", action="store_true", help="USB Recovery Doctor text menu (for Windows PE)")
    ap.add_argument("--install", action="store_true", help="install the built program for this user (no admin)")
    ap.add_argument("--uninstall", action="store_true", help="remove the installed program")
    ap.add_argument("--update-from", metavar="FOLDER", help="update the installed program from a newer build folder")
    ap.add_argument("--background", action="store_true", help="keep watching health without a window (early warnings)")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        # Device and event-log text can contain characters the Windows console code page lacks.
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.background:
        from .monitor.watch import run_background
        return run_background()
    if args.recovery:
        from .rescue.menu import main as recovery_main
        return recovery_main()
    if args.crash_dumps is not None:
        return _crash_dumps(args.crash_dumps)
    if args.install or args.uninstall or args.update_from:
        return _setup(args)
    if args.sandbox_selftest:
        from .sandbox import run_selftest, summary_text
        try:
            print(summary_text(run_selftest(Path(args.sandbox_selftest))))
        except PermissionError as exc:
            print(exc)
            return 3
        return 0
    if args.make_sandbox:
        from .config import data_dir
        from .sandbox import find_build, make_wsb
        build = find_build()
        if not build:
            print("Build the portable version first (build_exe.bat); the sandbox runs the built program.")
            return 1
        wsb = make_wsb(build, data_dir() / "sandbox-results", data_dir() / "repair-selftest.wsb")
        print(wsb)
        print("Double-click it to start the test. Results appear in", data_dir() / "sandbox-results")
        return 0
    if args.report is not None:
        from .core.history import History
        from .core.report import save_technician_report
        h = History()
        sid = args.report or next((x["id"] for x in h.list_sessions(1)), 0)
        if not sid or not h.get_session(sid):
            print("No repair session found.")
            return 1
        path = save_technician_report(h, sid)
        print(path)
        if args.pdf:
            from .core.report import export_pdf
            pdf, why = export_pdf(path)
            print(pdf or why)
            return 0 if pdf else 1
        return 0
    if args.list:
        from .modules import CHECKS, REPAIRS
        print(f"{len(CHECKS)} checks:")
        for c in CHECKS.values():
            print(f"  {c.id:28} {c.category:12} {c.title}")
        print(f"\n{len(REPAIRS)} repairs:")
        for r in REPAIRS.values():
            print(f"  {r.id:30} {r.risk:10} {'admin' if r.admin else '     '} {r.title}")
        return 0
    if args.health:
        from .core.executor import PowerShellRunner
        from .monitor.health import HealthMonitor
        rep = HealthMonitor(PowerShellRunner()).snapshot()
        print(json.dumps({"ok": rep.ok, "error": rep.error, "score": rep.score, "warnings": rep.warnings,
                          "data": rep.data}, indent=2, default=str))
        return 0 if rep.ok else 1
    if args.diagnose is not None or args.repair is not None:
        from .engine.engine import NET_ALLOW, NETWORK_TEST_QUESTION, RESEARCH_ALLOW, RESEARCH_QUESTION, Engine, SilentUI

        class PrintUI(SilentUI):
            def status(self, message, progress=None):
                print(f"  … {message}", flush=True)

            def ask(self, question, options):
                if question == NETWORK_TEST_QUESTION and args.allow_network:
                    return NET_ALLOW
                if question.startswith(RESEARCH_QUESTION) and args.research and args.allow_network:
                    return RESEARCH_ALLOW
                if not sys.stdin or not sys.stdin.isatty():
                    return None           # nobody at the keyboard: the result stays unconfirmed
                print("\n" + question)
                for n, o in enumerate(options, 1):
                    print(f"  {n}. {o}")
                try:
                    a = input("Number (Enter = skip): ").strip()
                except EOFError:
                    return None
                return options[int(a) - 1] if a.isdigit() and 1 <= int(a) <= len(options) else None
        eng = Engine()
        ui = PrintUI(allow_all=False)
        for entry in eng.interrupted():
            question, options = eng.describe_interrupted(entry)
            print("  … " + eng.recover(entry, ui.ask(question, options)), flush=True)
        if args.repair is not None:
            s = eng.diagnose_and_repair(args.repair, ui)
        else:
            s = eng.diagnose(args.diagnose, ui)
        _print_session(s)
        if args.ai_explain:
            from .modules import REPAIRS
            from .nlp.llm import LocalLLM
            eng.llm = eng.llm or LocalLLM(eng.settings.get("llm_model"))
            eng.settings.values["use_local_llm"] = True       # for this run only (not saved)
            ans = eng.ai_explain(s)
            print("\nAI explanation (local model; it can be wrong):")
            if ans is None:
                print("  No local AI model is running on this computer (Ollama).")
            elif ans.dropped or not ans.text:
                print("  No usable answer (answers with commands or code are not shown).")
            else:
                print("  " + ans.text)
                for a in ans.actions:
                    print(f"  Suggested repair from this app: {REPAIRS[a].title}")
        if args.research:
            r = eng.research(s, ui)
            if r.allowed:
                print("\nOfficial help found online (searched for: " + r.query + "):")
                for a in r.articles[:6]:
                    print(f"  - {a.title}\n    {a.url}")
                for label, url in r.maker_links:
                    print(f"  - {label}\n    {url}")
                if r.error:
                    print("  " + r.error)
                if r.suggestions and s.history_id is not None:
                    _print_session(s)
        return 0

    try:
        from .ui.app import main as gui_main
    except ImportError as exc:  # tkinter missing
        print(f"The graphical interface is unavailable ({exc}). Use --diagnose / --repair instead.", file=sys.stderr)
        return 2
    gui_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
