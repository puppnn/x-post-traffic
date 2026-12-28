"""Exercise failure paths that must never cause a foreground-window fallback."""
import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from official_browser import BrowserReadError, OfficialBrowser


class BackgroundTabTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.browser = OfficialBrowser()
        self.browser._page_lock = asyncio.Lock()
        self.browser._context_id = "isolated"
        self.browser._anchor = MagicMock()
        self.browser._anchor.is_closed.return_value = False
        self.ctx = MagicMock()
        self.page = MagicMock()
        future = asyncio.get_running_loop().create_future()
        future.set_result(self.page)
        self.ctx.expect_page.return_value.__aenter__.return_value.value = future
        self.session = AsyncMock()
        self.session.send.return_value = {"targetInfo": {"targetId": "new", "browserContextId": "isolated"}}
        self.ctx.new_cdp_session = AsyncMock(return_value=self.session)
        self.browser._cdp = AsyncMock()
        self.browser._cdp.send.side_effect = self.protocol
        self.state = "normal"
        self.requests = []

    def protocol(self, method, params):
        self.requests.append((method, params))
        if method == "Target.createTarget":
            return {"targetId": "new"}
        if method == "Browser.getWindowForTarget":
            return {"windowId": 42, "bounds": {"windowState": self.state}}
        return {}

    async def test_a_closed_batch_window_is_not_reopened(self):
        self.browser._anchor.is_closed.return_value = True
        with self.assertRaises(BrowserReadError):
            await self.browser._background_page(self.ctx)
        self.assertFalse(self.requests)

    async def test_unrelated_page_event_cannot_minimize_another_target(self):
        self.session.send.return_value = {"targetInfo": {"targetId": "other", "browserContextId": "isolated"}}
        with self.assertRaises(BrowserReadError):
            await self.browser._background_page(self.ctx)
        self.assertFalse(any(method.startswith("Browser.") for method, _ in self.requests))
        self.assertEqual(self.requests[-1], ("Target.closeTarget", {"targetId": "new"}))

    async def test_incompatible_window_manager_does_not_get_a_foreground_retry(self):
        with patch("official_browser.asyncio.sleep", new_callable=AsyncMock):
            with self.assertRaises(BrowserReadError):
                await self.browser._background_page(self.ctx)
        self.assertEqual(self.requests[-1], ("Target.closeTarget", {"targetId": "new"}))
        self.ctx.new_page.assert_not_called()

    async def test_asynchronous_minimization_completes_before_navigation(self):
        async def minimize(_delay):
            self.state = "minimized"
        with patch("official_browser.asyncio.sleep", side_effect=minimize):
            page = await self.browser._background_page(self.ctx)
        self.assertIs(page, self.page)
        self.assertTrue(self.requests[0][1]["background"])
        self.assertNotIn("newWindow", self.requests[0][1])
        self.assertEqual(self.state, "minimized")

    async def test_limit_while_waiting_for_creation_blocks_the_queued_page(self):
        async with self.browser._page_lock:
            task = asyncio.create_task(self.browser._background_page(self.ctx))
            await asyncio.sleep(0)
            self.browser._limited.set()
        with self.assertRaises(BrowserReadError) as error:
            await task
        self.assertEqual(error.exception.status, 429)
        self.assertFalse(self.requests)
