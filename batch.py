"""Serial account queue, independent outcomes and durable local exports."""
from __future__ import annotations

import copy
import contextlib
import csv
import html
import io
import json
import os
import re
import threading
import uuid
from pathlib import Path

from collector import FetchError, collect_originals, default_output_root, validate_capture_mode
from x_traffic import CollectorError, csv_safe, normalize_profile, now

ACTIVE = {"queued", "running"}


def parse_profiles(text: str) -> dict:
    if not isinstance(text, str) or len(text) > 50000:
        raise CollectorError("请输入主页名单（最多50000字符）。")
    valid, invalid, duplicates, seen = [], [], [], set()
    total = 0
    for line_number, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("#"):
            continue
        for value in re.split(r"[\s,;，；]+", line.strip()):
            if not value:
                continue
            total += 1
            try:
                username = normalize_profile(value)
            except (CollectorError, ValueError) as exc:
                # Invalid input may contain a user-pasted credential URL. Do not persist it.
                invalid.append({"line": line_number, "error": str(exc)})
                continue
            if username.lower() in seen:
                duplicates.append(username)
                continue
            seen.add(username.lower())
            valid.append({"username": username, "profile_url": "https://x.com/" + username})
    if len(valid) > 200:
        raise CollectorError("单个批次最多200个账号，请拆分名单。")
    return {"valid": valid, "invalid": invalid, "duplicates": duplicates, "total_inputs": total}


@contextlib.contextmanager
def atomic_open(path: Path, *, encoding="utf-8", newline=None):
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("w", encoding=encoding, newline=newline) as stream:
            yield stream
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()


def atomic_json(path: Path, data):
    with atomic_open(path) as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


def render_exports(job: dict, only=None):
    documents = {}

    def export(name, writer, *, encoding="utf-8", newline=None):
        if only is not None and only != name:
            return
        stream = io.StringIO(newline=newline)
        writer(stream)
        documents[name] = ("\ufeff" if encoding == "utf-8-sig" else "") + stream.getvalue()

    export("batch.json", lambda stream: json.dump(job, stream, ensure_ascii=False, indent=2))
    if only == "batch.json":
        return documents
    minimal = job.get("capture_mode", "full") == "average"
    summary_fields = (["username", "average_views", "requested_count", "status"] if minimal else
                      ["username", "average_views", "status", "requested_count", "sample_count", "verified_count", "error"])
    def write_summary(stream):
        writer = csv.DictWriter(stream, fieldnames=summary_fields, extrasaction="ignore")
        writer.writeheader()
        for account in job["accounts"]:
            result = account.get("result") or {}
            analysis = result.get("analysis") or {}
            writer.writerow({key: csv_safe(value) for key, value in {
                "username": account["username"], "average_views": result.get("average_views"),
                "status": account["status"], "requested_count": job["count"],
                "sample_count": analysis.get("sample_count", 0), "verified_count": analysis.get("verified_count", 0),
                "error": account.get("error") or "",
            }.items()})
    export("summary.csv", write_summary, encoding="utf-8-sig", newline="")
    if only == "summary.csv":
        return documents
    minimal = job.get("capture_mode", "full") == "average"
    fields = (["username", "post_id", "published_at", "views", "url", "source", "verification_method",
               "classification_verified", "fetched_at", "verification_error"] if minimal else
              ["username", "post_id", "published_at", "text", "views", "likes", "reposts", "replies",
               "quotes", "bookmarks", "url", "source", "classification_verified", "fetched_at", "verification_error"])
    def write_posts(stream):
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for account in job["accounts"]:
            for post in (account.get("result") or {}).get("posts", []):
                writer.writerow({key: csv_safe(post.get(key)) for key in fields})
    export("all_posts.csv", write_posts, encoding="utf-8-sig", newline="")
    if only == "all_posts.csv":
        return documents
    rows, details = [], []
    for account in job["accounts"]:
        result = account.get("result") or {}
        mean = result.get("average_views")
        rows.append("<tr><td>@" + html.escape(account["username"]) + "</td><td>" +
                    (f"{mean:,.2f}" if mean is not None else "—（不完整）") + "</td></tr>")
        posts = []
        for post in result.get("posts", []):
            posts.append('<li><a href="' + html.escape(post["url"], quote=True) + '">' +
                         html.escape(post["published_at"]) + "</a> · 浏览 " +
                         html.escape(str(post["views"]) if post.get("views") is not None else "未知") + " · " + html.escape(post.get("source", "")) +
                         "<p>" + html.escape(post.get("text") or "轻量模式未采集正文").replace("\n", "<br>") + "</p></li>")
        details.append("<details><summary>@" + html.escape(account["username"]) + " · " +
                       html.escape(account["status"]) + "</summary><ul>" + "".join(posts) + "</ul></details>")
    report = ("<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content='width=device-width'>"
              "<title>X 原创帖平均浏览量</title><style>body{font:15px system-ui;max-width:1100px;margin:40px auto;"
              "padding:20px;color:#172033;background:#f5f7fb}table{width:100%;border-collapse:collapse;background:white}"
              "th,td{padding:14px;text-align:left;border-bottom:1px solid #dde3ef}details{background:white;padding:16px;"
              "margin-top:12px}p{white-space:normal;overflow-wrap:anywhere}summary{cursor:pointer}</style>"
              f"<h1>最近{job['count']}条原创帖平均浏览量</h1><p>生成于 " + html.escape(now()) +
              "。排除转发、引用转发和回复；全部N条核实后才计算总和/N。</p><table><thead><tr><th>账号</th>"
              f"<th>{job['count']}条原创帖平均浏览量</th></tr></thead><tbody>" + "".join(rows) +
              "</tbody></table><h2>折叠明细</h2>" + "".join(details) +
              "<p>公开镜像可能缓存。浏览量是展示次数；不可据此推断去重人数或商业转化。</p></html>")
    export("report.html", lambda stream: stream.write(report))
    return documents


