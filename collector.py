"""v2 original-post collector with bounded discovery and identity verification."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import math
import ssl
import sys
import threading
import urllib.request
from pathlib import Path

import certifi

from analytics import analyze, is_original
from x_traffic import (ALLOWED_HOSTS, BEIJING, MAX_BYTES, MIRRORS, CollectorError, SafeRedirect,
                       make_summary, normalize_profile, now, parse_mirror_timeline,
                       parse_native_post, parse_native_timeline, save_result)

import urllib.error


def default_output_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data" / "results"
    return Path.home() / "Documents" / "XPostTraffic" / "results"


class FetchError(CollectorError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def fetch_html(url: str) -> str:
    host = urllib.parse.urlsplit(url).hostname
    if host not in ALLOWED_HOSTS or urllib.parse.urlsplit(url).scheme != "https":
        raise FetchError("不支持的公开网页地址。")
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    })
    context = ssl.create_default_context(cafile=certifi.where())
    # Also retain the operating system trust store (e.g. managed Windows networks).
    context.load_default_certs()
    try:
        opener = urllib.request.build_opener(SafeRedirect(), urllib.request.HTTPSHandler(context=context))
        with opener.open(request, timeout=12) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise FetchError("页面超过体积上限。")
            return raw.decode(response.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as exc:
        hints = {403: "访问被拒绝", 404: "账号或帖子不可公开访问", 429: "站点限流", 451: "此网络无法访问"}
        raise FetchError(f"{host}：HTTP {exc.code}，{hints.get(exc.code, '站点错误')}。", exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchError(f"{host}：连接失败或超时（{type(exc).__name__}）。") from exc


def collect_originals(profile: str, count: int = 10, output_root: Path | None = None,
                      progress=lambda message: None, cancel: threading.Event | None = None,
                      event=lambda value: None) -> dict:
    username = normalize_profile(profile)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 200:
        raise CollectorError("每个账号的N应为1–200之间的整数。")
    cancel = cancel or threading.Event()
    directory = (output_root or default_output_root()) / (
        username + "_" + dt.datetime.now(BEIJING).strftime("%Y%m%d_%H%M%S_%f"))
    evidence = directory / "evidence"
    evidence.mkdir(parents=True, exist_ok=False)
    started = now()
    candidates, checked = {}, {}
    warnings, sources = [], []
    max_pages = min(60, max(6, math.ceil(count / 4) + 4))
    max_requests = min(1200, max(40, count * 4 + 20))
    requests_used = 0
    lock = threading.Lock()
    coverage = False
    timeline_seen = False
    rate_limited = False
    frontier = None
    stopped_reason = ""

    def emit(phase, current, message):
        progress(message)
        event({"phase": phase, "current": current, "total": count, "message": message})

    def fetch(url, filename):
        nonlocal requests_used, rate_limited
        if cancel.is_set():
            raise CollectorError("已取消。")
        with lock:
            if requests_used >= max_requests:
                raise CollectorError("已达到本次请求预算。")
            requests_used += 1
        try:
            html = fetch_html(url)
        except FetchError as exc:
            if exc.status == 429:
                rate_limited = True
            raise
        (evidence / filename).write_text(html, encoding="utf-8")
        return html

    def verify(post):
        result = dict(post)
        try:
            filename = "post_" + post["post_id"] + ".html"
            html = fetch(post["url"], filename)
            native = parse_native_post(html, username, post["post_id"])
            result["discovery_snapshot"] = {key: post.get(key) for key in ("views", "likes", "reposts", "replies")}
            result.update(native)
            result.update(source="x_original", fetched_at=now(), evidence="evidence/" + filename,
                          verification_error=None)
        except CollectorError as exc:
            result["verification_error"] = str(exc)
        return result

    def available(exhausted=False):
        posts = []
        for pid, candidate in candidates.items():
            post = checked.get(pid, candidate)
            if not is_original(post):
                continue
            if candidate.get("pinned") and not exhausted and (frontier is None or int(pid) < frontier):
                continue
            posts.append(post)
        return sorted(posts, key=lambda p: int(p["post_id"]), reverse=True)

    def verify_selection(exhausted=False):
        # Native identity may reveal a quote/reply omitted by a mirror. Replace only excluded
        # identities, never replace a qualifying post merely because its view count is missing.
        while not cancel.is_set() and not rate_limited:
            selection = available(exhausted)[:count]
            todo = [p for p in selection if p["post_id"] not in checked]
            if not todo:
                return selection
            for offset in range(0, len(todo), 4):
                if cancel.is_set() or rate_limited:
                    break
                chunk = todo[offset:offset + 4]
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
                    for post in executor.map(verify, chunk):
                        checked[post["post_id"]] = post
                        verified_count = sum(p.get('source') == 'x_original' for p in available(exhausted)[:count])
                        emit("verify", verified_count, f"正在核实原创帖，已核实 {verified_count}/{count} 条…")
        return available(exhausted)[:count]

    emit("discover", 0, f"正在读取 @{username} 的公开主页…")
    for host in ("x.com", "twitter.com"):
        if cancel.is_set() or rate_limited:
            break
        try:
            filename = f"profile_{host}.html"
            url = f"https://{host}/{username}"
            html = fetch(url, filename)
            posts = parse_native_timeline(html, username)
            if not posts:
                raise CollectorError("X主页没有返回公开时间线。")
            sources.append({"url": url, "fetched_at": now(), "evidence": "evidence/" + filename})
            for post in posts:
                post.update(source="x_profile", fetched_at=now(), evidence="evidence/" + filename)
                candidates[post["post_id"]] = post
            break
        except CollectorError as exc:
            warnings.append(str(exc))

    selection = []
    for mirror in MIRRORS:
        next_url = mirror + "/" + username
        visited = set()
        empty_pages = 0
        for page_number in range(1, max_pages + 1):
            if cancel.is_set() or rate_limited:
                break
            if next_url in visited:
                stopped_reason = "分页地址重复，停止继续请求。"
                break
            visited.add(next_url)
            emit("discover", len(selection), f"正在寻找原创帖，第 {page_number} 页…")
            try:
                filename = f"timeline_{page_number}.html"
                html = fetch(next_url, filename)
                posts, next_href = parse_mirror_timeline(html, username)
                if not posts:
                    raise CollectorError("公开镜像未返回可解析的账号帖子。")
                timeline_seen = True
                sources.append({"url": next_url, "fetched_at": now(), "evidence": "evidence/" + filename})
                nonpinned = [int(p["post_id"]) for p in posts if not p["pinned"]]
                if nonpinned:
                    frontier = min(nonpinned)
                previous = len(candidates)
                for post in posts:
                    post.update(source="mirror", fetched_at=now(), evidence="evidence/" + filename)
                    prior = candidates.get(post["post_id"])
                    # Preserve already verified identity information from the X profile.
                    if prior and prior.get("classification_verified"):
                        for key in ("is_reply", "is_quote", "is_repost", "classification_verified"):
                            post[key] = prior[key]
                    candidates[post["post_id"]] = post
                empty_pages = empty_pages + 1 if len(candidates) == previous else 0
                exhausted = not next_href
                selection = verify_selection(exhausted)
                if len(selection) == count and (exhausted or frontier is not None and int(selection[-1]["post_id"]) >= frontier):
                    coverage = True
                    break
                if exhausted:
                    coverage = True
                    stopped_reason = f"已到公开时间线末尾，取得 {len(selection)}/{count} 条原创帖。"
                    break
                if empty_pages >= 3:
                    stopped_reason = "连续3页没有新增账号帖子。"
                    break
                parsed = urllib.parse.urlsplit(urllib.parse.urljoin(mirror, next_href))
                if parsed.scheme != "https" or parsed.hostname != urllib.parse.urlsplit(mirror).hostname or parsed.path.rstrip("/") != "/" + username:
                    raise CollectorError("镜像分页地址异常，停止分页。")
                next_url = urllib.parse.urlunsplit(parsed)
            except CollectorError as exc:
                warnings.append(str(exc))
                break
        else:
            stopped_reason = f"已达到本次 {max_pages} 页发现预算。"
        if timeline_seen:
            break

    if not timeline_seen and not cancel.is_set():
        # A partial X-only result remains useful, but is never labelled complete.
        selection = verify_selection(exhausted=False)
        warnings.append("公开分页时间线不可用，无法确认最近原创帖覆盖范围。")
    else:
        selection = available(exhausted=coverage)[:count]
    if rate_limited:
        warnings.append("站点限流，已停止本账号后续请求。")
    if stopped_reason:
        warnings.append(stopped_reason)
    if not selection and not candidates and not cancel.is_set():
        raise CollectorError("没有取得可用帖子。公开站点可能不可用、账号受保护或要求登录。")
    if any(p.get("source") != "x_original" for p in selection):
        warnings.append("部分帖子未通过原帖核实，正式平均浏览量留空。")
    warnings.append("公开时间线可能缓存；浏览量是展示次数，非去重人数。")
    analysis = analyze(selection, count, coverage_complete=coverage and not cancel.is_set())
    status = "cancelled" if cancel.is_set() else "completed" if analysis["complete"] else "partial"
    result = {
        "schema_version": 2, "username": username, "profile_url": f"https://x.com/{username}",
        "requested_count": count, "scope": f"最近{count}条原创主帖，排除转发、引用转发和回复",
        "started_at": started, "finished_at": now(), "timezone": "Asia/Shanghai",
        "status": status, "complete": analysis["complete"], "average_views": analysis["average_views"],
        "analysis": analysis, "summary": make_summary(selection), "posts": selection,
        "timeline_sources": sources, "warnings": list(dict.fromkeys(warnings)),
        "requests_used": requests_used, "rate_limited": rate_limited,
        "output_dir": str(directory.resolve()),
    }
    save_result(result, directory)
    emit("done", len(selection), f"{len(selection)}/{count} 条原创帖；" + ("均值已核实。" if result["complete"] else "结果不完整，均值留空。"))
    return result
