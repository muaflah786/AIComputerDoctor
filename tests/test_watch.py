import tempfile
import time
import unittest
from pathlib import Path

from aicd.config import Settings
from aicd.core.executor import PSResult
from aicd.monitor.health import HealthReport
from aicd.monitor.watch import (DAY, GB, WatchStore, Watcher, predictions, warning_key, write_report)


def snap(free_gb, health="Healthy", crashes=0):
    return {"disks": [{"letter": "C:", "size": 250 * GB, "free": free_gb * GB}],
            "physical": [{"name": "SSD", "health": health}], "crashes_24h": crashes}


class PredictionTests(unittest.TestCase):
    def test_disk_filling_up_is_predicted(self):
        now = time.time()
        hist = [(now - (10 - i) * DAY, snap(40 - 3 * i)) for i in range(10)]   # loses 3 GB a day
        w = predictions(hist, snap(10))
        msg = [m for lvl, area, m in w if area == "storage"]
        self.assertTrue(msg, w)
        self.assertIn("full in about 3 day", msg[0])
        self.assertEqual(w[0][0], "critical")

    def test_stable_disk_and_short_history_give_nothing(self):
        now = time.time()
        self.assertEqual(predictions([(now - (10 - i) * DAY, snap(40)) for i in range(10)], snap(40)), [])
        self.assertEqual(predictions([(now - i * 3600, snap(40 - i)) for i in range(5)], snap(30)), [], "under 2 days")

    def test_disk_health_getting_worse(self):
        now = time.time()
        hist = [(now - (5 - i) * DAY, snap(40)) for i in range(5)]
        w = predictions(hist, snap(40, health="Warning"))
        self.assertTrue(any("changed from Healthy" in m for _, _, m in w))

    def test_crashes_rising(self):
        now = time.time()
        hist = [(now - (10 - i) * DAY, snap(40, crashes=c)) for i, c in enumerate([0, 1, 0, 0, 1, 0, 0, 6, 7, 8])]
        self.assertTrue(any(a == "apps" for _, a, _ in predictions(hist, snap(40))))

    def test_warning_key_ignores_changing_numbers(self):
        self.assertEqual(warning_key("storage", "Drive C: is almost full (4.1 GB free)."),
                         warning_key("storage", "Drive C: is almost full (3.7 GB free)."))


class StoreAndRoundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = WatchStore(Path(self.tmp.name) / "h.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_notify_once_per_period(self):
        self.assertTrue(self.store.should_notify("k", 24))
        self.assertFalse(self.store.should_notify("k", 24))
        self.assertTrue(self.store.should_notify("other", 24))

    def test_round_notifies_new_warning_once_and_writes_weekly_report(self):
        calls = []

        class Runner:
            available = True

            def run(self, script, params=None, timeout=60, **kw):
                calls.append(params)
                if params and "title" in params:
                    return PSResult(ok=True, data={"shown": True})
                return PSResult(ok=True, data={"disks": [{"letter": "C:", "size": 250 * GB, "free": 1 * GB}],
                                               "physical": [], "os": "Windows 11", "uptime_h": 5})
        settings = Settings(Path(self.tmp.name) / "s.json")
        w = Watcher(Runner(), settings, self.store)
        import aicd.monitor.watch as watch
        old = watch.data_dir
        watch.data_dir = lambda: Path(self.tmp.name)
        try:
            rep = w.round()
            w.round()
        finally:
            watch.data_dir = old
        toasts = [c for c in calls if c and "title" in c]
        self.assertTrue(any("almost full" in c["body"] for c in toasts))
        self.assertEqual(sum("almost full" in c["body"] for c in toasts), 1, "the same warning is not repeated")
        self.assertEqual(sum("Weekly" in c["title"] for c in toasts), 1)
        self.assertTrue(list((Path(self.tmp.name) / "reports").glob("health-*.html")))
        self.assertLess(rep.score, 100)

    def test_report_escapes_text(self):
        rep = HealthReport(data={"os": "<b>x</b>", "disks": []}, warnings=[("warning", "apps", "<script>")], ok=True,
                           timestamp=time.time())
        page = write_report(rep, [], Path(self.tmp.name)).read_text(encoding="utf-8")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)


if __name__ == "__main__":
    unittest.main()
