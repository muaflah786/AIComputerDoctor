"""Recovery USB tests on a GitHub-hosted Windows machine, with a real virtual disk and a real virtual PC.

  python tools/cloud_usb_test.py disk results   break a real Windows disk (a .vhdx) and repair it with Microsoft's tools
  python tools/cloud_usb_test.py boot results   start a virtual PC from the recovery ISO, repair its unbootable disk by
                                                keyboard, then start the PC from its own disk

Refuses to run anywhere except on a GitHub-hosted runner.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from aicd.rescue.offline import RescueDoctor  # noqa: E402
from cloud_windows_test import on_throwaway_machine  # noqa: E402

WORK = Path(r"C:\aicd_usb")
VHD = WORK / "pc.vhdx"
PE = Path(os.environ.get("AICD_PE_WORK", r"C:\aicd_winpe"))
W, S = Path("W:\\"), Path("S:\\")


def sh(args, timeout=900, check=True) -> str:
    p = subprocess.run(args, capture_output=True, timeout=timeout)
    out = (p.stdout + p.stderr).decode("utf-8", "replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"{args[0]} {p.returncode}: {out[-600:]}")
    return out


def diskpart(*lines):
    f = WORK / "dp.txt"
    f.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
    return sh(["diskpart", "/s", str(f)])


def make_disk():
    """A PC disk: EFI partition + Windows partition holding Microsoft's own small Windows (Windows PE) as the system."""
    WORK.mkdir(exist_ok=True)
    if VHD.exists():
        diskpart(f"select vdisk file={VHD}", "detach vdisk")
        VHD.unlink()
    diskpart(f"create vdisk file={VHD} maximum=122880 type=expandable", f"select vdisk file={VHD}", "attach vdisk", "convert gpt",
             "create partition efi size=200", "format quick fs=fat32 label=SYSTEM", "assign letter=S", "create partition msr size=16",
             "create partition primary", "format quick fs=ntfs label=Windows", "assign letter=W")
    sh(["dism", "/Apply-Image", f"/ImageFile:{PE / 'media' / 'sources' / 'boot.wim'}", "/Index:1", "/ApplyDir:W:\\"], 1800)
    (W / "Windows" / "System32" / "winpeshl.ini").unlink(missing_ok=True)       # otherwise it would start something else
    startnet = W / "Windows" / "System32" / "startnet.cmd"
    startnet.write_text("@echo off\r\nwpeinit\r\ncolor 2F\r\ncls\r\necho.\r\necho   THIS PC STARTED FROM ITS OWN DISK\r\n", encoding="ascii")
    for p, text in ((W / "Users/Sara/Documents/thesis.docx", "important"), (W / "Users/Sara/Pictures/cat.jpg", "cat"),
                    (W / "Windows.old/Users/Sara/Documents/old-letter.docx", "old")):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    sh(["bcdboot", "W:\\Windows", "/s", "S:", "/f", "UEFI"])


STICK = WORK / "stick.vhdx"


def make_stick():
    """The same content as the real recovery stick: FAT32 with the files make_recovery_usb.ps1 prepared."""
    diskpart(f"create vdisk file={STICK} maximum=4096 type=expandable", f"select vdisk file={STICK}", "attach vdisk", "convert mbr",
             "create partition primary", "active", "format quick fs=fat32 label=AICD", "assign letter=U")
    code = subprocess.run(["robocopy", str(PE / "media"), "U:\\", "/E", "/NFL", "/NDL", "/NJH", "/NJS"], capture_output=True).returncode
    if code >= 8:
        raise RuntimeError(f"copying to the stick failed ({code})")
    diskpart(f"select vdisk file={STICK}", "detach vdisk")


WATCHED = ("Windows/System32/startnet.cmd", "Users/Sara/Documents/thesis.docx", "Users/Sara/Pictures/cat.jpg", "Windows.old/Users/Sara/Documents/old-letter.docx")


