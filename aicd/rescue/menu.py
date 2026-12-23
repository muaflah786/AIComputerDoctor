"""Text menu of the USB Recovery Doctor (runs in the Windows PE console)."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .offline import RescueDoctor, WindowsInstall

LINE = "-" * 70


class Menu:
    def __init__(self, doctor: RescueDoctor, ask: Callable[[str], str] = input, say: Callable[[str], None] = print):
        self.d, self.ask, self.say = doctor, ask, say
        self.win: Optional[WindowsInstall] = None
        self.issues, self.results = [], []

    # ---- small helpers
    def yes(self, question: str) -> bool:
        return self.ask(f"{question} Type YES to go ahead, anything else to cancel: ").strip().upper() == "YES"

    def pick(self, title: str, options: list[str]) -> Optional[int]:
        self.say(title)
        for n, o in enumerate(options, 1):
            self.say(f"  {n}. {o}")
        a = self.ask("Number (Enter = back): ").strip()
        return int(a) - 1 if a.isdigit() and 1 <= int(a) <= len(options) else None

    # ---- flow
    def run(self):
        self.say(LINE)
        self.say("AI Computer Doctor - USB Recovery")
        self.say("Examines a Windows that does not start. Nothing is changed without your YES.")
        self.say(LINE)
        self.unlock_bitlocker()
        if not self.choose_windows():
            self.say("No Windows was found on this computer's drives.")
            self.say("If the disk is not shown at all, it may be disconnected or failing (hardware), or need a storage driver.")
        while True:
            label = f"{self.win.name} on {self.win.letter}" if self.win else "no Windows found"
            options = self.options()
            choice = self.pick(f"\n{LINE}\nMain menu ({label})", [o[0] for o in options])
            if choice is None:
                continue
            if options[choice][1]() == "exit":
                return

    def options(self) -> list:
        """The main menu, built from what this computer has (no Windows -> install offered; Windows.old -> copy back)."""
        o = []
        if self.win:
            o += [("Find out why Windows does not start", self.diagnose),
                  ("Repair the problems found (asks for each)", self.repair_all),
                  ("Fix everything (one YES for all safe repairs)", self.fix_everything),
                  ("Rescue my files to another drive", self.rescue)]
            if self.d.windows_old_users(self.win):
                o.append(("Copy my files back from Windows.old", self.copy_back))
            if self.d.has_powershell():         # the small recovery system of Windows itself has none
                o.append(("Make a separate D: drive for files (split C:)", self.split))
            o += [("Add or remove the doctor in the computer's start-up menu", self.boot_entry),
                  ("Put a removed driver back", self.restore_drivers)]
        else:
            o += [("Install Windows (only because no Windows was found)", self.install_windows),
                  ("Rescue files from this computer's drives", self.rescue_any)]
        o += [("Choose another Windows / look again", lambda: self.choose_windows() and None),
              ("Save a report to the USB stick", lambda: self.say(f"Report saved: {self.save()}")),
              ("Restart the computer", self.restart), ("Exit to the command prompt", self.exit)]
        return o

    def exit(self):
        self.save()
        return "exit"

    def restart(self):
        self.save()
        if self.yes("Restart now? Remove the USB stick so the computer starts from its own disk."):
            self.d.cmd.run(["wpeutil", "reboot"], 30)

    def unlock_bitlocker(self):
        for letter in self.d.locked_volumes():
            self.say(f"\nDrive {letter} is locked with BitLocker. Its files cannot be read until it is unlocked.")
            self.say("Your recovery key (48 digits) is at aka.ms/myrecoverykey on another device, or printed/saved when BitLocker was set up.")
            for _ in range(3):
                key = self.ask(f"Recovery key for {letter} (Enter = skip): ").strip()
                if not key:
                    break
                r = self.d.unlock(letter, key)
                self.say(r.message)
                if r.outcome == "fixed":
                    break

    def choose_windows(self) -> bool:
        found = self.d.find_windows()
        if not found:
            self.win = None
            return False
        if len(found) == 1:
            self.win = found[0]
        else:
            i = self.pick("More than one Windows was found:", [f"{w.name} (build {w.build or '?'}) on {w.letter}" for w in found])
            self.win = found[i if i is not None else 0]
        self.say(f"Working on: {self.win.name} (build {self.win.build or '?'}) on {self.win.letter}")
        return True

    def diagnose(self):
        self.say("This only reads; nothing is changed. Checking the file system can take several minutes.")
        self.issues = self.d.diagnose(self.win, progress=self.say)
        self.say(LINE)
        if not self.issues:
            self.say("No problem was found by these checks. That does not prove Windows will start: if it still does not,")
            self.say("save a report and show it to a technician.")
            return
        for n, i in enumerate(self.issues, 1):
            sure = {"confirmed": "confirmed", "probable": "probable cause", "possible": "possible cause",
                    "hardware": "hardware problem"}.get(i.certainty, i.certainty)
            self.say(f"{n}. {i.title}  [{sure}]")
            self.say(f"   {i.detail}")
            if i.advice:
                self.say(f"   What to do: {i.advice}")
            self.say("   Can be repaired here." if i.fix else "   No automatic repair (advice only).")

    def repair_all(self):
        if not self.issues:
            self.say("Run 'Find out why Windows does not start' first.")
            return
        if any(i.certainty == "hardware" for i in self.issues):
            self.say("A hardware problem was found. Rescue your files before any repair.")
        for i in [x for x in self.issues if x.fix]:
            self.say(f"\nProblem: {i.title}")
            r = self.d.repair(i, self.win, confirm=lambda text: (self.say(text), self.yes("Repair this?"))[1])
            self.results.append(r)
            self.say(f"Result: {r.outcome.upper()} - {r.message}")
        self.say("\nRepairs finished. Re-checking…")
        self.issues = self.d.diagnose(self.win, progress=lambda s: None)
        left = [i.title for i in self.issues if i.severity == "critical"]
        self.say("No serious problem is left. Restart without the USB stick." if not left
                 else "Still present: " + "; ".join(left))

    def fix_everything(self):
        if not self.issues:
            self.say("First checking what is wrong (this only reads)…")
            self.issues = self.d.diagnose(self.win, progress=self.say)
        plan, why = self.d.fix_plan(self.issues)
        if not plan:
            self.say(why)
            return
        self.say("These repairs will run, in this order (each one saves what it changes to the USB stick first and is "
                 "checked afterwards):")
        from .offline import REPAIRS
        for n, i in enumerate(plan, 1):
            self.say(f"  {n}. {REPAIRS[i.fix]['title']} - for: {i.title}")
        self.say("Your personal files are not deleted. If you have not rescued important files yet, do that first.")
        if not self.yes("Run all of them now?"):
            self.say("Nothing was changed.")
            return
        self.results += self.d.fix_everything(self.win, self.issues, progress=self.say)
        self.say("\nRe-checking…")
        self.issues = self.d.diagnose(self.win, progress=lambda s: None)
        left = [i.title for i in self.issues if i.severity == "critical"]
        self.say("No serious problem is left. Restart without the USB stick." if not left
                 else "Still present: " + "; ".join(left) + ". Save a report and show it to a technician.")

    def copy_back(self):
        olds = self.d.windows_old_users(self.win)
        o = self.pick("Whose old files (in Windows.old)?", olds)
        if o is None:
            return
        if not self.win.users:
            self.say("This Windows has no user folder to copy into yet. Sign in to Windows once first.")
            return
        t = self.pick("Copy into which user's folder?", self.win.users)
        if t is None:
            return
        target = self.win.users[t]
        if not self.yes(f"Copy {olds[o]}'s old files into a new folder 'Recovered from Windows.old' in {target}'s "
                        "folder? Nothing is overwritten or deleted."):
            return
        r = self.d.copy_back_windows_old(self.win, olds[o], target, progress=self.say)
        self.results.append(r)
        self.say(f"{r.outcome.upper()}: {r.message}")

    def split(self):
        try:
            info = self.d.split_info(self.win)
        except Exception as exc:
            self.say(f"A split is not possible here: {exc}")
            return
        gb = 1024 ** 3
        self.say(f"Disk: {info['disk_name']}. {self.win.letter} is {info['size'] / gb:.0f} GB, "
                 f"{info['used'] / gb:.0f} GB used.")
        self.say(f"{self.win.letter} can give up to {info['max_d'] / gb:.0f} GB to a new drive "
                 "(Windows keeps enough free space). Only empty space is used; nothing is erased.")
        a = self.ask(f"Size of the new drive in GB (10 to {info['max_d'] / gb:.0f}, Enter = cancel): ").strip()
        if not a.isdigit():
            return
        size = int(a)
        if not self.yes(f"Make {self.win.letter} {(info['size'] / gb) - size:.0f} GB and a new empty {size} GB drive "
                        "'Data'? Rescue important files first if the disk is old."):
            self.say("Nothing was changed.")
            return
        r = self.d.split_disk(self.win, size, progress=self.say)
        self.results.append(r)
        self.say(f"{r.outcome.upper()}: {r.message}")

    def boot_entry(self):
        present = self.d.boot_entry_status(self.win)
        if present:
            if self.yes("The doctor is in the start-up menu. Remove it?"):
                r = self.d.remove_boot_entry(self.win)
                self.results.append(r)
                self.say(f"{r.outcome.upper()}: {r.message}")
            return
        self.say("This copies the recovery system to the computer's disk and adds 'AI Computer Doctor (recovery)' to "
                 "the menu shown when the computer starts, so it can be used without the USB stick. Windows stays the "
                 "default. The current start-up configuration is saved to the USB stick first.")
        if not self.yes("Add it?"):
            return
        r = self.d.add_boot_entry(self.win, progress=self.say)
        self.results.append(r)
        self.say(f"{r.outcome.upper()}: {r.message}")

    def install_windows(self):
        blockers = self.d.install_blockers()
        if blockers:
            for b in blockers:
                self.say(b)
            return
        installer = self.d.find_installer()
        if installer is None:
            self.say("No Windows installation USB was found. Plug in a USB stick made with Microsoft's Media Creation "
                     "Tool (it holds setup.exe and a 'sources' folder) and choose this again.")
            return
        self.say(f"Windows installation files found on {str(installer)[:2]}.")
        data = self.d.data_on_drives()
        if data:
            gb = 1024 ** 3
            self.say("These folders on the computer may hold personal files:")
            for p, size in data:
                self.say(f"  - {p}  ({size / gb:.1f} GB)")
            self.say("Installing Windows can erase them. Rescue them to another drive first.")
            if self.yes("Rescue them now?"):
                self.rescue_any()
        try:
            disks = self.d.disks()
        except Exception:
            disks = []
        if disks:
            self.say("Disks in this computer:")
            for d in disks:
                self.say(f"  Disk {d['number']}: {d['name']} ({d['bus']}), {d['size'] / 1024 ** 3:.0f} GB, "
                         f"{d['partitions']} partition(s)")
        self.say(LINE)
        self.say("WARNING: Windows Setup will ask where to install. Choose the computer's own disk (not a USB stick).")
        self.say("If you choose 'Delete' or 'Format' in Setup, everything on that part of the disk is erased.")
        self.say(LINE)
        if not self.yes("Start Windows Setup now?"):
            self.say("Nothing was changed.")
            return
        r = self.d.start_windows_setup(installer)
        self.results.append(r)
        self.say(r.message)

    def rescue_any(self):
        found = self.d.data_on_drives()
        if not found:
            self.say("No folders with personal files were found.")
            return
        i = self.pick("Rescue which folder?", [f"{p}  ({s / 1024 ** 3:.1f} GB)" for p, s in found])
        if i is None:
            return
        src = found[i][0]
        targets = [(l, f) for l, f in self.d.rescue_targets_all() if l.upper() != str(src)[:2].upper()]
        if not targets:
            self.say("Plug in an external drive or a second USB stick to copy the files to, then try again.")
            return
        t = self.pick("Copy to which drive?", [f"{l}  ({f / 1024 ** 3:.1f} GB free)" for l, f in targets])
        if t is None or not self.yes(f"Copy {src} to {targets[t][0]}? The originals are only read."):
            return
        r = self.d.rescue_folder(src, targets[t][0], progress=self.say)
        self.results.append(r)
        self.say(f"{r.outcome.upper()}: {r.message}")

    def rescue(self):
        if not self.win.users:
            self.say("No user folders were found on this Windows.")
            return
        u = self.pick("Whose files?", self.win.users)
        if u is None:
            return
        user = self.win.users[u]
        targets = self.d.rescue_targets(self.win)
        if not targets:
            self.say("Plug in an external drive or a second USB stick to copy the files to, then try again.")
            return
        size = self.d.folder_size(self.win.root / "Users" / user)
        self.say(f"The personal folders of {user} hold about {size / 1024 ** 3:.1f} GB.")
        t = self.pick("Copy to which drive?", [f"{l}  ({free / 1024 ** 3:.1f} GB free)" for l, free in targets])
        if t is None:
            return
        letter, free = targets[t]
        if free < size:
            self.say("That drive does not have enough free space; files that do not fit will be missing.")
        if not self.yes(f"Copy {user}'s files to {letter}? The originals are only read."):
            return
        r = self.d.rescue_files(self.win, user, letter, progress=self.say)
        self.results.append(r)
        self.say(f"{r.outcome.upper()}: {r.message}")

    def restore_drivers(self):
        base = self.d.usb / "recovery-backups"
        saved = sorted(base.glob("*-drivers"), reverse=True) if base.exists() else []
        if not saved:
            self.say("No saved drivers on this USB stick.")
            return
        i = self.pick("Which saved copy?", [p.name for p in saved])
        if i is None or not self.yes("Put these drivers back into the broken Windows?"):
            return
        r = self.d.restore_drivers(self.win, saved[i])
        self.results.append(r)
        self.say(r.message)

    def save(self) -> Path:
        return self.d.save_report(self.win, self.issues, self.results)


def main() -> int:
    from .offline import in_windows_pe
    doctor = RescueDoctor()
    if not in_windows_pe():
        print("The USB Recovery Doctor is meant to start from the recovery USB stick (Windows PE).")
        print("Inside a running Windows it only examines other Windows installations and repairs nothing.")
    try:
        Menu(doctor).run()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
    return 0
