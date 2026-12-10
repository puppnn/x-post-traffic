"""Launch this local tool once, detached from the terminal; no service installation."""
from pathlib import Path
import argparse
import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def write_record(path, value):
    temporary = path.with_name(path.name + "." + str(time.time_ns()) + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def process_identity(pid: int) -> tuple[str, str] | None:
    """Read one recorded PID locally; never display unrelated process information."""
    if sys.platform == "win32":
        return None  # This launcher targets macOS; Windows has start_windows.cmd.
    try:
        born = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], capture_output=True,
                              text=True, timeout=3, check=False).stdout.strip()
        command = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True,
                                 text=True, timeout=3, check=False).stdout.strip()
        return (born, command) if born and command else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="启动本机X原创帖工作台，不安装后台服务。")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if any(importlib.util.find_spec(name) is None for name in ("bs4", "certifi")):
        print("缺少运行依赖，请使用已安装requirements.txt的项目.venv解释器。", file=sys.stderr)
        return 1
    directory = ROOT / "runtime" / "desktop"
    directory.mkdir(parents=True, exist_ok=True)
    record = directory / "launch.json"
    app = ROOT / "app.py"
    local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if record.exists():
        try:
            previous = json.loads(record.read_text(encoding="utf-8"))
            identity = process_identity(int(previous["pid"]))
            if (identity and identity[0] == previous.get("process_start") and
                    identity[1] == previous.get("process_command") and str(app) in identity[1]):
                print("本项目工作台已在运行，请切回原标签页；未重复启动。")
                return 0
        except (OSError, ValueError, KeyError, TypeError):
            pass
    # Per-launch unique handshake avoids trusting an old ready file after a failed spawn.
    ready = directory / ("ready_" + str(time.time_ns()) + ".json")
    command = [sys.executable, "-X", "utf8", str(app), "--ready-file", str(ready)]
    if args.no_browser:
        command.append("--no-browser")
    kwargs = {"cwd": str(ROOT), "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    with (directory / "app.log").open("ab") as stream:
        process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, **kwargs)
    born = process_identity(process.pid)
    metadata = {"pid": process.pid, "started_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "process_start": born[0] if born else None, "process_command": born[1] if born else None,
                "app": str(app), "ready_file": str(ready)}
    write_record(record, metadata)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if ready.exists():
            try:
                data = json.loads(ready.read_text(encoding="utf-8"))
                if data.get("pid") == process.pid:
                    url = f"http://127.0.0.1:{data['port']}/"
                    with local_opener.open(url, timeout=3) as response:
                        if response.status != 200:
                            raise OSError("本机页面检查未通过。")
                    born = process_identity(process.pid)
                    metadata.update(port=data["port"], ready=True,
                                    process_start=born[0] if born else metadata["process_start"],
                                    process_command=born[1] if born else metadata["process_command"])
                    write_record(record, metadata)
                    print("本机工作台已启动；请使用自动打开的浏览器页面。")
                    print("运行记录：" + str(record))
                    print("请在界面点击“退出工具”结束；没有创建开机服务或计划任务。")
                    return 0
            except (OSError, ValueError, KeyError, TypeError):
                pass  # A partial/late handshake must not orphan an otherwise starting app.
        if process.poll() is not None:
            print("启动失败，请查看runtime/desktop/app.log；没有自动重复启动。", file=sys.stderr)
            return 1
        time.sleep(0.15)
    print("启动状态待核实，请先检查已记录PID和日志，不要重复启动。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
