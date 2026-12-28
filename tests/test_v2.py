"""v2 sample integrity, failure isolation and authenticated local API regression."""
import csv
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import collector
from analytics import analyze
from batch import JobManager, parse_profiles
from local_server import Dashboard
from app import state_root
from x_traffic import CollectorError, parse_native_post

BASE_ID = 2130883074468860319


def record(index, **changes):
    post = dict(post_id=str(BASE_ID - index * 4194304000), username="ExampleUser",
                views=100 + index, likes=3, reposts=2, replies=1, quotes=0, bookmarks=0,
                is_quote=False, is_reply=False, is_repost=False, pinned=False,
                source="x_original", classification_verified=True,
                text=f"Original post {index}", published_at="2026-12-10T12:00:00+08:00",
                fetched_at="2026-12-10T13:00:00+08:00")
    post.update(changes)
    post["url"] = f"https://x.com/ExampleUser/status/{post['post_id']}"
    return post


def native_html(post):
    node = {"__typename": "Tweet", "rest_id": post["post_id"],
            "core": {"user_results": {"result": {"core": {"screen_name": "ExampleUser"}}}},
            "details": {"full_text": post["text"]}, "counts": {
                "favorite_count": post["likes"], "retweet_count": post["reposts"],
                "reply_count": post["replies"], "quote_count": 0, "bookmark_count": 0},
            "views": {"count": None if post["views"] is None else str(post["views"])}}
    if post["is_quote"]:
        node["quoted_tweet_results"] = {"rest_id": "123456789"}
    if post["is_reply"]:
        node["reply_to_results"] = {"rest_id": "123456789"}
    if post["is_repost"]:
        node["retweeted_status_result"] = {"rest_id": "123456789"}
    return '<script>r={kind:"Result.Ok",value:' + json.dumps(json.dumps(node)) + '};</script>'


def mirror_html(posts, next_page=None):
    fragments = []
    for p in posts:
        flags = ("<div class=pinned>Pinned Tweet</div>" if p["pinned"] else "")
        flags += '<div class="quote"><a class=quote-link href="/Other/status/123">quote</a></div>' if p.get("mirror_quote", p["is_quote"]) else ""
        flags += '<div class=replying-to>Replying</div>' if p["is_reply"] else ""
        flags += '<div class=retweet-header>Retweeted</div>' if p["is_repost"] else ""
        stats = "".join('<span class=tweet-stat><span class=icon-container><span class="icon-' + icon + '"></span> ' +
                        str(p[key]) + "</span></span>" for icon, key in
                        (("views", "views"), ("heart", "likes"), ("retweet", "reposts"), ("comment", "replies")))
        fragments.append(f'<div class="timeline-item author-ExampleUser"><a class=tweet-link href="/ExampleUser/status/{p["post_id"]}#m"></a>' +
                         flags + '<div class=tweet-content>Mirror original</div><div class=tweet-stats>' + stats + '</div></div>')
    if next_page:
        fragments.append('<div class=show-more><a href="/ExampleUser?cursor=' + next_page + '">Load more</a></div>')
    return "<html>" + "".join(fragments) + "</html>"


class Dataset:
    def __init__(self, posts, per_page=8, fail_ids=()):
        self.posts = posts
        self.pages = [posts[i:i + per_page] for i in range(0, len(posts), per_page)]
        self.by_id = {p["post_id"]: p for p in posts}
        self.fail_ids = set(fail_ids)
        self.requested = []

    def fetch(self, url):
        self.requested.append(url)
        if "/status/" in url:
            pid = url.rsplit("/", 1)[1]
            if pid in self.fail_ids:
                raise CollectorError("模拟原帖网络失败")
            return native_html(self.by_id[pid])
        if "nitter.gq" in url:
            page = int(url.split("cursor=")[1]) if "cursor=" in url else 0
            return mirror_html(self.pages[page], str(page + 1) if page + 1 < len(self.pages) else None)
        return "<html>Profile without anonymous timeline</html>"


