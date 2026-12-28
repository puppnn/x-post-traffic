"""Controlled interleavings for account dispatch, stop signals and persistence."""
import csv
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector
from batch import JobManager
from collector import FetchError
from test_v2 import fake_result, mirror_html, native_html, record
from x_traffic import CollectorError


class ConcurrentBatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.release = threading.Event()

    def start(self, collect, profiles="First\nSecond\nThird", **settings):
        self.manager = JobManager(self.root / "state", collect)
        job = self.manager.start(profiles, 10, self.root / "results", **settings)
        self.job_id = job["id"]
        self.addCleanup(self.manager.wait, self.job_id, 5)
        self.addCleanup(self.release.set)
        return job

    def finish(self):
        self.release.set()
        job = self.manager.wait(self.job_id, 5)
        self.assertIsNone(self.manager.active_id())
        self.assertEqual(job["running_usernames"], [])
        self.assertIsNone(job["current_username"])
        return job

    def test_free_slot_refilled_and_saved_while_first_is_still_running(self):
        first_started = threading.Event()
        third_started = threading.Event()

        def collect(profile, *args, event, **kwargs):
            name = profile.rsplit("/", 1)[1]
            position = {"First": 1, "Second": 2, "Third": 3}[name]
            event(dict(phase="verify", current=position, total=10, message=name))
            if name == "First":
                first_started.set()
                self.release.wait(5)
            elif name == "Second":
                first_started.wait(5)
            else:
                third_started.set()
                self.release.wait(5)
            return fake_result(profile, *args, **kwargs)

        job = self.start(collect, capture_mode="full")
        self.assertEqual(job["account_concurrency"], 2)
        self.assertTrue(third_started.wait(3))
        mid = self.manager.snapshot(self.job_id)
        self.assertEqual(mid["running_usernames"], ["First", "Third"])
        self.assertEqual(mid["current_username"], "First")
        self.assertEqual([a["progress"]["current"] for a in mid["accounts"]], [1, 2, 3])
        self.assertEqual(mid["completed_accounts"], 1)
        output = Path(job["output_dir"])
        mid_disk = json.loads((output / "batch.json").read_text(encoding="utf-8"))
        self.assertEqual(mid_disk["accounts"][1]["status"], "completed")
        self.assertEqual(mid_disk["status"], "running")
        result = self.finish()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["completed_accounts"], 3)
        with (output / "summary.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual([r["username"] for r in csv.DictReader(stream)], ["First", "Second", "Third"])
        saved = json.loads((output / "batch.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["running_usernames"], [])
        self.assertEqual(saved["status"], "completed")

    def test_cancel_waits_for_inflight_and_keeps_finished_results(self):
        inflight = threading.Barrier(3)
        calls = []

        def collect(profile, *args, cancel, **kwargs):
            calls.append(profile)
            inflight.wait(3)
            cancel.wait(3)
            self.release.wait(5)
            return fake_result(profile, *args, **kwargs)

        self.start(collect)
        inflight.wait(3)
        self.manager.cancel(self.job_id)
        self.assertEqual(self.manager.active_id(), self.job_id)
        result = self.finish()
        self.assertEqual(result["stop_reason"], "user_cancelled")
        self.assertEqual(len(calls), 2)
        self.assertEqual([a["status"] for a in result["accounts"]], ["completed", "completed", "cancelled"])

    def test_rate_limit_blocks_refill_and_preserves_inflight(self):
        inflight = threading.Barrier(2)
        blocked = threading.Event()
        calls = []

        def collect(profile, *args, request_gate, **kwargs):
            calls.append(profile)
            inflight.wait(3)
            if profile.endswith("/Second"):
                raise FetchError("HTTP 429", 429)
            if request_gate.limited.wait(3):
                blocked.set()
            self.release.wait(5)
            return fake_result(profile, *args, **kwargs)

        self.start(collect)
        self.assertTrue(blocked.wait(4))
        self.assertEqual(self.manager.active_id(), self.job_id)
        result = self.finish()
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["stop_reason"], "rate_limited")
        self.assertEqual(result["status"], "partial")
        self.assertEqual([a["status"] for a in result["accounts"]], ["completed", "failed", "cancelled"])
        self.assertEqual(result["accounts"][0]["result"]["average_views"], 104.5)

    def test_http_429_stops_other_accounts_before_fallback_requests(self):
        inflight = threading.Barrier(2)
        calls = []
        gate = collector.RequestGate()

        def fetch(url):
            calls.append(url)
            inflight.wait(3)
            if url.endswith("/Second"):
                raise FetchError("HTTP 429", 429)
            gate.limited.wait(3)
            return "<html></html>"

        with patch("batch.RequestGate", return_value=gate), patch.object(collector, "fetch_html", side_effect=fetch):
            self.start(collector.collect_originals)
            result = self.finish()
        self.assertCountEqual(calls, ["https://x.com/First", "https://x.com/Second"])
        self.assertEqual(result["stop_reason"], "rate_limited")
        self.assertEqual(result["accounts"][2]["status"], "cancelled")

    def test_state_failure_stops_new_work_and_drains_inflight_before_failure(self):
        both_running = threading.Barrier(2)
        stopping = threading.Event()

        def collect(profile, *args, cancel, **kwargs):
            both_running.wait(3)
            if profile.endswith("/First"):
                if cancel.wait(3):
                    stopping.set()
                self.release.wait(5)
            return fake_result(profile, *args, **kwargs)

        original = JobManager._save
        def fail_once(manager, job):
            if job["status"] == "running" and job["completed_accounts"] == 1:
                raise PermissionError("simulated checkpoint lock")
            original(manager, job)

        with patch.object(JobManager, "_save", fail_once):
            self.start(collect)
            self.assertTrue(stopping.wait(4))
            self.assertEqual(self.manager.active_id(), self.job_id)
            result = self.finish()
        self.assertEqual(result["status"], "failed")
        self.assertEqual([a["status"] for a in result["accounts"]], ["completed", "completed", "cancelled"])
        saved = json.loads((self.root / "state" / (self.job_id + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(saved["completed_accounts"], 2)

    def test_all_accounts_share_four_http_slots_including_post_details(self):
        lock = threading.Lock()
        full = threading.Event()
        active = peak = 0
        posts = [record(i) for i in range(10)]
        details = {p["post_id"]: native_html(p) for p in posts}
        timeline = mirror_html(posts)
        all_mirrors = threading.Barrier(4)

        def fetch(url):
            nonlocal active, peak
            parsed = urlsplit(url)
            handle = parsed.path.split("/")[1]
            if "/status/" in parsed.path:
                with lock:
                    active += 1
                    peak = max(active, peak)
                    if active == 4:
                        full.set()
                try:
                    self.release.wait(5)
                    return details[parsed.path.rsplit("/", 1)[1]].replace("ExampleUser", handle)
                finally:
                    with lock:
                        active -= 1
            if parsed.hostname == "nitter.gq":
                all_mirrors.wait(3)
                return timeline.replace("ExampleUser", handle)
            return "<html></html>"

        with patch.object(collector, "fetch_html", side_effect=fetch):
            self.start(collector.collect_originals, "First\nSecond\nThird\nFourth", account_concurrency=4)
            self.assertTrue(full.wait(4))
            result = self.finish()
        self.assertEqual(peak, 4)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([a["result"]["username"] for a in result["accounts"]], ["First", "Second", "Third", "Fourth"])

    def test_retry_inherits_limit_and_includes_unknown_but_not_legacy_or_zero_followers(self):
        def collect(profile, *args, **kwargs):
            result = fake_result(profile, *args, **kwargs)
            if profile.endswith("/First"):
                result["followers_count"] = 0
            if profile.endswith("/Second"):
                result["followers_count"] = None
            return result

        self.start(collect, account_concurrency=3)
        job = self.finish()
        self.assertEqual(job["status"], "completed")
        retry = self.manager.retry(self.job_id)
        result = self.manager.wait(retry["id"], 5)
        self.assertEqual(result["account_concurrency"], 3)
        self.assertEqual([a["username"] for a in result["accounts"]], ["Second"])

    def test_rejects_invalid_limits_before_starting(self):
        manager = JobManager(self.root / "state", fake_result)
        for value in (0, 5, 1.5, "2", True, None):
            with self.subTest(value=value), self.assertRaises(CollectorError):
                manager.start("ExampleUser", 10, self.root / "out", account_concurrency=value)
        self.assertFalse((self.root / "out").exists())
