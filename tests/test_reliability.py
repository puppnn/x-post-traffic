"""Reliability regression using only synthetic pages and controlled transport failures."""
from pathlib import Path
import errno
import http.client
import json
import os
import mimetypes
import urllib.request
import socket
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import collector
from collector import FetchError, pagination_url, transport_failure
from x_traffic import CollectorError, number, native_payloads, parse_native_post, parse_native_timeline, SafeRedirect
from analytics import analyze
from batch import JobManager
from test_v2 import Dataset, record, mirror_html, native_html, fake_result
import test_v2 as v2_helpers
import local_server
import platform_support
from local_server import Dashboard


class PaginationTests(unittest.TestCase):
    def test_repost_only_final_page_releases_genuinely_needed_old_pin(self):
        recent = [record(i) for i in range(9)]
        pin = record(1000, pinned=True, views=400)
        data = [pin] + recent + [record(30 + i, is_repost=True) for i in range(3)]
        dataset = Dataset(data, per_page=10)
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=dataset.fetch):
            result = collector.collect_originals("ExampleUser", 10, Path(directory))
        self.assertTrue(result["complete"])
        self.assertTrue(result["timeline_exhausted"])
        self.assertIn(pin["post_id"], [p["post_id"] for p in result["posts"]])

    def test_query_only_next_link_keeps_account_path(self):
        self.assertEqual(pagination_url("https://nitter.gq", "ExampleUser", "?cursor=next",
                         current_url="https://nitter.gq/exampleuser?cursor=old"),
                         "https://nitter.gq/ExampleUser?cursor=next")

    def test_account_case_slash_encoded_character_and_fragment(self):
        for href in ("/exampleuser?cursor=a", "/EXAMPLEUSER/?cursor=a#items",
                     "https://nitter.gq:443/%45xampleUser?cursor=a"):
            self.assertEqual(pagination_url("https://nitter.gq", "ExampleUser", href),
                             "https://nitter.gq/ExampleUser?cursor=a")

    def test_case_fix_does_not_weaken_origin_or_account_validation(self):
        for href in ("http://nitter.gq/ExampleUser?cursor=a", "https://other.example/ExampleUser?cursor=a",
                     "/OtherUser?cursor=a", "https://user:pass@nitter.gq/ExampleUser?cursor=a",
                     "https://nitter.gq:444/ExampleUser?cursor=a", "/ExampleUser%2fOther?cursor=a",
                     "/ExampleUser/../Other?cursor=a", "https://nitter.gq:invalid/ExampleUser"):
            with self.subTest(href=href), self.assertRaises(CollectorError):
                pagination_url("https://nitter.gq", "ExampleUser", href)

    def test_mixed_case_second_page_does_not_stop_at_four(self):
        dataset = Dataset([record(i) for i in range(14)], per_page=4)
        original = dataset.fetch
        def fetch(url):
            html = original(url)
            return html.replace('/ExampleUser?cursor=', '/eXAMPLEuSER/?cursor=')
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=fetch):
            result = collector.collect_originals("ExampleUser", 10, Path(directory))
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["posts"]), 10)

    def test_multiple_repost_only_pages_continue_with_new_cursor(self):
        data = [record(i, is_repost=i < 16) for i in range(30)]
        dataset = Dataset(data, per_page=4)
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=dataset.fetch):
            result = collector.collect_originals("ExampleUser", 10, Path(directory))
        self.assertTrue(result["complete"])
        self.assertEqual(result["posts"][0]["post_id"], data[16]["post_id"])

    def test_profile_pin_is_retained_before_frontier_calculation(self):
        data = [record(i) for i in range(15)]
        old_pin = record(1000, pinned=False, views=999999999)
        node = next(native_payloads(native_html(old_pin)))
        instruction = {"__typename": "TimelinePinEntry", "entry": {"content": {
            "__typename": "TimelineTweet", "tweet_results": {"result": node}}}}
        profile = '<script>x={kind:"Result.Ok",value:' + json.dumps(json.dumps(instruction)) + '};</script>'
        dataset = Dataset([old_pin] + data, per_page=10)
        original = dataset.fetch
        def fetch(url):
            return profile if url == "https://x.com/ExampleUser" else original(url)
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=fetch):
            result = collector.collect_originals("ExampleUser", 10, Path(directory))
        self.assertTrue(result["complete"])
        self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in data[:10]])

    def test_redirect_gate_rejects_credentials_ports_and_other_host_group(self):
        handler = SafeRedirect(allowed_hosts={"nitter.gq"})
        for url in ("https://x.com/ExampleUser", "https://nitter.gq:8080/ExampleUser",
                    "https://user:pass@nitter.gq/ExampleUser", "https://nitter.gq:bad/ExampleUser"):
            with self.subTest(url=url), self.assertRaises(CollectorError):
                handler.redirect_request(None, None, 302, "", {}, url)


