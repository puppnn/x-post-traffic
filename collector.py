"""v2 original-post collector with bounded discovery and identity verification."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import math
import json
import errno
import http.client
import re
import socket
import ssl
import sys
import threading
import time
import functools
import urllib.request
from pathlib import Path

import certifi

from analytics import analyze, analyze_average, is_native_verified, is_original, valid_count
from x_traffic import (ALLOWED_HOSTS, BEIJING, MAX_BYTES, MIRRORS, CollectorError, SafeRedirect,
                       make_summary, mirror_has_entries, normalize_profile, now, parse_mirror_timeline,
                       parse_native_post, parse_native_timeline, save_result)

import urllib.error


def default_output_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data" / "results"
    return Path.home() / "Documents" / "XPostTraffic" / "results"


class FetchError(CollectorError):
    def __init__(self, message, status=None, *, retryable=False, details=None):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.details = details or {}


def validate_capture_mode(value):
    if value not in ("average", "full"):
        raise CollectorError("采集模式应为average（仅均值）或full（完整）。")
    return value


@functools.lru_cache(maxsize=1)
def tls_context():
    context = ssl.create_default_context(cafile=certifi.where())
    context.load_default_certs()
    return context


def safe_error_text(value) -> str:
    text = re.sub(r"\s+", " ", str(value)).strip()
    text = re.sub(r"[a-z][a-z0-9+.-]*://[^\s]+", "<URL>", text, flags=re.I)
    text = re.sub(r"(?i)(proxy-authorization|authorization)\s*[:=].*", r"\1=<redacted>", text)
    text = re.sub(r"(?i)\b(token|password|passwd|secret|authorization|api[_-]?key)\s*[:=]\s*\S+", r"\1=<redacted>", text)
    return text[:280]


def transport_failure(exc: Exception, host: str) -> FetchError:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    details = {"exception": type(exc).__name__, "reason_type": type(reason).__name__,
               "reason": safe_error_text(reason)}
    for name in ("errno", "winerror", "verify_code"):
        value = getattr(reason, name, None)
        if isinstance(value, int):
            details[name] = value
    lower = str(reason).lower()
    retryable = True
    if isinstance(reason, ssl.SSLCertVerificationError) or "certificate_verify_failed" in lower:
        category, label, retryable = "tls_certificate", "TLS证书校验失败", False
    elif isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in lower:
        category, label = "timeout", "连接或读取超时"
    elif isinstance(reason, socket.gaierror):
        category, label = "dns", "DNS解析失败"
        retryable = reason.errno == socket.EAI_AGAIN
    elif isinstance(reason, (ssl.SSLError, ssl.SSLEOFError)):
        category, label = "tls_connection", "TLS连接异常"
    elif isinstance(reason, (http.client.IncompleteRead, http.client.RemoteDisconnected)):
        category, label = "incomplete_response", "响应中断"
    elif "tunnel connection failed" in lower:
        category, label = "proxy_tunnel", "代理隧道连接失败"
        match = re.search(r"tunnel connection failed:\s*(\d{3})", lower)
        if match:
            details["proxy_http_status"] = int(match[1])
            retryable = int(match[1]) in {500, 502, 503, 504}
    else:
        category, label = "connection", "连接失败"
        if isinstance(reason, OSError) and reason.errno in {errno.EACCES, errno.EPERM, errno.ENOENT}:
            retryable = False
    details["category"] = category
    codes = ", ".join(f"{key}={details[key]}" for key in ("errno", "winerror", "verify_code") if key in details)
    message = f"{host}：{label}（{type(exc).__name__}/{type(reason).__name__}" + (", " + codes if codes else "") + "）。"
    if details["reason"]:
        message += " " + details["reason"]
    return FetchError(message, retryable=retryable, details=details)


def pagination_url(mirror: str, username: str, href: str, *, current_url=None) -> str:
    """Accept equivalent account casing, never credentials, another account or origin."""
    try:
        if not isinstance(href, str) or any(ord(c) < 32 for c in href):
            raise ValueError("invalid link")
        parsed = urllib.parse.urlsplit(urllib.parse.urljoin(current_url or mirror + "/" + username, href))
        expected = urllib.parse.urlsplit(mirror)
        path = urllib.parse.unquote(parsed.path).rstrip("/")
        if (parsed.scheme != "https" or parsed.hostname != expected.hostname or
                parsed.username is not None or parsed.password is not None or parsed.port not in (None, 443) or
                path.casefold() != ("/" + username).casefold()):
            raise ValueError("unexpected pagination destination")
        # A canonical account path also stops casing/trailing-slash cycles in visited URLs.
        return urllib.parse.urlunsplit(("https", expected.hostname, "/" + username, parsed.query, ""))
    except ValueError as exc:
        raise CollectorError("镜像分页地址异常，停止分页（账号或来源不匹配）。") from exc


def fetch_html(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise FetchError("不支持的公开网页地址格式。") from exc
    if (host not in ALLOWED_HOSTS or parsed.scheme != "https" or parsed.username is not None or
            parsed.password is not None or port not in (None, 443)):
        raise FetchError("不支持的公开网页地址。")
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    })
    context = tls_context()
    try:
        native_hosts = {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}
        hosts = native_hosts if host in native_hosts else {host}
        opener = urllib.request.build_opener(SafeRedirect(allowed_hosts=hosts), urllib.request.HTTPSHandler(context=context))
        with opener.open(request, timeout=12) as response:
            raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise FetchError("页面超过体积上限。")
            return raw.decode(response.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as exc:
        hints = {403: "访问被拒绝", 404: "账号或帖子不可公开访问", 429: "站点限流", 451: "此网络无法访问"}
        raise FetchError(f"{host}：HTTP {exc.code}，{hints.get(exc.code, '站点错误')}。", exc.code,
                         retryable=exc.code in {500, 502, 503, 504},
                         details={"category": "http", "http_status": exc.code}) from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise transport_failure(exc, host) from exc


def collect_originals(profile: str, count: int = 10, output_root: Path | None = None,
                      progress=lambda message: None, cancel: threading.Event | None = None,
                      event=lambda value: None, capture_mode="average") -> dict:
    capture_mode = validate_capture_mode(capture_mode)
    minimal = capture_mode == "average"
    began = time.perf_counter()
    username = normalize_profile(profile)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 200:
        raise CollectorError("每个账号的N应为1–200之间的整数。")
    cancel = cancel or threading.Event()
    directory = (output_root or default_output_root()) / (
        username + "_" + dt.datetime.now(BEIJING).strftime("%Y%m%d_%H%M%S_%f"))
    evidence = directory / "evidence"
    directory.mkdir(parents=True, exist_ok=False)
    if not minimal:
        evidence.mkdir()
    started = now()
    candidates, checked, profile_posts = {}, {}, {}
    warnings, sources = [], []
    max_pages = min(80, max(12, math.ceil(count / 4) + 8))
    max_requests = min(1200, max(40, count * 4 + 20))
    requests_used = 0
    request_diagnostics = []
    resource_attempts = {}
    verified_progress = 0
    lock = threading.Lock()
    coverage = False
    timeline_exhausted = False
    timeline_seen = False
    rate_limited = False
    frontier = None
    stopped_reason = ""

    def emit(phase, current, message):
        progress(message)
        event({"phase": phase, "current": current, "total": count, "message": message})

    def fetch(url, filename):
        nonlocal requests_used, rate_limited
        attempts = 3 if filename.startswith("post_") else 2
        for attempt in range(1, attempts + 1):
            if cancel.is_set():
                raise CollectorError("已取消。")
            with lock:
                if rate_limited:
                    raise FetchError("已因站点限流停止后续请求。", 429)
                if requests_used >= max_requests:
                    raise CollectorError("已达到本次请求预算。")
                requests_used += 1
                resource_attempts[filename] = attempt
            try:
                html = fetch_html(url)
            except FetchError as exc:
                details = dict(exc.details, attempt=attempt, resource=filename, http_status=exc.status)
                exc.details = details
                with lock:
                    request_diagnostics.append(details)
                    if exc.status == 429:
                        rate_limited = True
                if not exc.retryable or attempt == attempts or cancel.is_set() or rate_limited:
                    raise
                with lock:
                    current = verified_progress
                event({"phase": "verify" if filename.startswith("post_") else "discover",
                       "current": current, "total": count,
                       "message": f"请求暂时失败，准备第{attempt + 1}/{attempts}次尝试：{exc}"})
                # Wait is interruptible by the user's cancellation, unlike sleep.
                if cancel.wait(0.7 * attempt):
                    raise CollectorError("已取消。")
                continue
            if not minimal:
                (evidence / filename).write_text(html, encoding="utf-8")
            return html

    def verify(post):
        result = dict(post)
        cached = profile_posts.get(post["post_id"])
        if (minimal and cached and cached.get("native_profile_complete") is True and
                cached.get("classification_verified") is True and valid_count(cached.get("views")) and is_original(cached)):
            # Reuse only the separately retained native object, never a mirror row that
            # inherited its flags but may carry an older/different mirror view count.
            result = dict(cached)
            result.update(verification_method="x_profile_native", verification_error=None,
                          verification_url=f"https://x.com/{username}", verification_attempts=0)
            return result
        try:
            filename = "post_" + post["post_id"] + ".html"
            html = fetch(post["url"], filename)
            native = parse_native_post(html, username, post["post_id"], minimal=minimal)
            native["pinned"] = bool(post.get("pinned"))
            if not minimal:
                result["discovery_snapshot"] = {key: post.get(key) for key in ("views", "likes", "reposts", "replies")}
            result.update(native)
            result.update(source="x_original", fetched_at=now(), verification_method="x_post_detail",
                          verification_error=None)
            if not minimal:
                result["evidence"] = "evidence/" + filename
        except CollectorError as exc:
            result["verification_error"] = str(exc)
            if isinstance(exc, FetchError):
                result["verification_error_details"] = exc.details
        with lock:
            result["verification_attempts"] = resource_attempts.get("post_" + post["post_id"] + ".html", 0)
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
        nonlocal verified_progress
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
                        verified_count = sum(is_native_verified(p) for p in available(exhausted)[:count])
                        with lock:
                            verified_progress = verified_count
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
            posts = parse_native_timeline(html, username, minimal=minimal)
            if not posts:
                raise CollectorError("X主页没有返回公开时间线。")
            sources.append({"url": url, "fetched_at": now(), "evidence": None if minimal else "evidence/" + filename})
            for post in posts:
                post.update(source="x_profile", fetched_at=now())
                if not minimal:
                    post["evidence"] = "evidence/" + filename
                profile_posts[post["post_id"]] = dict(post)
                candidates[post["post_id"]] = post
            break
        except CollectorError as exc:
            warnings.append(str(exc))

    selection = []
    for mirror in MIRRORS:
        next_url = mirror + "/" + username
        visited = set()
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
                posts, next_href = parse_mirror_timeline(html, username, minimal=minimal)
                if not posts and not mirror_has_entries(html):
                    raise CollectorError("公开镜像未返回可解析的账号帖子。")
                validated_next = pagination_url(mirror, username, next_href, current_url=next_url) if next_href else None
                timeline_seen = True
                sources.append({"url": next_url, "fetched_at": now(), "evidence": None if minimal else "evidence/" + filename})
                for post in posts:
                    post.update(source="mirror", fetched_at=now())
                    if not minimal:
                        post["evidence"] = "evidence/" + filename
                    prior = candidates.get(post["post_id"])
                    if prior:
                        post["pinned"] = post["pinned"] or prior.get("pinned", False)
                    # Preserve already verified identity information from the X profile.
                    if prior and prior.get("classification_verified"):
                        for key in ("is_reply", "is_quote", "is_repost", "classification_verified"):
                            post[key] = prior[key]
                    candidates[post["post_id"]] = post
                nonpinned = [int(p["post_id"]) for p in posts if not p["pinned"]]
                if nonpinned:
                    frontier = min(nonpinned) if frontier is None else min(frontier, min(nonpinned))
                exhausted = not next_href
                timeline_exhausted = exhausted
                selection = verify_selection(exhausted)
                if cancel.is_set() or rate_limited:
                    break
                if len(selection) == count and (exhausted or frontier is not None and int(selection[-1]["post_id"]) >= frontier):
                    coverage = True
                    break
                if exhausted:
                    coverage = True
                    stopped_reason = f"已到公开时间线末尾，取得 {len(selection)}/{count} 条原创帖。"
                    break
                next_url = validated_next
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
        selection = available(exhausted=timeline_exhausted)[:count]
    if rate_limited:
        warnings.append("站点限流，已停止本账号后续请求。")
    if stopped_reason:
        warnings.append(stopped_reason)
    if not selection and not candidates and not cancel.is_set():
        if rate_limited:
            raise FetchError("站点限流，未取得账号数据，已停止后续请求。", 429)
        raise CollectorError("没有取得可用帖子。公开站点可能不可用、账号受保护或要求登录。")
    if any(not is_native_verified(p) for p in selection):
        warnings.append("部分帖子未通过原帖核实，正式平均浏览量留空。")
    warnings.append("公开时间线可能缓存；浏览量是展示次数，非去重人数。")
    analyzer = analyze_average if minimal else analyze
    analysis = analyzer(selection, count, coverage_complete=coverage and not cancel.is_set())
    status = "cancelled" if cancel.is_set() else "completed" if analysis["complete"] else "partial"
    result = {
        "schema_version": 2, "username": username, "profile_url": f"https://x.com/{username}",
        "capture_mode": capture_mode, "evidence_saved": not minimal,
        "requested_count": count, "scope": f"最近{count}条原创主帖，排除转发、引用转发和回复",
        "started_at": started, "finished_at": now(), "timezone": "Asia/Shanghai",
        "status": status, "complete": analysis["complete"], "average_views": analysis["average_views"],
        "analysis": analysis, "summary": analysis if minimal else make_summary(selection), "posts": selection,
        "timeline_sources": sources, "warnings": list(dict.fromkeys(warnings)),
        "requests_used": requests_used, "rate_limited": rate_limited,
        "request_diagnostics": request_diagnostics,
        "coverage_complete": coverage, "timeline_exhausted": timeline_exhausted,
        "profile_native_reused": sum(p.get("verification_method") == "x_profile_native" for p in selection),
        "output_dir": str(directory.resolve()),
    }
    result["elapsed_seconds"] = time.perf_counter() - began
    if minimal:
        (directory / "average.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        save_result(result, directory)
    emit("done", len(selection), f"{len(selection)}/{count} 条原创帖；" + ("均值已核实。" if result["complete"] else "结果不完整，均值留空。"))
    return result
