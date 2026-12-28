"""Platform-specific browser locations, tested without launching or installing browsers."""
import json
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import browser_discovery as discovery


class DiscoveryTests(unittest.TestCase):
    def test_registered_executable_must_be_absolute_local_and_unambiguous(self):
        path = r"D:\Apps\Custom browser\chrome.exe"
        self.assertEqual(discovery._windows_path(f'"{path}"', "chrome.exe"), PureWindowsPath(path))
        for bad in ("chrome.exe", "D:chrome.exe", r"\Apps\chrome.exe",
                    r"\\files\share\chrome.exe", "D:/Apps/../chrome.exe",
                    'D:/Apps/chrome.exe --argument', '"D:/Apps/chrome.exe" --argument',
                    "D:/Apps/other.exe", None, 12):
            with self.subTest(value=bad):
                self.assertIsNone(discovery._windows_path(bad, "chrome.exe"))

    def test_app_paths_checks_both_registry_views_and_expands_only_expandable_keys(self):
        registry = MagicMock(HKEY_CURRENT_USER="user", HKEY_LOCAL_MACHINE="machine", KEY_WOW64_64KEY=1,
                             KEY_WOW64_32KEY=2, KEY_READ=4, REG_EXPAND_SZ=2, REG_SZ=1)
        registry.QueryValueEx.side_effect = [FileNotFoundError(), PermissionError(),
                                             (r'%Apps%\chrome.exe', 2), (r'D:\Apps\other.exe', 1)]
        registry.ExpandEnvironmentStrings.return_value = r"D:\Apps\chrome.exe"
        with patch.dict(sys.modules, winreg=registry):
            paths = list(discovery._registered_paths("chrome.exe"))
        self.assertEqual(paths, [PureWindowsPath(r"D:\Apps\chrome.exe")])
        self.assertEqual([(call.args[0], call.args[3]) for call in registry.OpenKey.call_args_list],
                         [("user", 5), ("user", 6), ("machine", 5), ("machine", 6)])

    def test_windows_user_install_and_registry_duplicates_preserve_brand_order(self):
        env = {"ProgramFiles(x86)": "D:/Programs", "LOCALAPPDATA": "E:/User apps"}
        home = PureWindowsPath("E:/User")
        edge = PureWindowsPath("D:/Programs/Microsoft/Edge/Application/msedge.exe")
        chrome = PureWindowsPath("E:/User apps/Google/Chrome/Application/chrome.exe")
        custom = PureWindowsPath("F:/Other/Chrome.exe")
        def registry(exe):
            return [chrome, custom] if exe == "chrome.exe" else [edge]
        with patch.object(discovery, "_registered_paths", side_effect=registry), \
                patch.object(discovery, "_playwright_install", return_value=None), \
                patch.object(discovery, "_executable", side_effect={edge, chrome, custom}.__contains__), \
                patch.object(discovery.sys, "platform", "win32"), \
                patch.object(discovery.Path, "home", return_value=home), \
                patch.object(discovery.os, "environ", env):
            self.assertEqual(discovery.browser_candidates()[:-1], [
                ("Chrome", {"executable_path": str(chrome)}),
                ("Chrome", {"executable_path": str(custom)}),
                ("Edge", {"executable_path": str(edge)}),
            ])
            self.assertEqual(discovery.browser_hint(), "Chrome")

    def test_edge_only_and_no_browser_do_not_invent_an_installation(self):
        edge = PureWindowsPath("D:/Programs/Microsoft/Edge/Application/msedge.exe")
        with patch.object(discovery, "_system_paths", return_value=[("Edge", edge)]), \
                patch.object(discovery, "_chromium_paths", return_value=[]), \
                patch.object(discovery, "_executable", return_value=True) as exists:
            self.assertEqual(discovery.browser_hint(), "Edge")
            self.assertEqual(discovery.browser_candidates()[0], ("Edge", {"executable_path": str(edge)}))
            exists.return_value = False
            self.assertIsNone(discovery.browser_hint())
            self.assertEqual(discovery.browser_candidates(), [("Chromium", {"channel": None})])

    def test_mac_system_and_user_apps_and_linux_standard_paths(self):
        home = PurePosixPath("/Users/test")
        mac = list(discovery._system_paths("darwin", {}, home))
        self.assertIn(("Chrome", PurePosixPath("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")), mac)
        self.assertIn(("Edge", home / "Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"), mac)
        linux = list(discovery._system_paths("linux", {}, home))
        self.assertIn(("Chromium", PurePosixPath("/usr/bin/chromium")), linux)
        self.assertIn(("Edge", PurePosixPath("/opt/microsoft/msedge/msedge")), linux)

    def test_browser_cache_uses_matching_driver_revision_and_platform(self):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / "playwright/driver/package"
            package.mkdir(parents=True)
            spec = SimpleNamespace(origin=str(package.parents[1] / "__init__.py"))
            manifest = package / "browsers.json"
            manifest.write_text(json.dumps({"browsers": [{"name": "firefox", "revision": "1"},
                                                          {"name": "chromium", "revision": "1234"}]}), encoding="utf-8")
            with patch.object(discovery.importlib.util, "find_spec", return_value=spec):
                paths = discovery._chromium_paths
                win_home = PureWindowsPath("D:/User")
                home = PurePosixPath("/Users/test")
                self.assertIn(win_home / "AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe",
                              paths("win32", {}, win_home))
                self.assertIn(PureWindowsPath("E:/Cache/chromium-1234/chrome-win64/chrome.exe"),
                              paths("win32", {"PLAYWRIGHT_BROWSERS_PATH": "E:/Cache"}, win_home))
                self.assertIn(home / "Library/Caches/ms-playwright/chromium-1234/chrome-mac-arm64"
                              / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
                              paths("darwin", {}, home))
                self.assertIn(PurePosixPath("/tmp/cache/ms-playwright/chromium-1234/chrome-linux64/chrome"),
                              paths("linux", {"XDG_CACHE_HOME": "/tmp/cache"}, home))
                self.assertIn(package / ".local-browsers/chromium-1234/chrome-linux64/chrome",
                              paths("linux", {"PLAYWRIGHT_BROWSERS_PATH": "0"}, home))
                manifest.write_text("invalid", encoding="utf-8")
                self.assertIsNone(discovery._playwright_install())


if __name__ == "__main__":
    unittest.main()
