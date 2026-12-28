"""Loopback-only dashboard with per-launch authentication and bounded file routes."""
from __future__ import annotations

import hmac
import json
import re
import secrets
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from batch import ACTIVE, JobManager, parse_profiles, render_exports
from collector import default_output_root
from official_browser import browser_available
from browser_discovery import browser_hint
from platform_support import choose_folder, open_folder
from version import APP_VERSION
from x_traffic import CollectorError


class Dashboard:
    def __init__(self, assets: Path, state_root: Path, port: int = 0, manager=None):
        self.assets = assets
        self.manager = manager or JobManager(state_root)
        self.token = secrets.token_urlsafe(32)
        self.folder_lock = threading.Lock()
        self.lifecycle_lock = threading.Lock()
        self.shutting_down = threading.Event()
        dashboard = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass  # Do not log session tokens or user inputs.

            def send(self, status, body, content_type="application/json; charset=utf-8", filename=None):
                if not isinstance(body, bytes):
                    body = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'")
                if filename:
                    self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def allowed(self):
                host = self.headers.get("Host", "")
                expected = f"127.0.0.1:{dashboard.port}"
                origin = self.headers.get("Origin")
                if host != expected or origin and origin != "http://" + expected:
                    self.send(403, {"error": "请求来源不受支持。"})
                    return False
                return True

            def authenticated(self):
                if not self.allowed():
                    return False
                if not hmac.compare_digest(self.headers.get("X-Session-Token", ""), dashboard.token):
                    self.send(403, {"error": "本机会话已失效，请重新从程序打开界面。"})
                    return False
                return True

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                if not url.path.startswith("/api/"):
                    if not self.allowed():
                        return
                    name = "index.html" if url.path == "/" else url.path.lstrip("/")
                    if name not in {"index.html", "style.css", "app.js", "charts.js"}:
                        self.send(404, {"error": "资源不存在。"})
                        return
                    path = dashboard.assets / name
                    if not path.is_file():
                        self.send(404, {"error": "界面文件不完整。"})
                        return
                    content_types = {"index.html": "text/html; charset=utf-8",
                                     "style.css": "text/css; charset=utf-8",
                                     "app.js": "application/javascript; charset=utf-8",
                                     "charts.js": "application/javascript; charset=utf-8"}
                    self.send(200, path.read_bytes(), content_types[name])
                    return
                if not self.authenticated():
                    return
                try:
                    if url.path == "/api/config":
                        self.send(200, {"version": APP_VERSION, "default_count": 10, "max_count": 200,
                                        "default_capture_mode": "average",
                                        "default_account_concurrency": 2, "max_account_concurrency": 4,
                                        "default_browser_fallback": True, "browser_available": browser_available(),
                                        "browser_hint": browser_hint(),
                                        "default_output_root": str(default_output_root()),
                                        "active_job_id": dashboard.manager.active_id()})
                    elif url.path == "/api/jobs":
                        self.send(200, {"jobs": dashboard.manager.history()})
                    else:
                        match = re.fullmatch(r"/api/jobs/([a-f0-9]{32})(/export)?", url.path)
                        if not match:
                            self.send(404, {"error": "接口不存在。"})
                            return
                        job = dashboard.manager.snapshot(match[1])
                        if match[2]:
                            form = urllib.parse.parse_qs(url.query).get("format", [""])[0]
                            if form not in {"summary.csv", "all_posts.csv", "report.html", "batch.json"}:
                                raise CollectorError("不支持的导出格式。")
                            # Downloads are read-only snapshots, independent of Excel locks or
                            # whether the on-disk export was generated before the last account.
                            body = render_exports(job, only=form)[form].encode("utf-8")
                            self.send(200, body, "application/octet-stream", form)
                        else:
                            self.send(200, {"job": job})
                except (CollectorError, OSError) as exc:
                    self.send(400, {"error": str(exc)})

            def do_POST(self):
                if not self.authenticated():
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 <= size <= 1000000:
                        raise CollectorError("请求内容过大。")
                    data = json.loads(self.rfile.read(size) or b"{}")
                    if not isinstance(data, dict):
                        raise CollectorError("请求格式不正确。")
                    path = urllib.parse.urlsplit(self.path).path
                    if path == "/api/preview":
                        self.send(200, parse_profiles(data.get("profiles", "")))
                    elif path == "/api/jobs":
                        with dashboard.lifecycle_lock:
                            if dashboard.shutting_down.is_set():
                                self.send(409, {"error": "工具正在退出，不能创建新任务。"})
                            elif dashboard.manager.active_id():
                                self.send(409, {"error": "已有活动批次，请等待完成或先取消。"})
                            else:
                                self.send(200, {"job": dashboard.manager.start(data.get("profiles", ""),
                                          data.get("count", 10), data.get("output_root") or None,
                                          capture_mode=data.get("capture_mode", "average"),
                                          account_concurrency=data.get("account_concurrency", 2),
                                          browser_fallback=data.get("browser_fallback", True))})
                    elif path == "/api/open-folder":
                        job = dashboard.manager.snapshot(data.get("job_id"))
                        open_folder(job["output_dir"])
                        self.send(200, {"ok": True})
                    elif path == "/api/choose-folder":
                        with dashboard.folder_lock:
                            chosen = choose_folder()
                        self.send(200, {"path": chosen, "cancelled": not bool(chosen)})
                    elif path == "/api/shutdown":
                        with dashboard.lifecycle_lock:
                            active = dashboard.manager.active_id()
                            if active and not data.get("cancel_active"):
                                self.send(409, {"error": "仍有运行任务，请确认取消后退出。"})
                            else:
                                dashboard.shutting_down.set()
                                self.send(200, {"ok": True})
                                threading.Thread(target=dashboard.shutdown, daemon=True).start()
                    else:
                        match = re.fullmatch(r"/api/jobs/([a-f0-9]{32})/(cancel|retry)", path)
                        if not match:
                            self.send(404, {"error": "接口不存在。"})
                        elif match[2] == "cancel":
                            self.send(200, {"job": dashboard.manager.cancel(match[1])})
                        else:
                            with dashboard.lifecycle_lock:
                                if dashboard.shutting_down.is_set() or dashboard.manager.active_id():
                                    self.send(409, {"error": "工具正在退出或已有活动批次。"})
                                else:
                                    self.send(200, {"job": dashboard.manager.retry(match[1],
                                              browser_fallback=data.get("browser_fallback"))})
                except (CollectorError, ValueError, TypeError, OSError) as exc:
                    self.send(400, {"error": str(exc)})

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]

    def serve(self, open_browser=True):
        if open_browser:
            def open_page():
                try:
                    webbrowser.open(f"http://127.0.0.1:{self.port}/#token={self.token}")
                except (OSError, webbrowser.Error):
                    pass  # Never print the authenticated URL into an error log.
            threading.Thread(target=open_page, daemon=True, name="xtraffic-browser").start()
        try:
            self.server.serve_forever(poll_interval=0.2)
        finally:
            self.shutting_down.set()
            active = self.manager.active_id()
            if active:
                self.manager.cancel(active)
                self.manager.wait(active, timeout=25)
            self.server.server_close()

    def shutdown(self):
        with self.lifecycle_lock:
            self.shutting_down.set()
        active = self.manager.active_id()
        if active:
            self.manager.cancel(active)
            self.manager.wait(active, timeout=25)
        self.server.shutdown()
