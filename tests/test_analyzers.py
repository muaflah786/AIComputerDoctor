"""Every analyser against healthy and faulty evidence."""
import copy
import unittest

from aicd.core.models import CheckContext
from aicd.modules import CHECKS, REPAIRS
from tests.fakes import healthy_state

ALL_SYMPTOMS = {s for c in CHECKS.values() for s in c.symptoms}


def run(check_id, data, symptoms=(), text=""):
    ctx = CheckContext(is_admin=True, symptoms=set(symptoms), text=text)
    out = CHECKS[check_id].analyze(data, ctx)
    for f in out:
        f.check_id = check_id
        f.key = f.make_key()
    return out


def ids(findings):
    return [f.id for f in findings]


# Shown only when the person asked about exactly this (forgotten PIN, blurry text...): guidance, not a detected fault.
ANSWERS_TO_A_COMPLAINT = {"display.second_not_detected", "signin.pin_help", "signin.password_help", "signin.bitlocker_help", "power.kept_awake",
                          "desktop.blurry_help", "desktop.default_apps", "cloud.sync_stuck"}


class HealthyTests(unittest.TestCase):
    def test_guidance_appears_only_for_its_own_complaint(self):
        st = healthy_state()
        for cid in CHECKS:
            found = [f for f in run(cid, copy.deepcopy(st[cid]), set()) if f.id in ANSWERS_TO_A_COMPLAINT]
            self.assertEqual(ids(found), [], cid)

    def test_every_check_has_healthy_fixture(self):
        st = healthy_state()
        self.assertEqual(set(CHECKS) - set(st), set(), "missing fixtures")

    def test_healthy_system_has_no_problems(self):
        st = healthy_state()
        for cid in CHECKS:
            with self.subTest(check=cid):
                # "only one monitor detected" is a legitimate answer to a second-monitor complaint
                found = [f for f in run(cid, copy.deepcopy(st[cid]), ALL_SYMPTOMS)
                         if f.severity != "info" and f.id not in ANSWERS_TO_A_COMPLAINT]
                self.assertEqual(ids(found), [], f"{cid} reported problems on a healthy system")

    def test_none_data_is_safe(self):
        for cid in CHECKS:
            with self.subTest(check=cid):
                run(cid, None, ALL_SYMPTOMS)
                run(cid, {}, ALL_SYMPTOMS)

    def test_findings_reference_existing_repairs(self):
        # exercised further in the scenario tests; here check repair metadata
        for r in REPAIRS.values():
            self.assertIn(r.risk, ("safe", "moderate", "disruptive"), r.id)
            self.assertTrue(r.title and r.description, r.id)