class V2CollectorTests(unittest.TestCase):
    def test_frozen_default_paths_are_portable_and_outside_resource_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with patch.object(sys, "frozen", True, create=True), \
                 patch.object(sys, "platform", "win32"), \
                 patch.object(sys, "executable", str(folder / "XPostTraffic.exe")), \
                 patch.object(sys, "_MEIPASS", str(folder / "_internal"), create=True):
                self.assertEqual(state_root(), folder / "data" / "jobs")
                self.assertEqual(collector.default_output_root(), folder / "data" / "results")

    def collect(self, dataset, count=10, cancel=None):
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=dataset.fetch):
            result = collector.collect_originals("ExampleUser", count, Path(directory), cancel=cancel, capture_mode="full")
            saved = json.loads((Path(result["output_dir"]) / "posts.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["average_views"], result["average_views"])
            return result

    def test_skip_repost_quote_reply_and_old_pin_then_fill_ten(self):
        posts = [record(i) for i in range(17)]
        posts[0]["is_repost"] = True
        posts[1]["is_quote"] = True
        posts[2]["is_reply"] = True
        posts[4].update(is_quote=True, mirror_quote=False)  # Mirror omitted the quote marker.
        old_pin = record(1000, pinned=True, views=999999999)
        dataset = Dataset([old_pin] + posts)
        result = self.collect(dataset)
        expected = [p for p in posts if not (p["is_repost"] or p["is_quote"] or p["is_reply"])][:10]
        self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in expected])
        self.assertEqual(result["average_views"], sum(p["views"] for p in expected) / 10)
        self.assertTrue(result["complete"])

    def test_missing_view_keeps_latest_ten_without_using_eleventh(self):
        posts = [record(i) for i in range(14)]
        posts[3]["views"] = None
        result = self.collect(Dataset(posts))
        self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in posts[:10]])
        self.assertIsNone(result["average_views"])
        self.assertEqual(result["analysis"]["known_views_count"], 9)
        self.assertFalse(result["complete"])

    def test_only_nine_is_incomplete(self):
        result = self.collect(Dataset([record(i) for i in range(9)]))
        self.assertEqual(len(result["posts"]), 9)
        self.assertIsNone(result["average_views"])

    def test_confirmed_zero_counts_in_denominator(self):
        posts = [record(i, views=0 if i == 0 else 100) for i in range(10)]
        result = self.collect(Dataset(posts))
        self.assertEqual(result["average_views"], 90)

    def test_failed_verification_does_not_replace_post(self):
        posts = [record(i) for i in range(13)]
        result = self.collect(Dataset(posts, fail_ids=[posts[1]["post_id"]]))
        self.assertEqual(len(result["posts"]), 10)
        self.assertIn(posts[1]["post_id"], [p["post_id"] for p in result["posts"]])
        self.assertIsNone(result["average_views"])

    def test_custom_n_one_fifty_two_hundred(self):
        for count in (1, 50, 200):
            with self.subTest(count=count):
                result = self.collect(Dataset([record(i) for i in range(count + 2)], per_page=20), count)
                self.assertTrue(result["complete"])
                self.assertEqual(result["average_views"], 100 + (count - 1) / 2)

    def test_cancel_saves_partial_without_formal_mean(self):
        event = threading.Event()
        dataset = Dataset([record(i) for i in range(12)])
        original = dataset.fetch
        def fetch(url):
            if "/status/" in url:
                event.set()
            return original(url)
        dataset.fetch = fetch
        result = self.collect(dataset, cancel=event)
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result["average_views"])

    def test_quoted_post_payload_is_detected(self):
        example = record(1, is_quote=True)
        post = parse_native_post(native_html(example), "ExampleUser", example["post_id"])
        self.assertTrue(post["is_quote"])


def fake_result(profile, count, output_root=None, cancel=None, event=lambda e: None, capture_mode="average",
                request_gate=None):
    username = profile.rsplit("/", 1)[-1]
    if username == "BadAccount":
        raise CollectorError("模拟账号不可公开读取")
    posts = [record(i) for i in range(count)]
    for post in posts:
        post["username"] = username
    analysis = analyze(posts, count)
    return dict(username=username, status="completed", requested_count=count, complete=True, capture_mode=capture_mode,
                average_views=analysis["average_views"], analysis=analysis, posts=posts,
                warnings=[], output_dir=str(output_root), started_at="2026-12-10T12:00:00+08:00",
                finished_at="2026-12-10T13:00:00+08:00")


