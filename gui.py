"""A small local desktop UI; no web server or background service."""
import os
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from x_traffic import CollectorError, collect, normalize_profile


class TrafficApp:
    def __init__(self, root, profile=""):
        self.root = root
        self.events = queue.Queue()
        self.result = None
        self.busy = False
        self.cancel = threading.Event()
        root.title("X 推文流量 · 最近10条")
        root.geometry("1120x710")
        root.minsize(820, 540)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="输入主页，查看最近推文流量", font=("Microsoft YaHei UI", 18, "bold")).pack(anchor="w")
        ttk.Label(frame, text="公开浏览量、点赞、转发与回复 · 北京时间 · 每次抓取自动保存结果").pack(anchor="w", pady=(6, 18))
        form = ttk.Frame(frame)
        form.pack(fill="x")
        self.profile = tk.StringVar(value=profile)
        self.entry = ttk.Entry(form, textvariable=self.profile, font=("Segoe UI", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.entry.bind("<Return>", lambda event: self.start())
        self.button = ttk.Button(form, text="抓取前10条", command=self.start)
        self.button.pack(side="left", padx=(12, 0), ipady=5)
        options = ttk.Frame(frame)
        options.pack(fill="x", pady=(10, 12))
        self.include = tk.BooleanVar(value=False)
        self.check = ttk.Checkbutton(options, text="包含回复（默认只看主帖及引用帖）", variable=self.include)
        self.check.pack(side="left")
        ttk.Label(options, text="排除纯转发；旧置顶按实际发布时间排序").pack(side="right")
        self.status = tk.StringVar(value="可粘贴 https://x.com/用户名，也可直接输入 @用户名。")
        ttk.Label(frame, textvariable=self.status, wraplength=1050).pack(anchor="w", pady=(2, 10))
        self.bar = ttk.Progressbar(frame, mode="indeterminate")
        self.bar.pack(fill="x", pady=(0, 12))
        columns = ("time", "text", "views", "likes", "reposts", "replies", "source")
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse", height=12)
        for key, name, width in (("time", "发布时间", 135), ("text", "推文内容", 360),
                                 ("views", "浏览量", 90), ("likes", "点赞", 60),
                                 ("reposts", "转发", 60), ("replies", "回复", 60), ("source", "核实状态", 100)):
            self.table.heading(key, text=name)
            self.table.column(key, width=width, minwidth=45, anchor="w" if key in {"time", "text", "source"} else "e")
        scrollbar = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.table.bind("<<TreeviewSelect>>", self.preview)
        self.table.bind("<Double-1>", self.open_post)
        self.detail = tk.Text(frame, height=5, wrap="word", font=("Microsoft YaHei UI", 10), state="disabled")
        self.detail.pack(fill="x", pady=(12, 10))
        bottom = ttk.Frame(frame)
        bottom.pack(fill="x")
        self.summary = tk.StringVar(value="点击一行查看全文，双击打开 X 原帖。")
        ttk.Label(bottom, textvariable=self.summary).pack(side="left")
        self.folder_button = ttk.Button(bottom, text="打开结果文件夹", command=self.open_folder, state="disabled")
        self.folder_button.pack(side="right")
        ttk.Label(frame, text="公开站点可能限流或缓存；失败与未核实数据会单独标明。CSV / JSON / Markdown 随结果保存。",
                  foreground="#666666").pack(anchor="w", pady=(12, 0))
        self.entry.focus_set()
        self.poll_id = root.after(100, self.poll)

    def start(self):
        if self.busy:
            return
        try:
            username = normalize_profile(self.profile.get())
        except (CollectorError, ValueError) as exc:
            messagebox.showerror("检查主页链接", str(exc), parent=self.root)
            return
        self.busy = True
        self.result = None
        self.cancel.clear()
        self.table.delete(*self.table.get_children())
        self.folder_button.configure(state="disabled")
        self.button.configure(state="disabled")
        self.check.configure(state="disabled")
        self.entry.configure(state="disabled")
        self.summary.set("正在抓取…")
        self.bar.start(12)
        include_replies = self.include.get()

        def work():
            try:
                result = collect(username, include_replies=include_replies, cancel=self.cancel,
                                 progress=lambda text: self.events.put(("progress", text)))
                self.events.put(("done", result))
            except Exception as exc:
                # This thread boundary must report unexpected failures and restore controls.
                self.events.put(("error", f"{type(exc).__name__}: {exc}"))
        threading.Thread(target=work, daemon=True, name="x-traffic-fetch").start()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "progress":
                    self.status.set(value)
                    continue
                self.busy = False
                self.bar.stop()
                for widget in (self.button, self.check, self.entry):
                    widget.configure(state="normal")
                if kind == "error":
                    self.status.set("抓取失败：" + value)
                    self.summary.set("未取得可交付结果，可检查链接或稍后再试。")
                    continue
                self.show_result(value)
        except queue.Empty:
            pass
        self.poll_id = self.root.after(100, self.poll)

    def show_result(self, result):
        self.result = result
        for i, post in enumerate(result["posts"]):
            metrics = [f"{post[key]:,}" if post.get(key) is not None else "未知"
                       for key in ("views", "likes", "reposts", "replies")]
            self.table.insert("", "end", iid=str(i), values=(post["published_at"][5:16].replace("T", " "),
                post["text"].replace("\n", " ")[:140], *metrics,
                "X 原帖已核实" if post["source"] == "x_original" else "未通过原帖核实"))
        summary = result["summary"]
        total = f"{summary['views_total']:,}" if summary["views_total"] is not None else "未知"
        mean = f"{summary['views_mean']:,.0f}" if summary["views_mean"] is not None else "未知"
        self.summary.set(f"{len(result['posts'])}/10 条 · 浏览合计 {total} · 均值 {mean} · 原帖核实 {summary['verified_posts']} 条")
        self.status.set(("抓取完成。" if result["complete"] else "结果不完整。") + " ".join(result["warnings"]))
        self.folder_button.configure(state="normal")

    def preview(self, event=None):
        selected = self.table.selection()
        if self.result and selected:
            post = self.result["posts"][int(selected[0])]
            self.detail.configure(state="normal")
            self.detail.delete("1.0", "end")
            self.detail.insert("1.0", post["text"] + "\n\n" + post["url"])
            self.detail.configure(state="disabled")

    def open_post(self, event=None):
        selected = self.table.selection()
        if self.result and selected:
            webbrowser.open(self.result["posts"][int(selected[0])]["url"])

    def open_folder(self):
        if self.result:
            os.startfile(self.result["output_dir"])

    def close(self):
        if self.busy and not messagebox.askyesno("退出", "抓取仍在进行。是否取消并退出？", parent=self.root):
            return
        self.cancel.set()
        self.root.after_cancel(self.poll_id)
        self.root.destroy()


def run_gui(profile=""):
    root = tk.Tk()
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    TrafficApp(root, profile)
    root.mainloop()
