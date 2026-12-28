"""An isolated, minimized browser for public X pages that need JavaScript."""
import asyncio
import concurrent.futures
import contextlib
import importlib.util
import re
import sys
import threading
from urllib.parse import urlsplit

from browser_discovery import browser_candidates
from window_support import prevent_activation
from x_traffic import CollectorError, mapping


def browser_available():
    return importlib.util.find_spec("playwright") is not None


def client_shell(html):
    return ("entry-client-logged-out" in html and "__INITIAL_DATA__" in html and
            "tweet_results" not in html and "Result.Ok" not in html)


class BrowserReadError(CollectorError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


PROFILE_OPS = {"UserByScreenName", "UserOriginalsTimeline", "UserTweets"}
DETAIL_OPS = {"TweetResultByRestId", "TweetDetail"}


def response_operation(url, *, detail):
    """Only the public profile or focal-post response on this navigation is relevant."""
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname not in {"x.com", "api.x.com", "www.x.com"}
                or parts.port not in (None, 443) or parts.username is not None or parts.password is not None):
            return None
    except ValueError:
        return None
    op = parts.path.rsplit("/", 1)[-1]
    return op if op in (DETAIL_OPS if detail else PROFILE_OPS) else None


def unavailable_result(data, detail):
    keys = ("tweet_result_by_rest_id", "tweetResult", "tweet_result") if detail else (
        "user_result_by_screen_name", "user", "user_result", "user_results")
    for key in keys:
        if key not in data:
            continue
        container = data[key]
        node = mapping(container).get("result", container)
        if node is None or mapping(node).get("__typename") in {
                "UserUnavailable", "TweetTombstone", "TweetUnavailable", "UserTombstone"}:
            return True
    return False


