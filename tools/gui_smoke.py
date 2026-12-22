"""GUI smoke test: drives the real Tk interface against the simulated Windows backend and saves
screenshots. Run under a display (e.g. `xvfb-run python tools/gui_smoke.py OUTDIR`)."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AICD_DATA_DIR", tempfile.mkdtemp(prefix="aicd_gui_"))

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.ui.app import App  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
out.mkdir(parents=True, exist_ok=True)

st = healthy_state()
st["audio.endpoints"]["endpoints"][0]["muted"] = True           # safe auto-repair
st["audio.services"]["services"][0]["state"] = "Stopped"         # needs permission
st["audio.endpoints"]["endpoints"].append({"id": "{hdmi}", "name": "LG Monitor (HDMI)", "flow": "Playback",
                                           "state": "Unplugged", "is_default": False, "muted": False, "volume": -1})
runner = FakeRunner(st, admin=False)
app = App(runner=runner, history=History(), settings=Settings(), start_monitor=True)
app.root.geometry("1180x800+0+0")
errors = []


def shot(name):
    app.root.update()
    time.sleep(0.3)
    app.root.update()
    path = out / f"{name}.png"
    subprocess.run(["import", "-window", "root", "-crop", "1180x800+0+0", str(path)], check=True)
    print("saved", path)


confirm_seen = []
original_confirm = app.confirm_dialog


def auto_confirm(finding, repair, needs_admin):
    # show the real dialog, screenshot it, then press "Run repair"
    def press():
        d = [w for w in app.root.winfo_children() if str(w).startswith(".!toplevel")]
        if d:
            if not confirm_seen:
                shot("2_permission_dialog")
            confirm_seen.append(repair.id)
            for child in d[-1].winfo_children():
                for b in child.winfo_children():
                    if getattr(b, "cget", None) and b.winfo_class() == "TButton" and b.cget("text") == "Run repair":
                        b.invoke()
                        return
        app.root.after(200, press)
    app.root.after(600, press)
    return original_confirm(finding, repair, needs_admin)


app.confirm_dialog = auto_confirm


def step1():
    shot("1_home")
    app.show_page("diagnose")
    app._use_example("My computer has no sound")
    app.root.after(500, wait_done)


def wait_done():
    if app.worker and app.worker.is_alive():
        app.root.after(300, wait_done)
        return
    app.root.after(400, after_run)


def after_run():
    shot("3_results")
    text = " ".join(str(w.cget("text")) for w in app.results.inner.winfo_children()
                    for w in [w] + list(w.winfo_children()) if w.winfo_class() == "Label")
    if "fixed" not in text.lower():
        errors.append("results banner missing 'fixed'")
    app.show_page("health")
    app.root.after(1500, lambda: (shot("4_health"), app.show_page("history"), app.root.after(800, history)))


def history():
    kids = app.hist_tree.get_children()
    if kids:
        app.hist_tree.selection_set(kids[0])
    shot("5_history")
    app.show_page("hardware")
    app.root.after(2500, hardware)


def hardware():
    shot("6_hardware")
    if not app.hw_tree.get_children():
        errors.append("hardware page shows no parts")
    app.show_page("reports")
    app.root.after(800, reports)


def reports():
    shot("7_reports")
    app.show_page("settings")
    app.root.after(800, lambda: (shot("8_settings"), area_doctor()))


def area_doctor():
    before = len(runner.calls)
    app.start_diagnosis(text="Security Doctor", areas=["security", "browser"])

    def wait():
        if app.worker and app.worker.is_alive():
            app.root.after(300, wait)
            return
        shot("9_security_doctor")
        ran = {i for k, i, _ in runner.calls[before:] if k == "check"}
        if not ran or not all(i.startswith(("security.", "browser.")) for i in ran):
            errors.append(f"area doctor ran unrelated checks: {sorted(ran)}")
        finish()
    app.root.after(500, wait)


def finish():
    print("confirm dialogs:", confirm_seen)
    print("calls:", [c[:2] for c in runner.calls if c[0] == "repair"])
    if not confirm_seen:
        errors.append("no permission dialog was shown")
    if st["audio.endpoints"]["endpoints"][0]["muted"]:
        errors.append("unmute did not run")
    app.closing = True
    app.monitor.stop()
    app.root.destroy()


app.root.after(1200, step1)
app.root.mainloop()
print("ERRORS:", errors if errors else "none")
sys.exit(1 if errors else 0)
