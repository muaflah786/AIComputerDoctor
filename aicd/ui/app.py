"""AI Computer Doctor desktop interface (tkinter)."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import Any, Callable, Optional

from .. import APP_NAME, __version__
from ..config import IS_WINDOWS, Settings, data_dir
from ..core.executor import PowerShellRunner, relaunch_as_admin
from ..core.history import History
from ..core.logger import get_logger
from ..core.models import RISK_DISRUPTIVE, DiagnosisSession, Finding, Repair
from ..engine.engine import OUTCOME_TEXT, Engine
from ..config import resource_path
from ..monitor import control as mon_control
from ..monitor.health import HealthMonitor, HealthReport
from ..nlp.llm import LocalLLM
from . import theme as T

log = get_logger("ui")

EXAMPLES = [
    ("No sound", "My computer has no sound"),
    ("Wi-Fi / internet", "My Wi-Fi is not working and there is no internet"),
    ("Slow PC", "My PC is extremely slow"),
    ("Bluetooth", "My Bluetooth is not connecting"),
    ("Overheating", "My computer is overheating and the fan is loud"),
    ("Screen colours", "My display has strange colours"),
    ("Crashes / blue screen", "Windows is crashing with a blue screen"),
    ("Apps won't open", "My applications are not opening"),
    ("Slow startup", "My computer takes too long to start"),
    ("Keyboard / mouse", "My keyboard or mouse is not responding"),
    ("Disk full", "My storage is full"),
    ("Windows Update", "Windows Update fails to install updates"),
    ("Brightness", "My screen brightness is stuck and will not dim or brighten"),
    ("Virus", "I think my computer has a virus"),
    ("Lost files", "My files are gone, I want to recover my data"),
    ("Unsaved work", "Word crashed and I did not save my document"),
    ("Undo recent change", "Problems started after an update, go back to a restore point"),
    ("Printer", "My printer is not printing"),
    ("Webcam", "My camera is not working in Zoom"),
    ("Wrong time", "The time on my computer is wrong"),
    ("Wrong letters", "My keyboard is typing the wrong letters"),
    ("Search", "Start menu search is not working"),
    ("Pop-ups / homepage", "My browser homepage changed and I get pop-ups"),
]

# Home page doctors: (key, icon, title, what it looks at, categories examined | None = own page)
DOCTORS = [
    ("software", "🧩", "Software Doctor", "Programs that crash or will not open, Windows errors, updates, drivers",
     ["apps", "system", "update", "drivers"]),
    ("hardware", "🔧", "Hardware Doctor", "Processor, memory, graphics, disks, battery, temperatures", None),
    ("security", "🛡", "Security Doctor", "Antivirus, firewall, suspicious programs, browser hijacks", ["security", "browser"]),
    ("performance", "⚡", "Performance Doctor", "Slowness, memory, disk space, heat and power", ["performance", "storage", "power"]),
    ("network", "🌐", "Network Doctor", "Wi-Fi, Ethernet, internet, DNS, Bluetooth", ["network", "bluetooth"]),
    ("media", "🔊", "Sound & Screen", "Speakers, microphone, display, brightness, webcam", ["audio", "display", "camera"]),
    ("devices", "🖨", "Devices", "Printer, keyboard, mouse, USB drives, phones, time, search", ["printer", "input", "regional", "external"]),
    ("everyday", "🏠", "Everyday Windows", "Sign-in and PIN, desktop and File Explorer, games, OneDrive, sleep and shut-down",
     ["signin", "desktop", "gaming", "cloud", "power"]),
    ("recovery", "♻", "Recovery Centre", "Deleted files, unsaved documents, restore points", ["recovery"]),
]

VOICE_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$r = $null
try { $r = New-Object System.Speech.Recognition.SpeechRecognitionEngine } catch { throw 'No speech recogniser is installed. Add a speech language in Settings > Time & language > Speech.' }
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$r.SetInputToDefaultAudioDevice()
$r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(7)
$r.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.3)
$res = $r.Recognize([TimeSpan]::FromSeconds(20))
$text = ''; if ($res) { $text = $res.Text }
$r.Dispose()
@{ text = $text }
"""

VERIFIED_BY_TEXT = {"probe_passed": "independent test passed", "probe_failed": "independent test failed",
                    "self": "the repair's own measurement", "user_check": "you, after seeing the effect",
                    "user_yes": "you confirmed it", "user_no": "you said it was not fixed", "none": "nothing (unconfirmed)",
                    "": "not applicable"}
RISK_TEXT = {"safe": "Safe and reversible", "moderate": "Briefly interrupts the affected component",
             "disruptive": "Disruptive – read carefully"}