class OfficialBrowser:
    """One isolated, nonpersistent context per batch, with one event loop for all workers."""

    def __init__(self):
        self._lock = threading.Lock()
        self._loop = self._thread = self._opening = self._pw = self._browser = None
        self._closed = False
        self._denied_profiles = set()
        self._limited = threading.Event()
        self.name = None
        self.no_activate = False
        self._cdp = self._context_id = self._anchor = self._page_lock = None

    async def _background_page(self, context, *, first=False):
        """Bind a background tab to the one temporary context in our browser."""
        # Playwright's usual new_page() can activate the window on every navigation.
        # Serialize just tab creation, so concurrent readers cannot receive the same Page.
        async with self._page_lock:
            if self._limited.is_set():
                raise BrowserReadError("X 已限流。", 429)
            if not first and (self._anchor is None or self._anchor.is_closed()):
                raise BrowserReadError("后台核实窗口已关闭。")
            params = {"url": "about:blank", "browserContextId": self._context_id, "background": True}
            if first:
                params.update(newWindow=True, windowState="minimized")
            async with context.expect_page(timeout=6000) as created:
                target = await self._cdp.send("Target.createTarget", params)
            try:
                page = await created.value
                session = await context.new_cdp_session(page)
                try:
                    info = (await session.send("Target.getTargetInfo"))["targetInfo"]
                    if info["targetId"] != target["targetId"] or info.get("browserContextId") != self._context_id:
                        raise BrowserReadError("无法确认后台标签页的归属。")
                finally:
                    await session.detach()
                window = await self._cdp.send("Browser.getWindowForTarget", target)
                if window["bounds"]["windowState"] != "minimized":
                    await self._cdp.send("Browser.setWindowBounds", {
                        "windowId": window["windowId"], "bounds": {"windowState": "minimized"}})
                    # Some window managers apply the request asynchronously.
                    for _ in range(10):
                        await asyncio.sleep(0.05)
                        window = await self._cdp.send("Browser.getWindowForTarget", target)
                        if window["bounds"]["windowState"] == "minimized":
                            break
                    else:
                        raise BrowserReadError("无法保持核实窗口最小化，已停止该浏览器的抓取。")
                return page
            except BaseException:
                with contextlib.suppress(Exception):
                    await self._cdp.send("Target.closeTarget", target)
                raise

    async def _launch(self):
        if not browser_available():
            raise BrowserReadError("未安装可选的 Playwright 组件，无法核实 X 动态页面。")
        from playwright.async_api import async_playwright, Error
        self._pw = await async_playwright().start()
        self._page_lock = asyncio.Lock()
        for name, options in browser_candidates():
            try:
                self._browser = await self._pw.chromium.launch(
                    **options, headless=False, timeout=12000,
                    ignore_default_args=["--disable-popup-blocking"],
                    args=["--start-minimized", "--mute-audio", "--disable-notifications"])
                # A fixed emulated viewport resizes and restores a minimized native window.
                context = await self._browser.new_context(accept_downloads=False, no_viewport=True)
                self._cdp = await self._browser.new_browser_cdp_session()
                ids = (await self._cdp.send("Target.getBrowserContexts"))["browserContextIds"]
                if len(ids) != 1:
                    raise BrowserReadError("无法确认唯一的临时浏览器上下文。")
                self._context_id = ids[0]
                # Keep one inert tab so closing the last detail page cannot recreate a window.
                self._anchor = await self._background_page(context, first=True)
                if sys.platform == "win32":
                    # Only the browser on our own pipe, never a desktop-wide browser search.
                    with contextlib.suppress(Error, OSError):
                        info = await self._cdp.send("SystemInfo.getProcessInfo")
                        pids = [p["id"] for p in info.get("processInfo", []) if p.get("type") == "browser"]
                        if len(pids) == 1:
                            self.no_activate = prevent_activation(pids[0])
                self.name = name
                return context
            except (Error, BrowserReadError, KeyError, OSError):
                if self._browser is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(self._browser.close(), 5)
                self._browser = self._cdp = self._anchor = None
                continue
        raise BrowserReadError("未能启动可最小化的浏览器，请检查本机的 Chrome 或 Edge 及其版本。")

    async def _navigate(self, context, handle, post_id, minimal, on_limit):
        from x_traffic import parse_browser_detail, parse_browser_profile

        detail = post_id is not None
        url = f"https://x.com/{handle}" + (f"/status/{post_id}" if detail else "")
        page = await self._background_page(context)
        responses = asyncio.Queue()

        def limit():
            self._limited.set()
            on_limit()

        def capture(response):
            if response.request.resource_type == "document" and response.status >= 400:
                if response.status == 429:
                    limit()
                responses.put_nowait(("document", response))
                return
            if response.request.resource_type not in {"fetch", "xhr"}:
                return
            operation = response_operation(response.url, detail=detail)
            if not operation:
                return
            if response.status == 429:
                limit()
            responses.put_nowait((operation, response))

        page.on("response", capture)
        fans = timeline = None
        cutoff = None
        try:
            if self._limited.is_set():
                raise BrowserReadError("X 已限流。", 429)
            try:
                document = await page.goto(url, wait_until="commit", timeout=18000)
            except Exception as exc:
                if not responses.empty():
                    kind, response = responses.get_nowait()
                    if kind == "document":
                        raise BrowserReadError(f"浏览器访问 X 页面返回 HTTP {response.status}。", response.status) from None
                raise BrowserReadError("临时浏览器无法加载 X 公开页面。") from exc
            if document is None:
                raise BrowserReadError("X 页面没有返回文档。")
            if document.status >= 400:
                if document.status == 429:
                    limit()
                raise BrowserReadError(f"浏览器访问 X 页面返回 HTTP {document.status}。", document.status)
            final = urlsplit(document.url)
            if (final.scheme != "https" or final.hostname not in {"x.com", "www.x.com"}
                    or final.path.rstrip("/").casefold() != urlsplit(url).path.casefold()):
                raise BrowserReadError("X 未打开目标公开页面，可能需要登录。")
            while True:
                if page.is_closed():
                    raise BrowserReadError("临时浏览器页面已关闭。")
                current = urlsplit(page.url)
                if current.hostname not in {"x.com", "www.x.com"} or current.path.startswith(("/login", "/i/flow/")):
                    raise BrowserReadError("X 要求登录或离开了公开页面，已停止核实。", 401)
                try:
                    op, response = await asyncio.wait_for(responses.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    if cutoff is not None and asyncio.get_running_loop().time() >= cutoff:
                        return timeline, fans
                    continue
                if response.status in (401, 403, 429):
                    raise BrowserReadError(f"X 页面数据返回 HTTP {response.status}。", response.status)
                if response.status != 200:
                    raise BrowserReadError(f"X 数据暂不可用（HTTP {response.status}）。", response.status)
                try:
                    # Inspect response bodies only. Never export requests, headers, raw payloads or cookies.
                    data = await response.json()
                    if not isinstance(data, dict):
                        continue
                    if unavailable_result(mapping(data.get("data")), detail):
                        raise BrowserReadError("X 未公开此帖子或账号。", 404)
                    if detail:
                        post, author_fans = parse_browser_detail(data, handle, post_id, minimal=minimal)
                        return post, author_fans
                    posts, value = parse_browser_profile(data, handle, minimal=minimal)
                    if value is not None and fans is None:
                        fans = value
                    if op != "UserByScreenName":
                        timeline = posts
                        cutoff = asyncio.get_running_loop().time() + 1.5
                    if timeline is not None and fans is not None:
                        return timeline, fans
                except BrowserReadError:
                    raise
                except (CollectorError, TypeError, ValueError, KeyError, RecursionError):
                    continue
        finally:
            page.remove_listener("response", capture)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(page.close(), 3)

    async def _read(self, handle, post_id, minimal, on_limit):
        if self._opening is None:
            self._opening = asyncio.create_task(self._launch())
        context = await asyncio.shield(self._opening)
        if self._limited.is_set():
            raise BrowserReadError("X 已限流。", 429)
        if handle.casefold() in self._denied_profiles:
            raise BrowserReadError("此账号的 X 主页不可公开访问。", 403)
        try:
            return await asyncio.wait_for(self._navigate(context, handle, post_id, minimal, on_limit), 40)
        except BrowserReadError as exc:
            if post_id is None and exc.status in (401, 403, 404, 451):
                self._denied_profiles.add(handle.casefold())
            raise
        except asyncio.TimeoutError:
            raise BrowserReadError("等待 X 页面数据超时，未取得可核实的原生数据。") from None

    def read(self, handle, post_id=None, *, minimal, cancel, on_limit, limited=None):
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", handle) or (
                post_id is not None and not re.fullmatch(r"[0-9]{1,20}", post_id)):
            raise BrowserReadError("无效的公开账号或帖子编号。")
        with self._lock:
            if self._closed or cancel.is_set():
                raise BrowserReadError("浏览器核实已取消。")
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="xtraffic-browser")
                self._thread.start()
            future = asyncio.run_coroutine_threadsafe(self._read(handle, post_id, minimal, on_limit), self._loop)
        while True:
            try:
                return future.result(timeout=0.2)
            except concurrent.futures.TimeoutError:
                if future.done():
                    if future.exception() is None:
                        return future.result()
                    raise BrowserReadError("临时浏览器未能在时限内完成加载。") from None
                if self._limited.is_set() or (limited is not None and limited.is_set()):
                    future.cancel()
                    raise BrowserReadError("X 已限流，停止浏览器核实。", 429) from None
                if cancel.is_set():
                    future.cancel()
                    raise BrowserReadError("浏览器核实已取消。") from None
            except BrowserReadError:
                raise
            except Exception as exc:
                raise BrowserReadError(f"临时浏览器核实未完成（{type(exc).__name__}）。") from None

    async def _finish(self):
        if self._opening and not self._opening.done():
            self._opening.cancel()
            await asyncio.gather(self._opening, return_exceptions=True)
        if self._browser:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._browser.close(), 5)
        if self._pw:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._pw.stop(), 4)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._loop is None:
                return
            cleanup = asyncio.run_coroutine_threadsafe(self._finish(), self._loop)
        with contextlib.suppress(Exception):
            cleanup.result(timeout=12)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3)
        if not self._thread.is_alive():
            self._loop.close()