class BatchTests(unittest.TestCase):
    def test_profile_dedup_and_invalid_input_isolation(self):
        result = parse_profiles("@ExampleUser\nhttps://x.com/exampleuser\nhttps://other.site/a\n@BadAccount")
        self.assertEqual(len(result["valid"]), 2)
        self.assertEqual(len(result["duplicates"]), 1)
        self.assertEqual(len(result["invalid"]), 1)

    def test_one_account_failure_does_not_destroy_other_and_retry_only_failed(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = JobManager(Path(directory) / "state", fake_result)
            job = manager.start("GoodAccount\nBadAccount\nOtherAccount", 10, Path(directory) / "results", capture_mode="full")
            result = manager.wait(job["id"], 5)
            self.assertEqual([a["status"] for a in result["accounts"]], ["completed", "failed", "completed"])
            self.assertEqual(result["status"], "partial")
            path = Path(result["output_dir"])
            with (path / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[1]["average_views"], "")
            retry = manager.retry(job["id"])
            retry = manager.wait(retry["id"], 5)
            self.assertEqual([a["username"] for a in retry["accounts"]], ["BadAccount"])
            self.assertTrue((path / "batch.json").exists())
            self.assertEqual(len(manager.history()), 2)

    def test_shutdown_does_not_auto_replay_old_running_job(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = {"id": "a" * 32, "status": "running", "message": "", "created_at": "2026-12-10",
                    "accounts": [{"status": "running"}]}
            (root / ("a" * 32 + ".json")).write_text(json.dumps(data), encoding="utf-8")
            manager = JobManager(root, fake_result)
            self.assertIsNone(manager.active_id())
            self.assertEqual(manager.snapshot("a" * 32)["status"], "cancelled")


class LocalApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        manager = JobManager(self.root / "state", fake_result)
        self.dashboard = Dashboard(ROOT / "web_assets", self.root / "state", manager=manager)
        self.thread = threading.Thread(target=self.dashboard.serve, kwargs={"open_browser": False}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.dashboard.port}"

    def tearDown(self):
        self.dashboard.shutdown()
        self.thread.join(3)
        self.directory.cleanup()

    def request(self, path, data=None, token=True, origin=None):
        headers = {"X-Session-Token": self.dashboard.token} if token else {}
        if origin:
            headers["Origin"] = origin
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, headers=headers,
                    data=json.dumps(data).encode() if data is not None else None)
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)

    def test_token_and_cross_origin_are_enforced(self):
        for token, origin in ((False, None), (True, "https://unrelated.example")):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request("/api/config", token=token, origin=origin)
            self.assertEqual(error.exception.code, 403)
        self.assertEqual(self.request("/api/config")["default_count"], 10)
        self.assertEqual(self.request("/api/config")["default_capture_mode"], "average")

    def test_create_get_export_and_invalid_count(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.request("/api/jobs", {"profiles": "GoodAccount", "count": True})
        job = self.request("/api/jobs", {"profiles": "GoodAccount", "count": 10,
                                      "output_root": str(self.root / "results")})["job"]
        self.dashboard.manager.wait(job["id"], 5)
        job = self.request("/api/jobs/" + job["id"])["job"]
        self.assertEqual(job["capture_mode"], "average")
        self.assertEqual(job["accounts"][0]["result"]["average_views"], 104.5)
        request = urllib.request.Request(self.base + "/api/jobs/" + job["id"] + "/export?format=summary.csv",
                                         headers={"X-Session-Token": self.dashboard.token})
        with urllib.request.urlopen(request, timeout=3) as response:
            self.assertIn(b"GoodAccount", response.read())
        with self.assertRaises(urllib.error.HTTPError):
            self.request("/api/jobs/" + job["id"] + "/export?format=../../anything")


if __name__ == "__main__":
    unittest.main()
