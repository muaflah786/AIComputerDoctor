"""Phase 6: online research — permission, official sources only, privacy, catalogue-only fixes."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("AICD_PLATFORM", "windows")

from aicd.config import Settings  # noqa: E402
from aicd.core.history import History  # noqa: E402
from aicd.core.models import Finding  # noqa: E402
from aicd.engine import research as rs  # noqa: E402
from aicd.engine.engine import RESEARCH_ALLOW, RESEARCH_QUESTION, RESEARCH_SKIP, Engine, SilentUI  # noqa: E402
from aicd.nlp.classifier import load_kb  # noqa: E402
from tests.fakes import FakeRunner, healthy_state  # noqa: E402
from tests.test_engine import RecordingUI  # noqa: E402

MS = set(rs.MICROSOFT_HOSTS)
ONLINE = os.environ.get("AICD_ONLINE") == "1"


class SourceTests(unittest.TestCase):
    def test_only_https_official_hosts(self):
        rs.check_url("https://learn.microsoft.com/x", MS)
        for bad in ("http://learn.microsoft.com/x", "https://evil.example/x", "https://learn.microsoft.com.evil.example/",
                    "ftp://support.microsoft.com/", "https://www.dell.com/x"):
            with self.assertRaises(rs.ResearchBlocked, msg=bad):
                rs.check_url(bad, MS)

    def test_redirect_to_other_site_is_blocked(self):
        h = rs._CheckedRedirects(MS)
        with self.assertRaises(rs.ResearchBlocked):
            h.redirect_request(None, None, 302, "Found", {}, "https://evil.example/payload.ps1")

    def test_maker_sites_only_for_this_computers_makers(self):
        hosts = rs.allowed_hosts(["HP", "Intel Corporation"])
        self.assertTrue({"support.hp.com", "www.intel.com", "learn.microsoft.com"} <= hosts)
        self.assertNotIn("www.dell.com", hosts)
        self.assertNotIn("www.msi.com", rs.allowed_hosts(["Samsung Electronics"]), "no substring matches")
        links = rs.maker_links("no sound Windows 11", ["Hewlett-Packard"])
        self.assertEqual(len(links), 1)
        self.assertTrue(links[0][1].startswith("https://support.hp.com/"))

    def test_search_results_outside_microsoft_dropped(self):
        def fetch(url, hosts):
            self.assertTrue(url.startswith("https://learn.microsoft.com/api/search?search=no%20sound"))
            return {"results": [{"title": "Fix sound problems", "url": "https://support.microsoft.com/a", "description": "Run the troubleshooter"},
                                {"title": "Bad", "url": "https://evil.example/b"},
                                {"title": "Plain http", "url": "http://learn.microsoft.com/c"}]}
        arts = rs.search_microsoft("no sound", fetch=fetch)
        self.assertEqual([a.url for a in arts], ["https://support.microsoft.com/a"])


class PrivacyTests(unittest.TestCase):
    def test_personal_data_removed(self):
        words = rs.clean_words("testuser DESKTOP-ABC123 C:\\Users\\testuser\\file.txt me@mail.com 192.168.1.20 "
                               "aa:bb:cc:dd:ee:ff 1234567890 Realtek Audio 0xC000021A",
                               personal={"testuser", "desktop-abc123"})
        self.assertEqual(words, ["Realtek", "Audio", "0xC000021A"])

    def test_query_from_diagnosis_not_from_complaint(self):
        f = Finding(id="sys.bsod", title="Blue screen DRIVER_IRQL_NOT_LESS_OR_EQUAL (0x000000D1)",
                    detail="Seen 3 times. Driver C:\\Windows\\System32\\drivers\\netwtw.sys", category="system",
                    symptoms=["bsod"], evidence={"device": "Intel Wi-Fi 6 AX200"})
        q = rs.build_query(f, ["bsod"], load_kb())
        self.assertIn("DRIVER_IRQL_NOT_LESS_OR_EQUAL", q)
        self.assertIn("0x000000D1", q)
        self.assertIn("Intel", q)
        self.assertNotIn("System32", q)
        self.assertTrue(q.endswith("Windows 11"))

    def test_device_problem_code(self):
        f = Finding(id="device.problem", title="Webcam has a problem", detail="It reports problem code 43.",
                    category="camera", symptoms=["device_not_detected"])
        self.assertIn("Device Manager error code 43", rs.build_query(f, [], load_kb()))


class MatchingTests(unittest.TestCase):
    def art(self, text):
        return rs.Article("Fix Wi-Fi connection issues in Windows", "https://support.microsoft.com/x", text)

    def test_matches_catalogue_repairs_in_same_area(self):
        f = Finding(id="net.dns_failure", title="DNS", detail="", category="network")
        sugg = rs.suggestions_for(f, [self.art("Open a command prompt and type ipconfig /renew. Then run sfc /scannow. "
                                               "Also try wsreset.")], tried=set())
        self.assertEqual([s.repair_id for s in sugg], ["sys.sfc", "net.renew_ip"])
        self.assertNotIn("apps.reset_store", [s.repair_id for s in sugg], "store reset is for app problems only")

    def test_already_tried_not_suggested_and_max_two(self):
        f = Finding(id="net.dns_failure", title="DNS", detail="", category="network")
        text = "network reset, ipconfig /flushdns, ipconfig /renew, sfc /scannow, dism /restorehealth"
        sugg = rs.suggestions_for(f, [self.art(text)], tried={"net.reset_stack", "net.flush_dns"})
        self.assertEqual(len(sugg), 2)
        self.assertFalse({"net.reset_stack", "net.flush_dns"} & {s.repair_id for s in sugg})

    def test_unknown_command_in_article_is_never_a_repair(self):
        f = Finding(id="x", title="x", detail="", category="system")
        self.assertEqual(rs.suggestions_for(f, [self.art("Run Remove-Item -Recurse C:\\Windows; reg delete HKLM")], set()), [])


class AnsweringUI(RecordingUI):
    def __init__(self, research_answer, **kw):
        super().__init__(**kw)
        self.research_answer = research_answer
        self.research_questions = []

    def ask(self, question, options):
        if question.startswith(RESEARCH_QUESTION):
            self.research_questions.append(question)
            return self.research_answer
        return super().ask(question, options)


class EngineResearchTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        st = healthy_state()
        st["net.connectivity"]["dns_ok"] = False
        self.effects = {"net.flush_dns": lambda s, p: {"code": 0}, "net.set_public_dns": lambda s, p: {"interfaces": [5]},
                        "net.reset_stack": lambda s, p: (_ for _ in ()).throw(RuntimeError("no")),
                        "net.renew_ip": lambda s, p: s["net.connectivity"].update(dns_ok=True) or {"ok": True}}
        self.runner = FakeRunner(st, effects=self.effects)
        self.engine = Engine(self.runner, History(Path(self.dir) / "h.db"), Settings(Path(self.dir) / "s.json"))
        self.searched = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def search(self, q):
        self.searched.append(q)
        return [rs.Article("Fix DNS problems in Windows", "https://support.microsoft.com/dns",
                           "Type ipconfig /release and then ipconfig /renew in Command Prompt.")]

    def unsolved(self, ui):
        s = self.engine.diagnose_and_repair("dns error", ui)
        p = next(p for p in s.problems if p.finding.id == "net.dns_failure")
        self.assertIn(p.outcome, rs.UNSOLVED)
        return s, p

    def test_nothing_sent_without_permission(self):
        s, _ = self.unsolved(AnsweringUI(RESEARCH_SKIP))
        for ui in (AnsweringUI(RESEARCH_SKIP), SilentUI()):
            r = self.engine.research(s, ui, search=self.search, reader=lambda arts: None)
            self.assertFalse(r.allowed)
            self.assertEqual(self.searched, [])

    def test_question_shows_words_and_sites(self):
        ui = AnsweringUI(RESEARCH_SKIP)
        s, _ = self.unsolved(ui)
        self.engine.research(s, ui, search=self.search, reader=lambda arts: None)
        q = ui.research_questions[0]
        self.assertIn("Words that will be sent", q)
        self.assertIn("learn.microsoft.com", q)
        self.assertNotIn("dns error", q.split("Words that will be sent")[1], "the person's own sentence is not sent")

    def test_allowed_research_offers_catalogue_repair_through_normal_path(self):
        ui = AnsweringUI(RESEARCH_ALLOW)
        s, p = self.unsolved(ui)
        before = len(ui.confirms)
        r = self.engine.research(s, ui, search=self.search, reader=lambda arts: None)
        self.assertTrue(r.allowed)
        self.assertEqual(len(self.searched), 1)
        self.assertEqual([x.repair_id for x in r.suggestions], ["net.renew_ip"])
        self.assertEqual(ui.confirms[before:][0][1], "net.renew_ip", "asked before running it")
        self.assertEqual(p.attempts[-1].repair_id, "net.renew_ip")
        self.assertEqual(p.outcome, "resolved")
        self.assertIn("suggested by: Fix DNS problems", p.attempts[-1].message)
        self.assertIn(s.overall, ("resolved", "partial", "reboot_required"))

    def test_declining_the_suggested_repair_changes_nothing(self):
        ui = AnsweringUI(RESEARCH_ALLOW)
        s, p = self.unsolved(ui)
        ui.allow_all = False
        self.engine.research(s, ui, search=self.search, reader=lambda arts: None)
        self.assertEqual(p.attempts[-1].outcome, "declined")
        self.assertNotIn(("repair", "net.renew_ip"), [c[:2] for c in self.runner.calls])

    def test_offline_is_reported_not_crashing(self):
        ui = AnsweringUI(RESEARCH_ALLOW)
        s, _ = self.unsolved(ui)

        def offline(q):
            raise OSError("Network is unreachable")
        r = self.engine.research(s, ui, search=offline, reader=lambda arts: None)
        self.assertIn("did not work", r.error)
        self.assertEqual(r.suggestions, [])

    def test_diagnose_only_never_repairs(self):
        ui = AnsweringUI(RESEARCH_ALLOW)
        s = self.engine.diagnose("dns error", ui)
        s.problems = []
        r = self.engine.research(s, ui, search=self.search, reader=lambda arts: None)
        self.assertNotIn(("repair", "net.renew_ip"), [c[:2] for c in self.runner.calls])
        self.assertTrue(r.allowed or r.error)


class ReadingTests(unittest.TestCase):
    def test_only_troubleshooting_pages_read_and_text_used(self):
        arts = [rs.Article("Windows Documentation", "https://learn.microsoft.com/en-us/windows/"),
                rs.Article("Fix Wi-Fi connection issues", "https://support.microsoft.com/wifi"),
                rs.Article("DNS overview", "https://learn.microsoft.com/en-us/troubleshoot/windows-server/networking/dns")]
        read = []
        rs.read_articles(arts, fetch=lambda url, hosts: read.append(url) or "Step 2: type ipconfig /renew")
        self.assertEqual(read, [arts[1].url, arts[2].url])
        f = Finding(id="net.x", title="x", detail="", category="network")
        self.assertEqual([s.repair_id for s in rs.suggestions_for(f, arts, set())], ["net.renew_ip"])

    def test_page_text_has_no_markup(self):
        class Resp:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def geturl(self):
                return "https://support.microsoft.com/x"

            def read(self, n):
                return self.body

        class Opener:
            def open(self, req, timeout):
                return Resp(b"<html><script>evil()</script><p>Run&nbsp;<b>sfc /scannow</b></p></html>")
        text = rs.fetch_text("https://support.microsoft.com/x", MS, opener=Opener())
        self.assertEqual(text.strip(), "Run sfc /scannow")


@unittest.skipUnless(ONLINE, "set AICD_ONLINE=1 to query Microsoft Learn for real")
class LiveSearchTests(unittest.TestCase):
    def test_real_microsoft_learn_search(self):
        arts = rs.search_microsoft("no sound Windows 11")
        self.assertTrue(arts, "Microsoft Learn returned results")
        for a in arts:
            rs.check_url(a.url, MS)


if __name__ == "__main__":
    unittest.main()