class ScrollFrame(ttk.Frame):
    """A vertically scrollable frame."""

    def __init__(self, parent, bg=T.BG, **kw):
        super().__init__(parent, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
        self.inner.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.inner.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

    def clear(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)


class WorkerUI:
    """Bridge between the engine (worker thread) and Tk (main thread)."""

    def __init__(self, app: "App"):
        self.app = app
        self._cancel = threading.Event()

    def status(self, message: str, progress: Optional[float] = None):
        self.app.post(lambda: self.app.on_status(message, progress))

    def _ask(self, fn: Callable[[], Any]) -> Any:
        done = threading.Event()
        box: dict[str, Any] = {}

        def run():
            try:
                box["v"] = fn()
            finally:
                done.set()
        self.app.post(run)
        while not done.wait(0.2):
            if self.app.closing:
                return None
        return box.get("v")

    def confirm(self, finding: Finding, repair: Repair, needs_admin: bool) -> bool:
        return bool(self._ask(lambda: self.app.confirm_dialog(finding, repair, needs_admin)))

    def choose(self, finding: Finding, repair: Repair, options: list[dict], multiple: bool):
        return self._ask(lambda: self.app.choice_dialog(finding, repair, options, multiple))

    def ask(self, question: str, options: list[str]):
        return self._ask(lambda: self.app.ask_dialog(question, options))

    def cancel(self):
        self._cancel.set()

    def cancelled(self) -> bool:
        return self._cancel.is_set() or self.app.closing


class App:
    def __init__(self, runner: Optional[PowerShellRunner] = None, history: Optional[History] = None,
                 settings: Optional[Settings] = None, start_monitor: bool = True):
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.geometry("1120x760")
        self.root.minsize(940, 640)
        T.apply(self.root)
        self._set_icon()
        self.closing = False
        self._queue: "queue.Queue[Callable]" = queue.Queue()
        self.settings = settings or Settings()
        self.runner = runner or PowerShellRunner()
        self.history = history or History()
        self.llm = LocalLLM(self.settings.get("llm_model")) if self.settings.get("use_local_llm") else None
        self.engine = Engine(self.runner, self.history, self.settings, llm=self.llm)
        self.worker: Optional[threading.Thread] = None
        self.worker_ui: Optional[WorkerUI] = None
        self.last_health: Optional[HealthReport] = None
        self.monitor = HealthMonitor(self.runner, int(self.settings.get("monitor_interval_minutes")),
                                     on_report=lambda rep: self.post(lambda: self.on_health(rep)))
        self.monitor.gate = lambda: mon_control.state(self.settings) == mon_control.ON
        self._known_warnings: set[str] = set()
        try:
            from ..monitor.watch import WatchStore, add_predictions
            self.watch_store = WatchStore()
            self.monitor.enrich = lambda rep: add_predictions(self.watch_store, rep)
        except Exception:   # predictions are an extra; the health page works without them
            self.watch_store = None
        from ..platform import current as current_platform
        self.win = current_platform() == "windows"   # pages built on Windows-only scripts
        self.runner_too_old = self.runner.too_old() if hasattr(self.runner, "too_old") else ""
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(100, self._pump)
        if start_monitor:
            self.root.after(800, self._offer_interrupted)
        if not self.runner.available:
            self.show_page("diagnose")
            self.on_status("This application needs Windows (PowerShell was not found).", 0)
        elif self.runner_too_old:
            self.show_page("diagnose")
            self.on_status(self.runner_too_old, 0)
            self.root.after(500, lambda: messagebox.showwarning(APP_NAME, self.runner_too_old))
        elif not self.win:
            self.on_status("Running on Linux: network, disk and sound checks are available. Health, hardware and "
                           "early-warning pages are Windows-only for now.", 0)
        elif start_monitor and mon_control.state(self.settings) != mon_control.OFF:
            self.monitor.start()
        elif start_monitor:
            threading.Thread(target=lambda: self.post(lambda r=self.monitor.snapshot(): self.on_health(r)), daemon=True).start()
        if self.llm is not None:
            threading.Thread(target=self.llm.available, daemon=True).start()

    # ---------------------------------------------------------------- infra
    def _set_icon(self):
        try:
            from ..config import resource_path
            ico = resource_path("assets", "icon.ico")
            if IS_WINDOWS and ico.exists():
                self.root.iconbitmap(default=str(ico))
            png = resource_path("assets", "icon.png")
            if png.exists():
                self._icon_img = tk.PhotoImage(file=str(png))
                self.root.iconphoto(True, self._icon_img)
        except Exception:
            pass

    def post(self, fn: Callable):
        self._queue.put(fn)

    def _pump(self):
        try:
            while True:
                fn = self._queue.get_nowait()
                try:
                    fn()
                except Exception:
                    log.exception("UI callback failed")
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(80, self._pump)

    def run(self):
        self.root.mainloop()

    def on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_NAME, "A repair is in progress. Closing now may leave it unfinished. Close anyway?"):
                return
            if self.worker_ui:
                self.worker_ui.cancel()
        self.closing = True
        self.monitor.stop()
        self.root.destroy()

    # ---------------------------------------------------------------- layout
    def _build(self):
        self.sidebar = tk.Frame(self.root, bg=T.SIDEBAR, width=210)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        brand = tk.Frame(self.sidebar, bg=T.SIDEBAR)
        brand.pack(fill="x", pady=(22, 26), padx=18)
        try:
            self._brand_img = tk.PhotoImage(file=str(resource_path("assets", "sidebar.png")))
            tk.Label(brand, image=self._brand_img, bg=T.SIDEBAR).pack(side="left")
        except tk.TclError:         # picture missing or unreadable: the name alone is enough
            pass
        tk.Label(brand, text="AI Computer\nDoctor", fg="white", bg=T.SIDEBAR, font=T.f(13, "bold"),
                 justify="left").pack(side="left", padx=(8, 0))
        self.nav_buttons: dict[str, tk.Label] = {}
        for key, label in (("home", "🏠  Home"), ("diagnose", "🩺  Diagnose a Problem"), ("health", "📊  Computer Health"),
                           ("hardware", "🔧  Hardware Doctor"), ("reports", "📄  Reports"),
                           ("history", "🕘  History & Undo"), ("settings", "⚙  Settings")):
            b = tk.Label(self.sidebar, text=label, fg="#D6DEEE", bg=T.SIDEBAR, anchor="w", padx=20, pady=11,
                         font=T.f(11), cursor="hand2")
            b.pack(fill="x")
            b.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            b.bind("<Enter>", lambda e, w=b, k=key: w.configure(bg=T.SIDEBAR_HOVER) if self.page != k else None)
            b.bind("<Leave>", lambda e, w=b, k=key: w.configure(bg=T.SIDEBAR_ACTIVE if self.page == k else T.SIDEBAR))
            self.nav_buttons[key] = b
        self.health_badge = tk.Label(self.sidebar, text="Health: checking…" if self.win else "Linux (early support)", fg="#AFC0DD", bg=T.SIDEBAR, font=T.f(9),
                                     anchor="w", justify="left", wraplength=180)
        self.health_badge.pack(side="bottom", fill="x", padx=18, pady=(0, 16))
        admin_txt = "Administrator mode" if self.runner.admin else "Standard mode"
        tk.Label(self.sidebar, text=f"{admin_txt}\nOffline · v{__version__}", fg="#7F8DA8", bg=T.SIDEBAR, font=T.f(8),
                 justify="left", anchor="w").pack(side="bottom", fill="x", padx=18, pady=(0, 8))

        self.content = ttk.Frame(self.root)
        self.content.pack(side="left", fill="both", expand=True)
        self.pages: dict[str, ttk.Frame] = {}
        self.page = ""
        self._build_home()
        self._build_diagnose()
        self._build_health()
        self._build_hardware()
        self._build_reports()
        self._build_history()
        self._build_settings()
        self.show_page("home")

    def show_page(self, key: str):
        if key == self.page:
            return
        for k, p in self.pages.items():
            p.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        self.page = key
        for k, b in self.nav_buttons.items():
            b.configure(bg=T.SIDEBAR_ACTIVE if k == key else T.SIDEBAR, fg="white" if k == key else "#D6DEEE")
        if key == "history":
            self.refresh_history()
        if key == "reports":
            self.refresh_reports()
        if key == "health" and self.last_health is None:
            self.refresh_health()
        if key == "hardware" and not self._hw_loaded:
            self.refresh_hardware()

    # ------------------------------------------------------------ diagnose
    def _build_diagnose(self):
        page = ttk.Frame(self.content, padding=(28, 22, 28, 16))
        self.pages["diagnose"] = page
        ttk.Label(page, text="What's wrong with your computer?", style="H1.TLabel").pack(anchor="w")
        ttk.Label(page, text="Describe the problem in your own words. The doctor checks your computer, finds the "
                             "cause, repairs it and confirms the fix.", style="Muted.TLabel").pack(anchor="w", pady=(4, 12))
        self.admin_banner = tk.Frame(page, bg="#FFF7E6", highlightbackground="#F5D9A8", highlightthickness=1)
        if not self.runner.admin and IS_WINDOWS:
            tk.Label(self.admin_banner, text="ⓘ  Running in standard mode. Repairs that change system settings will ask for "
                     "administrator permission (Windows UAC).", bg="#FFF7E6", fg="#8A5A00", font=T.f(9)).pack(
                side="left", padx=10, pady=6)
            ttk.Button(self.admin_banner, text="Restart as administrator", command=self.restart_admin).pack(
                side="right", padx=8, pady=4)
            self.admin_banner.pack(fill="x", pady=(0, 10))

        box = tk.Frame(page, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        box.pack(fill="x")
        self.input = tk.Text(box, height=3, wrap="word", font=T.f(12), relief="flat", bg=T.SURFACE, fg=T.TEXT,
                             padx=12, pady=10, insertbackground=T.TEXT)
        self.input.pack(fill="x", side="top")
        self._placeholder = "e.g. \"My laptop has no sound since this morning\" or \"Wi-Fi keeps disconnecting\""
        self._show_placeholder()
        self.input.bind("<FocusIn>", lambda e: self._hide_placeholder())
        self.input.bind("<FocusOut>", lambda e: self._show_placeholder())
        self.input.bind("<Control-Return>", lambda e: (self.start_diagnosis(), "break")[1])
        bar = tk.Frame(box, bg=T.SURFACE)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        self.voice_btn = ttk.Button(bar, text="🎤  Speak", command=self.voice_input)
        self.voice_btn.pack(side="left")
        ttk.Button(bar, text="Full check-up", command=lambda: self.start_diagnosis(text="")).pack(side="left", padx=6)
        self.go_btn = ttk.Button(bar, text="Diagnose and Repair", style="Accent.TButton", command=self.start_diagnosis)
        self.go_btn.pack(side="right")
        self.cancel_btn = ttk.Button(bar, text="Stop", command=self.cancel)

        chips = ttk.Frame(page)
        chips.pack(fill="x", pady=(10, 6))
        ttk.Label(chips, text="Common problems:", style="Muted.TLabel").pack(anchor="w")
        flow = ttk.Frame(chips)
        flow.pack(fill="x")
        chip_widgets = [ttk.Button(flow, text=label, style="Chip.TButton",
                                   command=lambda t=text: self._use_example(t)) for label, text in EXAMPLES]

        def reflow(event=None):
            # Lay the chips out left-to-right, wrapping to a new row when the window is too narrow.
            width = max(flow.winfo_width(), 200)
            x = y = row_h = 0
            for w in chip_widgets:
                cw, ch = w.winfo_reqwidth(), w.winfo_reqheight()
                if x and x + cw > width:
                    x, y = 0, y + row_h + 6
                    row_h = 0
                w.place(x=x, y=y)
                x += cw + 6
                row_h = max(row_h, ch)
            flow.configure(height=y + row_h + 2)

        flow.bind("<Configure>", reflow)
        flow.after_idle(reflow)

        prog = ttk.Frame(page)
        prog.pack(fill="x", pady=(8, 4))
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(prog, textvariable=self.status_var, style="Muted.TLabel").pack(anchor="w")
        self.progress = ttk.Progressbar(prog, mode="determinate", maximum=1.0)
        self.progress.pack(fill="x", pady=(4, 0))

        panes = ttk.PanedWindow(page, orient="vertical")
        panes.pack(fill="both", expand=True, pady=(8, 0))
        self.results = ScrollFrame(panes)
        panes.add(self.results, weight=4)
        logf = ttk.Frame(panes)
        ttk.Label(logf, text="Activity", style="Muted.TLabel").pack(anchor="w")
        self.activity = tk.Text(logf, height=6, wrap="word", font=T.f(9), relief="flat", bg="#EEF1F6", fg=T.MUTED,
                                padx=8, pady=6, state="disabled")
        self.activity.pack(fill="both", expand=True)
        panes.add(logf, weight=1)
        self._welcome()

    def _welcome(self):
        self.results.clear()
        card = tk.Frame(self.results.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        card.pack(fill="x", pady=6)
        tk.Label(card, text="How it works", bg=T.SURFACE, font=T.f(12, "bold"), fg=T.TEXT).pack(anchor="w", padx=16, pady=(12, 4))
        steps = ("1.  Understands your description and picks the Windows areas to inspect.",
                 "2.  Collects real evidence: services, drivers, devices, event logs, settings and connectivity tests.",
                 "3.  Ranks the most likely causes and selects proven repairs.",
                 "4.  Runs safe repairs automatically; asks before anything disruptive or administrative.",
                 "5.  Re-checks the component to confirm the fix, tries another strategy if needed, and records the result.",
                 "Everything runs on this computer. No internet connection or account is required.")
        for s in steps:
            tk.Label(card, text=s, bg=T.SURFACE, fg=T.MUTED, font=T.f(10), justify="left", anchor="w").pack(
                anchor="w", padx=16, pady=1)
        tk.Frame(card, bg=T.SURFACE, height=10).pack()

    def _show_placeholder(self):
        if not self.input.get("1.0", "end").strip():
            self.input.insert("1.0", self._placeholder)
            self.input.configure(fg="#9AA4B5")
            self._ph = True

    def _hide_placeholder(self):
        if getattr(self, "_ph", False):
            self.input.delete("1.0", "end")
            self.input.configure(fg=T.TEXT)
            self._ph = False

    def _use_example(self, text: str):
        self._hide_placeholder()
        self.input.delete("1.0", "end")
        self.input.insert("1.0", text)
        self.start_diagnosis()

    def complaint_text(self) -> str:
        if getattr(self, "_ph", False):
            return ""
        return self.input.get("1.0", "end").strip()

    def log_activity(self, msg: str):
        self.activity.configure(state="normal")
        self.activity.insert("end", f"{datetime.now():%H:%M:%S}  {msg}\n")
        self.activity.see("end")
        self.activity.configure(state="disabled")

    def on_status(self, message: str, progress: Optional[float]):
        self.status_var.set(message)
        if progress is not None:
            self.progress["value"] = progress
        self.log_activity(message)

    def start_diagnosis(self, text: Optional[str] = None, areas: Optional[list] = None):
        if self.worker and self.worker.is_alive():
            return
        if not self.runner.available:
            messagebox.showerror(APP_NAME, "PowerShell was not found. AI Computer Doctor needs Windows.")
            return
        text = self.complaint_text() if text is None else text
        self.show_page("diagnose")
        self.results.clear()
        self.activity.configure(state="normal")
        self.activity.delete("1.0", "end")
        self.activity.configure(state="disabled")
        self.progress["value"] = 0
        self.go_btn.state(["disabled"])
        self.cancel_btn.pack(side="right", padx=6)
        self.worker_ui = WorkerUI(self)
        title = (f"{text}: examining the chosen areas" if areas else
                 (f"Diagnosing: “{text}”" if text else "Full computer check-up"))
        self._section_title(title)

        def work():
            try:
                session = self.engine.diagnose_and_repair(text, self.worker_ui, areas=areas)
                self.post(lambda: self.show_results(session))
            except Exception as exc:
                log.exception("diagnosis failed")
                self.post(lambda: self.on_error(exc))
            finally:
                self.post(self._done)
        self.worker = threading.Thread(target=work, name="diagnosis", daemon=True)
        self.worker.start()

    def cancel(self):
        if self.worker_ui:
            self.worker_ui.cancel()
            self.on_status("Stopping after the current step…", None)

    def _done(self):
        self.go_btn.state(["!disabled"])
        self.cancel_btn.pack_forget()
        self.monitor.refresh_now()

    def on_error(self, exc: Exception):
        self.on_status(f"Something went wrong: {exc}. Details are in the log file.", None)
        messagebox.showerror(APP_NAME, f"The diagnosis stopped because of an unexpected error:\n\n{exc}\n\n"
                                       f"Log: {data_dir() / 'logs' / 'aicd.log'}")

    def _section_title(self, text: str):
        tk.Label(self.results.inner, text=text, bg=T.BG, fg=T.TEXT, font=T.f(12, "bold"), anchor="w",
                 wraplength=760, justify="left").pack(fill="x", pady=(4, 6))

    def show_results(self, s: DiagnosisSession):
        self.results.clear()
        overall_text = {
            "resolved": ("✔  Problem fixed and verified", T.GOOD),
            "reboot_required": ("↻  Restart your computer to finish the repair", T.GOOD),
            "unverified": ("◐  Changes made — not yet confirmed as fixed", T.WARN),
            "partial": ("◐  Partly fixed — see details", T.WARN),
            "attention": ("⚠  Needs your attention", T.WARN),
            "declined": ("ⓘ  No changes were made", T.INFO),
            "healthy": ("✔  No problems found", T.GOOD),
            "busy": ("ⓘ  Another repair is already running", T.INFO),
            "unclear": ("ⓘ  Please tell me a little more", T.INFO),
            "not_checked": ("⚠  Could not be checked", T.WARN),
        }.get(s.overall, ("Finished", T.INFO))
        banner = tk.Frame(self.results.inner, bg=overall_text[1])
        banner.pack(fill="x", pady=(2, 8))
        tk.Label(banner, text=overall_text[0], bg=overall_text[1], fg="white", font=T.f(14, "bold"), anchor="w").pack(
            fill="x", padx=16, pady=(10, 2))
        explanation = s.explanation or ""
        if s.broad_scan and s.complaint:
            explanation = ("You asked for a full check-up, so every area was checked. " + explanation).strip()
        tk.Label(banner, text=explanation, bg=overall_text[1], fg="white", font=T.f(10), anchor="w", justify="left",
                 wraplength=780).pack(fill="x", padx=16, pady=(0, 10))
        acted = [p for p in s.problems if p.outcome != "skipped"]
        other = [p for p in s.problems if p.outcome == "skipped"]
        if acted:
            self._section_title("Problems found and what was done")
            for p in acted:
                self._problem_card(p)
        if other:
            self._section_title("Other observations")
            for p in other:
                self._problem_card(p, compact=True)
        self._research_offer(s)
        self._ai_offer(s)
        failed_checks = [r for r in s.check_runs if not r.ok]
        checked = len(s.check_runs) - len(failed_checks)
        foot = f"{checked} system checks completed"
        if failed_checks:
            foot += f"; {len(failed_checks)} could not run (" + ", ".join(
                f"{r.check_id}: {('needs administrator' if r.skipped else (r.error or 'error')[:60])}" for r in failed_checks[:4]) + ")"
        tk.Label(self.results.inner, text=foot + f".  Took {max(0, (s.finished or time.time()) - s.started):.0f} s.",
                 bg=T.BG, fg=T.MUTED, font=T.f(9), anchor="w", justify="left", wraplength=780).pack(fill="x", pady=(10, 4))

    # ----------------------------------------------------------- optional local AI
    def _ai_offer(self, s: DiagnosisSession):
        if (self.engine.llm is None or not self.settings.get("use_local_llm") or not s.findings
                or s.overall in ("unclear", "busy")):
            return
        ttk.Button(self.results.inner, text="Explain with local AI (runs on this computer)",
                   command=lambda: self.start_ai_explain(s)).pack(anchor="w", pady=(8, 2))

    def start_ai_explain(self, s: DiagnosisSession):
        if self.worker and self.worker.is_alive():
            return
        self.on_status("Asking the local AI model on this computer to explain the results…", None)

        def work():
            try:
                ans = self.engine.ai_explain(s)
                self.post(lambda: self.show_ai(ans))
            except Exception as exc:
                log.exception("AI explanation failed")
                self.post(lambda: self.on_error(exc))
        self.worker = threading.Thread(target=work, name="ai-explain", daemon=True)
        self.worker.start()

    def show_ai(self, ans):
        from ..modules import REPAIRS
        self._section_title("AI explanation (local model — it can be wrong; the checks above are the evidence)")
        if ans is None or ans.dropped or not (ans.text or ans.actions):
            text = ("The local AI model is not available or gave no usable answer." if ans is None or not ans.removed else
                    "The local AI answer was not shown because it contained commands or code, which the AI is not "
                    "allowed to give.")
            tk.Label(self.results.inner, text=text, bg=T.BG, fg=T.MUTED, font=T.f(10), anchor="w", justify="left",
                     wraplength=760).pack(fill="x")
            return
        box = tk.Frame(self.results.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        box.pack(fill="x", pady=4)
        tk.Label(box, text=ans.text, bg=T.SURFACE, fg=T.TEXT, font=T.f(10), anchor="w", justify="left",
                 wraplength=740).pack(fill="x", padx=14, pady=(10, 6))
        if ans.actions:
            tk.Label(box, text="Suggested (from this app's own repairs; they run only through the normal steps, "
                               "with your yes): " + "; ".join(REPAIRS[a].title for a in ans.actions if a in REPAIRS),
                     bg=T.SURFACE, fg=T.TEXT, font=T.f(9, "bold"), anchor="w", justify="left",
                     wraplength=740).pack(fill="x", padx=14, pady=(0, 6))
        if self.settings.get("technician_mode") and (ans.removed or ans.ignored_actions):
            tk.Label(box, text=f"Guard: {ans.removed} sentence(s) with commands/code removed; ignored actions not on the "
                               f"allowed list: {', '.join(ans.ignored_actions) or 'none'}.", bg=T.SURFACE, fg=T.MUTED,
                     font=T.f(9), anchor="w", justify="left", wraplength=740).pack(fill="x", padx=14, pady=(0, 6))
        tk.Frame(box, bg=T.SURFACE, height=4).pack()

    # ----------------------------------------------------------- online research
    def _research_offer(self, s: DiagnosisSession):
        unsolved = [p for p in s.problems if p.outcome in ("failed", "partial", "manual", "unverified")
                    and not p.finding.hardware]
        nothing_found = s.overall in ("healthy", "attention") and bool(s.symptoms)
        if not (unsolved or nothing_found) or getattr(s, "_researched", False):
            return
        box = tk.Frame(self.results.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        box.pack(fill="x", pady=(10, 4))
        tk.Label(box, text=("Not solved yet. The doctor can look this up in Microsoft's official documentation and the "
                            "computer maker's support site. It asks first and shows exactly what is sent; nothing is "
                            "downloaded or run from the internet."), bg=T.SURFACE, fg=T.TEXT, font=T.f(10),
                 anchor="w", justify="left", wraplength=720).pack(fill="x", padx=14, pady=(10, 6))
        ttk.Button(box, text="Search official help online", command=lambda: self.start_research(s)).pack(
            anchor="w", padx=14, pady=(0, 10))

    def start_research(self, s: DiagnosisSession):
        if self.worker and self.worker.is_alive():
            return
        self.go_btn.state(["disabled"])
        self.worker_ui = WorkerUI(self)

        def work():
            try:
                result = self.engine.research(s, self.worker_ui)
                s._researched = result.allowed
                self.post(lambda: (self.show_results(s), self.show_research(result)))
            except Exception as exc:
                log.exception("research failed")
                self.post(lambda: self.on_error(exc))
            finally:
                self.post(self._done)
        self.worker = threading.Thread(target=work, name="research", daemon=True)
        self.worker.start()

    def show_research(self, result):
        if not result.allowed:
            return
        import webbrowser
        self._section_title("Official help found online")
        if result.error:
            tk.Label(self.results.inner, text=result.error, bg=T.BG, fg=T.WARN, font=T.f(10), anchor="w",
                     justify="left", wraplength=760).pack(fill="x")
        tk.Label(self.results.inner, text=f"Searched for: {result.query}", bg=T.BG, fg=T.MUTED, font=T.f(9),
                 anchor="w", justify="left", wraplength=760).pack(fill="x", pady=(0, 4))
        for a in result.articles[:6]:
            row = tk.Frame(self.results.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=a.title, bg=T.SURFACE, fg=T.TEXT, font=T.f(10, "bold"), anchor="w", justify="left",
                     wraplength=600).pack(side="left", fill="x", expand=True, padx=10, pady=6)
            ttk.Button(row, text="Open", command=lambda u=a.url: webbrowser.open(u)).pack(side="right", padx=8)
        for label, url in result.maker_links:
            ttk.Button(self.results.inner, text=label, command=lambda u=url: webbrowser.open(u)).pack(anchor="w", pady=2)
        if not result.articles and not result.maker_links and not result.error:
            tk.Label(self.results.inner, text="No official article matched.", bg=T.BG, fg=T.MUTED, font=T.f(10),
                     anchor="w").pack(fill="x")

    def _problem_card(self, p, compact: bool = False):
        f = p.finding
        colour = T.OUTCOME_COLOURS.get(p.outcome, T.INFO) if not compact else T.SEVERITY_COLOURS.get(f.severity, T.INFO)
        card = tk.Frame(self.results.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        card.pack(fill="x", pady=4)
        tk.Frame(card, bg=colour, width=5).pack(side="left", fill="y")
        body = tk.Frame(card, bg=T.SURFACE)
        body.pack(side="left", fill="both", expand=True, padx=14, pady=10)
        top = tk.Frame(body, bg=T.SURFACE)
        top.pack(fill="x")
        tk.Label(top, text=f.title, bg=T.SURFACE, fg=T.TEXT, font=T.f(11, "bold"), anchor="w", justify="left",
                 wraplength=600).pack(side="left", fill="x", expand=True)
        badge = OUTCOME_TEXT.get(p.outcome, p.outcome) if not compact else f.severity.capitalize()
        tk.Label(top, text=f" {badge} ", bg=colour, fg="white", font=T.f(9, "bold")).pack(side="right")
        tk.Label(body, text=f.detail, bg=T.SURFACE, fg=T.MUTED, font=T.f(10), anchor="w", justify="left",
                 wraplength=720).pack(fill="x", pady=(4, 0))
        if f.cause_note:
            tk.Label(body, text="↳ " + f.cause_note, bg=T.SURFACE, fg=T.TEXT, font=T.f(9, "italic"), anchor="w",
                     justify="left", wraplength=720).pack(fill="x", pady=(4, 0))
        elif f.explains:
            tk.Label(body, text=f"★ Root cause: this most likely explains {len(f.explains)} other problem(s) below, "
                                "so it is dealt with first.", bg=T.SURFACE, fg=T.TEXT, font=T.f(9, "bold"), anchor="w",
                     justify="left", wraplength=720).pack(fill="x", pady=(4, 0))
        if compact:
            if f.advice:
                tk.Label(body, text="Tip: " + f.advice, bg=T.SURFACE, fg=T.TEXT, font=T.f(9), anchor="w",
                         justify="left", wraplength=720).pack(fill="x", pady=(4, 0))
            return
        for a in p.attempts:
            from ..modules import REPAIRS
            r = REPAIRS.get(a.repair_id)
            mark = {"resolved": "✔", "reboot_required": "↻", "partial": "◐", "unverified": "◐", "failed": "✖", "declined": "–",
                    "skipped": "–"}.get(a.outcome, "•")
            tk.Label(body, text=f"{mark}  {r.title if r else a.repair_id}: {a.message}", bg=T.SURFACE, fg=T.TEXT,
                     font=T.f(9), anchor="w", justify="left", wraplength=720).pack(fill="x", pady=(5, 0))
            if self.settings.get("technician_mode"):
                how = VERIFIED_BY_TEXT.get(getattr(a, "verified_by", ""), "not recorded")
                tk.Label(body, text=f"     {a.repair_id} → {a.outcome}; confirmed by: {how}", bg=T.SURFACE, fg=T.MUTED,
                         font=T.f(8), anchor="w", justify="left", wraplength=720).pack(fill="x")
        if p.outcome in ("manual", "failed") and f.advice and f.advice not in (p.summary or ""):
            tk.Label(body, text="What you can do: " + f.advice, bg=T.SURFACE, fg=T.TEXT, font=T.f(9), anchor="w",
                     justify="left", wraplength=720).pack(fill="x", pady=(5, 0))
        elif p.outcome == "manual" and not p.attempts:
            tk.Label(body, text="What you can do: " + (f.advice or "See details above."), bg=T.SURFACE, fg=T.TEXT,
                     font=T.f(9), anchor="w", justify="left", wraplength=720).pack(fill="x", pady=(5, 0))
        if f.hardware:
            tk.Label(body, text="This is a hardware or physical limitation that software cannot repair.", bg=T.SURFACE,
                     fg=T.WARN, font=T.f(9, "bold"), anchor="w").pack(fill="x", pady=(5, 0))

    # ---------------------------------------------------------- dialogs
    def _dialog(self, title: str) -> tk.Toplevel:
        d = tk.Toplevel(self.root)
        d.title(title)
        d.configure(bg=T.SURFACE)
        d.transient(self.root)
        d.resizable(False, False)
        return d

    def _center(self, d: tk.Toplevel):
        d.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - d.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - d.winfo_height()) // 3
        d.geometry(f"+{max(0, x)}+{max(0, y)}")
        d.grab_set()
        d.focus_force()

    def confirm_dialog(self, finding: Finding, repair: Repair, needs_admin: bool) -> bool:
        from ..engine.explain import repair_card
        d = self._dialog("Permission needed")
        result = {"ok": False}
        pad = {"padx": 22, "anchor": "w"}
        tk.Label(d, text="The doctor wants to run this repair", bg=T.SURFACE, fg=T.MUTED, font=T.f(9)).pack(pady=(18, 0), **pad)
        tk.Label(d, text=repair.title, bg=T.SURFACE, fg=T.TEXT, font=T.f(14, "bold"), wraplength=500,
                 justify="left").pack(pady=(2, 8), **pad)
        params = {**repair.default_params, **{k: v for k, v in finding.params.items() if not k.startswith("_")}}
        card = repair_card(finding, repair, params, needs_admin)
        for label, value in card.lines():
            colour = T.BAD if (label == "Risk" and repair.risk == RISK_DISRUPTIVE) else T.TEXT
            tk.Label(d, text=label, bg=T.SURFACE, fg=T.MUTED, font=T.f(9, "bold"), wraplength=500,
                     justify="left").pack(pady=(6, 0), **pad)
            tk.Label(d, text=value, bg=T.SURFACE, fg=colour, font=T.f(10), wraplength=500,
                     justify="left").pack(**pad)
        if self.settings.get("technician_mode"):
            tk.Label(d, text=f"Repair id: {repair.id}   Finding: {finding.id}   Risk level: {repair.risk}",
                     bg=T.SURFACE, fg=T.MUTED, font=T.f(8), wraplength=500, justify="left").pack(pady=(8, 0), **pad)
        btns = tk.Frame(d, bg=T.SURFACE)
        btns.pack(fill="x", padx=22, pady=18)

        def ok():
            result["ok"] = True
            d.destroy()
        ttk.Button(btns, text="Run repair", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(btns, text="Skip", command=d.destroy).pack(side="right", padx=8)
        d.bind("<Escape>", lambda e: d.destroy())
        self._center(d)
        self.root.wait_window(d)
        return result["ok"]

    def choice_dialog(self, finding: Finding, repair: Repair, options: list[dict], multiple: bool):
        d = self._dialog("Choose")
        prompt = (repair.choice or {}).get("prompt", "Choose an option")
        tk.Label(d, text=repair.title, bg=T.SURFACE, fg=T.TEXT, font=T.f(13, "bold")).pack(anchor="w", padx=22, pady=(18, 2))
        tk.Label(d, text=prompt, bg=T.SURFACE, fg=T.MUTED, font=T.f(10), wraplength=520, justify="left").pack(
            anchor="w", padx=22, pady=(0, 10))
        result: dict[str, Any] = {"v": None}
        vars_: list[tuple[tk.Variable, Any]] = []
        single = tk.StringVar(value="")
        rows: list[tuple[tk.Widget, str]] = []
        long_list = len(options) > 8
        if long_list:
            tools = tk.Frame(d, bg=T.SURFACE)
            tools.pack(fill="x", padx=22, pady=(0, 6))
            tk.Label(tools, text="Search:", bg=T.SURFACE, fg=T.MUTED, font=T.f(10)).pack(side="left")
            query = tk.StringVar()
            ttk.Entry(tools, textvariable=query, width=30).pack(side="left", padx=6)
            tk.Label(tools, text=f"{len(options)} items", bg=T.SURFACE, fg=T.MUTED, font=T.f(9)).pack(side="left", padx=6)
        holder = ScrollFrame(d, bg=T.SURFACE) if long_list else None
        if holder is not None:
            holder.configure(height=320, width=620)
            holder.pack_propagate(False)
            holder.pack(fill="both", expand=True, padx=22)
            frame = holder.inner
        else:
            frame = tk.Frame(d, bg=T.SURFACE)
            frame.pack(fill="both", padx=22)
        for i, opt in enumerate(options):
            label = str(opt["label"])
            if multiple:
                v = tk.BooleanVar(value=False)
                w = ttk.Checkbutton(frame, text=label[:110], variable=v, style="Card.TCheckbutton")
                vars_.append((v, opt["value"]))
            else:
                w = tk.Radiobutton(frame, text=label[:110], variable=single, value=str(i), bg=T.SURFACE,
                                   activebackground=T.SURFACE, font=T.f(10), anchor="w")
            w.pack(anchor="w", pady=2)
            rows.append((w, label.lower()))
        if long_list:
            def refilter(*_):
                q = query.get().strip().lower()
                for w, text in rows:
                    w.pack_forget()
                for w, text in rows:
                    if not q or q in text:
                        w.pack(anchor="w", pady=2)
            query.trace_add("write", refilter)
        btns = tk.Frame(d, bg=T.SURFACE)
        btns.pack(fill="x", padx=22, pady=16)

        def ok():
            if multiple:
                result["v"] = [val for var, val in vars_ if var.get()]
            elif single.get() != "":
                result["v"] = options[int(single.get())]["value"]
            d.destroy()
        ttk.Button(btns, text="Continue", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(btns, text="Skip", command=d.destroy).pack(side="right", padx=8)
        if multiple and len(options) > 1:
            def select_all():
                visible = {str(w) for w, _ in rows if w.winfo_manager()}
                state = not all(var.get() for (var, _), (w, _) in zip(vars_, rows) if str(w) in visible)
                for (var, _), (w, _) in zip(vars_, rows):
                    if str(w) in visible:
                        var.set(state)
            ttk.Button(btns, text="Select all", command=select_all).pack(side="left")
        self._center(d)
        self.root.wait_window(d)
        return result["v"]

    def _offer_interrupted(self):
        """A repair that was cut off (crash, power cut) is offered for undo once the window is up."""
        def work():
            for entry in self.engine.interrupted():
                question, options = self.engine.describe_interrupted(entry)
                answer = WorkerUI(self).ask(question, options)
                note = self.engine.recover(entry, answer)
                self.post(lambda n=note: self.on_status(n, None))
        threading.Thread(target=work, daemon=True).start()

    def ask_dialog(self, question: str, options: list[str]):
        """A short question with one button per answer; returns the chosen answer (None if closed)."""
        d = self._dialog("Please check")
        tk.Label(d, text="Please check", bg=T.SURFACE, fg=T.MUTED, font=T.f(9)).pack(anchor="w", padx=22, pady=(18, 0))
        tk.Label(d, text=question, bg=T.SURFACE, fg=T.TEXT, font=T.f(13, "bold"), wraplength=460,
                 justify="left").pack(anchor="w", padx=22, pady=(2, 14))
        result: dict[str, Any] = {"v": None}
        btns = tk.Frame(d, bg=T.SURFACE)
        btns.pack(fill="x", padx=22, pady=(0, 18))

        def pick(value):
            result["v"] = value
            d.destroy()
        per_row = 3 if len(options) > 3 else len(options)
        for i, opt in enumerate(options):
            b = ttk.Button(btns, text=opt, style="Accent.TButton" if i == 0 and len(options) <= 3 else "TButton",
                           command=lambda o=opt: pick(o))
            b.grid(row=i // per_row, column=i % per_row, sticky="ew", padx=(0, 8), pady=(0, 6))
        for col in range(per_row):
            btns.columnconfigure(col, weight=1)
        self._center(d)
        self.root.wait_window(d)
        return result["v"]

    # ------------------------------------------------------------- voice
    def voice_input(self):
        if not self.runner.available or not self.win:
            messagebox.showinfo(APP_NAME, "Speaking the problem uses Windows speech recognition, so it works on Windows only.")
            return
        self.voice_btn.state(["disabled"])
        self.voice_btn.configure(text="🎤  Listening…")
        self.on_status("Listening… describe the problem, then pause.", None)

        def work():
            res = self.runner.run(VOICE_SCRIPT, timeout=40)

            def done():
                self.voice_btn.state(["!disabled"])
                self.voice_btn.configure(text="🎤  Speak")
                text = (res.data or {}).get("text") if res.ok and isinstance(res.data, dict) else ""
                if text:
                    self._hide_placeholder()
                    self.input.delete("1.0", "end")
                    self.input.insert("1.0", text)
                    self.on_status("Heard: “" + text + "”. Press Diagnose and Repair to continue.", None)
                elif res.ok:
                    self.on_status("Nothing was recognised. Try again, closer to the microphone, or type the problem.", None)
                else:
                    self.on_status("Voice input is not available: " + res.error, None)
            self.post(done)
        threading.Thread(target=work, daemon=True).start()

    def restart_admin(self):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo(APP_NAME, "Please wait until the current repair has finished.")
            return
        if relaunch_as_admin():
            self.closing = True
            self.monitor.stop()
            self.root.destroy()

    # ------------------------------------------------------------- health
    def _build_health(self):
        page = ttk.Frame(self.content, padding=(28, 22, 28, 16))
        self.pages["health"] = page
        head = ttk.Frame(page)
        head.pack(fill="x")
        ttk.Label(head, text="Computer health", style="H1.TLabel").pack(side="left")
        ttk.Button(head, text="Full check-up & repair", style="Accent.TButton",
                   command=lambda: self.start_diagnosis(text="")).pack(side="right")
        ttk.Button(head, text="Refresh", command=self.refresh_health).pack(side="right", padx=8)
        self.health_sub = ttk.Label(page, text="Collecting information…", style="Muted.TLabel")
        self.health_sub.pack(anchor="w", pady=(4, 14))
        self.health_body = ScrollFrame(page)
        self.health_body.pack(fill="both", expand=True)

    # ------------------------------------------------------------ home
    def _build_home(self):
        page = ttk.Frame(self.content, padding=(28, 22, 28, 16))
        self.pages["home"] = page
        ttk.Label(page, text="What can I help with?", style="H1.TLabel").pack(anchor="w")
        ttk.Label(page, text="Describe a problem in your own words, or let one of the doctors examine an area. "
                             "Only the checks for that area run - nothing else is scanned. Important changes are always asked first.",
                  style="Muted.TLabel", wraplength=780, justify="left").pack(anchor="w", pady=(4, 12))
        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, 14))
        ttk.Button(top, text="🩺  Describe a problem", style="Accent.TButton",
                   command=lambda: self.show_page("diagnose")).pack(side="left")
        ttk.Button(top, text="Full check-up (all areas)",
                   command=lambda: self.start_diagnosis(text="")).pack(side="left", padx=10)
        grid = ttk.Frame(page)
        grid.pack(fill="both", expand=True)
        for i, (key, icon, title, desc, areas) in enumerate(DOCTORS):
            card = tk.Frame(grid, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1, cursor="hand2")
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0, 12), pady=(0, 12))
            tk.Label(card, text=f"{icon}  {title}", bg=T.SURFACE, fg=T.TEXT, font=T.f(12, "bold"), anchor="w").pack(
                fill="x", padx=14, pady=(10, 2))
            tk.Label(card, text=desc, bg=T.SURFACE, fg=T.MUTED, font=T.f(9), anchor="w", justify="left",
                     wraplength=330).pack(fill="x", padx=14, pady=(0, 10))
            action = (lambda: self.show_page("hardware")) if areas is None else \
                (lambda t=title, a=areas: self.start_diagnosis(text=t, areas=a))
            for w in (card, *card.winfo_children()):
                w.bind("<Button-1>", lambda e, fn=action: fn())
        for c in range(2):
            grid.columnconfigure(c, weight=1)

    # ------------------------------------------------------------ reports
    def _build_reports(self):
        page = ttk.Frame(self.content, padding=(28, 22, 28, 16))
        self.pages["reports"] = page
        head = ttk.Frame(page)
        head.pack(fill="x")
        ttk.Label(head, text="Reports", style="H1.TLabel").pack(side="left")
        ttk.Button(head, text="Export medical history", command=self.export_medical).pack(side="right")
        ttk.Button(head, text="Open folder", command=self.open_reports_folder).pack(side="right", padx=8)
        ttk.Label(page, text="Saved reports (technician reports are made in History & Undo; weekly health reports "
                             "are made automatically when switched on in Settings).",
                  style="Muted.TLabel", wraplength=780, justify="left").pack(anchor="w", pady=(4, 8))
        self.rep_tree = ttk.Treeview(page, columns=("when", "kind", "format"), show="headings", height=8)
        for c, w, t in (("when", 160, "Saved"), ("kind", 470, "Report"), ("format", 90, "Format")):
            self.rep_tree.heading(c, text=t)
            self.rep_tree.column(c, width=w, anchor="w")
        self.rep_tree.pack(fill="x")
        self.rep_tree.bind("<Double-1>", lambda e: self.open_selected_report())
        ttk.Button(page, text="Open selected", command=self.open_selected_report).pack(anchor="e", pady=(6, 12))
        ttk.Label(page, text="Problems that came back", style="H2.TLabel").pack(anchor="w")
        ttk.Label(page, text="The computer's medical history: problems found in more than one session in the last "
                             "6 months. A problem that keeps returning usually has a deeper cause.",
                  style="Muted.TLabel", wraplength=780, justify="left").pack(anchor="w", pady=(2, 6))
        self.rec_tree = ttk.Treeview(page, columns=("problem", "area", "times", "last"), show="headings", height=6)
        for c, w, t in (("problem", 420, "Problem"), ("area", 140, "Area"), ("times", 80, "Times"), ("last", 140, "Last seen")):
            self.rec_tree.heading(c, text=t)
            self.rec_tree.column(c, width=w, anchor="w")
        self.rec_tree.pack(fill="x")
        self._report_paths: dict[str, str] = {}

    def refresh_reports(self):
        from ..core.report import list_reports
        self.rep_tree.delete(*self.rep_tree.get_children())
        self._report_paths.clear()
        for i, r in enumerate(list_reports()[:300]):
            iid = str(i)
            self._report_paths[iid] = str(r["path"])
            self.rep_tree.insert("", "end", iid=iid, values=(
                datetime.fromtimestamp(r["when"]).strftime("%Y-%m-%d %H:%M"), f"{r['kind']} – {r['path'].name}", r["format"]))
        self.rec_tree.delete(*self.rec_tree.get_children())
        for x in self.history.recurring(180):
            self.rec_tree.insert("", "end", values=(x["title"], self.engine.classifier.category_label(x["category"]),
                                                    x["n"], datetime.fromtimestamp(x["last"]).strftime("%Y-%m-%d")))

    def open_selected_report(self):
        sel = self.rep_tree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Select a report first.")
            return
        if hasattr(os, "startfile"):
            os.startfile(self._report_paths[sel[0]])

    def open_reports_folder(self):
        from ..config import data_dir
        folder = data_dir() / "reports"
        folder.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(folder))

    def export_medical(self):
        hide = messagebox.askyesnocancel(APP_NAME, "Hide your user name and computer name in the export?")
        if hide is None:
            return
        from ..core.report import export_medical_record
        try:
            page, raw = export_medical_record(self.history, redact_names=hide)
        except Exception as exc:
            messagebox.showwarning(APP_NAME, f"The history could not be exported: {exc}")
            return
        self.refresh_reports()
        messagebox.showinfo(APP_NAME, f"Saved:\n{page}\n{raw}")
        if hasattr(os, "startfile"):
            os.startfile(str(page))

    # ------------------------------------------------------------ hardware
    def _build_hardware(self):
        page = ttk.Frame(self.content, padding=(28, 22, 28, 16))
        self.pages["hardware"] = page
        self._hw_loaded = False
        head = ttk.Frame(page)
        head.pack(fill="x")
        ttk.Label(head, text="Hardware Doctor", style="H1.TLabel").pack(side="left")
        ttk.Button(head, text="Check again", command=self.refresh_hardware).pack(side="right")
        ttk.Button(head, text="Read crash dumps", command=self.read_crash_dumps).pack(side="right", padx=(0, 8))
        ttk.Label(page, text="What is inside this computer and what Windows reports about it. Values Windows does not "
                             "report are shown as unknown - nothing is guessed. Software cannot repair broken parts; "
                             "when a part may be faulty, the evidence and next steps are shown.",
                  style="Muted.TLabel", wraplength=760, justify="left").pack(anchor="w", pady=(4, 10))
        self.hw_tree = ttk.Treeview(page, columns=("part", "info", "status"), show="headings", height=11)
        for c, w, t in (("part", 170, "Part"), ("info", 470, "Details"), ("status", 170, "Status")):
            self.hw_tree.heading(c, text=t)
            self.hw_tree.column(c, width=w, anchor="w")
        self.hw_tree.pack(fill="x")
        self.hw_findings = tk.Text(page, height=10, wrap="word", font=T.f(9), relief="flat", bg=T.SURFACE, padx=10,
                                   pady=8, state="disabled")
        self.hw_findings.pack(fill="both", expand=True, pady=(10, 0))

    def refresh_hardware(self):
        if not self.runner.available or not self.win:
            self._set_hw_text("The Hardware Doctor works on Windows only for now.")
            return
        self._hw_loaded = True
        self._set_hw_text("Reading hardware information… (about 10–30 seconds)")
        from ..modules.hardware import hardware_overview

        def work():
            try:
                rows, findings = hardware_overview(self.runner)
            except Exception as exc:
                self.post(lambda: self._set_hw_text(f"Hardware information could not be read: {exc}"))
                return
            self.post(lambda: self._show_hardware(rows, findings))
        threading.Thread(target=work, daemon=True).start()

    def read_crash_dumps(self):
        """Read the blue-screen dump files (the Minidump folder is readable only by administrators)."""
        if not self.runner.available or not self.win:
            messagebox.showinfo(APP_NAME, "Reading blue-screen dumps works on Windows only.")
            return
        if not self.runner.admin and not messagebox.askyesno(
                APP_NAME, "Windows keeps blue-screen dump files in a folder only administrators can read.\n\n"
                          "Windows will ask for permission once. The files are only read, never changed. Continue?"):
            return
        self._set_hw_text("Reading crash dump files…")
        from ..core.crashdump import text_summary
        from ..modules.system import DUMPS_SCRIPT, crash_dump_findings, read_dumps
        from ..nlp.classifier import load_kb

        def work():
            res = self.runner.run(DUMPS_SCRIPT, timeout=120, elevate=True)
            if not res.ok:
                msg = ("Permission was not given, so the dump files were not read." if res.declined
                       else f"The dump files could not be read: {res.error}")
                self.post(lambda: self._set_hw_text(msg))
                return
            dumps = read_dumps(res.data)
            if not dumps:
                where = (res.data or {}).get("folder", "the Minidump folder")
                text = (f"No blue-screen dump files from the last 60 days were found in {where}. Either there were no "
                        "blue screens, or Windows is set not to save small memory dumps.")
            else:
                text = text_summary(dumps, load_kb().get("bugchecks", {}))
                for f in crash_dump_findings(dumps):
                    if f.advice:
                        text += f"\n\nWhat to do: {f.advice}"
            self.post(lambda: self._set_hw_text(text))
        threading.Thread(target=work, daemon=True).start()

    def _show_hardware(self, rows, findings):
        self.hw_tree.delete(*self.hw_tree.get_children())
        for r in rows:
            self.hw_tree.insert("", "end", values=(r["part"], r["info"], r["status"]))
        if not findings:
            self._set_hw_text("No hardware problems are reported by Windows. (This does not prove every part is perfect: "
                              "many faults only show up as crashes or noises. If something seems wrong, describe it on "
                              "the Diagnose page.)")
            return
        lines = []
        for f in findings:
            kind = "Hardware - inspection recommended" if f.hardware else "Driver or setting - can often be repaired"
            lines += [f"• {f.title}", f"   {kind}. {f.detail}"]
            if f.advice:
                lines.append(f"   What to do: {f.advice}")
            lines.append("")
        self._set_hw_text("\n".join(lines))

    def _set_hw_text(self, text):
        self.hw_findings.configure(state="normal")
        self.hw_findings.delete("1.0", "end")
        self.hw_findings.insert("1.0", text)
        self.hw_findings.configure(state="disabled")

    def refresh_health(self):
        if not self.runner.available or not self.win:
            self.health_sub.configure(text="The health overview works on Windows only for now. On this computer, "
                                           "use Diagnose a Problem or the full check-up.")
            return
        self.health_sub.configure(text="Refreshing…")
        threading.Thread(target=lambda: self.post(lambda r=self.monitor.snapshot(): self.on_health(r)), daemon=True).start()

    def on_health(self, rep: HealthReport):
        self.last_health = rep
        if not rep.ok:
            self.health_badge.configure(text="Health: unavailable")
            self.health_sub.configure(text=f"Could not read system health: {rep.error}")
            return
        crit = [w for w in rep.warnings if w[0] == "critical"]
        warn = [w for w in rep.warnings if w[0] == "warning"]
        self.health_badge.configure(
            text=f"Health score {rep.score}/100\n" + (f"{len(crit)} critical, {len(warn)} warning(s)" if rep.warnings else "No warnings"),
            fg="#FCA5A5" if crit else ("#FCD34D" if warn else "#86EFAC"))
        new = [w for w in rep.warnings if w[0] == "critical" and w[2] not in self._known_warnings]
        self._known_warnings |= {w[2] for w in rep.warnings}
        if new and self.page != "health" and not (self.worker and self.worker.is_alive()):
            self.log_activity("Health warning: " + new[0][2])
            self.status_var.set("⚠ Health warning: " + new[0][2] + " (see Health)")
        self._render_health(rep)

    def _tile(self, parent, title: str, value: str, sub: str, colour: str, col: int):
        t = tk.Frame(parent, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        t.grid(row=0, column=col, sticky="nsew", padx=5)
        tk.Label(t, text=title, bg=T.SURFACE, fg=T.MUTED, font=T.f(9)).pack(anchor="w", padx=14, pady=(10, 0))
        size = 20 if len(value) <= 6 else 15
        tk.Label(t, text=value, bg=T.SURFACE, fg=colour, font=T.f(size, "bold")).pack(anchor="w", padx=14)
        sub_lbl = tk.Label(t, text=sub, bg=T.SURFACE, fg=T.MUTED, font=T.f(9), wraplength=140, justify="left")
        sub_lbl.pack(anchor="w", padx=14, pady=(0, 10))
        t.bind("<Configure>", lambda e, l=sub_lbl: l.configure(wraplength=max(80, e.width - 30)))

    def _render_health(self, rep: HealthReport):
        d = rep.data
        self.health_sub.configure(text=f"{d.get('maker', '')} {d.get('computer', '')} · {d.get('os', '')} "
                                       f"(build {d.get('build', '')}) · updated {datetime.fromtimestamp(rep.timestamp):%H:%M}")
        body = self.health_body
        body.clear()
        tiles = tk.Frame(body.inner, bg=T.BG)
        tiles.pack(fill="x", pady=(0, 12))
        for i in range(5):
            tiles.grid_columnconfigure(i, weight=1, uniform="t")
        score = rep.score
        self._tile(tiles, "Health score", f"{score}", "out of 100", T.GOOD if score >= 80 else (T.WARN if score >= 50 else T.BAD), 0)
        cpu = float(d.get("cpu") or 0)
        self._tile(tiles, "Processor", f"{cpu:.0f}%", "current load", T.BAD if cpu >= 90 else T.TEXT, 1)
        tot, free = float(d.get("mem_total") or 0), float(d.get("mem_free") or 0)
        used = 100 * (tot - free) / tot if tot else 0
        self._tile(tiles, "Memory", f"{used:.0f}%", f"of {tot / 1024 ** 3:.1f} GB in use", T.BAD if used >= 90 else T.TEXT, 2)
        defender = d.get("defender") or {}
        sec_ok = bool(defender.get("realtime"))
        self._tile(tiles, "Security", "Protected" if sec_ok else ("Check" if defender else "Unknown"),
                   "Real-time scan " + ("on" if sec_ok else "off/unknown"), T.GOOD if sec_ok else T.WARN, 3)
        up = float(d.get("uptime_h") or 0)
        self._tile(tiles, "Since restart", f"{up / 24:.1f} d" if up >= 24 else f"{up:.0f} h",
                   f"{int(d.get('crashes_24h') or 0)} app crash(es) today", T.TEXT, 4)

        disks = tk.Frame(body.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        disks.pack(fill="x", pady=6, padx=5)
        tk.Label(disks, text="Storage", bg=T.SURFACE, fg=T.TEXT, font=T.f(11, "bold")).pack(anchor="w", padx=14, pady=(10, 4))
        for disk in (d.get("disks") or []) if isinstance(d.get("disks"), list) else [d.get("disks")]:
            if not disk:
                continue
            size, fr = float(disk.get("size") or 0), float(disk.get("free") or 0)
            pct = (size - fr) / size if size else 0
            row = tk.Frame(disks, bg=T.SURFACE)
            row.pack(fill="x", padx=14, pady=3)
            tk.Label(row, text=disk.get("letter", "?"), bg=T.SURFACE, fg=T.TEXT, font=T.f(10, "bold"), width=4,
                     anchor="w").pack(side="left")
            bar = tk.Canvas(row, height=12, bg="#E6EAF1", highlightthickness=0)
            bar.pack(side="left", fill="x", expand=True, padx=8)
            colour = T.BAD if pct > 0.93 else (T.WARN if pct > 0.85 else T.ACCENT)
            bar.bind("<Configure>", lambda e, c=bar, p=pct, col=colour: (c.delete("all"),
                                                                       c.create_rectangle(0, 0, e.width * p, 12, fill=col, width=0)))
            tk.Label(row, text=f"{fr / 1024 ** 3:.0f} GB free of {size / 1024 ** 3:.0f} GB", bg=T.SURFACE, fg=T.MUTED,
                     font=T.f(9), width=22, anchor="e").pack(side="right")
        tk.Frame(disks, bg=T.SURFACE, height=8).pack()

        warn = tk.Frame(body.inner, bg=T.SURFACE, highlightbackground=T.BORDER, highlightthickness=1)
        warn.pack(fill="x", pady=6, padx=5)
        tk.Label(warn, text="Warnings", bg=T.SURFACE, fg=T.TEXT, font=T.f(11, "bold")).pack(anchor="w", padx=14, pady=(10, 4))
        if not rep.warnings:
            tk.Label(warn, text="✔  Everything monitored looks healthy.", bg=T.SURFACE, fg=T.GOOD, font=T.f(10)).pack(
                anchor="w", padx=14, pady=(0, 12))
        area_text = {"performance": "My PC is slow", "storage": "My storage is full", "apps": "My applications keep crashing",
                     "system": "Windows is crashing", "drivers": "I have driver problems", "security": "Check my antivirus protection"}
        for lvl, area, msg in rep.warnings:
            row = tk.Frame(warn, bg=T.SURFACE)
            row.pack(fill="x", padx=14, pady=3)
            tk.Label(row, text="●", bg=T.SURFACE, fg=T.SEVERITY_COLOURS.get(lvl, T.INFO), font=T.f(11)).pack(side="left")
            tk.Label(row, text=msg, bg=T.SURFACE, fg=T.TEXT, font=T.f(10), anchor="w", justify="left",
                     wraplength=640).pack(side="left", padx=6, fill="x", expand=True)
            ttk.Button(row, text="Fix", command=lambda t=area_text.get(area, ""): self._fix_from_health(t)).pack(side="right")
        tk.Frame(warn, bg=T.SURFACE, height=8).pack()
        tk.Label(body.inner, text="Background monitoring: " + mon_control.describe(self.settings)
                 + " Change it in Settings.",
                 bg=T.BG, fg=T.MUTED, font=T.f(9)).pack(anchor="w", padx=5, pady=8)

    def _fix_from_health(self, text: str):
        self._hide_placeholder()
        self.input.delete("1.0", "end")
        self.input.insert("1.0", text)
        self.start_diagnosis(text=text)

    # ------------------------------------------------------------ history
    def _build_history(self):
        page = ttk.Frame(self.content, padding=(28, 22, 28, 16))
        self.pages["history"] = page
        head = ttk.Frame(page)
        head.pack(fill="x")
        ttk.Label(head, text="Repair history", style="H1.TLabel").pack(side="left")
        ttk.Button(head, text="Clear history", command=self.clear_history).pack(side="right")
        ttk.Label(page, text="Every diagnosis, repair and verification result is recorded on this computer.",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 6))
        tools = ttk.Frame(page)
        tools.pack(fill="x", pady=(0, 6))
        ttk.Label(tools, text="Search:").pack(side="left")
        self.hist_search = tk.StringVar()
        ent = ttk.Entry(tools, textvariable=self.hist_search, width=34)
        ent.pack(side="left", padx=(6, 12))
        ent.bind("<Return>", lambda e: self.refresh_history())
        ttk.Button(tools, text="Find", command=self.refresh_history).pack(side="left")
        ttk.Button(tools, text="Undo this whole session", command=self.undo_session_selected).pack(side="right")
        ttk.Button(tools, text="Report for a technician", command=self.save_report_selected).pack(side="right", padx=(0, 8))
        cols = ("when", "problem", "result")
        self.hist_tree = ttk.Treeview(page, columns=cols, show="headings", height=6)
        for c, w, t in (("when", 150, "When"), ("problem", 520, "Problem"), ("result", 160, "Result")):
            self.hist_tree.heading(c, text=t)
            self.hist_tree.column(c, width=w, anchor="w")
        self.hist_tree.pack(fill="x")
        self.hist_tree.bind("<<TreeviewSelect>>", lambda e: self._show_history_detail())
        self.hist_detail = tk.Text(page, height=7, wrap="word", font=T.f(9), relief="flat", bg=T.SURFACE, padx=10,
                                   pady=8, state="disabled")
        self.hist_detail.pack(fill="both", expand=True, pady=(8, 10))
        ttk.Label(page, text="Undo changes", style="H2.TLabel").pack(anchor="w")
        ttk.Label(page, text="Settings changed by reversible repairs are backed up first and can be restored here.",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 6))
        undo = ttk.Frame(page)
        undo.pack(fill="x")
        self.backup_tree = ttk.Treeview(undo, columns=("when", "repair", "state"), show="headings", height=4)
        for c, w, t in (("when", 150, "When"), ("repair", 440, "Change"), ("state", 110, "State")):
            self.backup_tree.heading(c, text=t)
            self.backup_tree.column(c, width=w, anchor="w")
        ttk.Button(undo, text="Undo selected", command=self.undo_selected).pack(side="right", padx=(10, 0), anchor="n")
        self.backup_tree.pack(side="left", fill="x", expand=True)
        snap = ttk.Frame(page)
        snap.pack(fill="x", pady=(8, 0))
        self.snap_label = ttk.Label(snap, text="", style="Muted.TLabel", wraplength=640, justify="left")
        self.snap_label.pack(side="left", fill="x", expand=True)
        ttk.Button(snap, text="Open Windows System Restore", command=self.open_system_restore).pack(side="right")
        self._hist_sessions: dict[str, dict] = {}

    def refresh_history(self):
        from ..modules import REPAIRS
        self.hist_tree.delete(*self.hist_tree.get_children())
        self._hist_sessions.clear()
        for s in self.history.search_sessions(self.hist_search.get() if hasattr(self, "hist_search") else "", 200):
            iid = str(s["id"])
            self._hist_sessions[iid] = s
            when = datetime.fromtimestamp(s["started"]).strftime("%Y-%m-%d %H:%M") if s["started"] else ""
            label = {"resolved": "Fixed", "reboot_required": "Restart to finish", "partial": "Partly fixed",
                     "unverified": "Not yet confirmed",
                     "attention": "Needs attention", "declined": "No changes", "healthy": "Healthy", "not_checked": "Not checked"}.get(s.get("overall") or "", s.get("overall") or "—")
            self.hist_tree.insert("", "end", iid=iid, values=(when, s["complaint"] or "Full check-up", label))
        self.backup_tree.delete(*self.backup_tree.get_children())
        for b in self.history.list_backups(100):
            r = REPAIRS.get(b["repair_id"])
            if not r or not r.rollback_script:
                continue
            when = datetime.fromtimestamp(b["ts"]).strftime("%Y-%m-%d %H:%M")
            self.backup_tree.insert("", "end", iid=str(b["id"]),
                                    values=(when, r.title, "Undone" if b["restored"] else "Active"))
        snaps = self.history.list_snapshots(3)
        self.snap_label.configure(text=(
            "Restore points saved before big repairs: " + "; ".join(
                f"{datetime.fromtimestamp(x['ts']).strftime('%Y-%m-%d %H:%M')} – {x['note']}" for x in snaps))
            if snaps else "Before big repairs a Windows restore point is saved, so the whole system can be put back if needed.")

    def _show_history_detail(self):
        sel = self.hist_tree.selection()
        if not sel:
            return
        s = self._hist_sessions.get(sel[0])
        if not s:
            return
        from ..modules import REPAIRS
        lines = [f"Problem: {s['complaint'] or 'Full check-up'}", f"Summary: {s.get('summary') or ''}", ""]
        for p in s["problems"]:
            lines.append(f"• {p['title']} → {OUTCOME_TEXT.get(p['outcome'], p['outcome'])}")
            for a in s["attempts"]:
                if a["finding_id"] == p["finding_id"] and (a.get("finding_key") in (None, p["finding_key"])):
                    r = REPAIRS.get(a["repair_id"])
                    lines.append(f"     – {r.title if r else a['repair_id']}: {OUTCOME_TEXT.get(a['outcome'], a['outcome'])}. {a['message']}")
        self.hist_detail.configure(state="normal")
        self.hist_detail.delete("1.0", "end")
        self.hist_detail.insert("1.0", "\n".join(lines))
        self.hist_detail.configure(state="disabled")

    def undo_selected(self):
        sel = self.backup_tree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Select a change to undo first.")
            return
        if not messagebox.askyesno(APP_NAME, "Restore the settings from before this repair?"):
            return

        def work():
            ok, msg = self.engine.undo(int(sel[0]))
            self.post(lambda: (messagebox.showinfo(APP_NAME, msg) if ok else messagebox.showwarning(APP_NAME, msg),
                               self.refresh_history()))
        threading.Thread(target=work, daemon=True).start()

    def _selected_session(self) -> Optional[int]:
        sel = self.hist_tree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Select a session in the list first.")
            return None
        return int(sel[0])

    def save_report_selected(self):
        sid = self._selected_session()
        if sid is None:
            return
        hide = messagebox.askyesnocancel(APP_NAME, "Hide your user name and computer name in the report?\n\n"
                                                   "Yes = hide them (recommended if you will send it to someone).")
        if hide is None:
            return
        from ..core.report import save_technician_report
        try:
            health = self.monitor.last.data if self.monitor.last and self.monitor.last.ok else None
            path = save_technician_report(self.history, sid, health, redact_names=hide)
        except Exception as exc:     # disk full, no permission...
            messagebox.showwarning(APP_NAME, f"The report could not be saved: {exc}")
            return
        if messagebox.askyesno(APP_NAME, f"Report saved:\n{path}\n\nAlso save it as a PDF file?"):
            from ..core.report import export_pdf
            pdf, why = export_pdf(path)
            if pdf:
                path = pdf
            else:
                messagebox.showwarning(APP_NAME, why)
        if hasattr(os, "startfile"):
            os.startfile(str(path))

    def undo_session_selected(self):
        sid = self._selected_session()
        if sid is None:
            return
        active = [b for b in self.history.list_backups(1000) if b.get("session_id") == sid and not b.get("restored")]
        if not active:
            messagebox.showinfo(APP_NAME, "This session has no changes left that can be undone here. "
                                          "For older or bigger changes use Windows System Restore.")
            return
        if not messagebox.askyesno(APP_NAME, f"Put back the settings from before this session? ({len(active)} change(s))"):
            return

        def work():
            done, msgs = self.engine.undo_session(sid)
            text = f"{done} of {len(active)} change(s) undone.\n\n" + "\n".join(msgs)
            self.post(lambda: (messagebox.showinfo(APP_NAME, text), self.refresh_history()))
        threading.Thread(target=work, daemon=True).start()

    def open_system_restore(self):
        import subprocess
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "rstrui.exe")
        try:
            subprocess.Popen([exe])          # Windows' own wizard; it asks for permission and confirmation itself
        except OSError as exc:
            messagebox.showwarning(APP_NAME, f"System Restore could not be opened: {exc}")

    def clear_history(self):
        if not messagebox.askyesno(APP_NAME, "Delete the repair history (sessions, problems and results)?"):
            return
        everything = messagebox.askyesno(APP_NAME, "Also delete the undo backups and restore-point notes?\n\n"
                                                   "No = keep them, so recent changes can still be undone (recommended).")
        self.history.clear(everything=everything)
        self.refresh_history()

    # ----------------------------------------------------------- background monitoring
    def _apply_monitoring(self):
        """Start or stop the in-window monitor to match the person's choice."""
        if mon_control.state(self.settings) != mon_control.OFF and self.runner.available and self.win:
            self.monitor.interval = int(self.settings.get("monitor_interval_minutes")) * 60
            self.monitor.start()
        else:
            self.monitor.stop()
        if getattr(self, "mon_status", None) is not None:
            self.mon_status.config(text=mon_control.describe(self.settings))
            self._monitoring_buttons()

    def _build_monitoring(self, page):
        ttk.Label(page, text="Background monitoring", style="H2.TLabel").pack(anchor="w", pady=(4, 4))
        self.mon_status = ttk.Label(page, text=mon_control.describe(self.settings), wraplength=760, justify="left")
        self.mon_status.pack(anchor="w")
        self.mon_buttons = ttk.Frame(page)
        self.mon_buttons.pack(anchor="w", pady=6)
        self._monitoring_buttons()
        ttk.Label(page, text="What is checked in each round:", style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(page, text="\n".join("•  " + w for w in mon_control.WHAT_IS_MONITORED), style="Muted.TLabel",
                  wraplength=760, justify="left").pack(anchor="w", padx=12)
        ttk.Label(page, text=mon_control.MONITORING_PRIVACY, style="Muted.TLabel", wraplength=760,
                  justify="left").pack(anchor="w", pady=(4, 0))

    def _monitoring_buttons(self):
        for w in self.mon_buttons.winfo_children():
            w.destroy()
        st = mon_control.state(self.settings)

        def act(fn, *args):
            fn(self.settings, *args)
            if fn is mon_control.turn_off and self.runner.available and self.win:
                from ..monitor.watch import set_start_with_windows
                threading.Thread(target=lambda: set_start_with_windows(self.runner, False), daemon=True).start()
            self._apply_monitoring()
            self.on_status("Background monitoring: " + mon_control.describe(self.settings), None)
        if st == mon_control.OFF:
            ttk.Button(self.mon_buttons, text="Turn monitoring on", style="Accent.TButton",
                       command=lambda: act(mon_control.turn_on)).pack(side="left")
            return
        if st == mon_control.ON:
            ttk.Button(self.mon_buttons, text="Pause 1 hour", command=lambda: act(mon_control.pause, 1)).pack(side="left")
            ttk.Button(self.mon_buttons, text="Pause 24 hours", command=lambda: act(mon_control.pause, 24)).pack(side="left", padx=6)
            ttk.Button(self.mon_buttons, text="Pause until I resume", command=lambda: act(mon_control.pause, None)).pack(side="left")
        else:
            ttk.Button(self.mon_buttons, text="Resume", style="Accent.TButton",
                       command=lambda: act(mon_control.resume)).pack(side="left")
        ttk.Button(self.mon_buttons, text="Turn monitoring off", command=lambda: act(mon_control.turn_off)).pack(side="left", padx=6)

    # ----------------------------------------------------------- early warnings
    def _build_early_warnings(self, page):
        from ..monitor.watch import set_start_with_windows
        ttk.Label(page, text="Early warnings", style="H2.TLabel").pack(anchor="w", pady=(16, 4))
        flags = {}
        texts = [("notifications", "Warn me with a Windows notification when a new problem appears (at most once a day each)"),
                 ("start_with_windows", "Keep monitoring after the window is closed (starts quietly when I sign in; "
                                        "turns monitoring on)"),
                 ("weekly_report", "Save a health report page every week"),
                 ("weekly_cleanup", "Delete old temporary files every week (personal files are never touched)")]

        def toggle(key):
            value = bool(flags[key].get())
            self.settings.set(key, value)
            if key == "start_with_windows" and value and mon_control.state(self.settings) == mon_control.OFF:
                mon_control.turn_on(self.settings)
                self.settings.set("start_with_windows", True)
                self._apply_monitoring()
            if key == "start_with_windows" and self.runner.available and self.win:
                def work():
                    ok = set_start_with_windows(self.runner, value)
                    if ok and value:
                        import subprocess
                        from ..monitor.watch import background_command
                        try:
                            subprocess.Popen(background_command(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        except OSError:
                            pass
                    self.post(lambda: self.on_status(
                        ("Background watching is on." if value else "Background watching is off.") if ok
                        else "Could not change the sign-in setting.", None))
                threading.Thread(target=work, daemon=True).start()
        for key, text in texts:
            flags[key] = tk.BooleanVar(value=bool(self.settings.get(key)))
            ttk.Checkbutton(page, text=text, variable=flags[key], command=lambda k=key: toggle(k)).pack(anchor="w", pady=3)

        def open_reports():
            from ..config import data_dir
            folder = data_dir() / "reports"
            folder.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(folder))
        ttk.Button(page, text="Open weekly reports", command=open_reports).pack(anchor="w", pady=(6, 0))

        ttk.Label(page, text="Technician details", style="H2.TLabel").pack(anchor="w", pady=(16, 4))
        tech = tk.BooleanVar(value=bool(self.settings.get("technician_mode")))
        ttk.Checkbutton(page, text="Show technical details: repair and finding ids, and how each result was verified",
                        variable=tech, command=lambda: self.settings.set("technician_mode", bool(tech.get()))
                        ).pack(anchor="w", pady=3)

        ttk.Label(page, text="Test repairs safely", style="H2.TLabel").pack(anchor="w", pady=(16, 4))
        ttk.Label(page, text="Runs the real repairs inside Windows Sandbox, a throw-away copy of Windows that is deleted "
                             "when it closes. Your own Windows is never changed. Needs Windows Pro or Enterprise with "
                             "the Windows Sandbox feature turned on.", style="Muted.TLabel", wraplength=760,
                  justify="left").pack(anchor="w")
        ttk.Button(page, text="Start the sandbox test", command=self.start_sandbox_test).pack(anchor="w", pady=(6, 0))

        from .. import install as inst
        from ..config import portable_root
        ttk.Label(page, text="USB Recovery Doctor", style="H2.TLabel").pack(anchor="w", pady=(16, 4))
        ttk.Label(page, text=self._recovery_status(), style="Muted.TLabel", wraplength=760, justify="left").pack(anchor="w")
        ttk.Button(page, text="Prepare the recovery stick files (ISO)", command=self.prepare_recovery).pack(anchor="w", pady=(6, 0))

        ttk.Label(page, text="Install and update", style="H2.TLabel").pack(anchor="w", pady=(16, 4))
        if inst.is_installed_copy():
            where = f"Installed for this user in {inst.install_dir()}. Remove it from Windows Settings > Apps."
        elif portable_root():
            where = "Running in portable mode: history and reports are kept in the 'data' folder next to the program."
        elif inst.program_folder():
            where = "Running from a folder. Install copies it to your user folder and adds a Start menu entry (no admin needed)."
        else:
            where = "Running from source code. Install and update work with the built program."
        ttk.Label(page, text=where, style="Muted.TLabel", wraplength=760, justify="left").pack(anchor="w")
        row = ttk.Frame(page)
        row.pack(anchor="w", pady=(6, 0))
        if inst.program_folder() and not inst.is_installed_copy():
            ttk.Button(row, text="Install on this computer", command=self.install_here).pack(side="left", padx=(0, 8))
        ttk.Button(row, text="Update from USB stick", command=self.update_from_usb).pack(side="left")

    def _recovery_paths(self):
        from .. import install as inst
        here = inst.program_folder()
        script = (here / "recovery" / "make_recovery_usb.ps1") if here else None
        if script is None or not script.exists():
            src = Path(__file__).resolve().parents[2] / "tools" / "make_recovery_usb.ps1"
            script = src if src.exists() else None
        adk = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / \
            "Assessment and Deployment Kit" / "Windows Preinstallation Environment" / "copype.cmd"
        return here, script, adk.exists()

    def _recovery_status(self) -> str:
        here, script, adk = self._recovery_paths()
        parts = ["For a computer whose Windows no longer starts: a USB stick that starts the computer and examines, "
                 "repairs and rescues files from outside Windows."]
        if not self.win:
            return parts[0] + " It is made on a Windows PC."
        if not (here and (here / "AIComputerDoctorPE.exe").exists()):
            parts.append("Needs the built program (build_exe.bat).")
        parts.append("Microsoft's free Windows ADK and Windows PE add-on are " + ("installed." if adk else
                     "not installed yet (needed to make the stick)."))
        parts.append("This button makes an ISO file only; writing a USB stick is a separate step "
                     "(build_recovery_usb.bat E:) that erases that stick.")
        return " ".join(parts)

    def prepare_recovery(self):
        here, script, adk = self._recovery_paths()
        if not self.win:
            messagebox.showinfo(APP_NAME, "The recovery stick is made on a Windows PC.")
            return
        if not (here and (here / "AIComputerDoctorPE.exe").exists()) or script is None:
            messagebox.showinfo(APP_NAME, "The recovery files are made from the built program. Build it first with build_exe.bat.")
            return
        if not adk:
            messagebox.showinfo(APP_NAME, "Install Microsoft's free Windows ADK (Deployment Tools) and its Windows PE add-on "
                                          "first:\nhttps://learn.microsoft.com/windows-hardware/get-started/adk-install")
            return
        if not messagebox.askyesno(APP_NAME, "Make the recovery ISO file now? Windows asks for administrator permission; "
                                             "it takes 5-15 minutes. No USB stick or disk is changed."):
            return
        try:
            subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                              "-Build", str(here)])
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"The builder could not be started: {exc}")

    def install_here(self):
        from .. import install as inst
        if not messagebox.askyesno(APP_NAME, f"Copy {APP_NAME} to {inst.install_dir()} and add it to the Start menu "
                                             "and desktop?"):
            return
        ok, msg = inst.install(self.engine.runner)
        (messagebox.showinfo if ok else messagebox.showerror)(APP_NAME, msg)

    def update_from_usb(self):
        from .. import install as inst
        builds = inst.find_usb_builds()
        if not builds:
            messagebox.showinfo(APP_NAME, "No USB stick with a newer program was found.\n\nPut the built program in a "
                                          "folder named AIComputerDoctor on the stick (with its version.txt), plug it "
                                          "in and try again.")
            return
        folder, ver = max(builds, key=lambda b: inst.parse_version(b[1]))
        if inst.parse_version(ver) <= inst.parse_version(__version__):
            messagebox.showinfo(APP_NAME, f"The USB stick has version {ver}; this program is already {__version__}.")
            return
        if not inst.program_folder():
            messagebox.showinfo(APP_NAME, "Updating works with the built program, not when running from source code.")
            return
        if not messagebox.askyesno(APP_NAME, f"Update from {__version__} to {ver} (from {folder})?\n\nThe program "
                                             "closes, updates and starts again. Your history is kept."):
            return
        ok, msg = inst.update_from(folder)
        (messagebox.showinfo if ok else messagebox.showerror)(APP_NAME, msg)
        if ok:
            self.root.destroy()

    def start_sandbox_test(self):
        if not self.win:
            messagebox.showinfo(APP_NAME, "Windows Sandbox exists only on Windows.")
            return
        from ..config import data_dir
        from ..sandbox import find_build, make_wsb
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsSandbox.exe")
        if not os.path.exists(exe):
            messagebox.showinfo(APP_NAME, "Windows Sandbox is not turned on.\n\nTo turn it on (needs Windows Pro or "
                                          "Enterprise and administrator rights): Start > 'Turn Windows features on or off' "
                                          "> tick 'Windows Sandbox' > OK > restart.")
            return
        build = find_build()
        if not build:
            messagebox.showinfo(APP_NAME, "The sandbox test runs the built program. Build it first with build_exe.bat.")
            return
        results = data_dir() / "sandbox-results"
        wsb = make_wsb(build, results, data_dir() / "repair-selftest.wsb")
        if hasattr(os, "startfile"):
            os.startfile(str(wsb))
        messagebox.showinfo(APP_NAME, f"Windows Sandbox is starting. The test runs by itself (a few minutes); "
                                      f"close the sandbox when 'console.txt' appears in:\n{results}")

    # ----------------------------------------------------------- settings
    def _build_settings(self):
        outer = ScrollFrame(self.content)
        self.pages["settings"] = outer
        page = ttk.Frame(outer.inner, padding=(28, 22, 28, 16))
        page.pack(fill="both", expand=True)
        ttk.Label(page, text="Settings", style="H1.TLabel").pack(anchor="w", pady=(0, 14))
        self.var_auto = tk.BooleanVar(value=self.settings.get("auto_repair_safe"))
        self.var_llm = tk.BooleanVar(value=self.settings.get("use_local_llm"))
        self.var_interval = tk.StringVar(value=str(self.settings.get("monitor_interval_minutes")))

        def save(*_):
            self.settings.set("auto_repair_safe", bool(self.var_auto.get()))
            self.settings.set("use_local_llm", bool(self.var_llm.get()))
            try:
                self.settings.set("monitor_interval_minutes", max(5, min(240, int(self.var_interval.get()))))
            except ValueError:
                pass
            self._apply_monitoring()
            self.engine.llm = (self.llm or LocalLLM(self.settings.get("llm_model"))) if self.var_llm.get() else None
        self._build_monitoring(page)
        row = ttk.Frame(page)
        row.pack(anchor="w", pady=4, padx=24)
        ttk.Label(row, text="Check every").pack(side="left")
        sp = ttk.Spinbox(row, from_=5, to=240, width=5, textvariable=self.var_interval, command=save)
        sp.pack(side="left", padx=6)
        sp.bind("<FocusOut>", save)
        ttk.Label(row, text="minutes").pack(side="left")
        ttk.Checkbutton(page, text="Run safe, reversible repairs automatically (no confirmation)", variable=self.var_auto,
                        command=save).pack(anchor="w", pady=4)
        ttk.Checkbutton(page, text="Use a local AI model if one is installed (Ollama, runs offline on this computer). "
                                   "It only explains results and suggests the app's own repairs; it never writes or runs "
                                   "repair commands.",
                        variable=self.var_llm, command=save).pack(anchor="w", pady=4)
        self.llm_status = ttk.Label(page, text="", style="Muted.TLabel")
        self.llm_status.pack(anchor="w", padx=24)
        self._build_early_warnings(page)
        threading.Thread(target=self._detect_llm, daemon=True).start()

        ttk.Separator(page).pack(fill="x", pady=16)
        ttk.Label(page, text="Permissions", style="H2.TLabel").pack(anchor="w")
        ttk.Label(page, text=("Running as administrator: repairs do not need extra permission prompts." if self.runner.admin else
                              "Running in standard mode: Windows asks for permission (UAC) before system repairs."),
                  style="Muted.TLabel").pack(anchor="w", pady=4)
        if not self.runner.admin and IS_WINDOWS:
            ttk.Button(page, text="Restart as administrator", command=self.restart_admin).pack(anchor="w", pady=4)
        ttk.Separator(page).pack(fill="x", pady=16)
        ttk.Label(page, text="Data", style="H2.TLabel").pack(anchor="w")
        ttk.Label(page, text=f"History, backups, settings and logs are stored only on this computer:\n{data_dir()}",
                  style="Muted.TLabel").pack(anchor="w", pady=4)
        ttk.Button(page, text="Open data folder", command=self.open_data_folder).pack(anchor="w", pady=4)
        ttk.Separator(page).pack(fill="x", pady=16)
        ttk.Label(page, text=f"{APP_NAME} {__version__} — free, offline-first Windows diagnosis and repair. "
                             "No accounts, no paid services, no data leaves this computer.",
                  style="Muted.TLabel", wraplength=760).pack(anchor="w")

    def _detect_llm(self):
        llm = self.llm or LocalLLM()
        ok = llm.available()
        text = (f"Local model detected: {llm.model}. It helps understand unclear descriptions and writes summaries; "
                "repairs are always chosen by the built-in rule engine.") if ok else \
            "No local model detected. The built-in rule-based engine is used (fully functional without a model)."
        self.post(lambda: self.llm_status.configure(text=text))

    def open_data_folder(self):
        path = str(data_dir())
        try:
            if IS_WINDOWS:
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as exc:
            messagebox.showinfo(APP_NAME, f"{path}\n\n{exc}")


def main():
    app = App()
    app.run()


if __name__ == "__main__":
    main()
