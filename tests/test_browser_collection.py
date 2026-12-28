"""End-to-end source selection using synthetic public pages and an isolated fake renderer."""
import asyncio
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collector
from analytics import is_native_verified
from batch import JobManager
from official_browser import BrowserReadError, OfficialBrowser, response_operation, unavailable_result
from test_browser_native import tweet, profile, entry
from test_v2 import record, mirror_html
from x_traffic import parse_browser_profile, parse_browser_detail

SHELL = '<script>window.__INITIAL_DATA__={}</script><link href="/entry-client-logged-out-test.js">'


class BrowserCollectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.items = [record(i, views=999999) for i in range(13)]
        self.ids = [p["post_id"] for p in self.items]
        self.calls = []

    def pages(self, url):
        if "nitter.gq" in url:
            return mirror_html(self.items)
        return SHELL

    def read(self, handle, pid, *, minimal, **kwargs):
        self.calls.append(pid)
        if pid is None:
            return parse_browser_profile(profile([entry(tweet(pid, views=str(i))) for i, pid in enumerate(self.ids[:3])]),
                                         handle, minimal=minimal)
        i = self.ids.index(pid)
        node = tweet(pid, views=str(i))
        if i == 3:
            node["quoted_tweet_results"] = {"result": tweet("20")}
        data = {"data": {"tweet_result_by_rest_id": {"rest_id": pid, "result": node}}}
        return parse_browser_detail(data, handle, pid, minimal=minimal)

    def collect(self, mode="average", reader=None):
        with patch.object(collector, "fetch_html", side_effect=self.pages), \
                patch.object(OfficialBrowser, "read", side_effect=reader or self.read), \
                patch.object(OfficialBrowser, "close") as close:
            result = collector.collect_originals("ExampleUser", 10, self.root, capture_mode=mode)
            close.assert_called_once()
            return result

    def test_dynamic_profile_then_detail_excludes_hidden_quote(self):
        result = self.collect()
        self.assertTrue(result["complete"])
        self.assertEqual(result["average_views"], (sum(range(11)) - 3) / 10)
        self.assertIsNone(result["reference_average_views"])
        self.assertEqual(result["followers_source"], "x_browser_profile")
        self.assertEqual(result["followers_count"], 500)
        self.assertEqual(result["profile_native_reused"], 3)
        self.assertEqual(result["browser_pages"], 9)
        self.assertEqual([p["post_id"] for p in result["posts"]], self.ids[:3] + self.ids[4:11])
        self.assertTrue(all(is_native_verified(p) for p in result["posts"]))
        self.assertTrue(all("text" not in p and "likes" not in p for p in result["posts"]))
        self.assertFalse((Path(result["output_dir"]) / "evidence").exists())

    def test_complete_mode_projects_evidence_without_raw_browser_payloads(self):
        result = self.collect("full")
        self.assertTrue(result["complete"])
        for post in result["posts"]:
            self.assertEqual(post["source"], "x_browser_detail")
            path = Path(result["output_dir"]) / post["evidence"]
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["post_id"], post["post_id"])
            self.assertNotIn("core", saved)

    def test_static_profile_and_dynamic_details(self):
        def fetch(url):
            if "nitter.gq" in url:
                return mirror_html(self.items)
            return SHELL if "/status/" in url else "<html>profile</html>"
        with patch.object(collector, "fetch_html", side_effect=fetch), \
                patch.object(OfficialBrowser, "read", side_effect=self.read):
            result = collector.collect_originals("ExampleUser", 2, self.root)
        self.assertEqual(result["average_views"], 0.5)
        self.assertEqual(result["followers_source"], "x_browser_detail")
        self.assertEqual(self.calls.count(None), 0)

    def test_missing_browser_preserves_reference_and_never_creates_verified_mean(self):
        def unavailable(*args, **kwargs):
            raise BrowserReadError("浏览器不可用")
        result = self.collect(reader=unavailable)
        self.assertFalse(result["complete"])
        self.assertIsNone(result["average_views"])
        self.assertEqual(result["reference_average_views"], 999999)
        self.assertIn("浏览器不可用", result["warnings"])

    def test_browser_rate_limit_prevents_further_accounts_and_mirror_requests(self):
        manager = JobManager(self.root / "jobs")
        with patch.object(collector, "fetch_html", return_value=SHELL) as raw, \
                patch.object(OfficialBrowser, "read", side_effect=BrowserReadError("HTTP 429", 429)):
            job = manager.start("ExampleUser\nOtherUser", 10, self.root, account_concurrency=1)
            job = manager.wait(job["id"], 5)
        self.assertEqual(raw.call_count, 1)
        self.assertEqual(job["stop_reason"], "rate_limited")
        self.assertEqual(job["accounts"][1]["status"], "cancelled")

    def test_retry_can_enable_the_browser_for_an_old_or_disabled_batch(self):
        manager = JobManager(self.root / "jobs")
        with patch.object(collector, "fetch_html", side_effect=self.pages), \
                patch.object(OfficialBrowser, "read", side_effect=self.read) as browser:
            job = manager.start("ExampleUser", 10, self.root, browser_fallback=False)
            self.assertEqual(manager.wait(job["id"], 5)["status"], "partial")
            browser.assert_not_called()
            retry = manager.retry(job["id"], browser_fallback=True)
            self.assertEqual(manager.wait(retry["id"], 5)["status"], "completed")
            self.assertTrue(browser.called)

    def test_only_expected_x_operation_and_https_origin_are_accepted(self):
        self.assertEqual(response_operation("https://x.com/graphql/qid/UserOriginalsTimeline", detail=False),
                         "UserOriginalsTimeline")
        for url in ("http://x.com/TweetDetail", "https://x.com.example.org/TweetDetail",
                    "https://x.com:8443/TweetDetail", "https://name@x.com/TweetDetail",
                    "https://x.com/UserTweets", "https://x.com/Other"):
            self.assertIsNone(response_operation(url, detail=True))

    def test_cancel_before_navigation_never_opens_browser(self):
        obj = OfficialBrowser()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(BrowserReadError):
            obj.read("ExampleUser", minimal=True, cancel=stop, on_limit=lambda: None)
        obj.close()
        self.assertIsNone(obj._thread)

    def test_denied_profile_is_local_to_one_handle(self):
        obj = OfficialBrowser()
        obj._launch = AsyncMock(return_value=object())
        obj._navigate = AsyncMock(side_effect=[BrowserReadError("forbidden", 403), ([], 321)])
        def read(name):
            return obj.read(name, minimal=True, cancel=threading.Event(), on_limit=lambda: None)
        try:
            with self.assertRaises(BrowserReadError):
                read("ExampleUser")
            with self.assertRaises(BrowserReadError):
                read("exampleuser")
            self.assertEqual(read("OtherAccount"), ([], 321))
        finally:
            obj.close()
        self.assertFalse(obj._thread.is_alive())
        self.assertEqual(obj._navigate.await_count, 2)

    def test_inflight_browser_wait_stops_when_another_account_is_limited(self):
        obj = OfficialBrowser()
        limited = threading.Event()
        released = threading.Event()
        obj._launch = AsyncMock(return_value=object())
        async def wait(*args):
            limited.set()
            try:
                await asyncio.sleep(5)
            finally:
                released.set()
        obj._navigate = wait
        try:
            with self.assertRaises(BrowserReadError) as error:
                obj.read("ExampleUser", minimal=True, cancel=threading.Event(), on_limit=limited.set, limited=limited)
            self.assertEqual(error.exception.status, 429)
            self.assertTrue(released.wait(1))
        finally:
            obj.close()

    def test_unavailable_classification_ignores_nonfocal_objects(self):
        self.assertTrue(unavailable_result({"tweet_result_by_rest_id": {"result": {"__typename": "TweetTombstone"}}}, True))
        self.assertTrue(unavailable_result({"user_result_by_screen_name": {"result": None}}, False))
        self.assertFalse(unavailable_result({"tweet_result_by_rest_id": {"result": None}}, False))
        self.assertFalse(unavailable_result({"quote": {"__typename": "TweetTombstone"}}, True))