def contents() -> dict:
    """The watched files as they are on the PC's disk right now (its Windows partition has the letter W or gets it)."""
    for step in (("attach vdisk",), ("select partition 3", "assign letter=W"), ("select partition 4", "assign letter=W")):
        try:
            diskpart(f"select vdisk file={VHD}", *step)
        except RuntimeError:
            pass
        if (W / "Users/Sara").exists():
            break
        time.sleep(3)
    found = {n: (W / n).read_bytes() if (W / n).exists() else b"MISSING" for n in WATCHED}
    detach()
    return found


def detach():
    diskpart(f"select vdisk file={VHD}", "detach vdisk")


def bcd(letter="S") -> Path:
    return Path(f"{letter}:\\") / "EFI" / "Microsoft" / "Boot" / "BCD"


def remove_bcd(letter="S"):
    for p in bcd(letter).parent.glob("BCD*"):
        sh(["attrib", "-r", "-s", "-h", str(p)], check=False)
        p.unlink()


def disk_test(out: Path) -> list[dict]:
    rows = []
    make_disk()
    usb = WORK / "usb"
    usb.mkdir(exist_ok=True)
    d = RescueDoctor(roots=[W, S], usb=usb, firmware="uefi", allow_live=True)
    win = d.find_windows()[0]

    def test(name, fn):
        t = time.time()
        try:
            ok, detail = fn()
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        rows.append({"name": name, "ok": bool(ok), "detail": str(detail)[:500], "seconds": round(time.time() - t)})
        print(("PASS " if ok else "FAIL ") + name + " | " + str(detail)[:500], flush=True)

    def esp() -> str:
        return (d._start_partition() or "?")[0]

    print("letters:", d.disks_api.letters(), "start-up partitions:", d.disks_api.start_partitions(True), "start-up partition:", esp(), flush=True)

    def bad():
        return [i for i in d.diagnose(win) if i.severity == "critical"]

    def fix(expect):
        found = bad()
        ids = [i.id for i in found]
        if expect not in ids:
            return False, f"found {ids}"
        d.attempts.clear()
        r = d.repair(next(i for i in found if i.id == expect), win, lambda t: True)
        if expect != "boot_missing" and not (r.backup and Path(r.backup).stat().st_size):
            return False, "the old configuration was not saved"
        left = [i.id for i in bad()]
        letters = [c for c in "RSTUVQ" if Path(f"{c}:\\").exists()]
        listing = sh(["bcdedit", "/store", str(bcd(esp())), "/enum", "osloader"], check=False)
        return r.outcome == "fixed" and not left and "partition=W:" in listing and len(letters) == 1, f"letters {letters}; {ids} -> {r.outcome}: {r.message}; left {left}"

    def missing():
        remove_bcd(esp())
        return fix("boot_missing")

    def empty_and_no_letter():
        now = esp()
        shutil.rmtree(f"{now}:\\EFI")
        diskpart(f"select volume {now}", f"remove letter={now}")
        d._roots = [W]                                    # as in Windows PE, where this partition has no letter
        return fix("boot_missing")

    def damaged():
        now = esp()
        remove_bcd(now)
        bcd(now).write_bytes(b"not a boot configuration" * 500)
        return fix("boot_damaged")

    def no_entry():
        sh(["bcdedit", "/store", str(bcd(esp())), "/delete", "{default}"])
        return fix("boot_no_entry")

    def everything():
        remove_bcd(esp())
        d.attempts.clear()
        rs = d.fix_everything(win, d.diagnose(win))
        return [r.outcome for r in rs] == ["fixed"] and not bad(), [(r.repair, r.outcome, r.message[:80]) for r in rs]

    def chkdsk():
        from aicd.rescue.offline import Issue
        r = d.repair(Issue("fs_errors", "t", "d", fix="chkdsk_fix"), win, lambda t: True)
        return r.outcome == "fixed", r.message

    def entry():
        d.usb = usb
        (usb / "AIComputerDoctorPE.exe").write_bytes(b"x")
        d._media = lambda: PE / "media"
        r = d.add_boot_entry(win)
        txt = sh(["bcdedit", "/store", str(bcd(esp())), "/enum", "all"], check=False)
        has = "AI Computer Doctor (recovery)" in txt and "ramdisk=[W:]" in txt
        r2 = d.remove_boot_entry(win)
        txt2 = sh(["bcdedit", "/store", str(bcd(esp())), "/enum", "all"], check=False)
        return (r.outcome, r2.outcome) == ("fixed", "fixed") and has and "AI Computer Doctor" not in txt2, f"{r.message} / {r2.message}"

    def split():
        info = d.split_info(win)
        r = d.split_disk(win, 25)
        parts = sh(["powershell", "-NoProfile", "-Command", "Get-Partition -DiskNumber %d | Format-Table -AutoSize | Out-String" % info["disk"]])
        safe = (W / "Users/Sara/Documents/thesis.docx").read_text() == "important"
        return r.outcome == "fixed" and safe, f"{r.message} {parts}"

    def old():
        r = d.copy_back_windows_old(win, "Sara", "Sara")
        f = W / "Users/Sara/Recovered from Windows.old (Sara)/Documents/old-letter.docx"
        return r.outcome == "fixed" and f.read_text() == "old" and (W / "Windows.old/Users/Sara/Documents/old-letter.docx").exists(), r.message

    def rescue():
        r = d.rescue_files(win, "Sara", "C:")
        got = list(Path("C:\\Rescued files").rglob("thesis.docx"))
        return r.outcome == "fixed" and got and (W / "Users/Sara/Documents/thesis.docx").exists(), r.message

    def drivers():
        rows_ = d.drivers(win)
        return isinstance(rows_, list), f"{len(rows_)} separately installed drivers listed"

    def refuse():
        r = d.start_windows_setup(W)
        return r.outcome == "skipped", r.message

    test("A working disk is not called broken", lambda: (not bad(), [(i.id, i.detail[:150]) for i in bad()]))
    test("Boot files deleted", missing)
    test("Start-up partition empty and without a letter", empty_and_no_letter)
    test("Boot configuration damaged", damaged)
    test("Windows missing from the boot menu", no_entry)
    test("Fix everything with one YES", everything)
    test("File system repair runs and is checked", chkdsk)
    test("Start-up menu entry added and removed", entry)
    test("C: split, new Data drive, files intact", split)
    test("Files copied back from Windows.old", old)
    test("Files rescued to another drive", rescue)
    test("Drivers of the broken Windows are listed", drivers)
    test("Windows Setup refused because a Windows exists", refuse)
    detach()
    return rows


