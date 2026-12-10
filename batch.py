"""Serial account queue, independent outcomes and durable local exports."""
from __future__ import annotations

import copy
import csv
import html
import json
import os
import re
import threading
import uuid
from pathlib import Path

from collector import collect_originals, default_output_root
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


def atomic_json(path: Path, data):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def write_exports(job: dict):
    directory = Path(job["output_dir"])
    atomic_json(directory / "batch.json", job)
    summary_fields = ["username", "average_views", "status", "requested_count", "sample_count", "verified_count", "error"]
    with (directory / "summary.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=summary_fields)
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
    fields = ["username", "post_id", "published_at", "text", "views", "likes", "reposts", "replies",
              "quotes", "bookmarks", "url", "source", "classification_verified", "fetched_at", "verification_error"]
    with (directory / "all_posts.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for account in job["accounts"]:
            for post in (account.get("result") or {}).get("posts", []):
                writer.writerow({key: csv_safe(post.get(key)) for key in fields})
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
                         html.escape(str(post.get("views"))) + " · " + html.escape(post.get("source", "")) +
                         "<p>" + html.escape(post["text"]).replace("\n", "<br>") + "</p></li>")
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
    (directory / "report.html").write_text(report, encoding="utf-8")


class JobManager:
    def __init__(self, state_root: Path, collector=collect_originals):
        self.root = state_root
        self.root.mkdir(parents=True, exist_ok=True)
        self.collector = collector
        self.lock = threading.RLock()
        self.jobs = {}
        self.cancel_events = {}
        self.threads = {}
        for path in sorted(self.root.glob("*.json"))[-40:]:
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if not re.fullmatch(r"[a-f0-9]{32}", job.get("id", "")):
                    continue
                if job["status"] in ACTIVE:
                    job["status"] = "cancelled"
                    job["message"] = "上次程序已退出；该任务未自动重放，可选择重试未完成账号。"
                    for account in job["accounts"]:
                        if account["status"] in ACTIVE:
                            account["status"] = "cancelled"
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

    def start(self, profiles: str, count: int = 10, output_root: str | Path | None = None, retry_of=None):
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
                   "finished_at": None, "output_dir": str(directory.resolve()),
                   "total_accounts": len(parsed["valid"]), "completed_accounts": 0,
                   "current_username": None, "message": "等待开始", "retry_of": retry_of,
                   "input_warnings": {"duplicates": parsed["duplicates"], "invalid": parsed["invalid"]},
                   "accounts": [dict(account, status="queued", message="等待中", error=None, result=None,
                                     progress={"phase": "discover", "current": 0, "total": count})
                                for account in parsed["valid"]]}
            self.jobs[job_id] = job
            self.cancel_events[job_id] = threading.Event()
            self._save(job)
            thread = threading.Thread(target=self._run, args=(job_id,), daemon=True, name="xtraffic-batch")
            self.threads[job_id] = thread
            thread.start()
            return self.snapshot(job_id)

    def _run(self, job_id):
        job = self.jobs[job_id]
        cancel = self.cancel_events[job_id]
        with self.lock:
            job["status"] = "running"
            self._save(job)
        try:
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
                        self._save(job)

                try:
                    result = self.collector(account["profile_url"], job["count"],
                                            Path(job["output_dir"]) / "accounts", cancel=cancel, event=event)
                    with self.lock:
                        account["result"] = result
                        account["status"] = result["status"]
                        account["message"] = "已完整核实" if result["complete"] else "部分结果，正式均值留空"
                    if result.get("rate_limited"):
                        job["message"] = "站点限流，已保存结果并停止剩余账号；可稍后重试。"
                        cancel.set()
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
                    write_exports(job)
            with self.lock:
                if cancel.is_set():
                    for account in job["accounts"]:
                        if account["status"] in ACTIVE:
                            account["status"] = "cancelled"
                            account["message"] = "已取消，未继续请求"
                    job["status"] = "cancelled"
                elif all(a["status"] == "completed" for a in job["accounts"]):
                    job["status"] = "completed"
                elif any(a.get("result") for a in job["accounts"]):
                    job["status"] = "partial"
                else:
                    job["status"] = "failed"
                job["finished_at"] = now()
                job["current_username"] = None
                job["message"] = {"completed": "全部账号已完整核实", "partial": "批次完成，部分账号结果不完整",
                                  "failed": "批次未取得可用结果", "cancelled": job["message"] if "限流" in job["message"] else "已取消并保存已取得结果"}[job["status"]]
                self._save(job)
                write_exports(job)
        except OSError:
            with self.lock:
                job["status"] = "failed"
                job["finished_at"] = now()
                job["message"] = "结果保存失败，请检查目标目录权限和磁盘空间。"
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
        profiles = [a["profile_url"] for a in previous["accounts"] if a["status"] != "completed"]
        if not profiles:
            raise CollectorError("该批次没有需要重试的账号。")
        return self.start("\n".join(profiles), previous["count"], Path(previous["output_dir"]).parent, retry_of=job_id)

    def wait(self, job_id, timeout=None):
        thread = self.threads.get(job_id)
        if thread:
            thread.join(timeout)
        return self.snapshot(job_id)
