"""Only exact, account-matched follower snapshots belong in account summaries."""
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import collector
from batch import render_exports
from test_v2 import Dataset, native_html, record, mirror_html
from x_traffic import native_payloads, parse_mirror_page, parse_native_profile


def payload(node):
    return '<script>r={kind:"Result.Ok",value:' + json.dumps(json.dumps(node)) + '};</script>'


def user(handle, value):
    return {"__typename": "User", "core": {"screen_name": handle},
            "relationship_counts": {"following": 222, "followers": value},
            "subscribers_count": 333}


def card(handle, count):
    return (f'<a class="profile-card-username">@{handle}</a><ul class="profile-statlist">'
            '<li class="following"><span class="profile-stat-num">111</span></li>'
            f'<li class="followers"><a href="/{handle}/followers">'
            f'<span class="profile-stat-num" title="{count}">54.3K</span></a></li></ul>')


class FollowerTests(unittest.TestCase):
    def test_match_handle_and_use_followers_not_following_or_subscribers(self):
        html = payload([user("Other", 8492), user("eXampleUser", 0)])
        self.assertEqual(parse_native_profile(html, "ExampleUser")[1], 0)
        legacy = {"__typename": "User", "legacy": {"screen_name": "ExampleUser", "followers_count": "1,234"}}
        self.assertEqual(parse_native_profile(payload(legacy), "exampleuser")[1], 1234)
        self.assertIsNone(parse_native_profile(html, "Unknown")[1])

    def test_reject_unknown_rounded_and_mismatched_counters(self):
        for invalid in (None, False, -2, "1,2", "54.3K", "1.2M", ""):
            with self.subTest(invalid=invalid):
                self.assertIsNone(parse_native_profile(payload(user("Target", invalid)), "Target")[1])
                self.assertIsNone(parse_mirror_page(card("Target", invalid), "Target")[2])
        for html in (card("Other", "54321"), card("Target", "54321").replace("/Target/", "/Other/")):
            self.assertIsNone(parse_mirror_page(html, "Target")[2])
        self.assertEqual(parse_mirror_page(card("tArGeT", "54,321"), "Target")[2], 54321)

    def run_capture(self, profile_value=None, author_value=None, mirror_value=None, *, mode="average", count=1):
        data = Dataset([record(0, views=0)])
        def fetch(url):
            response = data.fetch(url)
            if "/status/" in url:
                tweet = next(native_payloads(response))
                tweet["core"]["user_results"]["result"] = user("ExampleUser", author_value)
                return payload(tweet)
            if "nitter.gq" in url:
                return card("ExampleUser", mirror_value) + response
            return payload([user("Other", 5000), user("ExampleUser", profile_value)])

        with tempfile.TemporaryDirectory() as folder, patch.object(collector, "fetch_html", side_effect=fetch):
            result = collector.collect_originals("ExampleUser", count, Path(folder), capture_mode=mode)
            stored = Path(result["output_dir"]) / ("average.json" if mode == "average" else "posts.json")
            self.assertEqual(json.loads(stored.read_text(encoding="utf-8"))["followers_count"], result["followers_count"])
            self.assertEqual(len(data.requested), 4)  # Same two empty timelines, one mirror, one detail.
            return result

    def test_existing_pages_suffice_and_official_profile_has_priority(self):
        for mode in ("average", "full"):
            result = self.run_capture(0, 999, "54,321", mode=mode)
            self.assertEqual(result["followers_count"], 0)
            self.assertEqual(result["followers_source"], "x_profile")
            self.assertTrue(result["followers_fetched_at"])
            self.assertEqual(result["average_views"], 0)
        result = self.run_capture(None, 456, "54,321")
        self.assertEqual((result["followers_count"], result["followers_source"]), (456, "x_post"))

    def test_missing_metrics_do_not_mask_each_other_or_become_zero_in_exports(self):
        no_fans = self.run_capture()
        self.assertTrue(no_fans["complete"])
        self.assertIsNone(no_fans["followers_count"])
        no_mean = self.run_capture(mirror_value="54,321", count=2)
        self.assertFalse(no_mean["complete"])
        self.assertIsNone(no_mean["average_views"])
        self.assertEqual(no_mean["followers_count"], 54321)
        self.assertEqual(no_mean["followers_source"], "mirror")
        for result in (no_fans, no_mean):
            for mode in ("average", "full"):
                job = dict(accounts=[dict(username="ExampleUser", status=result["status"], result=result)],
                           capture_mode=mode, count=result["requested_count"])
                files = render_exports(job)
                row = next(csv.DictReader(io.StringIO(files["summary.csv"].lstrip("\ufeff"))))
                self.assertEqual(row["average_views"], "0.0" if result is no_fans else "")
                self.assertEqual(row["followers_count"], "" if result is no_fans else "54321")
                self.assertIn("<th>粉丝数</th>", files["report.html"])
                if result is no_mean:
                    self.assertIn("54,321（镜像快照）", files["report.html"])

    def test_follower_only_profile_survives_when_timeline_unavailable(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(collector, "fetch_html",
                return_value=payload(user("ExampleUser", 275))):
            result = collector.collect_originals("ExampleUser", 10, Path(folder))
            self.assertEqual(result["followers_count"], 275)
            self.assertEqual(result["status"], "partial")
            self.assertIsNone(result["average_views"])


class MirrorReferenceTests(unittest.TestCase):
    shell = '<script>window.__INITIAL_DATA__={}</script><link href="/entry-client-logged-out-app.js">'

    def capture(self, posts, *, count=2, mode="average", details=None, timeline=None):
        def fetch(url):
            if "nitter.gq" in url:
                return timeline if timeline is not None else mirror_html(posts)
            if "/status/" in url:
                item = (details or {}).get(url.split("/")[-1], self.shell)
                if isinstance(item, Exception):
                    raise item
                return item
            return self.shell
        with tempfile.TemporaryDirectory() as folder, patch.object(collector, "fetch_html", side_effect=fetch):
            return collector.collect_originals("ExampleUser", count, Path(folder), capture_mode=mode, browser_fallback=False)

    def test_shell_observations_are_reference_only_and_correctly_exported(self):
        posts = [record(0, is_reply=True), record(1, is_quote=True), record(2, is_repost=True),
                 record(3, views=100), record(4, views=203), record(5, views=999999)]
        for mode in ("average", "full"):
            result = self.capture(posts, mode=mode)
            self.assertFalse(result["complete"])
            self.assertIsNone(result["average_views"])
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["reference_average_views"], 151.5)
            self.assertEqual([p["mirror_views"] for p in result["posts"]], [100, 203])
            self.assertIn("JavaScript", result["posts"][0]["verification_error"])
            job = dict(accounts=[dict(username="ExampleUser", result=result, status="partial")],
                       capture_mode=mode, count=2)
            files = render_exports(job)
            row = next(csv.DictReader(io.StringIO(files["summary.csv"].lstrip("\ufeff"))))
            self.assertEqual(row["average_views"], "")
            self.assertEqual(row["reference_average_views"], "151.5")
            self.assertIn("151.50（镜像参考 · 未核实）", files["report.html"])
            self.assertIn("mirror_views", files["all_posts.csv"].splitlines()[0])

    def test_reference_never_blends_native_with_mirror_or_overrides_a_verified_mean(self):
        posts = [record(0, views=0), record(1, views=0)]
        details = {posts[0]["post_id"]: native_html(record(0, views=12))}
        mixed = self.capture(posts, details=details)
        self.assertEqual(mixed["reference_average_views"], 0)
        self.assertIsNone(mixed["average_views"])
        self.assertEqual(mixed["posts"][0]["views"], 12)
        details[posts[1]["post_id"]] = native_html(record(1, views=22))
        complete = self.capture(posts, details=details)
        self.assertEqual(complete["average_views"], 17)
        self.assertIsNone(complete["reference_average_views"])

    def test_no_reference_for_short_sample_missing_view_or_abbreviated_counter(self):
        for value in (None, "3.2K", "1,2", ""):
            result = self.capture([record(0, views=value), record(1), record(2)])
            self.assertIsNone(result["reference_average_views"])
        self.assertIsNone(self.capture([record(0)])["reference_average_views"])
        with_missing = self.capture([record(0), record(1)], details={
            record(0)["post_id"]: native_html(record(0, views=None))})
        self.assertIsNone(with_missing["reference_average_views"])

    def test_no_reference_after_rate_limit_or_before_coverage(self):
        posts = [record(0), record(1)]
        result = self.capture(posts, details={posts[0]["post_id"]: collector.FetchError("HTTP429", 429)})
        self.assertTrue(result["rate_limited"])
        self.assertIsNone(result["reference_average_views"])
        data = [record(0), record(1, pinned=True)]
        result = self.capture(data, timeline=mirror_html(data, next_page="loop"))
        self.assertFalse(result["coverage_complete"])
        self.assertIsNone(result["reference_average_views"])
