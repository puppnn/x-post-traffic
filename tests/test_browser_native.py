"""Synthetic X browser response tests. No network, browser or user session required."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analytics import analyze, analyze_average, is_native_verified, is_original
from x_traffic import (CollectorError, make_summary, markdown_table, parse_browser_detail,
                       parse_browser_profile, parse_native_profile)


def author(name="ExampleUser", followers="500"):
    return {"__typename": "User", "core": {"screen_name": name},
            "relationship_counts": {"following": 321, "followers": followers}}


def tweet(pid="42", name="ExampleUser", views="100"):
    return {"__typename": "Tweet", "rest_id": pid,
            "core": {"user_results": {"result": author(name)}},
            "details": {"created_at_ms": "1796875200000", "full_text": "Test content"},
            "counts": {"favorite_count": 1, "retweet_count": 0, "reply_count": 2},
            "views": {"count": views}}


def entry(node, **kw):
    return {"content": {"__typename": "TimelineTimelineItem", "itemContent": {
        "__typename": "TimelineTweet", "tweet_results": {"result": node}}}, **kw}


def profile(entries, pin=None):
    instructions = [{"__typename": "TimelineAddEntries", "entries": entries}]
    if pin:
        instructions.insert(0, {"__typename": "TimelinePinEntry", "entry": pin})
    user = {"__typename": "User", "id": "test",
            "profile_user_originals_timeline": {"timeline": {"instructions": instructions}}}
    return {"data": {"user_result_by_screen_name": {"result": user}}}


def detail(node):
    return {"data": {"tweet_result_by_rest_id": {"rest_id": "42", "result": node}}}


class BrowserNativeTests(unittest.TestCase):
    def test_conversation_only_requires_a_direct_focal_entry_with_bound_id(self):
        item = entry(tweet(), entryId="tweet-42")
        data = {"data": {"threaded_conversation_with_injections_v2": {"instructions": [
            {"type": "TimelineAddEntries", "entries": [item]}]}}}
        result, _ = parse_browser_detail(data, "ExampleUser", "42")
        self.assertEqual(result["views"], 100)
        item["entryId"] = "conversationthread-42"
        with self.assertRaises(CollectorError):
            parse_browser_detail(data, "ExampleUser", "42")
        item["entryId"] = "tweet-42"
        data["data"]["tweet_result_by_rest_id"] = {"result": {"__typename": "TweetTombstone"}}
        with self.assertRaises(CollectorError):
            parse_browser_detail(data, "ExampleUser", "42")

    def test_profile_matches_author_skips_promotions_and_keeps_pinned_order(self):
        sponsored = entry(tweet("98"))
        sponsored["content"]["itemContent"]["promotedMetadata"] = {}
        data = profile([entry(tweet("50")), entry(tweet("49", "OtherUser")), sponsored,
                        entry(tweet("97"), entryId="promoted-tweet-97"), entry(tweet("42"))],
                       pin=entry(tweet("42")))
        for posts, followers in (parse_browser_profile(data, "exampleuser", minimal=True),
                                 parse_native_profile('r={kind:"Result.Ok",value:' + json.dumps(data) + '}',
                                                      "exampleuser", minimal=True)):
            self.assertEqual([p["post_id"] for p in posts], ["50", "42"])
            self.assertEqual([p["pinned"] for p in posts], [False, True])
            self.assertEqual(followers, 500)
            self.assertTrue(all("source" not in p and "text" not in p and "likes" not in p for p in posts))

    def test_user_lookup_and_unrelated_profiles_are_separate(self):
        data = {"data": {"user_result_by_screen_name": {"result": author(followers=0)},
                         "other": {"user": author(followers=999)}}}
        self.assertEqual(parse_browser_profile(data, "exampleuser"), ([], 0))
        self.assertEqual(parse_browser_profile(data, "unknown"), ([], None))
        data = profile([entry(tweet())])
        data["data"]["user_result_by_screen_name"]["result"].update(author("Other"))
        self.assertEqual(parse_browser_profile(data, "ExampleUser"), ([], None))

    def test_module_quoted_tweet_is_not_an_independent_timeline_item(self):
        parent = tweet()
        parent["quoted_tweet_results"] = {"result": tweet("75")}
        parent["unrelated"] = entry(tweet("77"))
        other = entry(tweet("80"), promotedMetadata={"ad": True})
        module = {"__typename": "TimelineEntry", "content": {"__typename": "TimelineTimelineModule", "items": [
            {"item": {"itemContent": entry(parent)["content"]["itemContent"]}}, other]}}
        posts, _ = parse_browser_profile(profile([module]), "ExampleUser")
        self.assertEqual([p["post_id"] for p in posts], ["42"])
        self.assertTrue(posts[0]["is_quote"])
        self.assertFalse(is_original(posts[0]))

    def test_detail_ignores_nested_tweets_wrong_author_wrong_id_and_partial_objects(self):
        parent = tweet("80")
        parent["quoted_tweet_results"] = {"result": tweet()}
        partial = tweet()
        del partial["counts"]["reply_count"]
        bad_time = tweet()
        bad_time["details"]["created_at_ms"] = "bad"
        ad = dict(tweet(), promoted_metadata={})
        mismatch = detail(tweet())
        mismatch["data"]["tweet_result_by_rest_id"]["rest_id"] = "999"
        for value in (None, {}, detail(parent), detail(tweet(name="Other")), detail(partial), detail(ad),
                      detail(bad_time), mismatch, detail({"__typename": "TweetTombstone"})):
            with self.subTest(value=value):
                if value:
                    value["data"]["threaded_conversation_with_injections_v2"] = entry(tweet())
                with self.assertRaises(CollectorError):
                    parse_browser_detail(value, "ExampleUser", "42")
        posts, _ = parse_browser_profile(profile([entry(partial), entry(bad_time)]), "ExampleUser")
        self.assertEqual(posts, [])

    def test_legacy_author_date_and_visibility_wrapper(self):
        node = tweet()
        node["legacy"] = dict(node.pop("counts"), created_at="Thu Dec 10 04:00:00 +0000 2026", full_text="Legacy")
        del node["details"]
        node["core"]["user_results"]["result"] = {
            "core": {"name": "A"}, "legacy": {"screen_name": "ExampleUser", "followers_count": "800"}}
        data = {"data": {"tweetResult": {"result": {"__typename": "TweetWithVisibilityResults", "tweet": node}}}}
        post, followers = parse_browser_detail(data, "exampleuser", "42")
        self.assertEqual(followers, 800)
        self.assertTrue(post["native_profile_complete"])
        self.assertEqual(post["published_at"], "2026-12-10T12:00:00+08:00")
        self.assertEqual((post["text"], post["likes"], post["views"]), ("Legacy", 1, 100))
        self.assertNotIn("source", post)

    def test_views_must_be_exact_and_zero_is_preserved(self):
        for value, expected in ((True, None), (False, None), ("1.2K", None), ("3,42", None), ("", None),
                                (None, None), (-1, None), ("0", 0), ("71234", 71234)):
            with self.subTest(value=value):
                post, _ = parse_browser_detail(detail(tweet(views=value)), "ExampleUser", "42", minimal=True)
                self.assertEqual(post["views"], expected)
                self.assertNotIn("text", post)
                post.update(source="x_browser_detail", verification_method="browser_detail_native")
                self.assertEqual(analyze_average([post], 1)["average_views"], expected)

    def test_browser_proof_is_bound_to_source_and_classification(self):
        for source, method in (("x_browser_profile", "browser_profile_native"),
                               ("x_browser_detail", "browser_detail_native")):
            post, _ = parse_browser_detail(detail(tweet()), "ExampleUser", "42")
            post.update(source=source, verification_method=method)
            self.assertTrue(is_native_verified(post))
            self.assertEqual(analyze([post], 1)["average_views"], 100)
            summary = make_summary([post])
            self.assertEqual(summary["verified_posts"], 1)
            report = markdown_table(dict(posts=[post], schema_version=2, summary=summary, username="ExampleUser",
                                         finished_at="", warnings=[], average_views=100, scope="originals"))
            self.assertIn("X 浏览器", report)
            for change in (dict(source="mirror"), dict(verification_method="x_post_detail"),
                           dict(verification_method=None), dict(native_profile_complete=False),
                           dict(classification_verified=False), dict(is_reply=True), dict(is_quote=True),
                           dict(is_repost=True)):
                self.assertFalse(is_native_verified(dict(post, **change)))

    def test_browser_replies_quotes_and_reposts_are_excluded(self):
        for change in (dict(reply_to_results={"rest_id": "123"}), dict(quoted_status_result={"result": {}}),
                       dict(retweeted_status_results={"result": {}}), dict(legacy={"quoted_status_id": 123}),
                       dict(legacy={"retweeted_status_id": 123})):
            post, _ = parse_browser_detail(detail(dict(tweet(), **change)), "ExampleUser", "42")
            self.assertFalse(is_original(post))


if __name__ == "__main__":
    unittest.main()
