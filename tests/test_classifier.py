import unittest

from aicd.nlp.classifier import SymptomClassifier


class ClassifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = SymptomClassifier()

    def top(self, text):
        r = self.c.classify(text)
        return r, (r.categories[0][0] if r.categories else None)

    def test_required_examples(self):
        cases = {
            "My computer has no sound.": "audio",
            "My PC is extremely slow.": "performance",
            "My Wi-Fi is not working.": "network",
            "My Bluetooth is not connecting.": "bluetooth",
            "My computer is overheating.": "power",
            "My display has strange colours.": "display",
            "My Windows is crashing.": "system",
            "My applications are not opening.": "apps",
            "My computer is taking too long to start.": "performance",
            "My keyboard or mouse is not responding.": "input",
            "My computer has driver problems.": "drivers",
            "My storage is behaving unusually.": "storage",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                r, top = self.top(text)
                self.assertEqual(top, expected, f"{text} -> {r.categories}")

    def test_plural_phrases(self):
        for text in ("my computer keeps getting blue screens", "I keep seeing bluescreens"):
            r, top = self.top(text)
            self.assertEqual(top, "system", text)
            self.assertIn("bsod", r.symptom_ids(), text)

    def test_typos_and_contractions(self):
        r, top = self.top("i cant here anything from my speekers")
        self.assertEqual(top, "audio")
        self.assertIn("no_sound", r.symptom_ids())
        r, top = self.top("wify keeps disconecting")
        self.assertEqual(top, "network")

    def test_specific_symptoms(self):
        self.assertIn("limited_connectivity", self.c.classify("wifi connected but no internet").symptom_ids())
        self.assertIn("mic_not_working", self.c.classify("people can't hear me on zoom, microphone").symptom_ids())
        self.assertIn("dns_error", self.c.classify("DNS_PROBE_FINISHED_NXDOMAIN in chrome").symptom_ids())
        self.assertIn("display_colours", self.c.classify("screen went black and white").symptom_ids())
        self.assertIn("keyboard_problem", self.c.classify("keys don't respond unless I hold them").symptom_ids())

    def test_error_codes(self):
        r = self.c.classify("update error 0x80070002")
        self.assertEqual(r.categories[0][0], "update")
        self.assertIn("0x80070002", r.error_codes)
        r = self.c.classify("I got 0x0000001a")
        self.assertIn("bsod", r.symptom_ids())

    def test_app_crash_is_not_system_crash(self):
        r, top = self.top("zoom keeps crashing")
        self.assertEqual(top, "apps")

    def test_unclear(self):
        r = self.c.classify("hmm something weird")
        self.assertTrue(r.unclear)
        self.assertTrue(self.c.classify("").unclear)


if __name__ == "__main__":
    unittest.main()


class NewComplaintTests(unittest.TestCase):
    def setUp(self):
        self.c = SymptomClassifier()

    def test_recovery_brightness_and_virus_complaints(self):
        cases = {
            "my files are gone after the computer restarted": "files_lost",
            "I accidentally deleted my photos": "files_lost",
            "restore data which is gone after an error": "files_lost",
            "word crashed and I didnt save my document": "unsaved_work",
            "problems since the update, go back to a restore point": "undo_recent_change",
            "brightness not dimming or brightening, it is stuck": "brightness_stuck",
            "laptop screen too dark": "brightness_stuck",
            "screen keeps dimming by itself": "brightness_changes",
            "can you clear all virus attacks": "virus_suspected",
            "we adjust the level but it not change the brightness": "brightness_no_effect",
            "I move the brightness slider but the screen does not change": "brightness_no_effect",
        }
        for text, symptom in cases.items():
            with self.subTest(text=text):
                self.assertIn(symptom, self.c.classify(text).symptom_ids())


class RealPcRegressions(unittest.TestCase):
    def test_full_check_up_is_not_disk_full(self):
        from aicd.nlp.classifier import SymptomClassifier
        c = SymptomClassifier()
        self.assertEqual(c.classify("full check up").symptoms, [])
        self.assertEqual(c.classify("my c drive is full").symptoms[0][0], "disk_full")

    def test_manual_service_stopped_is_not_reported(self):
        from aicd.modules.common import analyze_services
        data = {"services": [{"name": "WlanSvc", "display": "WLAN AutoConfig", "state": "Stopped", "start": "Manual"}]}
        f = analyze_services(data, None, "network", [], {"WlanSvc": "Auto"})
        self.assertEqual(f, [], "a stopped on-demand service is normal")


class MessyRealWorldText(unittest.TestCase):
    """Short, broken and misspelled descriptions, the way people really type them."""
    cases = [
     ("isit could need to clear all virur attack", "virus_suspected"),
     ("brightnes not dimming", "brightness_stuck"),
     ("we adjust the level but it not change the brightb", "brightness_no_effect"),
     ("no sond", "no_sound"), ("sound not comming", "no_sound"), ("cant here anything", "no_sound"),
     ("wifi not conecting", "wifi_problem"), ("net not working", "no_internet"), ("internet slow very", "slow_internet"),
     ("pc vry slow", "slow_pc"), ("laptop hanging", "freezing"), ("computer stuck and not move", "freezing"),
     ("printr not print", "printer_problem"), ("camra not work", "camera_problem"), ("webcam black in teams", "camera_problem"),
     ("blutooth not conect", "bluetooth_problem"), ("mouse not moving", "mouse_problem"), ("key board not typing", "keyboard_problem"),
     ("screen blue and restart", "bsod"), ("windows restarting itself", "random_restart"), ("time wrong showing", "wrong_time"),
     ("files deleted by mistake", "files_lost"), ("my photos gone", "files_lost"), ("app not opening", "app_wont_open"),
     ("c drive red full", "disk_full"), ("laptop very hot", "overheating"), ("battery draining fast", "battery_drain"),
     ("update not installing", "update_failed"), ("ads coming in chrome", "popups"), ("hard disk making noise", "disk_errors"),
     ("mic not working in zoom", "mic_not_working"), ("headphone not detect", "headphones_not_detected"),
     ("screen flickering", "display_flicker"), ("display resolution wrong", "wrong_resolution"),
     ("black screen after login", "black_screen"), ("pc not starting", "boot_problem"),
    ]

    def test_messy_text_is_understood(self):
        from aicd.nlp.classifier import SymptomClassifier
        c = SymptomClassifier()
        for text, want in self.cases:
            with self.subTest(text=text):
                self.assertIn(want, [s for s, _ in c.classify(text).symptoms[:2]])