class VM:
    """QEMU virtual PC, driven through its monitor (keys and screenshots)."""

    MODES = [["-accel", "tcg,thread=multi", "-cpu", "max"]]     # the faster whpx stays at the firmware logo when starting from USB

    def __init__(self, out: Path, name: str, stick=None, modes=None):
        self.out, self.name, self.n, self.port = out, name, 0, 4445
        for mode in modes or VM.MODES:
            self.port += 1
            try:
                self._start(mode, stick)
                time.sleep(35)
                px, _ = self.shot("start")
                lit = sum(1 for p in px if p > 25)
                print("virtual PC", name, mode, "lit points:", lit, flush=True)
                if lit > 3:
                    return
            except (OSError, RuntimeError) as exc:
                print("virtual PC", name, mode, "failed:", str(exc)[:200], flush=True)
            self.stop()
        raise RuntimeError("the virtual PC never showed a picture")

    def _start(self, mode, stick):
        extra = ["-no-reboot"] if stick else []        # a restart ends the visit from the stick
        q = Path(r"C:\Program Files\qemu")
        args = [str(q / "qemu-system-x86_64.exe"), "-machine", "q35", "-m", "3072", "-smp", "4", "-display", "none", "-vga", "std", "-no-shutdown", *extra, *mode,
                "-drive", f"if=pflash,format=raw,readonly=on,file={q / 'share' / 'edk2-x86_64-code.fd'}",
                "-drive", f"file={VHD},format=vhdx,if=none,id=hd", "-device", "ahci,id=ahci", "-device", f"ide-hd,drive=hd,bus=ahci.0,bootindex={2 if stick else 1}",
                "-nic", "none", "-monitor", f"tcp:127.0.0.1:{self.port},server,nowait"]
        if stick:
            args += ["-device", "qemu-xhci,id=xhci", "-drive", f"file={stick},format=vhdx,if=none,id=usb", "-device", "usb-storage,drive=usb,bus=xhci.0,removable=on,bootindex=1"]
        self.logfile = self.out / f"qemu-{self.name}-{self.port}.log"
        self.log = open(self.logfile, "wb")
        self.p = subprocess.Popen(args, stdout=self.log, stderr=self.log)
        for _ in range(20):
            try:
                self.s = socket.create_connection(("127.0.0.1", self.port), 5)
                return
            except OSError:
                time.sleep(1)
        raise RuntimeError("did not start: " + self.logfile.read_text(errors="replace")[-300:])

    def cmd(self, c):
        if self.p.poll() is not None:
            raise RuntimeError("the virtual PC stopped: " + self.logfile.read_text(errors="replace")[-300:])
        self.s.sendall((c + "\n").encode())
        time.sleep(0.25)

    def type(self, text):
        for ch in text:
            self.cmd("sendkey " + {"\n": "ret", " ": "spc"}.get(ch, ("shift-" + ch.lower()) if ch.isupper() else ch))

    def shot(self, label):
        from PIL import Image
        self.n += 1
        ppm = WORK / "shot.ppm"
        ppm.unlink(missing_ok=True)
        self.cmd(f"screendump {str(ppm).replace(chr(92), '/')}")
        time.sleep(1.5)
        png = self.out / f"{self.name}-{self.n:02d}-{label}.png"
        with Image.open(ppm) as im:
            im.save(png)
            small = im.convert("L").resize((64, 36))
            return list(small.getdata()), im.convert("RGB").resize((32, 18))

    def wait_changed(self, label, before, max_s):
        """Wait until the picture is really a different one than `before`, and has then stopped changing. Returns that picture."""
        def look():
            px, _ = self.shot("tmp")
            (self.out / f"{self.name}-{self.n:02d}-tmp.png").unlink()
            return px

        def diff(a, b):
            return sum(abs(x - y) for x, y in zip(a, b)) / len(a)
        start, last, same = time.time(), before, 0
        while time.time() - start < max_s:
            px = look()
            same = same + 1 if diff(px, last) < 0.4 and diff(px, before) > 1.5 and sum(1 for v in px if v > 25) > 20 else 0
            last = px
            if same >= 5:
                break
            time.sleep(5)
        self.shot(label)
        print(f"{label}: {'reached' if same >= 5 else 'NOT reached'} after {time.time() - start:.0f} s", flush=True)
        return last if same >= 5 else None

    def stop(self):
        try:
            self.cmd("quit")
        except (OSError, RuntimeError):
            pass
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait(10)
        self.log.close()


