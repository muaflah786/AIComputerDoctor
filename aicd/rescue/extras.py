"""More USB Recovery Doctor tools: fix everything with one YES, guided Windows install (only when no Windows
exists), splitting C: to make a D: drive for files, a start-up menu entry for the doctor, and copying files
back from Windows.old.

The same rules as the rest of the recovery doctor apply: nothing changes without a typed YES, what is changed
is recorded on the USB stick first, every change is checked afterwards, and nothing is ever erased:
- the disk split only shrinks C: (Windows keeps its files) and formats only the NEW empty space it created;
- the Windows install only starts Microsoft's own Windows Setup, and only when no Windows is on the computer;
- files are only copied, never moved or deleted, and existing files are never overwritten.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

GB = 1024 ** 3
# Fix everything: lower layers first (file system before files on it, update before system files, boot last)
FIX_ORDER = ("chkdsk_fix", "revert_pending", "sfc_offline", "remove_driver", "rebuild_boot")
MIN_C_FREE_GB = 30          # C: keeps at least this much free space after a split
MIN_C_SIZE_GB = 64          # and is never made smaller than this
MIN_D_GB = 10
ENTRY_NAME = "AI Computer Doctor (recovery)"
ENTRY_DIR = "AICD-Recovery"


class ExtrasMixin:
    """Methods added to RescueDoctor (see offline.py)."""

    # ------------------------------------------------------------------ helpers
    def ps_json(self, script: str, timeout: int = 420):      # the first PowerShell start in Windows PE can take minutes
        """Run a PowerShell query (Windows PE has the storage cmdlets) and parse its JSON answer."""
        code, out = self.cmd.run(["powershell", "-NoProfile", "-Command",
                                  f"$ErrorActionPreference='Stop'; {script} | ConvertTo-Json -Depth 4 -Compress"], timeout)
        if code != 0:
            raise RuntimeError(out.strip()[-300:] or "PowerShell failed")
        text = out.strip()
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
        return json.loads(text[start:]) if start >= 0 else None

    def bitlocker_on(self, letter: str) -> bool:
        """True when the volume is encrypted (even if it is unlocked right now)."""
        code, out = self.cmd.run(["manage-bde", "-status", letter], 60)
        m = re.search(r"Conversion Status:\s*(.+)", out)
        if m and "fully decrypted" not in m.group(1).lower():
            return True
        return bool(re.search(r"Protection Status:\s*Protection On", out))

    # ------------------------------------------------------------------ 1. fix everything with one YES
    def fix_plan(self, issues: list) -> tuple[list, str]:
        """The repairs 'fix everything' would run, in a safe order, or a reason why it must not run."""
        if any(i.certainty == "hardware" for i in issues):
            return [], ("A hardware problem was found (for example a failing disk). Repairs could make it worse: "
                        "rescue your files first, then replace the faulty part.")
        fixable = [i for i in issues if i.fix and i.severity in ("critical", "warning")]
        seen, plan = set(), []
        for rid in FIX_ORDER:
            for i in fixable:
                if i.fix == rid and rid not in seen:
                    seen.add(rid)
                    plan.append(i)
        return plan, "" if plan else "No problem with an automatic repair was found."

    def fix_everything(self, win, issues: list, progress: Callable[[str], None] = lambda s: None) -> list:
        """Run the whole plan after ONE yes (given by the caller). Each repair still backs up and re-checks."""
        from .offline import RepairResult
        plan, why = self.fix_plan(issues)
        if not plan:
            return [RepairResult("fix_everything", "skipped", why)]
        results = []
        for issue in plan:
            progress(f"Repairing: {issue.title}…")
            r = self.repair(issue, win, confirm=lambda text: True)     # the one YES covered the whole plan
            results.append(r)
            progress(f"  {r.outcome.upper()}: {r.message}")
            if r.outcome == "failed" and issue.fix == "chkdsk_fix":
                progress("  The file system could not be repaired, so the other repairs are not run on it.")
                break
        return results

    # ------------------------------------------------------------------ 2. Windows install (only when none exists)
    def find_installer(self) -> Optional[Path]:
        """A Windows installation USB/DVD: setup.exe plus sources\\install.wim/.esd/.swm."""
        for root in self.roots():
            src = root / "sources"
            if any((src / n).exists() for n in ("install.wim", "install.esd", "install.swm")) and \
                    ((root / "setup.exe").exists() or (src / "setup.exe").exists()):
                return root
        return None

    def install_blockers(self) -> list[str]:
        """Reasons the guided install must not be offered. Empty = allowed."""
        out = []
        if self.find_windows():
            out.append("Windows is already installed on this computer. A new Windows is never installed over it; "
                       "use the repairs instead.")
        locked = self.locked_volumes()
        if locked:
            out.append(f"Drive(s) {', '.join(locked)} are locked with BitLocker and may hold a Windows. Unlock them "
                       "first (restart the recovery doctor and enter the recovery key).")
        return out

    def data_on_drives(self) -> list[tuple[Path, int]]:
        """Folders that may hold personal files on drives without a working Windows (to rescue before install)."""
        from .offline import SKIP_USERS, present
        found = []
        for root in self.roots():
            for p in ([root / "Users" / u.name for u in _dirs(root / "Users") if u.name.lower() not in SKIP_USERS]
                      + ([root / "Windows.old"] if present(root / "Windows.old") else [])):
                size = self.folder_size(p, limit=10 ** 12)
                if size > 0:
                    found.append((p, size))
        return found

    def rescue_folder(self, src: Path, target: str, progress: Callable[[str], None] = lambda s: None):
        """Copy any folder to another drive (copy only; the source is never changed)."""
        from .offline import RepairResult
        if str(src)[:2].upper() == target[:2].upper():
            return RepairResult("rescue", "failed", "Choose another drive than the one the files are on.")
        dest = Path(target[:2] + "\\") / "Rescued files" / f"{src.name} {time.strftime('%Y-%m-%d %H%M')}"
        progress(f"Copying {src}…")
        code, _ = self.cmd.run(["robocopy", str(src), str(dest), "/E", "/COPY:DAT", "/DCOPY:T", "/R:1", "/W:1",
                                "/XJ", "/NP", "/NFL", "/NDL"], 24 * 3600)
        if code >= 8 or code < 0:
            return RepairResult("rescue", "partial", f"Copied to {dest}, but some files could not be read.")
        return RepairResult("rescue", "fixed", f"Copied to {dest}. The original files were not changed.")

    def rescue_targets_all(self) -> list[tuple[str, int]]:
        out = []
        for r in self.roots():
            try:
                out.append((str(r)[:2], shutil.disk_usage(str(r)).free))
            except OSError:
                pass
        return out

    def disks(self) -> list[dict]:
        data = self.ps_json("Get-Disk | Select-Object Number, FriendlyName, BusType, Size, PartitionStyle, "
                            "NumberOfPartitions, IsBoot, IsSystem")
        rows = data if isinstance(data, list) else ([data] if data else [])
        return [{"number": int(d.get("Number", -1)), "name": str(d.get("FriendlyName") or "Disk"),
                 "bus": str(d.get("BusType") or ""), "size": float(d.get("Size") or 0),
                 "style": str(d.get("PartitionStyle") or ""), "partitions": int(d.get("NumberOfPartitions") or 0)}
                for d in rows]

    def start_windows_setup(self, installer: Path):
        """Start Microsoft's Windows Setup (it asks its own questions). Refused if any Windows exists."""
        from .offline import RepairResult
        blockers = self.install_blockers()
        if blockers:
            return RepairResult("windows_setup", "skipped", " ".join(blockers))
        exe = installer / "sources" / "setup.exe"
        exe = exe if exe.exists() else installer / "setup.exe"
        self.note(f"Windows Setup started from {installer}")
        ok = self.cmd.start([str(exe)])
        return RepairResult("windows_setup", "fixed" if ok else "failed",
                            "Windows Setup is open. Follow its steps; when it asks where to install, choose the computer's "
                            "own disk. Choosing 'Delete' or 'Format' there erases that part of the disk."
                            if ok else "Windows Setup could not be started.")

    # ------------------------------------------------------------------ 3. split C: to make a D: drive for files
    def split_info(self, win) -> dict:
        """Current layout and the limits for a split. Raises with a plain reason if a split is not possible."""
        letter = win.letter[0]
        v = self.ps_json(f"Get-Volume -DriveLetter {letter} | Select-Object Size, SizeRemaining, FileSystem")
        p = self.ps_json(f"Get-Partition -DriveLetter {letter} | Select-Object DiskNumber, PartitionNumber, Size")
        s = self.ps_json(f"Get-PartitionSupportedSize -DriveLetter {letter} | Select-Object SizeMin, SizeMax")
        d = self.ps_json(f"Get-Disk -Number {int(p['DiskNumber'])} | Select-Object PartitionStyle, NumberOfPartitions, "
                         "Size, FriendlyName")
        size, free = float(v["Size"]), float(v["SizeRemaining"])
        used = size - free
        min_c = max(float(s["SizeMin"]) + 5 * GB, used + MIN_C_FREE_GB * GB, MIN_C_SIZE_GB * GB)
        info = {"letter": win.letter, "disk": int(p["DiskNumber"]), "size": size, "free": free, "used": used,
                "fs": str(v.get("FileSystem") or ""), "style": str(d.get("PartitionStyle") or ""),
                "partitions": int(d.get("NumberOfPartitions") or 0), "disk_name": str(d.get("FriendlyName") or ""),
                "min_c": min_c, "max_d": max(0.0, size - min_c)}
        if info["fs"].upper() != "NTFS":
            raise ValueError(f"{win.letter} uses {info['fs'] or 'an unknown file system'}, not NTFS; it cannot be shrunk safely.")
        if self.bitlocker_on(win.letter):
            raise ValueError(f"{win.letter} is encrypted with BitLocker. Split it from inside Windows (Disk Management) "
                             "instead, where BitLocker stays in control.")
        if info["style"].upper() == "MBR" and info["partitions"] >= 4:
            raise ValueError("This disk already has 4 partitions (the most an older MBR disk can hold).")
        if info["max_d"] < MIN_D_GB * GB:
            raise ValueError(f"There is not enough free space on {win.letter}: Windows must keep at least "
                             f"{MIN_C_FREE_GB} GB free, so less than {MIN_D_GB} GB could be split off.")
        return info

    def split_disk(self, win, d_gb: float, progress: Callable[[str], None] = lambda s: None):
        """Shrink C: by d_gb and make a new, empty NTFS drive 'Data' from the freed space. Nothing is erased."""
        from .offline import RepairResult, present
        self._guard(win)
        info = self.split_info(win)
        want = d_gb * GB
        if want < MIN_D_GB * GB or want > info["max_d"]:
            return RepairResult("split_disk", "skipped", f"Choose between {MIN_D_GB} and {info['max_d'] / GB:.0f} GB.")
        before = self.ps_json(f"Get-Partition -DiskNumber {info['disk']} | Select-Object PartitionNumber, DriveLetter, "
                              "Size, Type, Offset")
        record = self.backup_dir("disk-layout") / "partitions-before.json"
        record.write_text(json.dumps({"volume": info, "partitions": before}, indent=2), encoding="utf-8")
        letter = win.letter[0]
        new_c = int(info["size"] - want)
        progress(f"Shrinking {win.letter} to {new_c / GB:.0f} GB (its files stay where they are)…")
        code, out = self.cmd.run(["powershell", "-NoProfile", "-Command",
                                  f"$ErrorActionPreference='Stop'; Resize-Partition -DriveLetter {letter} -Size {new_c}"], 3600)
        if code != 0:
            return RepairResult("split_disk", "failed", f"{win.letter} could not be shrunk, nothing else was changed: "
                                                        f"{out.strip()[-200:]}", str(record))
        progress("Making the new drive from the freed space…")
        code, out = self.cmd.run(["powershell", "-NoProfile", "-Command",
                                  f"$ErrorActionPreference='Stop'; New-Partition -DiskNumber {info['disk']} -UseMaximumSize "
                                  "-AssignDriveLetter | Format-Volume -FileSystem NTFS -NewFileSystemLabel Data "
                                  "-Confirm:$false | Select-Object DriveLetter, Size | ConvertTo-Json -Compress"], 1800)
        if code != 0:
            return RepairResult("split_disk", "partial", f"{win.letter} was made smaller, but the new drive could not be "
                                                         f"made ({out.strip()[-200:]}). The freed space is empty; Disk "
                                                         "Management can use it or give it back to C:.", str(record))
        # independent check: read the layout again
        v = self.ps_json(f"Get-Volume -DriveLetter {letter} | Select-Object Size")
        vols = self.ps_json("Get-Volume | Where-Object FileSystemLabel -eq 'Data' | Select-Object DriveLetter, Size, FileSystem")
        vols = vols if isinstance(vols, list) else ([vols] if vols else [])
        data = [x for x in vols if str(x.get("FileSystem", "")).upper() == "NTFS" and float(x.get("Size") or 0) >= want * 0.9]
        if not present(win.windir / "System32" / "config" / "SYSTEM") or abs(float(v["Size"]) - new_c) > 1 * GB or not data:
            return RepairResult("split_disk", "not_fixed", "The check afterwards does not match the plan; see the report.",
                                str(record))
        return RepairResult("split_disk", "fixed",
                            f"{win.letter} is now {new_c / GB:.0f} GB with Windows and your files unchanged. The new empty "
                            f"drive 'Data' has {float(data[0]['Size']) / GB:.0f} GB (inside Windows it gets the next free "
                            "letter, usually D:). To undo: in Disk Management delete the empty 'Data' drive, then "
                            f"'Extend Volume' on {win.letter}.", str(record))

    # ------------------------------------------------------------------ 4. start-up menu entry
    def _media(self) -> Optional[Path]:
        """The Windows PE files of this USB stick (sources\\boot.wim, boot\\boot.sdi)."""
        root = Path(str(self.usb)[:3]) if len(str(self.usb)) >= 3 else self.usb
        for base in (root, self.usb.parent, self.usb):
            if (base / "sources" / "boot.wim").exists() and (base / "boot" / "boot.sdi").exists():
                return base
        return None

    def _doctor_entries(self) -> dict:
        """All boot-store entries this tool made: {'loader': id or None, 'options': [ids]}."""
        out = {"loader": None, "options": []}
        bcd, _ = self._bcd_path()
        if bcd is None:
            return out
        code, text = self.cmd.run(["bcdedit", "/store", str(bcd), "/enum", "all"], 60)
        for block in re.split(r"\r?\n\s*\r?\n", text):
            if ENTRY_NAME not in block:
                continue
            m = re.search(r"identifier\s+(\{[0-9a-f-]+\})", block, re.I)
            if not m:
                continue
            if block.lstrip().lower().startswith("device options"):
                out["options"].append(m.group(1))
            else:
                out["loader"] = m.group(1)
        return out

    def boot_entry_status(self, win) -> Optional[str]:
        """The id of an existing doctor entry in the boot menu, if any."""
        return self._doctor_entries()["loader"]

    def add_boot_entry(self, win, progress: Callable[[str], None] = lambda s: None):
        from .offline import RepairResult
        self._guard(win)
        if self.bitlocker_on(win.letter):
            return RepairResult("boot_entry", "skipped", f"{win.letter} is encrypted with BitLocker. Changing the start-up "
                                                         "menu there would make Windows ask for the recovery key, so it is "
                                                         "not done. Keep using the USB stick.")
        if self.boot_entry_status(win):
            return RepairResult("boot_entry", "skipped", "The doctor is already in the start-up menu.")
        media = self._media()
        if media is None:
            return RepairResult("boot_entry", "failed", "The Windows PE files (sources\\boot.wim) were not found on this USB stick.")
        bcd, system = self._bcd_path()
        if bcd is None:
            return RepairResult("boot_entry", "failed", "The start-up configuration was not found. Rebuild the boot files first.")
        prog = self.usb if (self.usb / "AIComputerDoctorPE.exe").exists() else media / "AIComputerDoctor"
        need = (media / "sources" / "boot.wim").stat().st_size + self.folder_size(prog) + 200 * 1024 ** 2
        if shutil.disk_usage(str(win.root)).free < need:
            return RepairResult("boot_entry", "failed", f"Not enough free space on {win.letter} ({need / GB:.1f} GB needed).")
        backup = self.save_bcd(bcd)
        if not backup:
            return RepairResult("boot_entry", "failed", "The start-up configuration could not be saved first, so nothing was changed.")
        dest = win.root / ENTRY_DIR
        progress(f"Copying the recovery system to {dest} (about {need / GB:.1f} GB)…")
        for args in (["robocopy", str(media / "sources"), str(dest / "sources"), "boot.wim", "/R:1", "/W:1", "/NP"],
                     ["robocopy", str(media / "boot"), str(dest / "boot"), "boot.sdi", "/R:1", "/W:1", "/NP"],
                     ["robocopy", str(prog), str(dest / "AIComputerDoctor"), "/E", "/XD", "data", "recovery-backups",
                      "recovery-reports", "/R:1", "/W:1", "/NP", "/NFL", "/NDL"]):
            code, _ = self.cmd.run(args, 3600)
            if code >= 8 or code < 0:
                return RepairResult("boot_entry", "failed", "Copying the recovery files failed; the start-up menu was not changed.",
                                    str(backup))
        store = ["bcdedit", "/store", str(bcd)]
        loader = "\\windows\\system32\\boot\\winload.efi" if self.firmware() == "uefi" else "\\windows\\system32\\boot\\winload.exe"
        wim = f"[{win.letter}]\\{ENTRY_DIR}\\sources\\boot.wim"
        code, out = self.cmd.run(store + ["/create", "/d", ENTRY_NAME, "/device"], 60)
        opts = re.search(r"\{[0-9a-f-]{36}\}", out, re.I)
        code2, out2 = self.cmd.run(store + ["/create", "/d", ENTRY_NAME, "/application", "osloader"], 60)
        entry = re.search(r"\{[0-9a-f-]{36}\}", out2, re.I)
        if not (opts and entry):
            for made in (opts, entry):          # remove whatever half was created
                if made:
                    self.cmd.run(store + ["/delete", made.group(0)], 60)
            return RepairResult("boot_entry", "failed", "Windows' boot tool did not create the entry; nothing was added.", str(backup))
        o, e = opts.group(0), entry.group(0)
        steps = [[o, "ramdisksdidevice", f"partition={win.letter}"], [o, "ramdisksdipath", f"\\{ENTRY_DIR}\\boot\\boot.sdi"],
                 [e, "device", f"ramdisk={wim},{o}"], [e, "osdevice", f"ramdisk={wim},{o}"], [e, "path", loader],
                 [e, "systemroot", "\\windows"], [e, "winpe", "yes"], [e, "detecthal", "yes"]]
        for s in steps:
            code, out = self.cmd.run(store + ["/set"] + s, 60)
            if code != 0:
                self._remove_entry(bcd, e, o)
                return RepairResult("boot_entry", "failed", f"Setting up the entry failed ({out.strip()[:120]}); it was removed again.",
                                    str(backup))
        self.cmd.run(store + ["/displayorder", e, "/addlast"], 60)
        self.cmd.run(store + ["/timeout", "5"], 60)
        if self.boot_entry_status(win) != e or not (dest / "sources" / "boot.wim").exists():
            return RepairResult("boot_entry", "not_fixed", "The check afterwards does not find the new entry.", str(backup))
        return RepairResult("boot_entry", "fixed",
                            f"'{ENTRY_NAME}' is now in the start-up menu (shown for 5 seconds when the computer starts). "
                            "Windows stays the default. It can be removed again from this menu.", str(backup))

    def _remove_entry(self, bcd, entry: str, opts: Optional[str] = None):
        self.cmd.run(["bcdedit", "/store", str(bcd), "/delete", entry, "/cleanup"], 60)
        if opts:
            self.cmd.run(["bcdedit", "/store", str(bcd), "/delete", opts], 60)

    def remove_boot_entry(self, win):
        from .offline import RepairResult
        self._guard(win)
        entry = self.boot_entry_status(win)
        if not entry:
            return RepairResult("boot_entry_remove", "skipped", "The doctor is not in the start-up menu.")
        bcd, _ = self._bcd_path()
        backup = self.save_bcd(bcd)
        if not backup:
            return RepairResult("boot_entry_remove", "failed", "The start-up configuration could not be saved first, so nothing was changed.")
        self._remove_entry(bcd, entry)
        for opts in self._doctor_entries()["options"]:
            self.cmd.run(["bcdedit", "/store", str(bcd), "/delete", opts], 60)
        shutil.rmtree(win.root / ENTRY_DIR, ignore_errors=True)     # only the folder this tool created
        if self.boot_entry_status(win):
            return RepairResult("boot_entry_remove", "not_fixed", "The entry is still there.", str(backup))
        return RepairResult("boot_entry_remove", "fixed", "The doctor was removed from the start-up menu.", str(backup))

    # ------------------------------------------------------------------ 5. copy files back from Windows.old
    def windows_old_users(self, win) -> list[str]:
        from .offline import SKIP_USERS
        return sorted(p.name for p in _dirs(win.root / "Windows.old" / "Users") if p.name.lower() not in SKIP_USERS)

    def copy_back_windows_old(self, win, old_user: str, to_user: str, progress: Callable[[str], None] = lambda s: None):
        """Copy an old user's personal folders from Windows.old into a separate folder in the current profile.
        Files are only copied; Windows.old is not changed and nothing existing is overwritten."""
        from .offline import RESCUE_FOLDERS, RepairResult
        if old_user not in self.windows_old_users(win) or to_user not in win.users:
            return RepairResult("windows_old", "failed", "Unknown user folder.")
        src_home = win.root / "Windows.old" / "Users" / old_user
        dest_home = win.root / "Users" / to_user / f"Recovered from Windows.old ({old_user})"
        copied, failed = 0, []
        for folder in RESCUE_FOLDERS:
            src = src_home / folder
            if not src.is_dir():
                continue
            progress(f"Copying {folder}…")
            # /XC /XN /XO: never replace a file that is already there
            code, _ = self.cmd.run(["robocopy", str(src), str(dest_home / folder), "/E", "/COPY:DAT", "/DCOPY:T",
                                    "/XC", "/XN", "/XO", "/R:1", "/W:1", "/XJ", "/NP", "/NFL", "/NDL"], 24 * 3600)
            if code >= 8 or code < 0:
                failed.append(folder)
            else:
                copied += 1
        if not copied and not failed:
            return RepairResult("windows_old", "skipped", "Windows.old has no personal files for this user.")
        if not dest_home.exists() or not any(dest_home.rglob("*")):
            return RepairResult("windows_old", "not_fixed", "The check afterwards finds no copied files.")
        if failed:
            return RepairResult("windows_old", "partial", f"Copied to {dest_home}, but some files in {', '.join(failed)} "
                                                          "could not be read.")
        return RepairResult("windows_old", "fixed", f"Copied to {dest_home}. Windows.old was not changed; delete it later "
                                                    "with Disk Clean-up once you have checked your files.")


def _dirs(p: Path) -> list[Path]:
    try:
        return [x for x in p.iterdir() if x.is_dir()]
    except OSError:
        return []
