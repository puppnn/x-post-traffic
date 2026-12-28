"""Light capture keeps strict selection and native proof, without full payloads."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import collector
from analytics import analyze_average, is_native_verified
from batch import JobManager, render_exports
from test_v2 import Dataset, fake_result, native_html, record
from x_traffic import CollectorError, native_payloads


class ProfileDataset(Dataset):
    def __init__(self, posts, native_changes=None):
        super().__init__(posts, per_page=20)
        self.native_changes = native_changes or {}

    def fetch(self, url):
        if "/status/" in url or "nitter.gq" in url:
            return super().fetch(url)
        self.requested.append(url)
        entries = []
        for post in self.posts:
            node = next(native_payloads(native_html(post)))
            node["details"]["created_at_ms"] = 1796894400000
            self.native_changes.get(post["post_id"], lambda node: None)(node)
            entries.append({"content": {"__typename": "TimelineTweet", "tweet_results": {"result": node}}})
        payload = {"__typename": "TimelineAddEntries", "entries": entries}
        return '<script>r={kind:"Result.Ok",value:' + json.dumps(json.dumps(payload)) + '};</script>'


class AverageModeTests(unittest.TestCase):
    def collect(self, dataset, directory, mode="average", count=10):
        with patch.object(collector, "fetch_html", side_effect=dataset.fetch):
            return collector.collect_originals("ExampleUser", count, Path(directory), capture_mode=mode)

    def test_native_reuse_matches_full_mean_and_reduces_requests(self):
        posts = [record(i) for i in range(12)]
        with tempfile.TemporaryDirectory() as directory:
            light_data, full_data = ProfileDataset(posts), ProfileDataset(posts)
            light = self.collect(light_data, directory)
            full = self.collect(full_data, directory, "full")
            self.assertTrue(light["complete"] and full["complete"])
            self.assertEqual(light["average_views"], full["average_views"])
            self.assertEqual([p["post_id"] for p in light["posts"]], [p["post_id"] for p in full["posts"]])
            self.assertEqual(light["requests_used"], 2)
            self.assertEqual(full["requests_used"], 12)
            self.assertEqual(light["profile_native_reused"], 10)
            self.assertTrue(all(is_native_verified(p) and p["source"] == "x_profile" for p in light["posts"]))
            self.assertTrue(all(p["source"] == "x_original" for p in full["posts"]))

    def test_minimal_payload_storage_and_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.collect(ProfileDataset([record(i) for i in range(10)]), directory)
            self.assertEqual([p.name for p in Path(result["output_dir"]).iterdir()], ["average.json"])
            for post in result["posts"]:
                for key in ("text", "likes", "reposts", "replies", "quotes", "bookmarks", "evidence", "discovery_snapshot"):
                    self.assertNotIn(key, post)
            for key in ("views_median", "engagement_rate_median", "likes_total", "coverage_days"):
                self.assertNotIn(key, result["analysis"])

    def test_separate_native_snapshot_prevents_mirror_views_being_reused(self):
        posts = [record(i) for i in range(10)]
        dataset = ProfileDataset(posts)
        native_fetch = dataset.fetch
        def fetch(url):
            response = native_fetch(url)
            if "nitter.gq" in url:
                response = response.replace("100</span>", "9999999</span>")
            return response
        with tempfile.TemporaryDirectory() as directory, patch.object(dataset, "fetch", side_effect=fetch):
            result = self.collect(dataset, directory)
            self.assertEqual(result["posts"][0]["views"], 100)
            self.assertEqual(result["average_views"], 104.5)

    def test_partial_profile_or_missing_views_falls_back_to_detail(self):
        for change in (lambda node: node["details"].pop("full_text"),
                       lambda node: node["details"].pop("created_at_ms"),
                       lambda node: node["counts"].pop("reply_count"),
                       lambda node: node.update(views={"count": None}),
                       lambda node: node.update(views={"count": True})):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                posts = [record(i) for i in range(10)]
                result = self.collect(ProfileDataset(posts, {posts[0]["post_id"]: change}), directory)
                self.assertTrue(result["complete"])
                self.assertEqual(result["profile_native_reused"], 9)
                self.assertEqual(result["requests_used"], 3)
                self.assertEqual(result["posts"][0]["source"], "x_original")

    def test_missing_views_not_replaced_by_older_or_mirror(self):
        posts = [record(i, views=None if i == 2 else 100) for i in range(11)]
        with tempfile.TemporaryDirectory() as directory:
            result = self.collect(ProfileDataset(posts), directory)
            self.assertFalse(result["complete"])
            self.assertIsNone(result["average_views"])
            self.assertEqual(result["analysis"]["known_views_count"], 9)
            self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in posts[:10]])

    def test_exclusions_and_old_pinned_do_not_change_selection(self):
        posts = [record(i) for i in range(15)]
        posts[0]["is_repost"] = True
        posts[1]["is_reply"] = True
        posts[2]["is_quote"] = True
        posts.append(record(1000, pinned=True))
        with tempfile.TemporaryDirectory() as directory:
            result = self.collect(ProfileDataset(posts), directory)
            self.assertTrue(result["complete"])
            self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in posts[3:13]])

    def test_only_explicit_native_proof_counts_and_zero_is_valid(self):
        post = record(0, source="x_profile", views=0, native_profile_complete=True)
        self.assertFalse(analyze_average([post], 1)["complete"])
        post["verification_method"] = "x_profile_native"
        self.assertEqual(analyze_average([post], 1)["average_views"], 0)
        post["source"] = "mirror"
        self.assertFalse(analyze_average([post], 1)["complete"])

    def test_job_default_exports_and_mode_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            manager = JobManager(folder / "state", fake_result)
            job = manager.start("ExampleUser", 10, folder / "results")
            job = manager.wait(job["id"], 5)
            self.assertEqual(job["capture_mode"], "average")
            self.assertEqual([p.name for p in Path(job["output_dir"]).iterdir()], ["summary.csv"])
            header = render_exports(job, "summary.csv")["summary.csv"].splitlines()[0].lstrip("\ufeff")
            self.assertEqual(header, "username,average_views,followers_count,reference_average_views,followers_source,requested_count,status")
            with self.assertRaises(CollectorError):
                manager.start("ExampleUser", 10, folder / "results", capture_mode="invalid")

    def test_retries_preserve_modes_and_old_jobs_remain_full(self):
        for mode in ("average", "full"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                manager = JobManager(folder / "state", fake_result)
                job = manager.start("GoodAccount\nBadAccount", 10, folder / "results", capture_mode=mode)
                manager.wait(job["id"], 5)
                retry = manager.retry(job["id"])
                retry = manager.wait(retry["id"], 5)
                self.assertEqual(retry["capture_mode"], mode)
                self.assertEqual([a["username"] for a in retry["accounts"]], ["BadAccount"])
                if mode == "full":
                    manager.jobs[job["id"]].pop("capture_mode")
                    legacy = manager.retry(job["id"])
                    legacy = manager.wait(legacy["id"], 5)
                    self.assertEqual(legacy["capture_mode"], "full")

    def test_collector_default_is_light_even_with_detail_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            dataset = Dataset([record(i) for i in range(10)], per_page=20)
            with patch.object(collector, "fetch_html", side_effect=dataset.fetch):
                result = collector.collect_originals("ExampleUser", 10, Path(directory))
            self.assertTrue(result["complete"])
            self.assertEqual(result["capture_mode"], "average")
            self.assertEqual(result["profile_native_reused"], 0)
            self.assertTrue(all("text" not in post and "likes" not in post for post in result["posts"]))


if __name__ == "__main__":
    unittest.main()