class FaultTests(unittest.TestCase):
    def setUp(self):
        self.st = healthy_state()

    def test_audio(self):
        d = self.st["audio.endpoints"]
        d["endpoints"][0]["muted"] = True
        self.assertIn("audio.muted", ids(run("audio.endpoints", d, {"no_sound"})))
        d["endpoints"][0].update(muted=False, volume=2)
        self.assertIn("audio.volume_low", ids(run("audio.endpoints", d, {"no_sound"})))
        d["endpoints"][0].update(state="Disabled", volume=50)
        self.assertIn("audio.endpoint_disabled", ids(run("audio.endpoints", d, {"no_sound"})))
        d["endpoints"][0].update(state="Unplugged")
        f = run("audio.endpoints", d, {"no_sound"})
        self.assertIn("audio.unplugged", ids(f))
        self.assertTrue(next(x for x in f if x.id == "audio.unplugged").hardware)
        d["endpoints"] = [d["endpoints"][1]]
        self.assertIn("audio.no_device", ids(run("audio.endpoints", d, {"no_sound"})))
        s = self.st["audio.services"]
        s["services"][0]["state"] = "Stopped"
        f = run("audio.services", s, {"no_sound"})
        self.assertEqual(ids(f), ["service.stopped"])
        self.assertEqual(f[0].repairs, ["service.start"])
        p = {"user": "Deny", "machine": "Allow", "desktop_apps": "Allow"}
        self.assertIn("audio.mic_privacy_blocked", ids(run("audio.mic_privacy", p, {"mic_not_working"})))

    def test_audio_default_device_choice(self):
        d = self.st["audio.endpoints"]
        d["endpoints"].append({"id": "{hp}", "name": "Headphones", "flow": "Playback", "state": "Active",
                               "is_default": False, "muted": False, "volume": 40})
        f = run("audio.endpoints", d, {"wrong_audio_device"})
        dd = next(x for x in f if x.id == "audio.default_device")
        self.assertEqual(dd.params["_choices"]["endpoint_id"][0]["value"], "{hp}")

    def test_device_codes(self):
        d = {"devices": [], "problems": [{"name": "Realtek Audio", "id": "HDAUDIO\\1", "cls": "MEDIA", "code": 22}]}
        f = run("audio.devices", d, {"no_sound"})
        self.assertEqual(f[0].repairs, ["device.enable"])
        d["problems"][0]["code"] = 28
        f = run("drv.problems", d, {"driver_problem"})
        self.assertEqual(f[0].repairs[0], "driver.windows_update")
        self.assertEqual(f[0].category, "audio")

    def test_network(self):
        c = self.st["net.connectivity"]
        c.update(dns_ok=False)
        self.assertEqual(ids(run("net.connectivity", c, {"no_internet"})), ["net.dns_failure"])
        c.update(dns_ok=True, internet_ip_ok=False, gateway_ok=False)
        self.assertEqual(ids(run("net.connectivity", c)), ["net.gateway_unreachable"])
        c.update(gateway_ok=True)
        f = run("net.connectivity", c)
        self.assertEqual(ids(f), ["net.upstream_down"])
        self.assertTrue(f[0].hardware)
        ip = self.st["net.ipconfig"]
        ip["configs"][0]["ipv4"] = ["169.254.3.4"]
        self.assertEqual(ids(run("net.ipconfig", ip)), ["net.apipa"])
        a = self.st["net.adapters"]
        a["adapters"][0].update(status="Disabled", admin="Down")
        self.assertIn("net.adapter_disabled", ids(run("net.adapters", a, {"wifi_problem"})))
        w = self.st["net.wifi"]
        w["radios"][0]["state"] = "Off"
        self.assertEqual(ids(run("net.wifi", w)), ["net.wifi_radio_off"])
        w["radios"][0]["state"] = "On"
        w["state"] = "disconnected"
        self.assertEqual(ids(run("net.wifi", w)), ["net.wifi_disconnected"])
        blocked = dict(w, visible=[], location_blocked=True)
        f = run("net.wifi", blocked, {"wifi_problem"})
        self.assertEqual(ids(f), ["net.wifi_location_blocked"])
        self.assertFalse(f[0].repairs)  # privacy setting: advice only, never changed automatically
        p = {"enabled": 1, "server": "127.0.0.1:8888", "reachable": False}
        self.assertEqual(ids(run("net.proxy", p)), ["net.broken_proxy"])

    def test_bluetooth(self):
        r = {"radios": [{"kind": "Bluetooth", "state": "Off", "name": "BT"}]}
        self.assertEqual(ids(run("bt.radio", r)), ["bt.radio_off"])
        a = {"adapters": [], "devices": []}
        self.assertEqual(ids(run("bt.adapter", a, {"bluetooth_problem"})), ["bt.no_adapter"])
        a = {"adapters": [{"name": "Intel BT", "id": "USB\\X", "code": 43}], "devices": []}
        self.assertEqual(ids(run("bt.adapter", a, {"bluetooth_problem"})), ["device.problem"])

    def test_performance(self):
        c = self.st["perf.cpu"]
        c["top"] = [{"name": "badapp", "pid": 4242, "cpu": 85.0, "start": "t"}, {"name": "MsMpEng", "pid": 5, "cpu": 50}]
        f = run("perf.cpu", c, {"slow_pc"})
        self.assertEqual(ids(f), ["perf.runaway_process", "perf.system_cpu"])
        self.assertEqual(f[0].params["pid"], 4242)
        m = self.st["perf.memory"]
        m.update(free_mb=500, top=[{"name": "chrome", "mem_mb": 6000, "pid": 7, "count": 30}, {"name": "svchost", "mem_mb": 900, "pid": 1}])
        f = run("perf.memory", m, {"slow_pc"})
        self.assertEqual(ids(f), ["perf.memory_pressure"])
        self.assertEqual([o["value"] for o in f[0].params["_choices"]["pid"]], [7])
        s = self.st["perf.startup"]
        s["items"] = [{"name": f"App{i}", "command": "x", "hive": "HKCU", "sub": "Run", "enabled": True} for i in range(10)]
        self.assertEqual(ids(run("perf.startup", s, {"slow_startup"})), ["perf.startup_load"])
        st = self.st["perf.state"]
        st["not_responding"] = [{"name": "word", "pid": 9, "title": "Doc1 - Word"}]
        st["power_scheme"] = "GUID: a1841308-3541-4fab-bc81-f71556f20b4a (Power saver)"
        self.assertEqual(ids(run("perf.state", st)), ["perf.not_responding", "perf.power_saver"])

    def test_protected_process_never_closable(self):
        from aicd.modules.performance import _valid_end
        self.assertFalse(_valid_end({"pid": 4, "name": "lsass"}))
        self.assertFalse(_valid_end({"pid": 4, "name": "svchost.exe"}))
        self.assertTrue(_valid_end({"pid": 44, "name": "notepad"}))
        self.assertFalse(REPAIRS["service.start"].validate({"name": "SomethingEvil"}))
        self.assertTrue(REPAIRS["service.start"].validate({"name": "Audiosrv"}))

    def test_power(self):
        t = self.st["power.thermal"]
        t["zones"][0]["celsius"] = 96
        self.assertIn("power.high_temperature", ids(run("power.thermal", t, {"overheating"})))
        b = {"present": True, "design": 50000, "full": 22000}
        f = run("power.battery", b, {"battery_drain"})
        self.assertEqual(ids(f), ["power.battery_worn"])
        self.assertTrue(f[0].hardware)

    def test_display(self):
        m = self.st["display.modes"]
        m["displays"][0].update(width=1024, height=768)
        f = run("display.modes", m, {"wrong_resolution"})
        self.assertEqual(ids(f), ["display.low_resolution"])
        self.assertEqual((f[0].params["width"], f[0].params["height"]), (1920, 1080))
        m["displays"][0].update(width=1920, height=1080)
        m["connected_monitors"] = 2
        self.assertEqual(ids(run("display.modes", m, {"multi_monitor"})), ["display.monitor_unused"])
        c = self.st["display.colour"]
        c.update(filter_active=1, filter_type=0, high_contrast=True)
        self.assertEqual(ids(run("display.colour", c, {"display_colours"})), ["display.color_filter", "display.high_contrast"])
        a = self.st["display.adapters"]
        a["gpus"][0]["name"] = "Microsoft Basic Display Adapter"
        a["tdr_events"] = ["a", "b", "c"]
        self.assertEqual(ids(run("display.adapters", a)), ["display.basic_driver", "display.driver_crashes"])

    def test_system(self):
        c = self.st["sys.crashes"]
        c["bsod"] = [{"time": "t", "code": "0x0000001a (0x0000000000041792, 0x)"}] * 2
        c["whea"] = [{"id": 18}]
        f = run("sys.crashes", c, {"bsod"})
        self.assertEqual(ids(f), ["sys.bsod", "sys.hardware_errors"])
        self.assertIn("MEMORY_MANAGEMENT", f[0].title)
        self.assertEqual(f[0].repairs[0], "sys.memory_diagnostic")
        c = {"bsod": [], "unexpected": [{"bugcheck": 0}] * 4, "whea": [], "memdiag": [{"id": 1202}]}
        self.assertEqual(ids(run("sys.crashes", c)), ["sys.power_loss", "sys.ram_faulty"])
        i = self.st["sys.integrity"]
        i.update(image_health="Repairable", pending=["Windows Update"])
        self.assertEqual(ids(run("sys.integrity", i)), ["sys.reboot_pending", "sys.component_store"])
        i = {"pending": [], "image_health": None, "sfc": None}
        self.assertEqual(ids(run("sys.integrity", i, {"system_files"})), ["sys.integrity_unverified"])
        sh = self.st["sys.shell"]
        sh["processes"][0]["running"] = False
        self.assertEqual(ids(run("sys.shell", sh)), ["sys.explorer_down"])

    def test_update(self):
        h = self.st["update.history"]
        h["history"] = [{"title": "KB5", "result": 4, "hresult": "0x80073712"}]
        f = run("update.history", h, {"update_failed"})
        self.assertEqual(ids(f), ["update.failures"])
        self.assertEqual(f[0].repairs[0], "sys.dism")
        h["history"].append({"title": "KB5", "result": 2, "hresult": "0x0"})
        self.assertEqual(ids(run("update.history", h)), [])
        self.assertEqual(ids(run("update.search", {"ok": False, "error": "0x8024402c"})), ["update.search_broken"])

    def test_apps(self):
        c = {"apps": [{"app": "zoom.exe", "count": 4, "crashes": 4, "hangs": 0, "modules": ["VCRUNTIME140.dll"],
                       "path": "C:\\Program Files\\Zoom\\zoom.exe"}], "sidebyside_errors": 1}
        f = run("apps.crashes", c, {"app_crash"}, text="zoom keeps crashing")
        self.assertEqual(ids(f), ["apps.crashing", "apps.sidebyside"])
        self.assertEqual(f[0].confidence, 0.92)
        self.assertIn("apps.install_vcredist", f[0].repairs)
        r = self.st["apps.runtimes"]
        r["vc_x86"]["installed"] = False
        self.assertEqual(ids(run("apps.runtimes", r, {"missing_dll"})), ["apps.vcredist_missing"])

    def test_storage(self):
        v = self.st["storage.volumes"]
        v["volumes"][0]["free"] = 2e9
        f = run("storage.volumes", v, {"disk_full"})
        self.assertEqual(ids(f), ["storage.low_space"])
        self.assertEqual(f[0].repairs[0], "storage.clean_temp")
        h = self.st["storage.health"]
        h["disks"][0].update(health="Warning", read_errors=12)
        h["events"] = [{"id": 7}, {"id": 55}]
        f = run("storage.health", h)
        self.assertEqual(ids(f), ["storage.disk_failing", "storage.bad_blocks", "storage.fs_errors"])
        self.assertTrue(f[0].hardware and not f[0].repairs)

    def test_security(self):
        d = self.st["security.defender"]
        d.update(realtime=False, sig_age=12)
        self.assertEqual(ids(run("security.defender", d)), ["security.realtime_off", "security.signatures_old"])
        d["products"].append({"name": "Norton 360"})
        d["mode"] = "Passive Mode"
        self.assertEqual(ids(run("security.defender", d)), [], "Defender passive with third-party AV is normal")
        fw = self.st["security.firewall"]
        fw["profiles"][2]["enabled"] = "False"
        fw["hosts"] = ["0.0.0.0 update.microsoft.com"]
        self.assertEqual(ids(run("security.firewall", fw)), ["security.firewall_off", "security.hosts_hijack"])
        p = {"suspicious": [{"name": "svchost.exe", "pid": 1, "path": "C:\\Users\\a\\AppData\\Local\\Temp\\svchost.exe",
                             "signed": False, "reasons": ["uses a Windows process name but runs from the wrong folder"]}],
             "startup": []}
        f = run("security.processes", p)
        self.assertEqual(f[0].repairs, ["security.scan_file"])

    def test_input(self):
        a = self.st["input.accessibility"]
        a.update(filter_flags=0x7F, mouse_swapped=True)
        self.assertEqual(ids(run("input.accessibility", a, {"keyboard_problem"})), ["input.filter_keys", "input.mouse_swapped"])
        d = {"devices": [], "problems": []}
        self.assertEqual(ids(run("input.devices", d, {"keyboard_problem"})), ["input.no_keyboard"])


