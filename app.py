"""Desktop entry point and command-line interface for the original-post workbench."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

from analytics import analyze
from batch import JobManager, atomic_json
from local_server import Dashboard
from platform_support import check_folder_picker
from x_traffic import CollectorError, now


def resource_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def state_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "XPostTraffic" / "jobs"
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data" / "jobs"
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "XPostTraffic" / "jobs"


def self_test(report: Path) -> int:
    """Offline executable smoke test: the packaged runtime, assets, auth and statistics."""
    with tempfile.TemporaryDirectory(prefix="xtraffic-smoke-") as directory:
        dashboard = Dashboard(resource_root() / "web_assets", Path(directory) / "state")
        thread = threading.Thread(target=dashboard.serve, kwargs={"open_browser": False}, daemon=True)
        thread.start()
        checks = {}
        local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            base = f"http://127.0.0.1:{dashboard.port}"
            for path in ("/", "/style.css", "/app.js", "/charts.js"):
                with local_opener.open(base + path, timeout=5) as response:
                    checks[path] = response.status == 200 and bool(response.read())
            request = urllib.request.Request(base + "/api/config", headers={"X-Session-Token": dashboard.token})
            with local_opener.open(request, timeout=5) as response:
                checks["authenticated_api"] = json.load(response)["default_count"] == 10
            try:
                local_opener.open(base + "/api/config", timeout=5)
                checks["reject_unauthenticated"] = False
            except urllib.error.HTTPError as exc:
                checks["reject_unauthenticated"] = exc.code == 403
            posts = [dict(source="x_original", classification_verified=True, views=value,
                          is_reply=False, is_quote=False, is_repost=False) for value in range(10)]
            checks["strict_average"] = analyze(posts, 10)["average_views"] == 4.5
            posts[0]["views"] = None
            checks["missing_is_incomplete"] = analyze(posts, 10)["average_views"] is None
            import certifi
            import ssl
            checks["certificates"] = bool(ssl.create_default_context(cafile=certifi.where()).get_ca_certs())
            checks["folder_picker_runtime"] = check_folder_picker()
        finally:
            dashboard.shutdown()
            thread.join(5)
        checks["server_closed"] = not thread.is_alive()
        result = {"passed": all(checks.values()), "checks": checks, "frozen": bool(getattr(sys, "frozen", False)),
                  "executable": str(Path(sys.executable)), "checked_at": now()}
        result["asset_hashes"] = {name: hashlib.sha256((resource_root() / "web_assets" / name).read_bytes()).hexdigest()
                                  for name in ("index.html", "style.css", "app.js", "charts.js")}
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if result["passed"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="X 原创帖平均浏览量：批量主页、本机工作台")
    parser.add_argument("profiles", nargs="*", help="主页或用户名（可多个）")
    parser.add_argument("--profiles-file", type=Path)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--mode", choices=("average", "full"), default="average", help="默认均值和粉丝数，full保留正文、互动和分析")
    parser.add_argument("--account-concurrency", type=int, choices=range(1, 5), default=2, help="同时处理的账号数，默认2")
    parser.add_argument("--no-browser-fallback", action="store_true", help="命令行抓取时不打开临时浏览器核实 X 动态页面")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--self-test", type=Path, metavar="REPORT_JSON")
    args = parser.parse_args()
    if args.self_test:
        return self_test(args.self_test)
    try:
        profiles = "\n".join(args.profiles)
        if args.profiles_file:
            profiles += "\n" + args.profiles_file.read_text(encoding="utf-8-sig")
        if args.cli or profiles and not args.gui:
            manager = JobManager(args.state_dir or state_root())
            job = manager.start(profiles, args.count, args.output, capture_mode=args.mode,
                                account_concurrency=args.account_concurrency, browser_fallback=not args.no_browser_fallback)
            previous = None
            while True:
                job = manager.wait(job["id"], timeout=0.5)
                if job["message"] != previous:
                    if sys.stdout:
                        print(job["message"], flush=True)
                    previous = job["message"]
                if job["status"] not in {"queued", "running"}:
                    break
            for account in job["accounts"]:
                result = account.get("result") or {}
                value = result.get("average_views")
                fans = result.get("followers_count")
                if sys.stdout:
                    reference = result.get("reference_average_views")
                    mean_text = f"{value:,.2f}" if value is not None else "不完整"
                    if value is None and reference is not None:
                        mean_text = f"{reference:,.2f}（镜像参考 · 未核实）"
                    print(f"@{account['username']} | 平均浏览量 " + mean_text +
                          " | 粉丝数 " + (f"{fans:,}" if fans is not None else "未知") +
                          ("（镜像快照）" if result.get("followers_source") == "mirror" else ""))
            if sys.stdout:
                print("结果目录：" + job["output_dir"])
            return 0 if job["status"] == "completed" else 2
        dashboard = Dashboard(resource_root() / "web_assets", args.state_dir or state_root(), args.port)
        if args.ready_file:
            atomic_json(args.ready_file, {"pid": os.getpid(), "port": dashboard.port,
                "started_at": now(), "frozen": bool(getattr(sys, "frozen", False))})
        dashboard.serve(open_browser=not args.no_browser)
        return 0
    except KeyboardInterrupt:
        if "manager" in locals():
            active = manager.active_id()
            if active:
                manager.cancel(active)
                manager.wait(active, timeout=25)
        return 130
    except (CollectorError, OSError, ValueError) as exc:
        if sys.stderr:
            print("操作失败：" + str(exc), file=sys.stderr)
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(exc), "X 推文流量工具", 16)
        return 1


if __name__ == "__main__":
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.stderr and hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