class TransportTests(unittest.TestCase):
    def test_non_http_proxy_and_auth_header_are_redacted(self):
        text = collector.safe_error_text("socks5://u:EXAMPLE_ONLY_PASSWORD@proxy.example:1080")
        self.assertNotIn("EXAMPLE_ONLY_PASSWORD", text)
        self.assertNotIn("proxy.example", text)
        self.assertNotIn("DUMMY_CREDENTIAL", collector.safe_error_text("Proxy-Authorization: Basic DUMMY_CREDENTIAL"))

    def test_error_reason_is_classified_and_sensitive_url_is_redacted(self):
        error = transport_failure(urllib.error.URLError(
            "Tunnel connection failed: 502 Bad Gateway https://user:privatepw@proxy.example/path?token=privatekey"), "x.com")
        self.assertTrue(error.retryable)
        self.assertEqual(error.details["category"], "proxy_tunnel")
        self.assertEqual(error.details["proxy_http_status"], 502)
        self.assertNotIn("privatepw", str(error.details))
        self.assertNotIn("privatekey", str(error.details))

    def test_certificate_failure_is_not_retryable(self):
        error = transport_failure(urllib.error.URLError(ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED")), "x.com")
        self.assertFalse(error.retryable)
        self.assertEqual(error.details["category"], "tls_certificate")

    def test_dns_and_incomplete_response_categories(self):
        temporary = transport_failure(urllib.error.URLError(socket.gaierror(socket.EAI_AGAIN, "temporary")), "x.com")
        permanent = transport_failure(urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "not found")), "x.com")
        incomplete = transport_failure(http.client.IncompleteRead(b"abc", 6), "x.com")
        self.assertTrue(temporary.retryable)
        self.assertFalse(permanent.retryable)
        self.assertEqual(incomplete.details["category"], "incomplete_response")

    def collect_with_fault(self, fault, *, cancel_during_wait=False):
        data = [record(i) for i in range(12)]
        dataset = Dataset(data)
        original = dataset.fetch
        calls = []
        cancel = threading.Event()
        def fetch(url):
            if url.endswith('/status/' + data[1]["post_id"]):
                calls.append(url)
                error = fault(len(calls))
                if error:
                    raise error
            return original(url)
        def wait(seconds):
            if cancel_during_wait:
                cancel.set()
                return True
            return False
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=fetch), \
             patch.object(cancel, "wait", side_effect=wait):
            result = collector.collect_originals("ExampleUser", 10, Path(directory), cancel=cancel)
        return result, calls, data

    def test_transient_native_failure_recovers_without_changing_sample(self):
        result, calls, data = self.collect_with_fault(lambda n: FetchError("timeout", retryable=True,
                details={"category": "timeout"}) if n == 1 else None)
        self.assertTrue(result["complete"])
        self.assertEqual(len(calls), 2)
        self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in data[:10]])
        target = next(p for p in result["posts"] if p["post_id"] == data[1]["post_id"])
        self.assertEqual(target["verification_attempts"], 2)

    def test_retry_budget_three_then_preserve_missing_slot(self):
        result, calls, data = self.collect_with_fault(lambda n: FetchError("reset", retryable=True,
                details={"category": "connection", "errno": errno.ECONNRESET}))
        self.assertEqual(len(calls), 3)
        self.assertFalse(result["complete"])
        self.assertIsNone(result["average_views"])
        self.assertEqual([p["post_id"] for p in result["posts"]], [p["post_id"] for p in data[:10]])
        target = next(p for p in result["posts"] if p["post_id"] == data[1]["post_id"])
        self.assertEqual(target["verification_error_details"]["attempt"], 3)

    def test_access_denied_not_retried(self):
        result, calls, _ = self.collect_with_fault(lambda n: FetchError("HTTP403", 403))
        self.assertEqual(len(calls), 1)
        self.assertFalse(result["complete"])

    def test_cancel_interrupts_backoff_and_preserves_partial(self):
        result, calls, _ = self.collect_with_fault(lambda n: FetchError("timeout", retryable=True), cancel_during_wait=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result["average_views"])


