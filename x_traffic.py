"""Public X post traffic collector. No login, credentials or paid API required."""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import json
import re
import statistics
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable

from bs4 import BeautifulSoup

from analytics import is_native_verified

BEIJING = dt.timezone(dt.timedelta(hours=8))
ROOT = Path(__file__).resolve().parent
MIRRORS = ("https://nitter.gq",)
ALLOWED_HOSTS = {"x.com", "twitter.com", "www.x.com", "www.twitter.com", "nitter.gq"}
MAX_BYTES = 6_000_000
METRICS = ("views", "likes", "reposts", "replies", "quotes", "bookmarks")
NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, OSError, ValueError)


class CollectorError(Exception):
    """An actionable fetch, input or parsing failure."""


def now() -> str:
    return dt.datetime.now(BEIJING).isoformat(timespec="seconds")


def normalize_profile(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"@?[A-Za-z0-9_]{1,15}", value):
        name = value.lstrip("@")
    else:
        try:
            url = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
            port = url.port
        except ValueError as exc:
            raise CollectorError("主页链接格式不正确。") from exc
        if (url.scheme not in {"https", "http"} or url.username or url.password
                or url.hostname not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com",
                                        "mobile.twitter.com", "m.twitter.com"} or port):
            raise CollectorError("请输入 x.com / twitter.com 主页链接，或 @用户名。")
        parts = url.path.strip("/").split("/")
        if len(parts) != 1 or not re.fullmatch(r"[A-Za-z0-9_]{1,15}", parts[0]):
            raise CollectorError("需要账号主页链接，例如 https://x.com/KylieHopkinsX。")
        name = parts[0]
    if name.lower() in {"home", "explore", "search", "settings", "intent", "login", "i", "messages"}:
        raise CollectorError("这个地址是 X 功能页面，请输入账号主页。")
    return name


def snowflake_time(post_id: str) -> str:
    milliseconds = (int(post_id) >> 22) + 1288834974657
    return dt.datetime.fromtimestamp(milliseconds / 1000, BEIJING).isoformat(timespec="seconds")


def number(value, *, blank_as_zero=True) -> int | None:
    """Unknown values stay unknown; blank visible counters mean zero."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    text = str(value).strip().replace(",", "")
    if not text:
        return 0 if blank_as_zero else None
    return int(text) if re.fullmatch(r"\d+", text) else None


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts=None):
        self.allowed_hosts = frozenset(allowed_hosts or ALLOWED_HOSTS)
        super().__init__()

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            destination = urllib.parse.urlsplit(newurl)
            invalid = (destination.scheme != "https" or destination.hostname not in self.allowed_hosts or
                       destination.username is not None or destination.password is not None or
                       destination.port not in (None, 443))
        except ValueError:
            invalid = True
        if invalid:
            raise CollectorError("网页重定向到了预期站点以外，已停止该请求。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_html(url: str, timeout: float = 15) -> str:
    target = urllib.parse.urlsplit(url)
    if target.scheme != "https" or target.hostname not in ALLOWED_HOSTS:
        raise CollectorError("不支持的抓取地址。")
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        # One opener per call: concurrent requests do not share mutable session state.
        with urllib.request.build_opener(SafeRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise CollectorError("页面体积超过安全上限。")
            return raw.decode(response.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as exc:
        hint = {403: "访问被拒绝", 404: "账号/帖子不存在或不可公开访问",
                429: "请求被限流，请稍后再试", 451: "此网络无法访问"}.get(exc.code, "站点返回错误")
        raise CollectorError(f"{target.hostname}：HTTP {exc.code}，{hint}。") from exc
    except NETWORK_ERRORS as exc:
        # Avoid echoing arbitrary response bodies, proxy URLs or local environment details.
        raise CollectorError(f"{target.hostname}：网络连接失败或超时（{type(exc).__name__}）。") from exc


def native_payloads(html: str):
    """Decode JSON literals, never execute scripts found in public pages."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r'kind\s*:\s*["\']Result\.Ok["\']\s*,\s*value\s*:', html):
        try:
            value, _ = decoder.raw_decode(html[match.end():].lstrip())
            yield json.loads(value) if isinstance(value, str) else value
        except (json.JSONDecodeError, TypeError):
            continue


