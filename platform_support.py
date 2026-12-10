"""Small native desktop operations without a GUI-framework requirement on macOS."""
from pathlib import Path
import os
import subprocess
import sys

from x_traffic import CollectorError


def open_folder(path: str):
    directory = str(Path(path).resolve())
    if not Path(directory).is_dir():
        raise CollectorError("结果目录不存在。")
    if sys.platform == "win32":
        os.startfile(directory)
    elif sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", directory])
    else:
        subprocess.Popen(["xdg-open", directory])


def choose_folder() -> str:
    if sys.platform == "darwin":
        try:
            result = subprocess.run([
                "/usr/bin/osascript", "-e",
                'POSIX path of (choose folder with prompt "选择抓取结果保存目录")',
            ], capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired as exc:
            raise CollectorError("目录选择超时，可重新选择或手动输入路径。") from exc
        if result.returncode == 0:
            return result.stdout.strip()
        if "-128" in result.stderr:
            return ""  # User cancelled the native dialog.
        raise CollectorError("系统目录选择器不可用，可在保存目录框内手动填写路径。")
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as exc:
        raise CollectorError("当前Python没有目录选择组件，可手动输入保存路径。") from exc
    root = tk.Tk()
    root.withdraw()
    try:
        return filedialog.askdirectory(title="选择抓取结果保存目录", parent=root)
    finally:
        root.destroy()


def check_folder_picker() -> bool:
    if sys.platform == "darwin":
        return Path("/usr/bin/osascript").is_file()
    if sys.platform != "win32":
        return True  # A headless Linux environment may enter paths manually.
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    root.update()
    root.destroy()
    return True
