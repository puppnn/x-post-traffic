"""Locate installed Chromium-family executables without starting them or inspecting profiles."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys


def _windows_path(value, executable):
    """App Paths defaults name an executable, never a command line or a network share."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    path = PureWindowsPath(value)
    if (not path.is_absolute() or not re.fullmatch(r"[A-Za-z]:", path.drive)
            or path.name.casefold() != executable or '"' in value or "\x00" in value
            or ".." in path.parts or ":" in value[2:]):
        return None
    return path


def _registered_paths(executable):
    try:
        import winreg
    except ImportError:
        return
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + executable
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as opened:
                    value, kind = winreg.QueryValueEx(opened, None)
                if kind == winreg.REG_EXPAND_SZ:
                    value = winreg.ExpandEnvironmentStrings(value)
                elif kind != winreg.REG_SZ:
                    continue
                path = _windows_path(value, executable)
                if path:
                    yield path
            except OSError:
                continue


def _system_paths(system, env, home):
    if system == "win32":
        roots = [env.get(key) for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        for label, app, exe in (("Chrome", "Google/Chrome", "chrome.exe"),
                                ("Edge", "Microsoft/Edge", "msedge.exe"),
                                ("Chromium", "Chromium", "chrome.exe")):
            for root in roots:
                if root:
                    path = _windows_path(str(PureWindowsPath(root, app, "Application", exe)), exe)
                    if path:
                        yield label, path
            if label != "Chromium":
                for path in _registered_paths(exe):
                    yield label, path
    elif system == "darwin":
        for label, app in (("Chrome", "Google Chrome"), ("Edge", "Microsoft Edge"), ("Chromium", "Chromium")):
            for root in (PurePosixPath("/Applications"), home / "Applications"):
                yield label, root / (app + ".app") / "Contents" / "MacOS" / app
    elif system.startswith("linux"):
        for label, paths in (
            ("Chrome", ("/opt/google/chrome/chrome", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable")),
            ("Edge", ("/opt/microsoft/msedge/msedge", "/usr/bin/microsoft-edge", "/usr/bin/microsoft-edge-stable")),
            ("Chromium", ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium")),
        ):
            for path in paths:
                yield label, PurePosixPath(path)


def _playwright_install():
    """Read the driver's matching Chromium revision, including in a frozen application."""
    try:
        spec = importlib.util.find_spec("playwright")
        if not spec or not spec.origin:
            return None
        package = Path(spec.origin).parent / "driver" / "package"
        manifest = json.loads((package / "browsers.json").read_text(encoding="utf-8"))
        for browser in manifest["browsers"]:
            if browser["name"] == "chromium" and str(browser["revision"]).isdigit():
                return package, str(browser["revision"])
    except (OSError, TypeError, KeyError, ImportError, ValueError):
        pass
    return None


def _chromium_paths(system, env, home):
    # Playwright's frozen transport otherwise only tries the bundled .local-browsers.
    installed = _playwright_install()
    if not installed:
        return
    package, revision = installed
    custom = env.get("PLAYWRIGHT_BROWSERS_PATH")
    path_type = PureWindowsPath if system == "win32" else PurePosixPath
    if custom == "0":
        cache = package / ".local-browsers"
    elif custom:
        cache = path_type(custom)
    elif system == "win32":
        cache = path_type(env.get("LOCALAPPDATA") or home / "AppData/Local") / "ms-playwright"
    elif system == "darwin":
        cache = home / "Library/Caches/ms-playwright"
    else:
        cache = path_type(env.get("XDG_CACHE_HOME") or home / ".cache") / "ms-playwright"
    if not cache.is_absolute() or (system == "win32" and not re.fullmatch(r"[A-Za-z]:", cache.drive)):
        return
    root = cache / ("chromium-" + revision)
    if system == "win32":
        yield root / "chrome-win64/chrome.exe"
        yield root / "chrome-win/chrome.exe"
    elif system == "darwin":
        for arch in ("arm64", "x64"):
            yield root / ("chrome-mac-" + arch) / "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
        yield root / "chrome-mac/Chromium.app/Contents/MacOS/Chromium"
    elif system.startswith("linux"):
        yield root / "chrome-linux64/chrome"
        yield root / "chrome-linux/chrome"


def _executable(path):
    try:
        return Path(path).is_file() and (sys.platform == "win32" or os.access(path, os.X_OK))
    except (ValueError, OSError):
        return False


def _installed():
    home = Path.home()
    seen = set()
    for label, path in _system_paths(sys.platform, os.environ, home):
        if path not in seen and _executable(path):
            seen.add(path)
            yield label, {"executable_path": str(path)}
    for path in _chromium_paths(sys.platform, os.environ, home):
        if path not in seen and _executable(path):
            yield "Chromium", {"executable_path": str(path)}


def browser_candidates() -> list[tuple[str, dict]]:
    """Prefer installed Chrome, Edge, Chromium, then the driver's own local resolution."""
    result = list(_installed())
    # Leave uncommon Playwright cache layouts to its own resolver. launch never downloads.
    result.append(("Chromium", {"channel": None}))
    return result


def browser_hint() -> str | None:
    """A name found on disk, not a guarantee that launch will succeed."""
    return next((name for name, _ in _installed()), None)