if __name__ == "__main__":
    unittest.main()


class NewFeatureAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.st = healthy_state()

    def test_brightness(self):
        b = self.st["display.brightness"]
        self.assertEqual(ids(run("display.brightness", copy.deepcopy(b))), [], "no complaint, nothing reported")
        f = run("display.brightness", copy.deepcopy(b), {"brightness_stuck"})
        self.assertEqual(ids(f), ["display.brightness_control"])
        self.assertEqual(f[0].repairs, ["display.set_brightness", "display.reinstall_monitor", "driver.windows_update"])
        self.assertIn("question", f[0].user_check, "only the person can confirm the screen really changes")
        self.assertEqual([c["value"] for c in f[0].params["_choices"]["level"]], [100, 75, 50, 25])
        self.assertIn("40%", f[0].title)
        # no GPU id: never fall back to installing every driver
        nogpu = dict(copy.deepcopy(b), gpus=[])
        self.assertEqual(run("display.brightness", nogpu, {"brightness_stuck"})[0].repairs,
                         ["display.set_brightness", "display.reinstall_monitor"])
        # the level moves but the panel does not respond: skip setting the level, go to the drivers
        f = run("display.brightness", copy.deepcopy(b), {"brightness_no_effect", "brightness_stuck"})
        self.assertEqual(f[0].repairs, ["display.reinstall_monitor", "display.reset_graphics", "driver.windows_update"])
        self.assertIn("does not respond", f[0].title)
        self.assertEqual(f[0].params["monitor_id"], "DISPLAY\\BOE0900\\4&1")
        valid = REPAIRS["display.reinstall_monitor"].validate
        self.assertTrue(valid({"monitor_id": "DISPLAY\\BOE0900\\4&1"}))
        self.assertFalse(valid({"monitor_id": "PCI\\VEN_8086&DEV_9A49\\3&1"}), "never removes anything but a monitor")
        self.assertFalse(valid({}))
        # adaptive brightness on
        ad = dict(copy.deepcopy(b), adaptive_dc=1)
        self.assertEqual(ids(run("display.brightness", ad, {"brightness_changes"})), ["display.adaptive_brightness"])
        # external monitor with DDC/CI
        ext = dict(copy.deepcopy(b), panels=[], battery=False,
                   external=[{"index": 0, "name": "DELL U2722D", "supported": True, "current": 80}])
        self.assertEqual(ids(run("display.brightness", ext, {"brightness_stuck"})), ["display.brightness_external"])
        # external monitor without DDC/CI: honest advice, no fake repair
        ext["external"][0]["supported"] = False
        f = run("display.brightness", ext, {"brightness_stuck"})
        self.assertEqual(ids(f), ["display.brightness_unsupported"])
        self.assertEqual(f[0].repairs, [])
        self.assertIn("DDC/CI", f[0].advice)
        # laptop without brightness support -> graphics driver
        lap = dict(copy.deepcopy(b), panels=[], external=[])
        self.assertEqual(run("display.brightness", lap, {"brightness_stuck"})[0].repairs, ["driver.windows_update"])
        # disabled monitor device is a real fault even without a complaint
        bad = copy.deepcopy(b)
        bad["monitors"][0]["code"] = 22
        self.assertEqual(ids(run("display.brightness", bad)), ["device.problem"])

    def test_virus_scan_escalation(self):
        d = copy.deepcopy(self.st["security.defender"])
        self.assertEqual(ids(run("security.defender", d, {"virus_suspected"})), [])
        d["full_age"] = 4294967295
        f = run("security.defender", d, {"virus_suspected"})
        self.assertEqual(ids(f), ["security.scan_needed"])
        self.assertEqual(f[0].repairs, ["security.full_scan", "security.offline_scan"])
        self.assertIn("No full scan", f[0].detail)
        verify = REPAIRS["security.full_scan"].verify
        self.assertEqual(verify({}, {}, {"completed": True, "found": 0, "active": 0})[0], "resolved")
        self.assertEqual(verify({}, {}, {"completed": True, "found": 3, "active": 0})[0], "resolved")
        self.assertEqual(verify({}, {}, {"completed": True, "found": 3, "active": 1})[0], "failed")
        self.assertEqual(REPAIRS["security.offline_scan"].verify({}, {}, {"started": True})[0], "reboot_required")
        self.assertEqual(REPAIRS["security.offline_scan"].risk, "disruptive")

    def test_recycle_bin(self):
        rb = {"count": 2, "items": [
            {"info": "C:\\$Recycle.Bin\\S-1-5-21-1-2-3-1001\\$IAB12CD.docx", "original": "C:\\Users\\Sam\\Documents\\Thesis.docx",
             "size": 52000, "deleted": "2026-12-16T10:00:00", "folder": False},
            {"info": "D:\\$Recycle.Bin\\S-1-5-21-1-2-3-1001\\$IXY.jpg", "original": "D:\\Photos\\Trip", "size": 0,
             "deleted": "2026-12-10T10:00:00", "folder": True}]}
        self.assertEqual(run("recovery.recycle_bin", rb), [], "only offered when files are reported lost")
        f = run("recovery.recycle_bin", rb, {"files_lost"})
        self.assertEqual(ids(f), ["recovery.recycle_bin"])
        opts = f[0].params["_choices"]["items"]
        self.assertTrue(opts[0]["label"].startswith("Thesis.docx"))
        self.assertIn("folder", opts[1]["label"])
        valid = REPAIRS["recovery.restore_recycle"].validate
        self.assertTrue(valid({"items": [o["value"] for o in opts]}))
        self.assertFalse(valid({"items": ["C:\\Users\\Sam\\Documents\\Thesis.docx"]}), "only Recycle Bin entries")
        self.assertFalse(valid({"items": ["C:\\$Recycle.Bin\\S-1-5\\$I..\\..\\x"]}))
        self.assertFalse(valid({"items": []}))

    def test_previous_versions(self):
        pv = copy.deepcopy(self.st["recovery.previous_versions"])
        f = run("recovery.previous_versions", pv, {"files_lost"})
        self.assertEqual(ids(f), ["recovery.previous_versions"])
        self.assertEqual([c["value"] for c in f[0].params["_choices"]["folders"]], pv["folders"])
        pv["access"] = "denied"
        pv["shadows"] = []
        self.assertEqual(ids(run("recovery.previous_versions", pv, {"files_lost"})), ["recovery.previous_versions"])
        pv["access"] = "ok"
        pv["onedrive"] = True
        f = run("recovery.previous_versions", pv, {"files_lost"})
        self.assertEqual(ids(f), ["recovery.no_snapshots"])
        self.assertEqual(f[0].repairs, [])
        self.assertIn("OneDrive", f[0].advice)
        valid = REPAIRS["recovery.copy_previous_versions"].validate
        self.assertTrue(valid({"folders": ["C:\\Users\\Sam\\Documents"]}))
        self.assertFalse(valid({"folders": ["Documents"]}))
        self.assertFalse(valid({"folders": ["C:\\Users\\Sam\\..\\..\\Windows"]}))
        verify = REPAIRS["recovery.copy_previous_versions"].verify
        self.assertEqual(verify({}, {}, {"snapshots": 2, "copied": 5, "present": 5, "bytes": 1e6, "dest": "x"})[0], "resolved")
        self.assertEqual(verify({}, {}, {"snapshots": 2, "copied": 0, "present": 0})[0], "failed")
        self.assertEqual(verify({}, {}, {"snapshots": 0})[0], "failed")
        self.assertEqual(verify({}, {}, {"snapshots": 2, "copied": 5, "present": 3})[0], "partial")

    def test_unsaved_and_restore_points(self):
        u = {"count": 1, "files": [{"app": "Word", "path": "C:\\x\\AutoRecovery save of Report.asd", "name": "x.asd",
                                    "size": 30000, "modified": "2026-12-17T09:00:00"}]}
        self.assertEqual(ids(run("recovery.unsaved", u, {"unsaved_work"})), ["recovery.unsaved_files"])
        f = run("recovery.unsaved", {"count": 0, "files": []}, {"unsaved_work"})
        self.assertEqual(ids(f), ["recovery.no_unsaved"])
        self.assertIn("Recover Unsaved Documents", f[0].advice)
        rp = copy.deepcopy(self.st["recovery.restore_points"])
        self.assertEqual(run("recovery.restore_points", rp, {"files_lost"}), [], "System Restore does not recover files")
        f = run("recovery.restore_points", rp, {"undo_recent_change"})
        self.assertEqual(ids(f), ["recovery.restore_point"])
        self.assertEqual(f[0].params["_choices"]["sequence"][0]["value"], 12)
        self.assertEqual(REPAIRS["recovery.system_restore"].risk, "disruptive")
        self.assertFalse(REPAIRS["recovery.system_restore"].validate({"sequence": "abc"}))
        self.assertEqual(ids(run("recovery.restore_points", {"access": "denied", "points": []}, {"undo_recent_change"})),
                         ["recovery.restore_points_locked"])