def write_exports(job: dict):
    directory = Path(job["output_dir"])
    errors = []
    only = "summary.csv" if job.get("capture_mode", "full") == "average" else None
    for name, text in render_exports(job, only=only).items():
        try:
            with atomic_open(directory / name) as stream:
                stream.write(text)
        except OSError as exc:
            errors.append(f"{name}写入失败（{type(exc).__name__}），请关闭占用文件；网页仍可下载最新数据。")
    return errors


class JobManager:
    def __init__(self, state_root: Path, collector=collect_originals):
        self.root = state_root
        self.root.mkdir(parents=True, exist_ok=True)
        self.collector = collector
        self.lock = threading.RLock()
        self.export_lock = threading.Lock()
        self.jobs = {}
        self.cancel_events = {}
        self.threads = {}
        def modified(path):
            try:
                return path.stat().st_mtime
            except OSError:
                return 0
        for path in sorted(self.root.glob("*.json"), key=modified, reverse=True)[:40]:
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(job, dict):
                    continue
                if not re.fullmatch(r"[a-f0-9]{32}", job.get("id", "")):
                    continue
                if (job["id"] != path.stem or not isinstance(job.get("accounts"), list) or
                        not isinstance(job.get("created_at"), str) or
                        any(not isinstance(a, dict) or "status" not in a for a in job["accounts"])):
                    continue
                if job["status"] in ACTIVE:
                    job["status"] = "cancelled"
                    job["message"] = "上次程序已退出；该任务未自动重放，可选择重试未完成账号。"
                    for account in job["accounts"]:
                        if account["status"] in ACTIVE:
                            account["status"] = "cancelled"
                    job["finished_at"] = now()
                    job["current_username"] = None
                    try:
                        self._save(job)
                    except OSError:
                        job["recovery_warning"] = "恢复状态未能落盘；当前界面仍按中断处理，未自动重放。"
                self.jobs[job["id"]] = job
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def active_id(self):
        with self.lock:
            return next((key for key, value in self.jobs.items() if value["status"] in ACTIVE), None)

    def snapshot(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise CollectorError("任务不存在。")
            return copy.deepcopy(self.jobs[job_id])

    def history(self):
        with self.lock:
            return [copy.deepcopy(job) for job in sorted(self.jobs.values(), key=lambda j: j["created_at"], reverse=True)]

    def _save(self, job):
        atomic_json(self.root / (job["id"] + ".json"), job)

    def refresh_exports(self, job_id):
        with self.export_lock:
            snapshot = self.snapshot(job_id)
            errors = write_exports(snapshot)
        with self.lock:
            job = self.jobs[job_id]
            previous = (job.get("export_warnings", []), job["message"])
            job["export_warnings"] = errors
            message = job["message"].split("；导出告警：", 1)[0]
            job["message"] = message + ("；导出告警：" + " ".join(errors) if errors else "")
            if previous != (errors, job["message"]):
                try:
                    self._save(job)
                except OSError:
                    job["export_state_warning"] = "导出告警暂未落盘；抓取结果与批次完成状态不受影响。"
        return errors

    def start(self, profiles: str, count: int = 10, output_root: str | Path | None = None, retry_of=None,
              capture_mode="average"):
        capture_mode = validate_capture_mode(capture_mode)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 200:
            raise CollectorError("N应为1–200之间的整数。")
        parsed = parse_profiles(profiles)
        if not parsed["valid"]:
            raise CollectorError("名单中没有有效账号。")
        destination = Path(output_root).expanduser() if output_root else default_output_root()
        if not destination.is_absolute() or str(destination).startswith("\\\\"):
            raise CollectorError("请选择本机绝对目录。")
        with self.lock:
            if self.active_id():
                raise CollectorError("已有活动批次，请等待完成或先取消。")
            job_id = uuid.uuid4().hex
            directory = destination / ("batch_" + now().replace(":", "").replace("+", "_") + "_" + job_id[:8])
            directory.mkdir(parents=True, exist_ok=False)
            job = {"id": job_id, "status": "queued", "count": count, "created_at": now(),
                   "capture_mode": capture_mode,
                   "finished_at": None, "output_dir": str(directory.resolve()),
                   "total_accounts": len(parsed["valid"]), "completed_accounts": 0,
                   "current_username": None, "message": "等待开始", "retry_of": retry_of,
                   "input_warnings": {"duplicates": parsed["duplicates"], "invalid": parsed["invalid"]},
                   "accounts": [dict(account, status="queued", message="等待中", error=None, result=None,
                                     progress={"phase": "discover", "current": 0, "total": count})
                                for account in parsed["valid"]]}
            self._save(job)
            self.jobs[job_id] = job
            self.cancel_events[job_id] = threading.Event()
            thread = threading.Thread(target=self._run, args=(job_id,), daemon=True, name="xtraffic-batch")
            self.threads[job_id] = thread
            thread.start()
            return self.snapshot(job_id)

    def _run(self, job_id):
        job = self.jobs[job_id]
        cancel = self.cancel_events[job_id]
        limited = False
        try:
            with self.lock:
                job["status"] = "running"
                self._save(job)
            for account in job["accounts"]:
                if cancel.is_set():
                    break
                with self.lock:
                    account["status"] = "running"
                    job["current_username"] = account["username"]
                    self._save(job)

                def event(value):
                    with self.lock:
                        account["progress"] = {key: value[key] for key in ("phase", "current", "total")}
                        account["message"] = value["message"]
                        job["message"] = "@" + account["username"] + "：" + value["message"]
                        # UI reads live memory. Persist at account boundaries so a busy JSON
                        # reader cannot turn one progress update into an account failure.

                try:
                    result = self.collector(account["profile_url"], job["count"],
                                            Path(job["output_dir"]) / "accounts", cancel=cancel, event=event,
                                            capture_mode=job["capture_mode"])
                    with self.lock:
                        account["result"] = result
                        account["status"] = result["status"]
                        account["message"] = ("已取消，结果不完整" if result["status"] == "cancelled" else
                                              "已完整核实" if result["complete"] else "部分结果，正式均值留空")
                    if result.get("rate_limited"):
                        limited = True
                except FetchError as exc:
                    with self.lock:
                        account["status"] = "cancelled" if cancel.is_set() else "failed"
                        account["error"] = str(exc)
                        account["message"] = str(exc)
                    limited = exc.status == 429
                except (CollectorError, OSError) as exc:
                    with self.lock:
                        account["status"] = "cancelled" if cancel.is_set() else "failed"
                        account["error"] = str(exc)
                        account["message"] = str(exc)
                except Exception as exc:
                    # A single unexpected account error must not destroy completed accounts.
                    with self.lock:
                        account["status"] = "failed"
                        account["error"] = f"账号处理异常（{type(exc).__name__}）"
                        account["message"] = account["error"]
                with self.lock:
                    job["completed_accounts"] += 1
                    self._save(job)
                self.refresh_exports(job_id)
                if limited:
                    break
            with self.lock:
                if cancel.is_set() or limited:
                    for account in job["accounts"]:
                        if account["status"] in ACTIVE:
                            account["status"] = "cancelled"
                            account["message"] = "站点限流，未开始请求" if limited else "已取消，未继续请求"
                    job["stop_reason"] = "rate_limited" if limited else "user_cancelled"
                    job["status"] = "partial" if limited and any(a.get("result") for a in job["accounts"]) else "failed" if limited else "cancelled"
                elif all(a["status"] == "completed" for a in job["accounts"]):
                    job["status"] = "completed"
                elif any(a.get("result") for a in job["accounts"]):
                    job["status"] = "partial"
                else:
                    job["status"] = "failed"
                job["finished_at"] = now()
                job["current_username"] = None
                job["message"] = "站点限流，已保存结果并停止剩余账号，可稍后重试。" if limited else {"completed": "全部账号已完整核实", "partial": "批次完成，部分账号结果不完整",
                                  "failed": "批次未取得可用结果", "cancelled": job["message"] if "限流" in job["message"] else "已取消并保存已取得结果"}[job["status"]]
                self._save(job)
            self.refresh_exports(job_id)
        except OSError:
            with self.lock:
                job["status"] = "failed"
                job["finished_at"] = now()
                job["message"] = "结果保存失败，请检查目标目录权限和磁盘空间。"
                job["current_username"] = None
                for account in job["accounts"]:
                    if account["status"] == "running":
                        account["status"] = "failed"
                        account["error"] = "任务状态或结果保存失败。"
                    elif account["status"] == "queued":
                        account["status"] = "cancelled"
                        account["message"] = "存储失败，未继续请求。"
                try:
                    self._save(job)
                except OSError:
                    pass

    def cancel(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise CollectorError("任务不存在。")
            if self.jobs[job_id]["status"] not in ACTIVE:
                return self.snapshot(job_id)
            if job_id in self.cancel_events:
                self.cancel_events[job_id].set()
            self.jobs[job_id]["message"] = "正在取消，在途请求结束后保存结果…"
            return self.snapshot(job_id)

    def retry(self, job_id):
        previous = self.snapshot(job_id)
        profiles = [a["profile_url"] for a in previous["accounts"] if a["status"] != "completed" or not (a.get("result") or {}).get("complete")]
        if not profiles:
            raise CollectorError("该批次没有需要重试的账号。")
        return self.start("\n".join(profiles), previous["count"], Path(previous["output_dir"]).parent,
                          retry_of=job_id, capture_mode=previous.get("capture_mode", "full"))

    def wait(self, job_id, timeout=None):
        thread = self.threads.get(job_id)
        if thread:
            thread.join(timeout)
        return self.snapshot(job_id)