def easy_stick():
    """The stick as a person makes it: by "MAKE USB STICK.cmd", from this Windows' own recovery system, on a 64 GB stick."""
    WORK.mkdir(exist_ok=True)
    diskpart(f"create vdisk file={STICK} maximum=65536 type=expandable", f"select vdisk file={STICK}", "attach vdisk")
    number = sh(["powershell", "-NoProfile", "-Command", "(Get-Disk | Where-Object Location -like '*stick.vhdx*').Number"]).strip()
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "dist/AIComputerDoctor/recovery/make_usb_easy.ps1"),
                        "-TestDisk", number], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(p.stdout.decode("utf-8", "replace"), flush=True)
    if p.returncode:
        raise RuntimeError("the stick was not made")
    letter = sh(["powershell", "-NoProfile", "-Command", f"(Get-Partition -DiskNumber {number}).DriveLetter"]).strip()
    left = list(Path("C:\\").glob("aicd_usb_*"))
    image = PE / "media" / "sources" / "boot.wim"          # the "PC" of this test gets the same small Windows
    image.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(f"{letter}:\\sources\\boot.wim", image)
    print("temporary folders left:", left, flush=True)
    diskpart(f"select vdisk file={STICK}", "detach vdisk")


def boot_test(out: Path, easy: bool = False) -> list[dict]:
    rows = []
    if easy:
        easy_stick()
    make_disk()
    remove_bcd()                                   # the PC cannot start any more
    detach()
    original = contents()
    print("before:", {n: (len(b), b[:24]) for n, b in original.items()}, flush=True)
    if not easy:
        make_stick()

    def green(vm) -> float:                        # the start screen of the PC's own Windows is green
        _, rgb = vm.shot("final")
        return sum(1 for r, g, b in rgb.getdata() if g > 90 and r < 80 and b < 80) / (32 * 18)

    vm = VM(out, "0-broken-pc")                    # Windows' own error screen
    before = green(vm)
    vm.stop()
    for n, mode in enumerate(VM.MODES):
        vm = VM(out, f"1-usb-{n}", STICK, [mode])
        logo, _ = vm.shot("logo")
        menu = vm.wait_changed("doctor-menu", logo, 2400)
        if menu:
            break
        vm.stop()
    else:
        return [{"name": "A virtual PC starts from the USB stick and shows the doctor", "ok": False, "detail": "the menu did not appear"}]
    vm.type("3\n")                                 # fix everything
    plan = vm.wait_changed("fix-everything-plan", menu, 900) or menu
    vm.type("YES\n")
    repairing = vm.wait_changed("repairing", plan, 300) or plan
    vm.wait_changed("fixed", repairing, 1200)
    time.sleep(240)                                # the new check afterwards takes a while on this slow virtual PC
    done, _ = vm.shot("checked-again")
    vm.type("10\n" if easy else "11\n")            # Restart the computer (without PowerShell there is no "split C:")
    asks = vm.wait_changed("restart-question", done, 300) or done
    vm.type("YES\n")
    vm.wait_changed("restarting", asks, 200)
    time.sleep(20)
    vm.stop()
    vm = VM(out, "2-own-disk", modes=[mode])
    first, _ = vm.shot("first")
    vm.wait_changed("started-from-own-disk", first, 1200)
    after = green(vm)
    vm.stop()
    now = contents()
    print("after:", {n: (len(b), b[:24]) for n, b in now.items()}, flush=True)
    same = now == original and all(b.strip(b"\0") and b != b"MISSING" for b in original.values())
    rows.append({"name": "The files on the PC are the same as before the rescue, byte for byte", "ok": same,
                 "detail": "all the same" if same else str([n for n in WATCHED if now[n] != original[n]])})
    rows.append({"name": "Without its boot files the PC does not start", "ok": before < 0.02, "detail": f"{before:.0%} of the screen is the green start screen"})
    rows.append({"name": "Started from the USB stick and repaired by keyboard, the PC starts from its own disk", "ok": after > 0.3,
                 "detail": f"{after:.0%} of the screen is the green start screen"})
    for r in rows:
        print(("PASS " if r["ok"] else "FAIL ") + r["name"], "|", r["detail"], flush=True)
    return rows


def main() -> int:
    if not on_throwaway_machine():
        print("REFUSED: this test creates and breaks disks and only runs on a GitHub-hosted machine. Nothing was changed.")
        return 1
    mode, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows = {"disk": disk_test, "boot": boot_test, "easy": lambda o: boot_test(o, easy=True)}[mode](out)
    (out / f"usb-{mode}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    with open(os.environ.get("GITHUB_STEP_SUMMARY") or os.devnull, "a", encoding="utf-8") as fh:
        fh.write(f"## Recovery USB: {mode}\n\n| Test | Result |\n|---|---|\n" + "".join(f"| {r['name']} | {'passed' if r['ok'] else '**FAILED**'} |\n" for r in rows) + "\n")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
