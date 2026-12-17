"""Chinese desktop front end. Run with pythonw -m rea_video.desktop on Windows."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .desktop_job import mode

BG, WHITE, INK, MUTED = "#f2f5fa", "#ffffff", "#142541", "#55677f"
BLUE, GREEN, AMBER, LINE = "#2254d7", "#06795d", "#a55a07", "#dbe3ef"
CHECKS = {
    "base": ("基础环境", "Python  /  FFmpeg  /  ffprobe"),
    "links": ("网页解析", "抖音分享链接  /  yt-dlp"),
    "vision": ("画面理解", "Ollama  /  Qwen3-VL"),
    "ocr": ("文字识别", "PaddleOCR"),
    "sam": ("主体跟踪", "SAM 2"),
}


def worker(task, events):
    # A console-less child also keeps FFmpeg and model subprocesses off the desktop.
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    last = None
    try:
        with subprocess.Popen([str(python), "-X", "utf8", "-u", "-m", "rea_video.desktop_job"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            proc.stdin.write(json.dumps(task))
            proc.stdin.close()
            for line in proc.stdout:
                if line.startswith("REA "):
                    event = json.loads(line[4:])
                    if event["kind"] in {"error", "result", "ready"}:
                        last = event
                    else:
                        events.put(event)
                elif line.startswith(("SAM 2", "PaddleOCR")) or "] 本地识别" in line:
                    events.put(dict(kind="progress", text=line.strip()))
        events.put(last or dict(kind="error", text=f"后台进程退出（{proc.returncode}），请重新检查环境。"))
    except (OSError, ValueError) as exc:
        events.put(dict(kind="error", text=f"无法运行后台任务，请检查 Python 安装。\n{exc}"))


def open_item(path):
    try:
        if os.name == "nt":
            os.startfile(path)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    except OSError as exc:
        messagebox.showerror("无法打开", f"{path}\n{exc}")


def label(parent, text, size=10, color=INK, bold=False, **opts):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                    font=("Microsoft YaHei UI", size, "bold" if bold else "normal"),
                    anchor="w", padx=0, pady=0, **opts)


def button(parent, text, action, primary=False):
    bg, fg = (BLUE, WHITE) if primary else (parent["bg"], BLUE)
    return tk.Button(parent, text=text, command=action, relief="flat", borderwidth=0,
                     padx=10, pady=9 if primary else 4, cursor="hand2", bg=bg, fg=fg,
                     activebackground="#173ea8" if primary else "#edf3ff", activeforeground=fg,
                     disabledforeground="#bdcffb" if primary else "#8492a8",
                     font=("Microsoft YaHei UI", 12 if primary else 10, "bold"))


class Desktop:
    def __init__(self, root, output):
        self.root, self.output = root, output
        self.events = queue.Queue()
        self.details, self.ready = {}, {}
        self.state, self.pending, self.result = "", "", None
        root.configure(bg=BG)
        root.title("视频提示词  ·  rea-video")
        root.resizable(True, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=28, pady=(22, 16))
        mark = tk.Canvas(header, bg=BG, width=44, height=44, highlightthickness=0)
        mark.pack(side="left", padx=(0, 12))
        mark.create_rectangle(1, 1, 43, 43, fill=BLUE, outline="")
        mark.create_polygon(16, 11, 16, 33, 33, 22, fill=WHITE)
        label(header, "视频提示词", 18, bold=True).pack(side="left")
        label(header, "rea-video", 11, MUTED).pack(side="left", padx=10, pady=(6, 0))
        button(header, "打开输出目录", self.open_folder).pack(side="right")

        def card():
            frame = tk.Frame(root, bg=WHITE, padx=21, pady=14, highlightbackground=LINE, highlightcolor=LINE,
                             highlightthickness=1)
            frame.pack(fill="x", padx=28, pady=(0, 14))
            return frame

        form = card()
        row = tk.Frame(form, bg=WHITE)
        row.pack(fill="x")
        label(row, "视频地址", 12, bold=True).pack(side="left")
        self.browse = button(row, "选择文件", self.choose)
        self.browse.pack(side="right")
        self.paste_btn = button(row, "粘贴", self.paste)
        self.paste_btn.pack(side="right")
        field = tk.Frame(form, bg=WHITE, highlightthickness=1, highlightbackground="#b6c6db",
                         highlightcolor=BLUE)
        field.pack(fill="x", pady=(8, 10))
        self.value = tk.StringVar()
        self.entry = tk.Entry(field, relief="flat", font=("Microsoft YaHei UI", 12),
                              textvariable=self.value, fg=INK, bg=WHITE, insertbackground=BLUE)
        self.entry.pack(fill="x", padx=11, pady=10)
        self.hint = label(field, "粘贴整段抖音分享文字、网页链接或本地视频路径", 11, "#75859c")
        self.hint.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.value.trace_add("write", self.placeholder)
        self.placeholder()
        self.entry.bind("<Return>", lambda e: self.start())
        self.entry.bind("<Button-3>", lambda e: self.paste())
        self.entry.bind("<FocusIn>", lambda e: field.configure(highlightbackground=BLUE))
        self.entry.bind("<FocusOut>", lambda e: field.configure(highlightbackground="#b6c6db"))
        label(form, "网页链接只保存提示词.txt，本地视频额外保留参考帧和分析报告。", 10, MUTED).pack(anchor="w")
        self.run = button(form, "生成提示词", self.start, True)
        self.run.pack(fill="x", pady=(16, 12))
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Task.Horizontal.TProgressbar", thickness=3, borderwidth=0,
                        background=BLUE, troughcolor="#eaf0f9", lightcolor=BLUE, darkcolor=BLUE)
        strip = tk.Frame(form, bg=LINE, height=4)
        strip.pack(fill="x", pady=(0, 10))
        self.bar = ttk.Progressbar(strip, mode="indeterminate", style="Task.Horizontal.TProgressbar")
        self.bar.place(relwidth=1, relheight=1)
        info = tk.Frame(form, bg=WHITE)
        info.pack(fill="x")
        self.status = label(info, "", 10, MUTED)
        self.status.pack(side="left")
        self.clock = label(info, "", 10, MUTED)
        self.clock.pack(side="right")
        self.links = tk.Frame(info, bg=WHITE)
        button(self.links, "打开提示词", lambda: open_item(self.result)).pack(side="left")
        self.frames = button(self.links, "查看分镜", lambda: open_item(self.result.parent / "逐镜头"))

        env = card()
        row = tk.Frame(env, bg=WHITE)
        row.pack(fill="x", pady=(0, 8))
        self.heading = label(row, "环境自检", 12, bold=True)
        self.heading.pack(side="left")
        self.retry = button(row, "重新检查", self.check)
        self.retry.pack(side="right")
        button(row, "查看详情", self.show_details).pack(side="right")
        self.badges = {}
        for key, (title, subtitle) in CHECKS.items():
            row = tk.Frame(env, bg=WHITE)
            row.pack(fill="x", pady=4)
            label(row, title, width=12).pack(side="left")
            label(row, subtitle, 10, MUTED).pack(side="left", padx=(12, 0))
            badge = label(row, "", 10, MUTED)
            badge.pack(side="right", padx=8)
            self.badges[key] = badge
        label(root, "本机分析  ·  网页视频只在内存读取  ·  完成后清理临时分析图",
              9, MUTED).pack(pady=(0, 18))
        root.update_idletasks()
        width = max(root.winfo_reqwidth(), round(root.winfo_fpixels("1i") * 7))
        height = root.winfo_reqheight()
        root.minsize(width, height)
        root.geometry(f"{width}x{height}+{max(0,(root.winfo_screenwidth()-width)//2)}"
                      f"+{max(0,(root.winfo_screenheight()-height)//2-30)}")
        self.entry.focus_set()
        self.check()
        self.poll()

    def placeholder(self, *_):
        if self.value.get():
            self.hint.place_forget()
        else:
            self.hint.place(x=14, rely=.5, anchor="w")

    def paste(self):
        if self.entry["state"] != "normal":
            return
        try:
            self.value.set(" ".join(self.root.clipboard_get().splitlines()).strip())
            self.entry.focus_set()
        except tk.TclError:
            self.status.configure(text="剪贴板中没有文字，请先复制视频地址。", fg=AMBER)

    def choose(self):
        path = filedialog.askopenfilename(title="选择视频", filetypes=[
            ("视频文件", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.flv *.wmv *.mts"), ("所有文件", "*")])
        if path:
            self.value.set(path)
            self.entry.focus_set()

    def show_details(self):
        text = "\n\n".join(CHECKS[k][0] + "\n" + detail for k, detail in self.details.items())
        messagebox.showinfo("环境检查详情", text or "正在检查，请稍候。", parent=self.root)

    def open_folder(self):
        if self.result:
            open_item(self.result.parent)
        elif self.output.exists():
            open_item(self.output)
        else:
            messagebox.showinfo("输出目录", str(self.output))

    def lock(self, locked):
        for widget in (self.entry, self.run, self.browse, self.paste_btn):
            widget.configure(state="disabled" if locked else "normal")

    def launch(self, state, status, **task):
        self.state, self.started = state, time.monotonic()
        self.retry.configure(state="disabled")
        self.status.configure(text=status, fg=MUTED)
        self.bar.configure(mode="indeterminate")
        self.bar.start(15)
        threading.Thread(target=worker, args=(dict(output=str(self.output), **task), self.events),
                         daemon=True).start()

    def check(self):
        self.links.pack_forget()
        self.ready.clear()
        self.details.clear()
        self.lock(False)
        self.heading.configure(text="环境自检")
        for badge in self.badges.values():
            badge.configure(text="检查中", fg=MUTED)
        self.launch("check", "正在检查本机环境，可以先输入视频地址…")

    def start(self):
        if self.pending or self.state == "running":
            return
        value = self.value.get().strip()
        if not value:
            self.status.configure(text="请先粘贴视频链接或选择文件。", fg=AMBER)
            self.entry.focus_set()
            return
        if self.state == "check":
            self.pending = value
            self.lock(True)
            self.status.configure(text="自检结束后将自动开始生成…", fg=BLUE)
        elif self.ready.get("base"):
            self.links.pack_forget()
            self.lock(True)
            self.run.configure(text="正在生成…")
            self.launch("running", "准备读取视频…", value=value, ready=self.ready.copy())

    def handle(self, kind, **data):
        if kind == "check":
            key, ok = data["name"], data["ok"]
            self.details[key] = data["detail"]
            self.badges[key].configure(text="●  正常" if ok else "●  不可用", fg=GREEN if ok else AMBER)
            return
        if kind == "progress":
            self.status.configure(text=data["text"][:50])
            return
        self.state = ""
        self.bar.stop()
        self.bar.configure(mode="determinate", value=100 if kind == "result" else 0)
        self.retry.configure(state="normal")
        self.run.configure(text="生成提示词")
        self.lock(False)
        pending, self.pending = self.pending, ""
        if kind == "error":
            self.status.configure(text="任务未完成，请根据提示重试。", fg=AMBER)
            messagebox.showerror("未完成", data["text"], parent=self.root)
        elif kind == "ready":
            self.ready = data["ready"]
            self.clock.configure(text="")
            count = sum(self.ready.values())
            self.heading.configure(text=f"环境自检   {count} / {len(CHECKS)}")
            if self.ready["base"]:
                hint = "可以生成提示词" if self.ready["links"] else "链接不可用，请选择本地文件"
                self.status.configure(text=f"{mode(self.ready)}  ·  {hint}", fg=GREEN if count == 5 else AMBER)
                if pending:
                    self.start()
            else:
                self.status.configure(text="基础环境缺失，请查看详情并重新检查。", fg=AMBER)
        else:
            self.result = Path(data["file"])
            if data.get("text_only"):
                self.frames.pack_forget()
            else:
                self.frames.pack(side="left")
            self.status.configure(text=f"已保存提示词.txt  ·  {data['count']} 个镜头  ·  {data['level']}", fg=GREEN)
            self.links.pack(side="right", padx=6)
            open_item(self.result)
        if not self.ready.get("base") and self.state != "check":
            self.run.configure(state="disabled")

    def poll(self):
        while not self.events.empty():
            self.handle(**self.events.get_nowait())
        if self.state:
            self.clock.configure(text=f"{int(time.monotonic()-self.started)} 秒")
        self.root.after(100, self.poll)

    def close(self):
        if self.state == "running":
            messagebox.showinfo("生成中", "请保持窗口打开，等待文件保存完成。可以最小化窗口。")
        else:
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-home", type=Path)
    parser.add_argument("--output", type=Path, default=Path.home() / "rea-video" / "输出")
    args = parser.parse_args()
    if args.model_home:
        os.environ.setdefault("REA_LOCAL_AI_HOME", str(args.model_home))
    root = tk.Tk()
    icon = Path(sys.executable).with_name("rea-video.ico")
    if os.name == "nt" and icon.is_file():
        root.iconbitmap(str(icon))
    Desktop(root, args.output.resolve())
    root.mainloop()


if __name__ == "__main__":
    main()