def payload_html(node):
    return '<script>x={kind:"Result.Ok",value:' + json.dumps(json.dumps(node)) + '};</script>'


class NativeIntegrityTests(unittest.TestCase):
    def test_descriptive_view_statistics_use_one_known_value_pool(self):
        posts = [record(0, views=100), record(1, views=1000, source="mirror", classification_verified=False)]
        result = analyze(posts, 2)
        self.assertEqual(result["views_total"], 1100)
        self.assertEqual(result["views_median"], 550)
        self.assertEqual(result["views_max"], 1000)
        self.assertEqual(result["verified_count"], 1)
        self.assertIsNone(result["average_views"])

    def test_null_timeline_entries_do_not_abort_mirror_fallback(self):
        payload = {"instructions": [{"__typename": "TimelinePinEntry"},
                   {"__typename": "TimelineAddEntries", "entries": None},
                   {"__typename": "TimelineAddEntries", "entries": [None, {"content": {
                    "__typename": "TimelineTweet", "tweet_results": {"result": None}}}]}]}
        profile = payload_html(payload)
        self.assertEqual(parse_native_timeline(profile, "ExampleUser"), [])
        dataset = Dataset([record(i) for i in range(12)])
        original = dataset.fetch
        def fetch(url):
            return profile if "/status/" not in url and "nitter.gq" not in url else original(url)
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=fetch):
            result = collector.collect_originals("ExampleUser", 10, Path(directory))
        self.assertTrue(result["complete"])

    def test_empty_native_views_and_boolean_counts_are_unknown(self):
        for value in ("", "  ", True, False):
            node = next(native_payloads(native_html(record(0))))
            node["views"]["count"] = value
            post = parse_native_post(payload_html(node), "ExampleUser", node["rest_id"])
            self.assertIsNone(post["views"])
            post.update(source="x_original")
            self.assertIsNone(analyze([post], 1)["average_views"])
        self.assertIsNone(number(False))
        self.assertEqual(number(""), 0)  # Visible blank like/repost icons retain their legacy meaning.

    def test_analytics_rejects_boolean_and_invalid_count(self):
        self.assertIsNone(analyze([record(0, views=False)], 1)["average_views"])
        self.assertIsNone(analyze([record(0, views=-1)], 1)["views_max"])
        for count in (0, True):
            with self.assertRaises(ValueError):
                analyze([], count)

    def test_visibility_wrapper_null_note_and_string_timestamp(self):
        node = next(native_payloads(native_html(record(0))))
        node.pop("__typename")
        node.update(note_tweet=None, legacy=None)
        node["details"]["created_at_ms"] = "1796875200000"
        wrapped = {"__typename": "TweetWithVisibilityResults", "tweet": node}
        post = parse_native_post(payload_html(wrapped), "ExampleUser", node["rest_id"])
        self.assertEqual(post["views"], 100)
        self.assertTrue(post["published_at"].endswith("+08:00"))

    def test_missing_author_is_friendly_parse_failure(self):
        node = next(native_payloads(native_html(record(0))))
        node["core"] = None
        with self.assertRaises(CollectorError):
            parse_native_post(payload_html(node), "ExampleUser", node["rest_id"])

    def test_deleted_parent_and_variant_quote_repost_are_not_original(self):
        for field, value, expected in (("reply_to_results", {"result": {"__typename": "TweetTombstone"}}, "is_reply"),
                                       ("retweeted_status_results", {"result": {}}, "is_repost")):
            node = next(native_payloads(native_html(record(0))))
            node[field] = value
            post = parse_native_post(payload_html(node), "ExampleUser", node["rest_id"])
            self.assertTrue(post[expected])
        node = next(native_payloads(native_html(record(0))))
        node["details"]["is_quote_status"] = True
        self.assertTrue(parse_native_post(payload_html(node), "ExampleUser", node["rest_id"])["is_quote"])