def walk_dicts(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_dicts(child)


def mapping(value):
    return value if isinstance(value, dict) else {}


def exact_counter(value) -> int | None:
    """Never expand a rounded label such as 54.3K into an invented exact count."""
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if len(text) <= 24 and re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", text):
            return int(text.replace(",", ""))
    return None


def _user_handle(user: dict):
    return (mapping(user.get("core")).get("screen_name") or
            mapping(user.get("legacy")).get("screen_name") or user.get("screen_name"))


def user_followers(user: dict, username: str) -> int | None:
    legacy = mapping(user.get("legacy"))
    handle = _user_handle(user)
    if not isinstance(handle, str) or handle.casefold() != username.casefold():
        return None
    for value in (mapping(user.get("relationship_counts")).get("followers"),
                  legacy.get("followers_count"), user.get("followers_count"),
                  mapping(user.get("public_metrics")).get("followers_count")):
        count = exact_counter(value)
        if count is not None:
            return count
    return None


def _tweet_author(tweet):
    user = mapping(mapping(mapping(tweet.get("core")).get("user_results")).get("result"))
    return user if user.get("__typename") in (None, "User") else {}


def _native_time(details, legacy):
    created = exact_counter(details.get("created_at_ms"))
    try:
        if created:
            return dt.datetime.fromtimestamp(created / 1000, BEIJING)
        raw = details.get("created_at") or legacy.get("created_at")
        if isinstance(raw, str):
            parsed = parsedate_to_datetime(raw)
            if parsed.tzinfo is not None:
                return parsed.astimezone(BEIJING)
    except (TypeError, ValueError, OSError, OverflowError):
        pass
    return None


def _promoted(node: dict) -> bool:
    return (any(node.get(key) is not None for key in ("promotedMetadata", "promoted_metadata")) or
            node.get("is_promoted") is True or
            str(node.get("entryId") or node.get("entry_id") or "").lower().startswith("promoted"))


def native_post(tweet: dict, username: str, *, minimal=False) -> dict | None:
    tweet = mapping(tweet)
    legacy = mapping(tweet.get("legacy"))
    details = mapping(tweet.get("details")) or legacy
    handle = _user_handle(_tweet_author(tweet))
    post_id = tweet.get("rest_id")
    if (not re.fullmatch(r"[0-9]{1,20}", str(post_id)) or not isinstance(handle, str) or
            handle.casefold() != username.casefold() or _promoted(tweet)):
        return None
    counts = mapping(tweet.get("counts")) or legacy
    created = _native_time(details, legacy)
    timestamp = created.isoformat(timespec="seconds") if created else snowflake_time(str(post_id))
    reply = mapping(tweet.get("reply_to_results"))
    post = {
        "post_id": str(post_id), "username": handle,
        "url": f"https://x.com/{handle}/status/{post_id}",
        "published_at": timestamp,
        "views": exact_counter(mapping(tweet.get("views")).get("count")),
        "is_reply": bool(details.get("in_reply_to_status_id_str") or
                         details.get("in_reply_to_status_id") or
                         legacy.get("in_reply_to_status_id_str") or legacy.get("in_reply_to_status_id") or
                         details.get("in_reply_to_user_id_str") or legacy.get("in_reply_to_user_id_str") or
                         details.get("in_reply_to_screen_name") or legacy.get("in_reply_to_screen_name") or
                         reply.get("rest_id") or reply.get("result")),
        "is_repost": any(bool(data.get(key)) for data in (tweet, legacy, details) for key in (
            "retweeted_status_result", "retweeted_status_results", "retweeted_tweet_results",
            "retweeted_status_id_str", "retweeted_status_id")),
        "is_quote": any(bool(data.get(key)) for data in (tweet, legacy, details) for key in (
            "quoted_tweet_results", "quoted_status_result", "quoted_status_results", "quoted_status_id_str",
            "quoted_status_id", "is_quote_status", "quoted_status_permalink")),
        "classification_verified": bool(mapping(tweet.get("counts")) or "favorite_count" in legacy),
        "native_profile_complete": (isinstance(details.get("full_text"), str) and created is not None and
                                    all(exact_counter(counts.get(key)) is not None
                                        for key in ("favorite_count", "retweet_count", "reply_count"))),
        "pinned": False,
    }
    if not minimal:
        note = mapping(mapping(mapping(tweet.get("note_tweet")).get("note_tweet_results")).get("result"))
        post["text"] = note.get("text") or details.get("full_text", "")
        for name, field in (("likes", "favorite_count"), ("reposts", "retweet_count"), ("replies", "reply_count"),
                            ("quotes", "quote_count"), ("bookmarks", "bookmark_count")):
            post[name] = number(counts.get(field), blank_as_zero=False)
    return post


def parse_native_post(html: str, username: str, post_id: str, *, minimal=False) -> dict:
    return parse_native_detail(html, username, post_id, minimal=minimal)[0]


def parse_native_detail(html: str, username: str, post_id: str, *, minimal=False) -> tuple[dict, int | None]:
    for payload in native_payloads(html):
        for node in walk_dicts(payload):
            if node.get("__typename") == "TweetWithVisibilityResults":
                node = dict(mapping(node.get("tweet")))
                node.setdefault("__typename", "Tweet")
            if node.get("__typename") == "Tweet" and str(node.get("rest_id")) == str(post_id):
                if not mapping(node.get("counts")) and "favorite_count" not in mapping(node.get("legacy")):
                    continue  # A partial reference is not a verified metric snapshot.
                post = native_post(node, username, minimal=minimal)
                if post is not None:
                    return post, user_followers(_tweet_author(node), username)
    if "entry-client-logged-out" in html and "__INITIAL_DATA__" in html and "tweet_results" not in html:
        raise CollectorError("X 仅返回需要 JavaScript 加载的页面，未提供可核实的原帖数据。")
    raise CollectorError("原帖未返回可解析的公开数据（可能要求登录或页面结构改变）。")


def parse_native_timeline(html: str, username: str, *, minimal=False) -> list[dict]:
    return parse_native_profile(html, username, minimal=minimal)[0]


def _tweet_result(container):
    """Unwrap only the intended result and visibility layer, never embedded tweets."""
    node = mapping(container)
    if _promoted(node):
        return {}
    node = mapping(node.get("result", node))
    if _promoted(node):
        return {}
    if node.get("__typename") == "TweetWithVisibilityResults":
        node = mapping(node.get("tweet"))
        if node and "__typename" not in node:
            node = dict(node, __typename="Tweet")
    return node if node.get("__typename") == "Tweet" else {}


def parse_browser_detail(payload: dict, username: str, post_id: str, *, minimal=False) -> tuple[dict, int | None]:
    """The conversation may contain the requested ID inside a quote or reply. Ignore it."""
    data = mapping(mapping(payload).get("data"))
    roots = [mapping(data[key]) for key in ("tweet_result_by_rest_id", "tweetResult", "tweet_result") if key in data]
    # Older TweetDetail responses can lack a direct root. Accept only the exact
    # top-level focal timeline entry, never a nested quote or conversation module.
    if not roots:
        instructions = mapping(data.get("threaded_conversation_with_injections_v2")).get("instructions")
        for step in instructions if isinstance(instructions, list) else []:
            step = mapping(step)
            if (step.get("__typename") or step.get("type")) != "TimelineAddEntries":
                continue
            entries = step.get("entries")
            for item in entries if isinstance(entries, list) else []:
                item = mapping(item)
                if item.get("entryId") != f"tweet-{post_id}" or _promoted(item):
                    continue
                content = mapping(item.get("content"))
                inner = mapping(content.get("itemContent"))
                if (inner.get("__typename") or inner.get("itemType")) == "TimelineTweet" and not (
                        _promoted(content) or _promoted(inner)):
                    roots.append(mapping(inner.get("tweet_results")))
    for container in roots:
        if "rest_id" in container and str(container["rest_id"]) != str(post_id):
            continue
        tweet = _tweet_result(container)
        if not tweet or str(tweet.get("rest_id")) != str(post_id):
            continue
        post = native_post(tweet, username, minimal=minimal)
        if post and post["classification_verified"] and post["native_profile_complete"]:
            return post, user_followers(_tweet_author(tweet), username)
    raise CollectorError("X 浏览器未返回与目标作者及帖子 ID 匹配的完整原帖数据。")


def _timeline_items(value):
    """Only walk timeline containers. Tweet payloads and recommendations are leaves."""
    if isinstance(value, list):
        for child in value:
            yield from _timeline_items(child)
    elif isinstance(value, dict) and not _promoted(value):
        kind = value.get("__typename") or value.get("itemType")
        if kind == "TimelineTweet":
            yield _tweet_result(value.get("tweet_results"))
        elif kind in (None, "TimelineEntry", "TimelineTimelineItem", "TimelineTimelineModule",
                      "TimelineModuleItem", "TimelineTimelineModuleItem", "TimelineItem", "TimelineModule"):
            for key in ("content", "itemContent", "item_content", "items", "item"):
                yield from _timeline_items(value.get(key))


def _add_instruction(posts, instruction, username, *, minimal, browser=False):
    followers = None
    kind = instruction.get("__typename") or instruction.get("type")
    if kind not in ("TimelinePinEntry", "TimelineAddEntries") or _promoted(instruction):
        return None
    pin = kind == "TimelinePinEntry"
    entries = [instruction.get("entry")] if pin else instruction.get("entries")
    for tweet in _timeline_items(entries):
        post = native_post(tweet, username, minimal=minimal)
        if not post:
            continue
        if followers is None:
            followers = user_followers(_tweet_author(tweet), username)
        if browser and not (post["native_profile_complete"] and post["classification_verified"]):
            continue
        pid = post["post_id"]
        post["pinned"] = pin or posts.get(pid, {}).get("pinned", False)
        posts[pid] = post
    return followers


def _newest(posts):
    return sorted(posts.values(), key=lambda p: int(p["post_id"]), reverse=True)


def parse_browser_profile(payload: dict, username: str, *, minimal=False) -> tuple[list[dict], int | None]:
    """Parse a single response from X's own profile or user lookup page."""
    data = mapping(mapping(payload).get("data"))
    posts = {}
    followers = None
    for key in ("user_result_by_screen_name", "user", "user_result", "user_results"):
        container = mapping(data.get(key))
        user = mapping(container.get("result", container))
        if not user or user.get("__typename") not in (None, "User"):
            continue
        handle = _user_handle(user)
        if handle is not None and (not isinstance(handle, str) or handle.casefold() != username.casefold()):
            continue
        if followers is None:
            followers = user_followers(user, username)
        # Anonymous timelines may have only a user ID. Bind every tweet to its own author.
        for path in ("profile_user_originals_timeline", "timeline_v2", "timeline"):
            timeline = mapping(user.get(path))
            instructions = mapping(timeline.get("timeline", timeline)).get("instructions")
            if not isinstance(instructions, list):
                continue
            for instruction in instructions:
                count = _add_instruction(posts, mapping(instruction), username, minimal=minimal, browser=True)
                if followers is None:
                    followers = count
    return _newest(posts), followers


def parse_native_profile(html: str, username: str, *, minimal=False) -> tuple[list[dict], int | None]:
    posts = {}
    followers = None
    for payload in native_payloads(html):
        for instruction in walk_dicts(payload):
            kind = instruction.get("__typename")
            if followers is None and (kind == "User" or (kind is None and "relationship_counts" in instruction)):
                followers = user_followers(instruction, username)
            if kind in {"TimelinePinEntry", "TimelineAddEntries"}:
                _add_instruction(posts, instruction, username, minimal=minimal)
    return _newest(posts), followers


def parse_mirror_timeline(html: str, username: str, *, minimal=False) -> tuple[list[dict], str | None]:
    return parse_mirror_page(html, username, minimal=minimal)[:2]


def mirror_followers(soup: BeautifulSoup, username: str) -> int | None:
    handle = soup.select_one(".profile-card-username")
    if not handle or handle.get_text(strip=True).lstrip("@").casefold() != username.casefold():
        return None
    counter = soup.select_one(".profile-statlist .followers .profile-stat-num")
    if counter is None:
        return None
    link = counter.find_parent("a", href=True)
    if link and link["href"].rstrip("/").casefold() != f"/{username.casefold()}/followers":
        return None
    count = exact_counter(counter.get("title"))
    return count if count is not None else exact_counter(counter.get_text(strip=True))


def parse_mirror_page(html: str, username: str, *, minimal=False) -> tuple[list[dict], str | None, int | None, bool]:
    soup = BeautifulSoup(html, "html.parser")
    posts = {}
    for item in soup.select(".timeline-item"):
        link = item.select_one("a.tweet-link")
        if not link or item.select_one(".retweet-header"):
            continue
        match = re.fullmatch(r"/([A-Za-z0-9_]{1,15})/status/(\d{1,20})(?:#.*)?", link.get("href", ""))
        if not match or match[1].lower() != username.lower():
            continue
        classes = item.get("class", [])
        content = item.select_one(".tweet-content")
        if not content:
            continue
        post = {
            "post_id": match[2], "username": match[1],
            "url": f"https://x.com/{match[1]}/status/{match[2]}",
            "published_at": snowflake_time(match[2]),
            "is_reply": bool(item.select_one(".replying-to")) or any(
                c in classes for c in ("thread-middle", "thread-last")),
            "is_repost": False, "pinned": bool(item.select_one(".pinned")),
            "is_quote": bool(item.select_one(".quote, .quote-link, .quote-unavailable")),
            "classification_verified": False,
        }
        icon = item.select_one(".tweet-stats .icon-views")
        mirror_views = exact_counter(icon.parent.get_text(" ", strip=True)) if icon else None
        post["mirror_views"] = mirror_views
        if not minimal:
            post.update(text=content.get_text(" ", strip=True), quotes=None, bookmarks=None, views=mirror_views)
            for metric, icon_class in (("likes", "icon-heart"), ("reposts", "icon-retweet"), ("replies", "icon-comment")):
                icon = item.select_one(".tweet-stats ." + icon_class)
                post[metric] = number(icon.parent.get_text(" ", strip=True)) if icon else None
        posts[post["post_id"]] = post
    next_link = soup.select_one(".show-more a[href*='cursor=']")
    has_entries = bool(posts) or soup.select_one(".timeline-item a.tweet-link[href]") is not None
    return (sorted(posts.values(), key=lambda p: int(p["post_id"]), reverse=True),
            next_link.get("href") if next_link else None, mirror_followers(soup, username), has_entries)


def mirror_has_entries(html: str) -> bool:
    return BeautifulSoup(html, "html.parser").select_one(".timeline-item a.tweet-link[href]") is not None


def collapsed_threads(html: str, username: str) -> list[str]:
    """Find thread roots whose middle replies were hidden by the public timeline."""
    soup = BeautifulSoup(html, "html.parser")
    roots = []
    for more in soup.select("a.more-replies-text"):
        for item in more.find_all_previous("div", class_="timeline-item"):
            if "thread-first" not in item.get("class", []):
                continue
            link = item.select_one("a.tweet-link")
            href = link.get("href", "") if link else ""
            match = re.fullmatch(r"/([A-Za-z0-9_]{1,15})/status/(\d+)(?:#.*)?", href)
            if match and match[1].lower() == username.lower():
                roots.append(f"/{username}/status/{match[2]}")
            break
    return list(dict.fromkeys(roots))


def make_summary(posts: list[dict]) -> dict:
    # The legacy collector also counts verified detail pages containing replies and quotes.
    result = {"post_count": len(posts), "verified_posts": sum(
        p.get("source") == "x_original" or is_native_verified(p) for p in posts)}
    for metric in METRICS:
        values = [p[metric] for p in posts if p.get(metric) is not None]
        result[metric + "_known_count"] = len(values)
        result[metric + "_total"] = sum(values) if values else None
    views = [p["views"] for p in posts if p.get("views") is not None]
    result["views_mean"] = statistics.mean(views) if views else None
    result["views_median"] = statistics.median(views) if views else None
    return result


def collect(profile: str, count: int = 10, include_replies: bool = False,
            output_root: Path | None = None, progress: Callable[[str], None] = print,
            cancel: threading.Event | None = None) -> dict:
    username = normalize_profile(profile)
    if not 1 <= count <= 50:
        raise CollectorError("抓取数量应为 1–50。")
    cancel = cancel or threading.Event()
    stamp = dt.datetime.now(BEIJING).strftime("%Y%m%d_%H%M%S_%f")
    run_dir = (output_root or ROOT / "results") / f"{username}_{stamp}"
    evidence = run_dir / "evidence"
    evidence.mkdir(parents=True, exist_ok=False)
    warnings, sources = [], []
    candidates = {}
    started = now()

    def eligible(post):
        return not post["is_repost"] and (include_replies or not post["is_reply"])

    def check_cancel():
        if cancel.is_set():
            raise CollectorError("抓取已取消；已保存的证据保留。")

    progress(f"正在读取 @{username} 的 X 主页…")
    for host in ("x.com", "twitter.com"):
        check_cancel()
        try:
            source = f"https://{host}/{username}"
            html = fetch_html(source)
            filename = f"profile_{host}.html"
            (evidence / filename).write_text(html, encoding="utf-8")
            found = parse_native_timeline(html, username)
            if not found:
                raise CollectorError("主页未返回公开时间线。")
            sources.append({"url": source, "fetched_at": now(), "evidence": f"evidence/{filename}"})
            for post in found:
                post.update(source="x_profile", fetched_at=now())
                candidates[post["post_id"]] = post
            break
        except CollectorError as exc:
            warnings.append(str(exc))

    # Anonymous X profiles can expose only a handful of entries. Mirrors supply pagination.
    mirror_ok = False
    reply_coverage_ok = True
    expanded_threads = set()
    for mirror in MIRRORS:
        page_url = mirror + "/" + username + ("/with_replies" if include_replies else "")
        seen_urls = set()
        for page in range(1, 7):
            check_cancel()
            if page_url in seen_urls:
                break
            seen_urls.add(page_url)
            progress(f"正在读取公开时间线，第 {page} 页…")
            try:
                html = fetch_html(page_url)
                filename = f"timeline_{page}.html"
                (evidence / filename).write_text(html, encoding="utf-8")
                found, next_href = parse_mirror_timeline(html, username)
                if not found:
                    raise CollectorError("公开镜像未返回帖子，可能不可用、账号受保护或正在验证访问。")
                if include_replies:
                    cutoff_posts = sorted((p for p in found if not p["pinned"]),
                                          key=lambda p: int(p["post_id"]), reverse=True)[:count]
                    cutoff = int(cutoff_posts[-1]["post_id"]) if len(cutoff_posts) == count else 0
                    for thread in collapsed_threads(html, username):
                        if thread in expanded_threads or int(thread.rsplit("/", 1)[1]) < cutoff:
                            continue
                        check_cancel()
                        expanded_threads.add(thread)
                        progress("正在展开帖子串中被折叠的回复…")
                        try:
                            thread_html = fetch_html(mirror + thread)
                            thread_posts, _ = parse_mirror_timeline(thread_html, username)
                            if not thread_posts:
                                raise CollectorError("折叠回复未能展开。")
                            thread_filename = f"thread_{thread.rsplit('/', 1)[1]}.html"
                            (evidence / thread_filename).write_text(thread_html, encoding="utf-8")
                            sources.append({"url": mirror + thread, "fetched_at": now(),
                                            "evidence": "evidence/" + thread_filename})
                            for thread_post in thread_posts:
                                thread_post["discovery_evidence"] = "evidence/" + thread_filename
                            found.extend(thread_posts)
                        except CollectorError as exc:
                            warnings.append(str(exc))
                            reply_coverage_ok = False
                fetched = now()
                sources.append({"url": page_url, "fetched_at": fetched, "evidence": f"evidence/{filename}"})
                mirror_ok = True
                for post in found:
                    post.update(source="mirror", fetched_at=fetched, evidence=f"evidence/{filename}")
                    old = candidates.get(post["post_id"])
                    if old:
                        post["pinned"] = post["pinned"] or old["pinned"]
                    candidates[post["post_id"]] = post
                enough = sum(eligible(p) and not p["pinned"] for p in candidates.values()) >= count
                if enough or not next_href:
                    break
                next_url = urllib.parse.urljoin(mirror, next_href)
                parsed = urllib.parse.urlsplit(next_url)
                if parsed.hostname != urllib.parse.urlsplit(mirror).hostname or parsed.path.rstrip("/") not in {
                    "/" + username, "/" + username + "/with_replies"}:
                    raise CollectorError("镜像分页地址异常，已停止分页。")
                page_url = next_url
            except CollectorError as exc:
                warnings.append(str(exc))
                break
        if mirror_ok:
            break

    selected = sorted((p for p in candidates.values() if eligible(p)),
                      key=lambda p: int(p["post_id"]), reverse=True)[:count]
    if not selected:
        raise CollectorError("没有取得可用推文。可能是受保护账号、登录限制或公开镜像不可用；没有生成虚假数据。")
    progress(f"已找到 {len(selected)} 条，正在逐条核实 X 原帖…")

    def verify(post):
        if cancel.is_set():
            return post
        try:
            html = fetch_html(post["url"])
            filename = "post_" + post["post_id"] + ".html"
            (evidence / filename).write_text(html, encoding="utf-8")
            original = parse_native_post(html, username, post["post_id"])
            if original["is_reply"] and not include_replies:
                post["exclude_after_verification"] = True
            post["discovery_snapshot"] = {key: post.get(key) for key in METRICS}
            post.update(original)
            post.update(source="x_original", fetched_at=now(), evidence="evidence/" + filename)
        except CollectorError as exc:
            post["verification_error"] = str(exc)
        return post

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        posts = list(executor.map(verify, selected))
    check_cancel()
    posts = [p for p in posts if not p.get("exclude_after_verification")]
    if any(p["source"] != "x_original" for p in posts):
        warnings.append("部分帖子未通过原帖核实；对应行保留发现时的数据，来源已逐条标明。")
    if len(posts) < count:
        warnings.append(f"仅取得 {len(posts)}/{count} 条，结果不完整。")
    if not mirror_ok:
        warnings.append("公开分页时间线不可用：只能报告 X 主页可见帖子，无法确认覆盖最近全部帖子。")
    warnings.append("公开时间线可能有缓存；原帖核实仅证明该帖当次指标，不保证镜像与登录后时间线完全同步。")
    result = {
        "schema_version": 1, "username": username, "profile_url": f"https://x.com/{username}",
        "requested_count": count, "include_replies": include_replies,
        "scope": "包含回复，排除纯转发；按发布时间排序" if include_replies else
                 "主帖（含引用帖），排除串内回复和纯转发；置顶帖按实际发布时间排序",
        "started_at": started, "finished_at": now(), "timezone": "Asia/Shanghai",
        "complete": len(posts) == count and mirror_ok and reply_coverage_ok,
        "timeline_sources": sources, "warnings": list(dict.fromkeys(warnings)),
        "summary": make_summary(posts), "posts": posts, "output_dir": str(run_dir.resolve()),
    }
    save_result(result, run_dir)
    progress("结果已保存：" + str(run_dir))
    return result


def csv_safe(value):
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value


def markdown_table(result: dict) -> str:
    lines = [f"# @{result['username']} 最近推文流量", "", f"抓取完成：{result['finished_at']}",
             "", "口径：" + result["scope"], "", "| 发布时间（北京） | 推文 | 浏览量 | 点赞 | 转发 | 回复 | 来源 |",
             "|---|---|---:|---:|---:|---:|---|"]
    for post in result["posts"]:
        title = re.sub(r"[\[\]\\|\n\r]", " ", post["text"])[:58]
        values = [str(post[key]) if post.get(key) is not None else "未知" for key in METRICS[:4]]
        source = "X 原帖" if post["source"] == "x_original" else "未核实：" + post["source"]
        if is_native_verified(post) and post["source"] != "x_original":
            source = {"x_profile": "X 主页", "x_browser_profile": "X 浏览器主页",
                      "x_browser_detail": "X 浏览器原帖"}[post["source"]]
        lines.append(f"| {post['published_at'][:19].replace('T', ' ')} | [{title}]({post['url']}) | " +
                     " | ".join(values) + f" | {source} |")
    summary = result["summary"]
    if result.get("schema_version", 1) >= 2:
        mean = result.get("average_views")
        fans = result.get("followers_count")
        lines[3:3] = ["原创帖平均浏览量 " + (str(mean) if mean is not None else "不完整，不计算") +
                      " · 粉丝数 " + (str(fans) if fans is not None else "未知") +
                      ("（镜像快照）" if result.get("followers_source") == "mirror" else ""), ""]
        if result.get("reference_average_views") is not None:
            lines[5:5] = [f"镜像参考均值 {result['reference_average_views']}（候选帖未经 X 完整核实）", ""]
    else:
        lines += ["", f"已知浏览量合计：{summary['views_total']}；均值：{summary['views_mean']}；中位数：{summary['views_median']}。", ""]
    lines += ["- " + warning for warning in result["warnings"]]
    return "\n".join(lines) + "\n"


def save_result(result: dict, directory: Path):
    (directory / "posts.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    fields = ["post_id", "username", "published_at", "text", *METRICS, "mirror_views",
              "url", "source", "verification_method", "fetched_at", "verification_error", "evidence",
              "is_reply", "is_quote", "is_repost", "classification_verified"]
    with (directory / "posts.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for post in result["posts"]:
            writer.writerow({key: csv_safe(post.get(key)) for key in fields})
    (directory / "report.md").write_text(markdown_table(result), encoding="utf-8")


def legacy_main() -> int:
    parser = argparse.ArgumentParser(description="输入 X 主页，抓取最近10条主帖的公开流量。")
    parser.add_argument("profile", nargs="?", help="主页链接或 @用户名")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--include-replies", action="store_true", help="包含回复（不含纯转发）")
    parser.add_argument("--output", type=Path, help="结果根目录；每次创建独立子目录")
    parser.add_argument("--gui", action="store_true", help="打开粘贴链接窗口")
    args = parser.parse_args()
    if args.gui or not args.profile:
        from gui import run_gui
        run_gui(args.profile or "")
        return 0
    try:
        result = collect(args.profile, args.count, args.include_replies, args.output,
                         progress=lambda message: print(message, flush=True))
        print(markdown_table(result))
        return 0 if result["complete"] and result["summary"]["verified_posts"] == len(result["posts"]) else 2
    except (CollectorError, OSError) as exc:
        print(f"抓取失败：{exc}", file=sys.stderr)
        return 1


def main() -> int:
    from app import main as application_main
    return application_main()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