class BatchReliabilityTests(unittest.TestCase):
    def test_export_warning_state_write_failure_never_changes_completed_status(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = JobManager(Path(directory) / "state", fake_result)
            job = manager.start("ExampleUser", 10, Path(directory) / "results")
            manager.wait(job["id"], 5)
            with patch("batch.write_exports", return_value=["summary.csv写入失败"]), \
                 patch.object(manager, "_save", side_effect=PermissionError("checkpoint temporarily locked")):
                errors = manager.refresh_exports(job["id"])
            self.assertTrue(errors)
            result = manager.snapshot(job["id"])
            self.assertEqual(result["status"], "completed")
            self.assertIn("export_state_warning", result)

    def test_history_stat_race_does_not_break_startup(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            identifier = "b" * 32
            path = folder / (identifier + ".json")
            path.write_text(json.dumps({"id": identifier, "status": "completed", "created_at": "2026-12-10", "accounts": []}), encoding="utf-8")
            original_stat = Path.stat
            def stat(p, *args, **kwargs):
                if p == path:
                    raise FileNotFoundError("simulated race")
                return original_stat(p, *args, **kwargs)
            with patch.object(Path, "stat", stat):
                manager = JobManager(folder, fake_result)
            self.assertEqual(manager.snapshot(identifier)["status"], "completed")

    def test_first_rate_limit_propagates_from_collector_to_batch(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(collector, "fetch_html", side_effect=FetchError("HTTP429", 429)) as fetch:
            manager = JobManager(Path(directory) / "state", collector.collect_originals)
            job = manager.start("ExampleUser\nOtherAccount", 10, Path(directory) / "results", account_concurrency=1)
            result = manager.wait(job["id"], 5)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(result["stop_reason"], "rate_limited")

    def test_first_request_rate_limit_stops_later_accounts(self):
        called = []
        def limited(profile, *args, **kwargs):
            called.append(profile)
            raise FetchError("HTTP429", 429)
        with tempfile.TemporaryDirectory() as directory:
            manager = JobManager(Path(directory) / "state", limited)
            job = manager.start("FirstAccount\nSecondAccount\nThirdAccount", 10, Path(directory) / "results",
                                capture_mode="full", account_concurrency=1)
            result = manager.wait(job["id"], 5)
            self.assertEqual(len(called), 1)
            self.assertEqual(result["stop_reason"], "rate_limited")
            self.assertNotIn(result["status"], {"running", "queued"})

    def test_locked_csv_does_not_abort_remaining_accounts(self):
        original_replace = Path.replace
        def replace(path, target):
            if Path(target).name == "summary.csv":
                raise PermissionError("simulated Excel lock")
            return original_replace(path, target)
        with tempfile.TemporaryDirectory() as directory, patch.object(Path, "replace", replace):
            manager = JobManager(Path(directory) / "state", fake_result)
            job = manager.start("FirstAccount\nSecondAccount\nThirdAccount", 10, Path(directory) / "results", capture_mode="full")
            result = manager.wait(job["id"], 5)
            self.assertEqual([a["status"] for a in result["accounts"]], ["completed"] * 3)
            self.assertTrue(any("summary.csv" in x for x in result["export_warnings"]))
            self.assertTrue((Path(result["output_dir"]) / "all_posts.csv").is_file())
            saved = json.loads((Path(directory) / "state" / (job["id"] + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "completed")

    def test_initial_state_write_failure_does_not_leave_phantom_active_job(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = JobManager(Path(directory) / "state", fake_result)
            with patch.object(manager, "_save", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    manager.start("ExampleUser", 10, Path(directory) / "results")
            self.assertIsNone(manager.active_id())

    def test_worker_state_failure_becomes_terminal(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = JobManager(Path(directory) / "state", fake_result)
            original = manager._save
            calls = []
            def save(job):
                calls.append(1)
                if len(calls) == 2:
                    raise PermissionError("worker checkpoint locked")
                original(job)
            with patch.object(manager, "_save", side_effect=save):
                job = manager.start("ExampleUser", 10, Path(directory) / "results")
                result = manager.wait(job["id"], 5)
            self.assertEqual(result["status"], "failed")
            self.assertIsNone(manager.active_id())
            self.assertIsNone(result["current_username"])

    def test_latest_history_not_selected_by_random_uuid_and_recovery_is_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for i in range(45):
                identifier = f"{45 - i:032x}"
                job = {"id": identifier, "status": "running" if i == 44 else "completed",
                       "created_at": f"2026-12-10T12:{i:02}:00+08:00", "accounts": [], "message": ""}
                path = folder / (identifier + ".json")
                path.write_text(json.dumps(job), encoding="utf-8")
                os.utime(path, (1700000000 + i, 1700000000 + i))
            manager = JobManager(folder, fake_result)
            latest = manager.snapshot(f"{1:032x}")
            self.assertEqual(latest["status"], "cancelled")
            saved = json.loads((folder / (f"{1:032x}" + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "cancelled")
            self.assertIsNotNone(saved["finished_at"])


class ApiReliabilityTests(unittest.TestCase):
    setUp = v2_helpers.LocalApiTests.setUp
    tearDown = v2_helpers.LocalApiTests.tearDown
    request = v2_helpers.LocalApiTests.request

    def test_static_javascript_mime_is_independent_of_registry(self):
        with patch.object(mimetypes, "guess_type", return_value=("text/plain", None)):
            with urllib.request.urlopen(self.base + "/app.js", timeout=3) as response:
                self.assertEqual(response.headers.get_content_type(), "application/javascript")
                self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")

    def test_shutdown_state_blocks_new_jobs(self):
        self.dashboard.shutting_down.set()
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request("/api/jobs", {"profiles": "ExampleUser", "count": 10})
        self.assertEqual(error.exception.code, 409)
        self.assertIsNone(self.dashboard.manager.active_id())

    def test_locked_export_can_be_regenerated_without_scraping_again(self):
        job = self.request("/api/jobs", {"profiles": "ExampleUser", "count": 10,
                                      "output_root": str(self.root / "results")})["job"]
        self.dashboard.manager.wait(job["id"], 5)
        original_replace = Path.replace
        def replace(path, target):
            if Path(target).name == "summary.csv":
                raise PermissionError("locked")
            return original_replace(path, target)
        endpoint = self.base + "/api/jobs/" + job["id"] + "/export?format=summary.csv"
        headers = {"X-Session-Token": self.dashboard.token}
        previous_message = self.dashboard.manager.snapshot(job["id"])["message"]
        # A browser download must not need to replace an Excel-locked disk copy or save state.
        with patch.object(Path, "replace", side_effect=PermissionError("all writes blocked")) as writes:
            with urllib.request.urlopen(urllib.request.Request(endpoint, headers=headers), timeout=3) as response:
                self.assertIn(b"ExampleUser", response.read())
            writes.assert_not_called()
        self.assertEqual(self.dashboard.manager.snapshot(job["id"])["message"], previous_message)
        with urllib.request.urlopen(urllib.request.Request(endpoint, headers=headers), timeout=3) as response:
            self.assertIn(b"ExampleUser", response.read())
        self.assertEqual(self.dashboard.manager.snapshot(job["id"])["status"], "completed")

    def test_macos_picker_timeout_returns_readable_api_error(self):
        import subprocess
        with patch.object(sys, "platform", "darwin"), \
             patch.object(platform_support.subprocess, "run", side_effect=subprocess.TimeoutExpired("osascript", 180)), \
             self.assertRaises(urllib.error.HTTPError) as error:
            self.request("/api/choose-folder", {})
        body = json.load(error.exception)
        self.assertIn("超时", body["error"])

    def test_slow_browser_open_does_not_block_http_server(self):
        dashboard = Dashboard(ROOT / "web_assets", self.root / "other-state")
        release = threading.Event()
        with patch.object(local_server.webbrowser, "open", side_effect=lambda url: release.wait(5)):
            thread = threading.Thread(target=dashboard.serve, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{dashboard.port}/", timeout=1) as response:
                    self.assertEqual(response.status, 200)
            finally:
                release.set()
                dashboard.shutdown()
                thread.join(3)


if __name__ == "__main__":
    unittest.main()
