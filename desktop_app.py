# Copyright (c) 2026 CHWMQ
# GitHub: https://github.com/chwmq
# Website: https://chwmq.github.io

from __future__ import annotations

import argparse
import copy
import ctypes
import hashlib
import math
import os
import queue
import random
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from pathlib import Path
from tkinter import messagebox
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageStat, ImageTk

import liquid as lq
from errors import ServiceError
from github_service import (
    DownloadManager,
    GitHubService,
    build_source_asset,
    normalize_repo_input,
    pick_installers,
    system_downloads_dir,
)

APP_NAME = "CITHUB++"
PLACEHOLDER = "例如  HloongDev/Lumedesktop"
FILTER_PLACEHOLDER = "筛选版本"

C_INK = (24, 25, 30)
C_SUB = (68, 72, 84)
C_DIM = (120, 124, 136)
C_FAINT = (154, 158, 170)
C_WHITE = (255, 255, 255)

BG_FALLBACK = "#f7f8fa"
ENTRY_BG_FALLBACK = "#f0f1f4"
ENTRY_FG = "#16171c"
ENTRY_PH = "#8b909b"
VEIL_LIGHT = (234, 235, 239)

TRAFFIC_SPECS = (
    ("win_close", (255, 95, 87), "close", (96, 12, 10)),
    ("win_min", (254, 188, 46), "min", (110, 66, 0)),
    ("win_max", (40, 200, 64), "max", (8, 96, 24)),
)

FALLBACK_SEARCH_ERROR = {
    "code": "unexpected",
    "title": "遇到了一点意外情况",
    "message": "查询时软件内部出现了没有预料到的问题。",
    "hint": "请再点一次“查询”；如果仍然失败，可以关闭软件后重新打开。",
    "retryable": True,
}

FALLBACK_LOOKUP_ERROR = {
    "code": "lookup_failed",
    "title": "查找安装包时出了点意外",
    "message": "读取这个版本的发布资源时，软件内部出现了没有预料到的问题。",
    "hint": "请点“重试”再试一次；如果仍然失败，可以关闭软件后重新打开。",
    "retryable": True,
}

SOURCE_FALLBACK_CODES = (
    "no_installer",
    "rate_limited",
    "network_error",
    "network_timeout",
    "upstream_unavailable",
    "upstream_error",
    "bad_response",
    "access_denied",
)

HELP_LINES = (
    "输入 作者/项目名（如 HloongDev/Lumedesktop）或粘贴项目链接。",
    "点选一个版本，软件会优先从它的发布资源里下载 .exe / .msi 安装包。",
    "如果这个版本没有安装包，会自动改为下载源码 ZIP 压缩包。",
    "下载的内容都保存在系统的“下载”文件夹，同名文件不会覆盖。",
)

def human_size(value) -> str:
    n = max(0, int(value or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{n / (1024 * 1024 * 1024):.2f} GB"

def downloads_label(path) -> str:
    try:
        name = Path(path).name or str(path)
    except (TypeError, ValueError):
        name = "下载"
    return "下载" if name.lower() == "downloads" else name

def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

def prepare_root(root: tk.Tk) -> None:
    try:
        dpi = float(root.winfo_fpixels("1i"))
    except Exception:
        dpi = 96.0
    scale = max(1.0, dpi / 96.0)
    lq.init_scale(scale)
    try:
        root.tk.call("tk", "scaling", dpi / 72.0)
    except Exception:
        pass

def resource_path(rel: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parent / rel

def default_download_dir() -> Path:
    target = system_downloads_dir()
    try:
        target.mkdir(parents=True, exist_ok=True)
        return target
    except OSError:
        return Path(tempfile.mkdtemp(prefix="github-installer-downloads-"))

def write_error_log(text: str) -> str:
    try:
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).resolve().parent
        else:
            base = Path(__file__).resolve().parent
        filename = "CITHUB++-错误日志.txt"
        target = base / filename
        try:
            handle = open(target, "a", encoding="utf-8")
        except OSError:
            target = Path(tempfile.gettempdir()) / filename
            handle = open(target, "a", encoding="utf-8")
        with handle:
            handle.write(time.strftime("[%Y-%m-%d %H:%M:%S]\n") + text.rstrip() + "\n\n")
        return str(target)
    except Exception:
        return ""

def open_in_file_manager(folder: Path, select_file: Path | None = None) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            if select_file is not None and Path(select_file).is_file():
                subprocess.Popen(["explorer", "/select,", str(select_file)])
            else:
                import os

                os.startfile(str(folder))
            return True
        if sys.platform == "darwin":
            cmd = ["open", "-R", str(select_file)] if select_file and Path(select_file).is_file() else ["open", str(folder)]
            subprocess.Popen(cmd)
            return True
        subprocess.Popen(["xdg-open", str(folder)])
        return True
    except Exception:
        return False

def work_area(root) -> tuple:
    if sys.platform == "win32":
        try:
            class _Rect(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            rect = _Rect()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                if rect.right - rect.left > 0 and rect.bottom - rect.top > 0:
                    return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()

def monitor_work_area(root, hwnd=None) -> tuple:
    if sys.platform == "win32":
        try:
            class _Rect(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            class _MonInfo(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_ulong),
                    ("rcMonitor", _Rect),
                    ("rcWork", _Rect),
                    ("dwFlags", ctypes.c_ulong),
                ]

            user32 = ctypes.windll.user32
            hmon = user32.MonitorFromWindow(hwnd or user32.GetForegroundWindow(), 2)
            if hmon:
                info = _MonInfo()
                info.cbSize = ctypes.sizeof(_MonInfo)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                    r = info.rcWork
                    if r.right - r.left > 0 and r.bottom - r.top > 0:
                        return r.left, r.top, r.right, r.bottom
        except Exception:
            pass
    return work_area(root)

def fit_window(root: tk.Tk, logical_w: int = 1000, logical_h: int = 740) -> tuple:
    wl, wt_, wr, wb = work_area(root)
    aw, ah = wr - wl, wb - wt_
    w = min(lq.p(logical_w), aw - lq.p(24))
    h = min(lq.p(logical_h), ah - lq.p(24))
    w = max(lq.p(360), w)
    h = max(lq.p(420), h)
    x = wl + max(0, (aw - w) // 2)
    y = wt_ + max(0, (ah - h) // 2)
    root.geometry(f"{w}x{h}+{x}+{y}")
    return w, h

def _lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k

def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)

def download_progress(job: dict, status: str) -> float | None:
    if status != "active" or not isinstance(job, dict):
        return None
    total = job.get("total_bytes")
    got = int(job.get("bytes") or 0)
    if got <= 0 or not isinstance(total, (int, float)) or total <= 0:
        return None
    return max(0.0, min(1.0, got / float(total)))

def _hex(rgb) -> str:
    return "#%02x%02x%02x" % (int(max(0, min(255, rgb[0]))), int(max(0, min(255, rgb[1]))), int(max(0, min(255, rgb[2]))))

def _hgrad3(w: int, h: int, c1: tuple, c2: tuple, c3: tuple) -> Image.Image:
    strip = Image.new("RGB", (128, 1))
    px = strip.load()
    for x in range(128):
        u = x / 127.0
        if u < 0.5:
            k = u / 0.5
            col = tuple(int(c1[i] * (1 - k) + c2[i] * k) for i in range(3))
        else:
            k = (u - 0.5) / 0.5
            col = tuple(int(c2[i] * (1 - k) + c3[i] * k) for i in range(3))
        px[x, 0] = col
    return strip.resize((max(1, w), max(1, h)), Image.BICUBIC)

class DesktopApp:
    def __init__(self, root: tk.Tk, github=None, downloads=None, download_dir=None) -> None:
        self.root = root
        self.download_dir = Path(download_dir) if download_dir is not None else (
            Path(downloads.download_dir) if downloads is not None else default_download_dir()
        )
        self.github = github if github is not None else GitHubService()
        self.downloads = downloads if downloads is not None else DownloadManager(self.download_dir)

        self.repo: dict = {}
        self.tags: list = []
        self.filtered: list = []
        self.filter_text: str = ""
        self.selected_tag = None
        self.searching = False
        self.error = None
        self.rate = None
        self.help_open = False
        self.mode = "home"
        self.overlay = None

        self._search_token = 0
        self._search_queue: "queue.Queue" = queue.Queue()
        self._search_poll_id = None
        self._asset_token = 0
        self._asset_queue: "queue.Queue" = queue.Queue()
        self._asset_poll_id = None
        self._dl_poll_id = None
        self._closing = False
        self._loop_id = None

        self._hwnd = None
        self._maximized = False
        self._restore_rect = None
        self._press = None
        self._cursor = ""
        self._edge_cursors = {
            "w": "size_we", "e": "size_we", "n": "size_ns", "s": "size_ns",
            "nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
        }

        self.time = 0.0
        self.hero = 1.0
        self.hero_target = 1.0
        self.sheet = 0.0
        self.sheet_target = 0.0
        self.sheet_h = 0.0
        self.help_anim = 0.0
        self.scroll = 0.0
        self.scroll_target = 0.0
        self._max_scroll = 0.0
        self.orb_pop = 0.0
        self.hover_id = None
        self.hover_vals: dict = {}
        self.nudge_until = 0.0
        self._bar_jitter = 0.0
        self._bar_jitter_target = 0.0
        self._bar_jitter_next = 0.0
        self.closing_hint_until = 0.0
        self._frame_ms = 33.0
        self._last_t = time.perf_counter()
        self._perf = {"render_ms": 0.0, "frames": 0, "max_ms": 0.0}

        self._aurora = None
        self._bg_size = None
        self._frame_i = 0
        self._bg_cache = None
        self._frosted_cache = None
        self._sprites: dict = {}
        self._regions: list = []
        self._lay: dict = {}
        self._repo_bg_new = None
        self._filter_bg_new = None
        self._repo_bg_applied = None
        self._filter_bg_applied = None
        self._list_vp = None
        self._rows_geo = (0, 0, 0, 0.0)
        self._help_size = None
        self._veil_light = None
        self._base_scene_cache = None
        self._base_regions = ()
        self._base_max_scroll = 0.0
        self._overlay_bg = None
        self._pending_resize = None

        self.W = 0
        self.H = 0
        self._build_tk()

    def _build_tk(self) -> None:
        root = self.root
        root.title(APP_NAME)
        root.configure(bg=BG_FALLBACK)
        self._icon_photo = None
        self._apply_window_icon()
        try:
            root.overrideredirect(True)
        except tk.TclError:
            pass
        self.canvas = tk.Canvas(root, highlightthickness=0, bd=0, bg=BG_FALLBACK, takefocus=1)
        self.canvas.pack(fill="both", expand=True)
        self.img_item = self.canvas.create_image(0, 0, anchor="nw")
        self.photo = None

        self.repo_entry = self._make_entry(lq.p(17))
        self.repo_win = self.canvas.create_window(0, 0, window=self.repo_entry, anchor="nw", state="hidden")
        self.filter_entry = self._make_entry(lq.p(13))
        self.filter_win = self.canvas.create_window(0, 0, window=self.filter_entry, anchor="nw", state="hidden")

        self._repo_ph = True
        self._filter_ph = True
        self.repo_entry.configure(fg=ENTRY_PH)
        self.repo_entry.insert(0, PLACEHOLDER)
        self.filter_entry.configure(fg=ENTRY_PH)
        self.filter_entry.insert(0, FILTER_PLACEHOLDER)

        self.repo_entry.bind("<Return>", self.on_submit)
        self.repo_entry.bind("<KP_Enter>", self.on_submit)
        self.repo_entry.bind("<FocusIn>", self._on_repo_focus_in)
        self.repo_entry.bind("<FocusOut>", self._on_repo_focus_out)
        self.repo_entry.bind("<Control-a>", self._select_all_repo)
        self.repo_entry.bind("<Control-A>", self._select_all_repo)

        self.filter_entry.bind("<KeyRelease>", self._on_filter_key)
        self.filter_entry.bind("<FocusIn>", self._on_filter_focus_in)
        self.filter_entry.bind("<FocusOut>", self._on_filter_focus_out)
        self.filter_entry.bind("<Escape>", self._on_filter_escape)
        self.filter_entry.bind("<Return>", self._on_filter_return)
        self.filter_entry.bind("<Control-a>", self._select_all_filter)
        self.filter_entry.bind("<Control-A>", self._select_all_filter)

        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Double-Button-1>", self._on_double)
        self.root.bind_all("<MouseWheel>", self._on_wheel)
        self.root.bind("<Escape>", self._on_escape)
        self.root.bind("<Up>", self._on_up)
        self.root.bind("<Down>", self._on_down)
        self.root.bind("<Alt-F4>", self._on_alt_f4)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.root.update_idletasks()
        self.root.update()
        self.W = max(360, int(self.canvas.winfo_width()))
        self.H = max(420, int(self.canvas.winfo_height()))
        self._bg_size = (self.W, self.H)
        self._veil_light = Image.new("RGB", (self.W, self.H), VEIL_LIGHT)
        self._pending_resize = None
        self.canvas.bind("<Configure>", self._on_configure)
        self._setup_borderless()
        self._start_loop()

    def _apply_window_icon(self) -> None:
        try:
            icon = resource_path("assets/icon.png")
            if icon.is_file():
                self._icon_photo = tk.PhotoImage(file=str(icon))
                self.root.iconphoto(True, self._icon_photo)
        except Exception:
            self._icon_photo = None

    def _setup_borderless(self) -> None:
        if sys.platform != "win32":
            return
        try:
            user32 = ctypes.windll.user32
            root_id = self.root.winfo_id()
            hwnd = user32.GetParent(root_id) or root_id
            self._hwnd = hwnd
            gwl_style, gwl_exstyle = -16, -20
            ws_ex_appwindow, ws_ex_toolwindow = 0x00040000, 0x00000080
            ws_minimizebox, ws_maximizebox, ws_sysmenu = 0x00020000, 0x00010000, 0x00080000
            ex = user32.GetWindowLongW(hwnd, gwl_exstyle)
            ex = (ex | ws_ex_appwindow) & ~ws_ex_toolwindow
            user32.SetWindowLongW(hwnd, gwl_exstyle, ex)
            style = user32.GetWindowLongW(hwnd, gwl_style)
            style |= ws_minimizebox | ws_maximizebox | ws_sysmenu
            user32.SetWindowLongW(hwnd, gwl_style, style)
            flags = 0x0020 | 0x0001 | 0x0002 | 0x0004
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, flags)
            user32.ShowWindow(hwnd, 0)
            user32.ShowWindow(hwnd, 5)
            user32.SetForegroundWindow(hwnd)
            self._set_corner_pref(True)
        except Exception:
            self._hwnd = None

    def _set_corner_pref(self, rounded: bool) -> None:
        if sys.platform != "win32" or not self._hwnd:
            return
        try:
            pref = ctypes.c_int(2 if rounded else 1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(self._hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass

    def _make_entry(self, font_px: int) -> tk.Entry:
        return tk.Entry(
            self.canvas,
            relief="flat",
            bd=0,
            highlightthickness=0,
            bg=ENTRY_BG_FALLBACK,
            fg=ENTRY_FG,
            insertbackground=ENTRY_FG,
            insertwidth=max(2, lq.p(2)),
            selectbackground="#1d1e24",
            selectforeground="#ffffff",
            disabledbackground=ENTRY_BG_FALLBACK,
            disabledforeground="#9a9ea8",
            font=("Microsoft YaHei UI", -int(max(9, font_px))),
        )

    def _min_size(self) -> tuple:
        wl, wt_, wr, wb = monitor_work_area(self.root, self._hwnd)
        aw, ah = wr - wl, wb - wt_
        return (
            max(lq.p(360), min(lq.p(800), aw - lq.p(16))),
            max(lq.p(420), min(lq.p(600), ah - lq.p(16))),
        )

    def _minimize(self) -> None:
        if sys.platform == "win32" and self._hwnd:
            try:
                ctypes.windll.user32.ShowWindow(self._hwnd, 6)
                return
            except Exception:
                pass
        try:
            self.root.iconify()
        except tk.TclError:
            pass

    def _is_minimized(self) -> bool:
        if sys.platform == "win32" and self._hwnd:
            try:
                return bool(ctypes.windll.user32.IsIconic(self._hwnd))
            except Exception:
                pass
        try:
            return self.root.state() == "iconic"
        except tk.TclError:
            return False

    def _toggle_maximize(self) -> None:
        if self._maximized and self._restore_rect:
            x, y, w, h = self._restore_rect
            self._maximized = False
            self._restore_rect = None
            self._set_corner_pref(True)
            self.root.geometry(f"{int(w)}x{int(h)}+{int(x)}+{int(y)}")
        else:
            self._restore_rect = (
                self.root.winfo_x(),
                self.root.winfo_y(),
                max(lq.p(360), self.root.winfo_width()),
                max(lq.p(420), self.root.winfo_height()),
            )
            wl, wt_, wr, wb = monitor_work_area(self.root, self._hwnd)
            self._maximized = True
            self._set_corner_pref(False)
            self.root.geometry(f"{int(wr - wl)}x{int(wb - wt_)}+{int(wl)}+{int(wt_)}")

    def _on_alt_f4(self, _e=None):
        self.on_close()
        return "break"

    def set_repo_input(self, text: str) -> None:
        self._repo_ph = False
        self.repo_entry.configure(fg=ENTRY_FG)
        self.repo_entry.delete(0, "end")
        if text:
            self.repo_entry.insert(0, text)

    def get_repo_input(self) -> str:
        if self._repo_ph:
            return ""
        try:
            return self.repo_entry.get().strip()
        except tk.TclError:
            return ""

    def _on_repo_focus_in(self, _e=None) -> None:
        if self._repo_ph:
            self._repo_ph = False
            self.repo_entry.delete(0, "end")
            self.repo_entry.configure(fg=ENTRY_FG)

    def _on_repo_focus_out(self, _e=None) -> None:
        if self.searching:
            return
        try:
            empty = not self.repo_entry.get().strip()
        except tk.TclError:
            return
        if empty and not self._repo_ph:
            self._repo_ph = True
            self.repo_entry.delete(0, "end")
            self.repo_entry.configure(fg=ENTRY_PH)
            self.repo_entry.insert(0, PLACEHOLDER)

    def _select_all_repo(self, _e=None):
        self.repo_entry.selection_range(0, "end")
        self.repo_entry.icursor("end")
        return "break"

    def _focus_repo(self) -> None:
        try:
            if self.overlay is not None or self.help_open:
                return
            self.repo_entry.focus_set()
            self.repo_entry.icursor("end")
        except tk.TclError:
            pass

    def _reset_filter_entry(self) -> None:
        self._filter_ph = True
        self.filter_text = ""
        try:
            self.filter_entry.delete(0, "end")
            self.filter_entry.insert(0, FILTER_PLACEHOLDER)
            self.filter_entry.configure(fg=ENTRY_PH)
        except tk.TclError:
            pass

    def _on_filter_focus_in(self, _e=None) -> None:
        if self._filter_ph:
            self._filter_ph = False
            self.filter_entry.delete(0, "end")
            self.filter_entry.configure(fg=ENTRY_FG)

    def _on_filter_focus_out(self, _e=None) -> None:
        try:
            empty = not self.filter_entry.get().strip()
        except tk.TclError:
            return
        if empty and not self._filter_ph:
            self._filter_ph = True
            self.filter_entry.delete(0, "end")
            self.filter_entry.configure(fg=ENTRY_PH)
            self.filter_entry.insert(0, FILTER_PLACEHOLDER)

    def _on_filter_key(self, _e=None):
        if self._filter_ph:
            text = ""
        else:
            try:
                text = self.filter_entry.get().strip()
            except tk.TclError:
                text = ""
        if text != self.filter_text:
            self.filter_text = text
            self.apply_filter()
        return None

    def _on_filter_escape(self, _e=None):
        self._reset_filter_entry()
        self.apply_filter()
        self._focus_repo()
        return "break"

    def _on_filter_return(self, _e=None):
        self._focus_repo()
        return "break"

    def _select_all_filter(self, _e=None):
        self.filter_entry.selection_range(0, "end")
        self.filter_entry.icursor("end")
        return "break"

    def apply_filter(self) -> None:
        q = self.filter_text.strip().lower()
        self.filtered = [t for t in self.tags if (not q or q in str(t.get("name", "")).lower())]
        if self.selected_tag is not None and not any(str(t.get("name")) == self.selected_tag for t in self.filtered):
            self.selected_tag = None
        self.scroll = 0.0
        self.scroll_target = 0.0

    def on_submit(self, _event=None):
        if self.searching:
            return "break"
        if self.overlay is not None:
            return "break"
        raw = self.get_repo_input()
        self._search_token += 1
        token = self._search_token
        self.searching = True
        self.error = None
        self.help_open = False
        self._clear_results()
        self.hero_target = 1.0
        try:
            self.repo_entry.configure(state="disabled")
        except tk.TclError:
            pass
        self.root.focus_set()
        worker = threading.Thread(target=self._search_worker, args=(token, raw), name="tag-search", daemon=True)
        worker.start()
        self._schedule_search_poll()
        return "break"

    def _clear_results(self) -> None:
        self.repo = {}
        self.tags = []
        self.filtered = []
        self.selected_tag = None
        self.rate = None
        self.mode = "home"
        self._reset_filter_entry()
        self.scroll = 0.0
        self.scroll_target = 0.0

    def _search_worker(self, token: int, raw: str) -> None:
        try:
            data = self.github.fetch_repo_and_tags(raw)
            self._search_queue.put((token, {"ok": True, "data": data}))
        except ServiceError as exc:
            self._search_queue.put((token, {"ok": False, "error": exc.to_dict()}))
        except Exception:
            write_error_log("查询时发生未预期的错误：\n" + traceback.format_exc())
            self._search_queue.put((token, {"ok": False, "error": dict(FALLBACK_SEARCH_ERROR)}))

    def _schedule_search_poll(self) -> None:
        self._cancel_search_poll()
        self._search_poll_id = self.root.after(60, self._poll_search)

    def _cancel_search_poll(self) -> None:
        if self._search_poll_id is not None:
            try:
                self.root.after_cancel(self._search_poll_id)
            except Exception:
                pass
            self._search_poll_id = None

    def _poll_search(self) -> None:
        self._search_poll_id = None
        outcome = None
        try:
            while True:
                token, data = self._search_queue.get_nowait()
                if token == self._search_token:
                    outcome = data
        except queue.Empty:
            pass
        if outcome is not None:
            self._search_finished(outcome)
        elif self.searching:
            self._search_poll_id = self.root.after(60, self._poll_search)

    def _search_finished(self, outcome: dict) -> None:
        self.searching = False
        self._cancel_search_poll()
        try:
            self.repo_entry.configure(state="normal")
        except tk.TclError:
            pass
        if outcome.get("ok"):
            data = outcome.get("data") or {}
            self.repo = data.get("repo") if isinstance(data.get("repo"), dict) else {}
            self.tags = data.get("tags") if isinstance(data.get("tags"), list) else []
            self.rate = data.get("rate") if isinstance(data.get("rate"), dict) else None
            self.filtered = list(self.tags)
            self.filter_text = ""
            self._reset_filter_entry()
            self.selected_tag = None
            self.error = None
            self.mode = "results"
            self.hero_target = 0.0
            self.scroll = 0.0
            self.scroll_target = 0.0
            try:
                self.canvas.focus_set()
            except tk.TclError:
                pass
        else:
            self.mode = "home"
            self.hero_target = 1.0
            self.error = outcome.get("error") or dict(FALLBACK_SEARCH_ERROR)
            try:
                self.repo_entry.focus_set()
                self.repo_entry.icursor("end")
            except tk.TclError:
                pass

    def select_tag(self, name: str) -> None:
        if any(str(t.get("name")) == name for t in self.filtered):
            self.selected_tag = name

    def _move_selection(self, delta: int) -> None:
        if self.mode != "results" or self.overlay is not None or self.help_open or not self.filtered:
            return
        names = [str(t.get("name")) for t in self.filtered]
        if self.selected_tag in names:
            idx = names.index(self.selected_tag)
            idx = max(0, min(len(names) - 1, idx + delta))
        else:
            idx = 0 if delta > 0 else len(names) - 1
        self.select_tag(names[idx])
        if self._list_vp is not None:
            row_h, gap, n, content_h = self._rows_geo
            vh = self._list_vp[3]
            step = row_h + gap
            y = idx * step
            if y < self.scroll:
                self.scroll_target = float(y)
            elif y + row_h > self.scroll + vh:
                self.scroll_target = float(y + row_h - vh)

    def _on_up(self, _e=None):
        if self._is_typing():
            return None
        self._move_selection(-1)
        return None

    def _on_down(self, _e=None):
        if self._is_typing():
            return None
        self._move_selection(1)
        return None

    def _is_typing(self) -> bool:
        try:
            f = self.root.focus_get()
        except Exception:
            return False
        return f in (self.repo_entry, self.filter_entry)

    def _nudge_select(self) -> None:
        self.nudge_until = self.time + 1.0

    def _row_dbl(self, name: str) -> None:
        if self.overlay is not None:
            return
        self.select_tag(name)
        self.on_download_clicked()

    def on_download_clicked(self) -> None:
        if self.overlay is not None:
            return
        if self.searching:
            return
        if not self.selected_tag:
            self._nudge_select()
            return
        full = str(self.repo.get("full_name") or "")
        tag = str(self.selected_tag)
        if not full or not tag:
            return
        self.overlay = {
            "status": "preparing",
            "stage": "lookup",
            "repo": full,
            "tag": tag,
            "repo_name": str(self.repo.get("name") or full.split("/")[-1]),
            "installers": [],
            "asset": None,
            "fallback": False,
            "job": {},
            "job_id": None,
            "error": None,
            "saved_path": "",
            "filename": "",
            "size": 0,
        }
        self.sheet_target = 1.0
        self.orb_pop = 1.0
        self.sheet_h = float(self._overlay_metrics(self.W // 1))
        self.error = None
        self.help_open = False
        try:
            self.canvas.focus_set()
        except tk.TclError:
            pass
        self._begin_lookup()

    def _begin_lookup(self) -> None:
        ov = self.overlay
        if ov is None:
            return
        self._cancel_dl_poll()
        self._asset_token += 1
        token = self._asset_token
        ov.update(status="preparing", stage="lookup", error=None, installers=[], asset=None, fallback=False, job={}, job_id=None, cancelled=False)
        self.closing_hint_until = 0.0
        full, tag = str(ov["repo"]), str(ov["tag"])
        worker = threading.Thread(target=self._lookup_worker, args=(token, full, tag), name="release-lookup", daemon=True)
        worker.start()
        self._cancel_asset_poll()
        self._asset_poll_id = self.root.after(60, self._poll_asset)

    def _lookup_worker(self, token: int, full: str, tag: str) -> None:
        try:
            data = self.github.fetch_release_installers(full, tag)
            self._asset_queue.put((token, {"ok": True, "data": data}))
        except ServiceError as exc:
            self._asset_queue.put((token, {"ok": False, "error": exc.to_dict()}))
        except Exception:
            write_error_log("查找安装包时发生未预期的错误：\n" + traceback.format_exc())
            self._asset_queue.put((token, {"ok": False, "error": dict(FALLBACK_LOOKUP_ERROR)}))

    def _cancel_asset_poll(self) -> None:
        if self._asset_poll_id is not None:
            try:
                self.root.after_cancel(self._asset_poll_id)
            except Exception:
                pass
            self._asset_poll_id = None

    def _poll_asset(self) -> None:
        self._asset_poll_id = None
        outcome = None
        try:
            while True:
                token, data = self._asset_queue.get_nowait()
                if token == self._asset_token:
                    outcome = data
        except queue.Empty:
            pass
        ov = self.overlay
        if outcome is not None:
            self._lookup_finished(outcome)
        elif ov is not None and ov.get("stage") == "lookup":
            self._asset_poll_id = self.root.after(60, self._poll_asset)

    def _lookup_finished(self, outcome: dict) -> None:
        ov = self.overlay
        if ov is None or ov.get("stage") != "lookup" or ov.get("cancelled"):
            return
        if outcome.get("ok"):
            data = outcome.get("data") or {}
            rate = data.get("rate")
            if isinstance(rate, dict):
                self.rate = rate
            installers = data.get("installers") if isinstance(data.get("installers"), list) else []
            ov["installers"] = installers
            if not installers:
                self._start_source_fallback()
            elif len(installers) == 1:
                ov["asset"] = installers[0]
                self.orb_pop = 1.0
                self._begin_download_job()
            else:
                ov["status"] = "choose"
                ov["stage"] = "choose"
                self.orb_pop = 1.0
        else:
            err = outcome.get("error") or dict(FALLBACK_LOOKUP_ERROR)
            if str(err.get("code") or "") in SOURCE_FALLBACK_CODES:
                self._start_source_fallback()
                return
            ov["status"] = "error"
            ov["error"] = err
            self.orb_pop = 1.0

    def _start_source_fallback(self) -> None:
        ov = self.overlay
        if ov is None:
            return
        try:
            asset = build_source_asset(str(ov.get("repo") or ""), str(ov.get("tag") or ""))
        except ServiceError as exc:
            ov["status"] = "error"
            ov["error"] = exc.to_dict()
            self.orb_pop = 1.0
            return
        ov["installers"] = []
        ov["asset"] = asset
        ov["fallback"] = True
        self.orb_pop = 1.0
        self._begin_download_job()

    def _pick_installer(self, index: int) -> None:
        ov = self.overlay
        if ov is None or ov.get("status") != "choose":
            return
        items = ov.get("installers") or []
        if 0 <= index < len(items):
            ov["asset"] = items[index]
            self.orb_pop = 1.0
            self._begin_download_job()

    def _begin_download_job(self) -> None:
        ov = self.overlay
        if ov is None:
            return
        asset = ov.get("asset")
        if not isinstance(asset, dict):
            self._begin_lookup()
            return
        ov.update(status="active", stage="download", error=None, job={}, job_id=None, cancelled=False)
        self.closing_hint_until = 0.0
        self._cancel_asset_poll()
        try:
            job = self.downloads.create(ov["repo"], ov["tag"], asset)
        except ServiceError as exc:
            ov["status"] = "error"
            ov["error"] = exc.to_dict()
            self.orb_pop = 1.0
            return
        except Exception:
            write_error_log("创建下载任务时发生未预期的错误：\n" + traceback.format_exc())
            ov["status"] = "error"
            ov["error"] = {
                "code": "download_failed",
                "title": "下载没有开始",
                "message": "准备下载时软件内部出现了没有预料到的问题。",
                "hint": "请点“重试”再试一次；如果仍然失败，可以关闭软件后重新打开。",
                "retryable": True,
            }
            self.orb_pop = 1.0
            return
        ov["job"] = job or {}
        ov["job_id"] = (job or {}).get("id")
        self._handle_job(job or {})
        if ov["status"] == "active":
            self._schedule_dl_poll()

    def retry_download(self) -> None:
        ov = self.overlay
        if ov is None or ov.get("status") != "error":
            return
        if ov.get("stage") == "download" and isinstance(ov.get("asset"), dict):
            self._begin_download_job()
        else:
            self._begin_lookup()

    def _schedule_dl_poll(self) -> None:
        self._cancel_dl_poll()
        self._dl_poll_id = self.root.after(110, self._poll_dl)

    def _cancel_dl_poll(self) -> None:
        if self._dl_poll_id is not None:
            try:
                self.root.after_cancel(self._dl_poll_id)
            except Exception:
                pass
            self._dl_poll_id = None

    def _poll_dl(self) -> None:
        self._dl_poll_id = None
        ov = self.overlay
        if ov is None or ov.get("status") != "active" or not ov.get("job_id") or ov.get("cancelled"):
            return
        job = self.downloads.get(ov["job_id"])
        if job is None:
            ov["status"] = "error"
            ov["error"] = {
                "code": "job_missing",
                "title": "下载任务不见了",
                "message": "软件没有找到刚才的下载任务，可能被意外中断了。",
                "hint": "请点“重试”重新下载。",
                "retryable": True,
            }
            self.orb_pop = 1.0
            return
        self._handle_job(job)
        if ov["status"] == "active":
            self._schedule_dl_poll()

    def _handle_job(self, job: dict) -> None:
        ov = self.overlay
        if ov is None or ov.get("cancelled"):
            return
        ov["job"] = job
        state = str(job.get("status") or "")
        if state == "cancelled":
            self.cancel_download()
            return
        if state in ("queued", "downloading"):
            ov["status"] = "active"
        elif state == "done":
            if ov["status"] != "done":
                ov["status"] = "done"
                self.orb_pop = 1.0
            path = str(job.get("saved_path") or "")
            filename = str(job.get("filename") or "")
            size = job.get("total_bytes") or job.get("bytes") or 0
            try:
                if path and Path(path).is_file():
                    size = Path(path).stat().st_size
                    if not filename:
                        filename = Path(path).name
            except OSError:
                pass
            ov.update(saved_path=path, filename=filename or "（未知文件名）", size=size)
        elif state == "error":
            if ov["status"] != "error":
                ov["status"] = "error"
                ov["error"] = job.get("error") or {"title": "下载没有完成", "message": "下载过程中遇到了一点问题。", "hint": ""}
                self.orb_pop = 1.0
        else:
            ov["status"] = "error"
            ov["error"] = {"title": "下载状态异常", "message": "软件收到了看不懂的下载状态。", "hint": "请点“重试”再试一次。", "retryable": True}
            self.orb_pop = 1.0

    def close_overlay(self) -> None:
        ov = self.overlay
        if ov is None:
            return
        if ov.get("status") in ("active", "preparing"):
            self.cancel_download()
            return
        self.sheet_target = 0.0
        self._cancel_dl_poll()
        self._cancel_asset_poll()

    def cancel_download(self, wait: bool = False) -> None:
        ov = self.overlay
        if ov is None:
            return
        if ov.get("status") not in ("active", "preparing") or ov.get("cancelled"):
            return
        ov["cancelled"] = True
        if ov.get("stage") == "lookup":
            self._asset_token += 1
        self._cancel_asset_poll()
        self._cancel_dl_poll()
        job_id = ov.get("job_id")
        if job_id and hasattr(self.downloads, "cancel"):
            try:
                self.downloads.cancel(job_id, wait=wait)
            except TypeError:
                try:
                    self.downloads.cancel(job_id)
                except Exception:
                    write_error_log("取消下载时发生未预期的错误：\n" + traceback.format_exc())
            except Exception:
                write_error_log("取消下载时发生未预期的错误：\n" + traceback.format_exc())
        self.sheet_target = 0.0

    def _finalize_overlay_close(self) -> None:
        self._cancel_dl_poll()
        self._cancel_asset_poll()
        self.overlay = None
        self.sheet = 0.0
        self.sheet_target = 0.0
        self.sheet_h = 0.0
        self._base_scene_cache = None
        self._base_regions = ()
        self._base_max_scroll = 0.0
        self._overlay_bg = None
        try:
            self.canvas.focus_set()
        except tk.TclError:
            pass

    def _open_overlay_file(self) -> None:
        ov = self.overlay
        if ov is None:
            return
        path = Path(str(ov.get("saved_path") or ""))
        if not path.is_file():
            self._open_overlay_folder()
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(path))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception:
            try:
                messagebox.showwarning(APP_NAME, f"没能打开文件，请手动打开：\n\n{path}", parent=self.root)
            except Exception:
                pass

    def _open_overlay_folder(self) -> None:
        ov = self.overlay
        path = Path(str(ov.get("saved_path") or "")) if ov else None
        folder = Path(self.downloads.download_dir) if hasattr(self.downloads, "download_dir") else self.download_dir
        if not open_in_file_manager(folder, select_file=path if path and path.is_file() else None):
            self._warn_folder(folder)

    def _open_download_folder(self) -> None:
        folder = Path(self.downloads.download_dir) if hasattr(self.downloads, "download_dir") else self.download_dir
        if not open_in_file_manager(folder):
            self._warn_folder(folder)

    def _warn_folder(self, folder: Path) -> None:
        try:
            messagebox.showwarning(APP_NAME, f"没能自动打开文件夹，请手动打开：\n\n{folder}", parent=self.root)
        except Exception:
            pass

    def toggle_help(self) -> None:
        if self.overlay is not None:
            return
        self.help_open = not self.help_open
        if self.help_open:
            try:
                self.canvas.focus_set()
            except tk.TclError:
                pass

    def close_help(self) -> None:
        self.help_open = False

    def _hit(self, x: int, y: int):
        for reg in reversed(self._regions):
            rx, ry, rw, rh = reg["rect"]
            if rx <= x <= rx + rw and ry <= y <= ry + rh and reg.get("enabled", True):
                return reg
        return None

    def _dispatch(self, hit: dict) -> None:
        action = hit.get("action")
        if action is None:
            return
        try:
            action()
        except Exception:
            write_error_log("点击处理发生未预期的错误：\n" + traceback.format_exc())

    def _edge_at(self, x: int, y: int) -> str:
        tol = lq.p(5)
        W, H = self.W, self.H
        if W <= 0 or H <= 0:
            return ""
        edge = ""
        if y <= tol:
            edge += "n"
        elif y >= H - 1 - tol:
            edge += "s"
        if x <= tol:
            edge += "w"
        elif x >= W - 1 - tol:
            edge += "e"
        return edge

    def _set_cursor(self, name: str) -> None:
        if name != self._cursor:
            self._cursor = name
            try:
                self.canvas.configure(cursor=name)
            except tk.TclError:
                pass

    def _in_titlebar(self, x: int, y: int) -> bool:
        return y <= lq.p(54) and self.overlay is None

    def _on_motion(self, e) -> None:
        if self._press is not None:
            return
        if not self._maximized:
            edge = self._edge_at(e.x, e.y)
            if edge:
                self._set_cursor(self._edge_cursors.get(edge, ""))
                return
        hit = self._hit(e.x, e.y)
        rid = hit["id"] if hit else None
        if rid != self.hover_id:
            self.hover_id = rid
        self._set_cursor("hand2" if hit and hit.get("action") is not None else "")

    def _on_leave(self, _e=None) -> None:
        if self._press is not None:
            return
        self.hover_id = None
        self._set_cursor("")

    def _on_press(self, e) -> None:
        if self._press is not None:
            return
        if not self._maximized:
            edge = self._edge_at(e.x, e.y)
            if edge:
                self._press = {
                    "mode": "resize",
                    "edge": edge,
                    "x": e.x_root,
                    "y": e.y_root,
                    "rect": (self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width(), self.root.winfo_height()),
                }
                return
        hit = self._hit(e.x, e.y)
        if hit is not None:
            self._dispatch(hit)
            return
        if self._in_titlebar(e.x, e.y) and not self._maximized:
            self._press = {
                "mode": "drag",
                "x": e.x_root,
                "y": e.y_root,
                "wx": self.root.winfo_x(),
                "wy": self.root.winfo_y(),
            }

    def _on_drag(self, e) -> None:
        pr = self._press
        if pr is None:
            return
        if pr["mode"] == "drag":
            nx = pr["wx"] + (e.x_root - pr["x"])
            ny = pr["wy"] + (e.y_root - pr["y"])
            self.root.geometry(f"+{int(nx)}+{int(ny)}")
        elif pr["mode"] == "resize":
            x0, y0, w0, h0 = pr["rect"]
            edge = pr["edge"]
            dx, dy = e.x_root - pr["x"], e.y_root - pr["y"]
            minw, minh = self._min_size()
            nw, nh, nx, ny = w0, h0, x0, y0
            if "e" in edge:
                nw = max(minw, w0 + dx)
            if "w" in edge:
                nw = max(minw, w0 - dx)
                nx = x0 + (w0 - nw)
            if "s" in edge:
                nh = max(minh, h0 + dy)
            if "n" in edge:
                nh = max(minh, h0 - dy)
                ny = y0 + (h0 - nh)
            self.root.geometry(f"{int(nw)}x{int(nh)}+{int(nx)}+{int(ny)}")

    def _on_release(self, _e=None) -> None:
        self._press = None

    def _on_double(self, e) -> None:
        hit = self._hit(e.x, e.y)
        if hit is not None:
            dbl = hit.get("dbl")
            if dbl is not None:
                try:
                    dbl()
                except Exception:
                    write_error_log("双击处理发生未预期的错误：\n" + traceback.format_exc())
            return
        if self._in_titlebar(e.x, e.y):
            self._toggle_maximize()

    def _on_wheel(self, e):
        if self.mode != "results" or self.overlay is not None or self.help_open:
            return None
        if self._max_scroll <= 0:
            return None
        delta = getattr(e, "delta", 0)
        if not delta:
            return None
        step = -delta / 120.0 * lq.p(62)
        self.scroll_target = max(0.0, min(self._max_scroll, self.scroll_target + step))
        return "break"

    def _on_escape(self, _e=None):
        if self.overlay is not None:
            self.close_overlay()
            return "break"
        if self.help_open:
            self.close_help()
            return "break"
        try:
            focused = self.root.focus_get()
        except Exception:
            focused = None
        if focused is self.filter_entry and self.filter_text:
            self._reset_filter_entry()
            self.apply_filter()
            self._focus_repo()
            return "break"
        return None

    def _on_configure(self, e) -> None:
        if e.widget is not self.canvas:
            return
        w, h = int(e.width), int(e.height)
        if w < 100 or h < 100:
            return
        if (w, h) != (self.W, self.H):
            self._pending_resize = (w, h)

    def on_close(self) -> None:
        ov = self.overlay
        if ov is not None and ov.get("status") in ("active", "preparing"):
            self.cancel_download(wait=True)
        self._closing = True
        self._cancel_search_poll()
        self._cancel_asset_poll()
        self._cancel_dl_poll()
        if self._loop_id is not None:
            try:
                self.root.after_cancel(self._loop_id)
            except Exception:
                pass
            self._loop_id = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _start_loop(self) -> None:
        self._last_t = time.perf_counter()
        self._loop_id = self.root.after(30, self._loop)

    def _loop(self) -> None:
        self._loop_id = None
        if self._closing:
            return
        now = time.perf_counter()
        dt = min(0.12, max(0.001, now - self._last_t))
        self._last_t = now
        try:
            self._tick(dt)
            minimized = self._is_minimized()
            if not minimized:
                t0 = time.perf_counter()
                self.render()
                ms = (time.perf_counter() - t0) * 1000.0
                self._perf["render_ms"] = ms
                self._perf["frames"] += 1
                self._perf["max_ms"] = max(self._perf["max_ms"], ms)
        except Exception:
            write_error_log("界面刷新发生未预期的错误：\n" + traceback.format_exc())
            minimized = False
        if not self._closing:
            busy_overlay = self.overlay is not None and self.overlay.get("status") in ("active", "preparing")
            cap = 66.0 if minimized else (48.0 if busy_overlay else self._frame_ms)
            spent = (time.perf_counter() - now) * 1000.0
            delay = int(max(4.0, cap - spent))
            self._loop_id = self.root.after(delay, self._loop)

    def _tick(self, dt: float) -> None:
        self.time += dt
        self.hero = self._toward(self.hero, self.hero_target, dt, 8.5, 0.002)
        self.sheet = self._toward(self.sheet, self.sheet_target, dt, 12.0, 0.003)
        self.help_anim = self._toward(self.help_anim, 1.0 if self.help_open else 0.0, dt, 14.0, 0.003)
        self.scroll = self._toward(self.scroll, self.scroll_target, dt, 13.0, 0.15)
        self.orb_pop = max(0.0, self.orb_pop - dt * 2.4)
        ov_busy = self.overlay is not None and self.overlay.get("status") in ("active", "preparing")
        if ov_busy:
            if self.time >= self._bar_jitter_next:
                self._bar_jitter_target = random.uniform(0.0, 0.05)
                self._bar_jitter_next = self.time + random.uniform(0.18, 0.34)
            self._bar_jitter = self._toward(self._bar_jitter, self._bar_jitter_target, dt, 16.0, 0.0004)
        else:
            self._bar_jitter = 0.0
            self._bar_jitter_target = 0.0
            self._bar_jitter_next = 0.0
        if self.overlay is not None:
            target_h = float(self._overlay_metrics(self.W // 1))
            self.sheet_h = self._toward(self.sheet_h, target_h, dt, 12.0, 0.4)
            if self.sheet_target == 0.0 and self.sheet <= 0.004:
                self._finalize_overlay_close()
        else:
            self.sheet_h = 0.0
        ids = set(self.hover_vals.keys())
        if self.hover_id:
            ids.add(self.hover_id)
        for k in ids:
            target = 1.0 if k == self.hover_id else 0.0
            v = self._toward(self.hover_vals.get(k, 0.0), target, dt, 15.0, 0.01)
            if v <= 0.001 and target == 0.0:
                self.hover_vals.pop(k, None)
            else:
                self.hover_vals[k] = v

    @staticmethod
    def _toward(cur: float, target: float, dt: float, rate: float, snap: float) -> float:
        nxt = cur + (target - cur) * (1.0 - math.exp(-dt * rate))
        if abs(nxt - target) <= snap:
            return target
        return nxt

    def compute_layout(self) -> dict:
        P = lq.p
        W, H = self.W, self.H
        top = max(0, (H - P(740)) // 2)
        cw = min(P(860), W - P(56))
        x0 = (W - cw) // 2
        cx = W // 2
        hero = _smooth(self.hero)
        lay = {"top": top, "x0": x0, "cw": cw, "cx": cx, "W": W, "H": H, "hero": hero}

        head_y = top + P(30)
        lay["head_y"] = head_y
        lay["titlebar"] = (0, 0, W, P(56))
        d_ = P(24)
        step_ = d_ + P(10)
        c0 = P(17.5) + d_ // 2
        lay["traffic"] = [(c0 + step_ * i, head_y, d_) for i in range(3)]
        lay["traffic_step"] = step_
        folder_w, folder_h = P(128), P(36)
        folder_x = W - P(30) - folder_w
        lay["folder_btn"] = (folder_x, head_y - folder_h // 2, folder_w, folder_h)
        help_s = P(36)
        lay["help_btn"] = (folder_x - P(10) - help_s, head_y - help_s // 2, help_s, help_s)

        pw = int(_lerp(P(780), P(720), hero))
        ph = int(_lerp(P(62), P(76), hero))
        py = int(_lerp(P(74), P(332), hero)) + top
        px = (W - pw) // 2
        lay["pill"] = (px, py, pw, ph, ph // 2)

        bw = P(104) if hero > 0.55 else P(92)
        bh = ph - P(16)
        bx = px + pw - P(8) - bw
        by = py + (ph - bh) // 2
        lay["submit"] = (bx, by, bw, bh)
        ex = px + P(58)
        eh = P(32)
        ew = max(P(120), bx - P(12) - ex)
        lay["entry"] = (ex, py + (ph - eh) // 2, ew, eh)

        lay["title_y"] = top + P(236)

        lay["repo"] = (x0, top + P(160), cw, P(112), P(22))
        lay["list"] = (x0, top + P(288), cw, P(324), P(24))
        return lay

    def _help_metrics(self) -> tuple:
        P = lq.p
        pop_w = P(470)
        pad = P(24)
        inner_w = pop_w - pad * 2 - P(18)
        lines = []
        for line in HELP_LINES:
            lines.extend(lq.wrap_text(line, "reg", P(12.5), inner_w))
        line_h = P(23)
        pop_h = pad + P(30) + P(8) + len(lines) * line_h + pad - P(4)
        return pop_w, pop_h, lines, pad, line_h

    def _overlay_metrics(self, _unused=0) -> int:
        P = lq.p
        ov = self.overlay
        if ov is None:
            return P(362)
        mw = P(440)
        cw = mw - P(56)
        st = ov.get("status")
        if st in ("active", "preparing"):
            return P(362)
        if st == "choose":
            items = ov.get("installers") or []
            n = min(6, len(items))
            extra = P(26) if len(items) > 6 else 0
            return P(130) + n * P(60) - P(8) + extra + P(28)
        if st == "done":
            return P(450)
        err = ov.get("error") or {}
        msg = str(err.get("message") or "处理过程中遇到了一点问题。")
        hint = str(err.get("hint") or "").strip()
        msg_lines = lq.wrap_text(msg, "reg", P(13), cw)
        hint_lines = lq.wrap_text(hint, "reg", P(12), cw - P(10)) if hint else ()
        y = P(258) + len(msg_lines) * P(22)
        if hint_lines:
            y += P(8) + len(hint_lines) * P(20)
        y += P(20) + P(44) + P(28)
        return int(max(P(360), y))

    def render(self) -> None:
        if self._pending_resize is not None:
            w, h = self._pending_resize
            self._pending_resize = None
            if w != self.W or h != self.H:
                self.W, self.H = w, h
                self._aurora = None
                self._bg_size = None
                self._bg_cache = None
                self._frosted_cache = None
                self._veil_light = None
                self._help_size = None
                self._base_scene_cache = None
                self._overlay_bg = None
        W, H = self.W, self.H
        t = self.time
        if self._aurora is None or self._bg_size != (W, H):
            self._aurora = lq.Aurora(W, H)
            self._bg_size = (W, H)
            self._bg_cache = None
            self._frosted_cache = None
        if self._veil_light is None or self._veil_light.size != (W, H):
            self._veil_light = Image.new("RGB", (W, H), VEIL_LIGHT)
        self._frame_i += 1
        overlay_static = self.overlay is not None and self.sheet > 0.6
        if self._bg_cache is None or (not overlay_static and self._frame_i % 3 == 1):
            bg = self._aurora.render(t)
            fw, fh = max(8, W // 8), max(8, H // 8)
            self._frosted_cache = bg.resize((fw, fh), Image.BILINEAR).resize((W, H), Image.BILINEAR)
            self._bg_cache = bg
        bg = self._bg_cache
        frosted = self._frosted_cache

        lay = self.compute_layout()
        self._lay = lay
        self._repo_bg_new = None
        self._filter_bg_new = None

        base_stable = (
            self.overlay is not None
            and self.sheet > 0.35
            and self.help_anim <= 0.004
            and abs(self.hero - self.hero_target) <= 0.002
        )
        use_base = base_stable and self._base_scene_cache is not None and self._base_scene_cache.size == (W, H)
        if use_base:
            scene = self._base_scene_cache.copy()
            self._regions = list(self._base_regions)
            self._max_scroll = self._base_max_scroll
            self._list_vp = None
        else:
            scene = bg.copy()
            self._regions = []
            self._max_scroll = 0.0
            self._list_vp = None

            self._draw_header(scene, frosted, t, lay)

            hero = self.hero
            vis = 1.0 - hero
            if vis > 0.004:
                if vis >= 0.9961:
                    self._draw_results(scene, frosted, t, lay)
                else:
                    tmp = scene.copy()
                    self._draw_results(tmp, frosted, t, lay)
                    scene = Image.blend(scene, tmp, _smooth(vis))
            if hero > 0.004:
                self._draw_hero_texts(scene, t, lay, _smooth(hero) * (1.0 - _smooth(self.help_anim)))
            self._draw_pill(scene, frosted, t, lay)
            if self.error is not None and self.overlay is None:
                self._draw_error_card(scene, frosted, t, lay)
            if self.help_anim > 0.004:
                scene = self._draw_help(scene, frosted, t, lay)
            if base_stable:
                self._base_scene_cache = scene.copy()
                self._base_regions = tuple(self._regions)
                self._base_max_scroll = self._max_scroll
            else:
                self._base_scene_cache = None
                self._overlay_bg = None
        if self.overlay is not None and self.sheet > 0.004:
            scene = self._draw_overlay(scene, t, lay)

        self._sync_entries(lay)
        self.photo = ImageTk.PhotoImage(scene)
        self.canvas.itemconfigure(self.img_item, image=self.photo)

    def _region(self, rid: str, rect, action=None, enabled: bool = True, dbl=None) -> None:
        self._regions.append({"id": rid, "rect": tuple(int(v) for v in rect), "action": action, "enabled": enabled, "dbl": dbl})

    def _traffic_sprite(self, color: tuple, d: int) -> Image.Image:
        key = ("traffic", color, d)
        if key in self._sprites:
            return self._sprites[key]
        mask = lq.circle_mask(d)
        img = Image.new("RGBA", (d, d), tuple(color) + (0,))
        img.putalpha(mask)
        hl = Image.new("RGBA", (d, d), (255, 255, 255, 0))
        hl.putalpha(ImageChops.multiply(lq.vertical_gradient(d, d, 80, 0, mode="L"), mask))
        img = Image.alpha_composite(img, hl)
        ring = lq.ring_mask(d, d, d // 2, max(1, int(round(0.8 * lq.scale()))))
        rl = Image.new("RGBA", (d, d), (0, 0, 0, 0))
        rl.putalpha(ring.point(lambda v: int(v * 0.24)))
        img = Image.alpha_composite(img, rl)
        self._sprites[key] = img
        return img

    def _draw_traffic(self, scene: Image.Image, lay: dict) -> None:
        P = lq.p
        actions = {"win_close": self.on_close, "win_min": self._minimize, "win_max": self._toggle_maximize}
        hit_w = int(lay.get("traffic_step") or P(34))
        hit_h = P(40)
        for (rid, color, glyph, glyph_col), (cx, cy, d) in zip(TRAFFIC_SPECS, lay["traffic"]):
            spr = self._traffic_sprite(color, d)
            scene.paste(spr, (int(cx - d / 2), int(cy - d / 2)), spr)
            hv = self.hover_vals.get(rid, 0.0)
            if hv > 0.35:
                dr = ImageDraw.Draw(scene)
                w = max(1, int(round(P(2.0))))
                g = d * 0.21
                if glyph == "close":
                    dr.line([(cx - g, cy - g), (cx + g, cy + g)], fill=glyph_col, width=w)
                    dr.line([(cx - g, cy + g), (cx + g, cy - g)], fill=glyph_col, width=w)
                elif glyph == "min":
                    dr.line([(cx - g, cy), (cx + g, cy)], fill=glyph_col, width=w)
                else:
                    dr.line([(cx - g, cy), (cx + g, cy)], fill=glyph_col, width=w)
                    dr.line([(cx, cy - g), (cx, cy + g)], fill=glyph_col, width=w)
            self._region(rid, (cx - hit_w // 2, cy - hit_h // 2, hit_w, hit_h), actions[rid])

    def _draw_header(self, scene: Image.Image, frosted: Image.Image, t: float, lay: dict) -> None:
        P = lq.p
        self._draw_traffic(scene, lay)

        hx, hy, hw, hh = lay["help_btn"]
        hv = self.hover_vals.get("help", 0.0)
        lq.draw_glass(scene, frosted, hx, hy, hw, hh, hh // 2, "chip_hov" if hv > 0.5 else "chip",
                      shadow=True, shadow_blur=P(8), shadow_alpha=22, shadow_dy=P(4))
        d = ImageDraw.Draw(scene)
        d.text((hx + hw // 2, hy + hh // 2 - P(1)), "?", font=lq.font("bold", P(16)), fill=C_INK, anchor="mm")
        self._region("help", (hx, hy, hw, hh), self.toggle_help)

        fx, fy, fw, fh = lay["folder_btn"]
        fv = self.hover_vals.get("folder", 0.0)
        lq.draw_glass(scene, frosted, fx, fy, fw, fh, fh // 2, "chip_hov" if fv > 0.5 else "chip",
                      shadow=True, shadow_blur=P(8), shadow_alpha=22, shadow_dy=P(4))
        d = ImageDraw.Draw(scene)
        self._draw_folder_icon(d, fx + P(24), fy + fh // 2, P(8), C_INK if fv > 0.5 else C_SUB)
        d.text((fx + P(40), fy + fh // 2 - P(1)), "下载文件夹", font=lq.font("bold", P(12.5)),
               fill=C_INK if fv > 0.5 else C_SUB, anchor="lm")
        self._region("folder", (fx, fy, fw, fh), self._open_download_folder)

    def _grad_text(self, text: str, size_px: int, colors: tuple) -> Image.Image:
        key = ("grad", text, size_px, colors)
        if key in self._sprites:
            return self._sprites[key]
        f = lq.font("bold", size_px)
        bbox = f.getbbox(text)
        pad = 4
        Wt = max(1, bbox[2] - bbox[0]) + pad * 2
        Ht = max(1, bbox[3] - bbox[1]) + pad * 2
        mask = Image.new("L", (Wt, Ht), 0)
        ImageDraw.Draw(mask).text((pad - bbox[0], pad - bbox[1]), text, font=f, fill=255)
        grad = _hgrad3(Wt, Ht, colors[0], colors[1], colors[2]).convert("RGBA")
        grad.putalpha(mask)
        self._sprites[key] = grad
        return grad

    def _text_sprite(self, text: str, kind: str, size_px: int, color: tuple) -> Image.Image:
        key = ("txt", text, kind, size_px, color)
        if key in self._sprites:
            return self._sprites[key]
        f = lq.font(kind, size_px)
        bbox = f.getbbox(text)
        pad = 3
        Wt = max(1, bbox[2] - bbox[0]) + pad * 2
        Ht = max(1, bbox[3] - bbox[1]) + pad * 2
        img = Image.new("RGBA", (Wt, Ht), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((pad - bbox[0], pad - bbox[1]), text, font=f, fill=color + (255,))
        self._sprites[key] = img
        return img

    def _paste_alpha(self, scene: Image.Image, sprite: Image.Image, cx: float, cy: float, alpha: float) -> None:
        if alpha <= 0.004:
            return
        sw, sh = sprite.size
        pos = (int(round(cx - sw / 2)), int(round(cy - sh / 2)))
        if alpha >= 0.996:
            scene.paste(sprite, pos, sprite)
            return
        a = sprite.getchannel("A").point(lambda v: int(v * alpha))
        scene.paste(sprite, pos, a)

    def _draw_hero_texts(self, scene: Image.Image, t: float, lay: dict, alpha: float) -> None:
        P = lq.p
        cx = lay["cx"]
        title = "正在获取版本" if self.searching else APP_NAME
        sprite = self._grad_text(title, P(46), ((14, 15, 19), (88, 92, 104), (14, 15, 19)))
        ty = lay["title_y"] + (1 - alpha) * P(-18)
        self._paste_alpha(scene, sprite, cx, ty, alpha)

    def _draw_pill(self, scene: Image.Image, frosted: Image.Image, t: float, lay: dict) -> None:
        P = lq.p
        x, y, w, h, r = lay["pill"]
        try:
            focused = (self.root.focus_get() is self.repo_entry) and not self.searching and self.overlay is None and not self.help_open
        except Exception:
            focused = False
        hv = self.hover_vals.get("pill", 0.0)
        active = focused or self.searching
        pulse = 0.5 + 0.5 * math.sin(t * 2.1)

        lq.paste_halo(scene, x, y, w, h, r, (170, 174, 186), P(22), int(22 + 20 * hv + (16 if active else 0) + 6 * pulse))
        lq.paste_halo(scene, x, y, w, h, r, (206, 209, 218), P(30), int(18 + 14 * hv + (10 if active else 0)))

        style = "pill_focus" if active else "pill"
        lq.draw_glass(scene, frosted, x, y, w, h, r, style, shadow=True,
                      shadow_blur=P(18), shadow_alpha=38 + int(14 * hv) + (10 if active else 0), shadow_dy=P(10))

        fw = max(10, w // 6)
        prof = Image.new("L", (fw, 1))
        pp = prof.load()
        for ix in range(fw):
            u = ix / float(fw - 1)
            a = 0.5 + 0.5 * math.sin(u * 8.6 + t * 1.10)
            b = 0.5 + 0.5 * math.sin(u * 14.3 - t * 0.82 + 1.9)
            pp[ix, 0] = int(255 * (0.30 + 0.44 * a + 0.26 * b))
        prof = prof.resize((w, h), Image.BILINEAR)
        band = lq.liquid_band(w, h)
        la = ImageChops.multiply(prof, band)
        la = ImageChops.multiply(la, lq.round_mask(w, h, r))
        peak = 148 if active else 104
        la = la.point(lambda v: v * peak // 255)
        scene.paste((255, 255, 255), (x, y), la)

        strength = 0.92 if active else 0.55
        lq.draw_flow_rim(scene, x, y, w, h, r, phase=(t * (0.10 if active else 0.06)) % 1.0, strength=strength)

        d = ImageDraw.Draw(scene)
        self._draw_search_icon(d, x + P(31), y + h / 2, P(15), C_INK if active else (118, 122, 134))
        if self.help_anim > 0.3 and not self.get_repo_input():
            ex_, ey_, ew_, eh_ = lay["entry"]
            d.text((ex_ + P(1), ey_ + eh_ / 2 - P(1)), PLACEHOLDER, font=lq.font("reg", P(16)), fill=(146, 150, 161), anchor="lm")

        bx, by, bw, bh = lay["submit"]
        shv = self.hover_vals.get("submit", 0.0)
        idle = 0.5 + 0.5 * math.sin(t * 2.6)
        if self.searching:
            lq.paste_halo(scene, bx, by, bw, bh, bh // 2, (150, 154, 165), P(16), int(30 + 18 * idle))
        elif shv > 0.02:
            lq.paste_halo(scene, bx, by, bw, bh, bh // 2, (120, 124, 136), P(16), int(52 * shv))
        mask, img = lq.gradient_button(bw, bh, bh // 2, (46, 47, 54), (10, 10, 12))
        scene.paste(img, (bx, by), mask)
        lq.draw_static_rim(scene, bx, by, bw, bh, bh // 2, (255, 255, 255), (255, 255, 255), 70, 18)
        d = ImageDraw.Draw(scene)
        if self.searching:
            self._draw_spinner(scene, bx + bw / 2, by + bh / 2, bh * 0.23, t, (255, 255, 255))
        else:
            d.text((bx + bw / 2, by + bh / 2 - P(1)), "查询", font=lq.font("bold", P(15)), fill=C_WHITE, anchor="mm")
        self._region("pill", (x, y, w, h), self._focus_repo)
        self._region("submit", (bx, by, bw, bh), None if self.searching else self.on_submit, enabled=not self.searching)

        ex, ey, ew, eh = lay["entry"]
        try:
            crop = scene.crop((max(0, ex), max(0, ey), min(scene.width, ex + ew), min(scene.height, ey + eh)))
            mean = ImageStat.Stat(crop).mean
            self._repo_bg_new = _hex(mean)
        except Exception:
            self._repo_bg_new = ENTRY_BG_FALLBACK

    def _draw_spinner(self, scene: Image.Image, cx: float, cy: float, radius: float, t: float, color: tuple) -> None:
        d = ImageDraw.Draw(scene)
        bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
        w = max(2, int(radius * 0.28))
        d.arc(bbox, start=0, end=360, fill=(126, 129, 138), width=w)
        start = int((t * 300) % 360)
        d.arc(bbox, start=start, end=start + 250, fill=color, width=max(3, int(radius * 0.30)))

    def _draw_search_icon(self, d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, color: tuple) -> None:
        w = max(2, int(round(s * 0.15)))
        r = s * 0.58
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=w)
        d.line([(cx + r * 0.72, cy + r * 0.72), (cx + s * 0.95, cy + s * 0.95)], fill=color, width=w)

    def _draw_folder_icon(self, d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, color: tuple) -> None:
        w = max(1, int(round(s * 0.17)))
        d.rounded_rectangle([cx - s, cy - s * 0.72, cx + s, cy + s * 0.82], radius=s * 0.28, outline=color, width=w)
        d.line([(cx - s * 0.92, cy - s * 0.44), (cx - s * 0.28, cy - s * 0.44), (cx - s * 0.08, cy - s * 0.14), (cx + s * 0.92, cy - s * 0.14)], fill=color, width=w, joint="curve")

    def _draw_check(self, d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, color: tuple, width: int = 3) -> None:
        d.line([(cx - s, cy + s * 0.05), (cx - s * 0.25, cy + s * 0.72), (cx + s, cy - s * 0.62)], fill=color, width=width, joint="curve")

    def _draw_down_arrow(self, d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, color: tuple) -> None:
        w = max(2, int(round(s * 0.30)))
        d.line([(cx, cy - s), (cx, cy + s * 0.82)], fill=color, width=w)
        d.line([(cx - s * 0.62, cy + s * 0.22), (cx, cy + s * 0.86), (cx + s * 0.62, cy + s * 0.22)], fill=color, width=w, joint="curve")

    def _draw_results(self, scene: Image.Image, frosted: Image.Image, t: float, lay: dict) -> None:
        P = lq.p
        W, H = scene.size
        x0, cw, top = lay["x0"], lay["cw"], lay["top"]
        d = ImageDraw.Draw(scene)

        rx, ry, rw, rh, rr = lay["repo"]
        lq.draw_glass(scene, frosted, rx, ry, rw, rh, rr, "panel", shadow=True, shadow_blur=P(16), shadow_alpha=30, shadow_dy=P(8))
        d = ImageDraw.Draw(scene)
        repo = self.repo or {}
        name = str(repo.get("full_name") or "")
        d.text((rx + P(24), ry + P(21)), lq.fit_text(name, lq.font("bold", P(21)), rw - P(190)), font=lq.font("bold", P(21)), fill=C_INK)

        chip_text = f"共 {len(self.tags)} 个版本"
        cf = lq.font("bold", P(12))
        chip_w = int(lq.text_w(chip_text, cf)) + P(28)
        chip_h = P(28)
        chip_x = rx + rw - P(20) - chip_w
        chip_y = ry + P(18)
        lq.draw_glass(scene, frosted, chip_x, chip_y, chip_w, chip_h, chip_h // 2, "chip", shadow=False)
        d = ImageDraw.Draw(scene)
        d.text((chip_x + chip_w / 2, chip_y + chip_h / 2 - P(1)), chip_text, font=cf, fill=C_INK, anchor="mm")

        desc = str(repo.get("description") or "").strip() or "这个项目没有填写简介"
        df = lq.font("reg", P(13))
        d.text((rx + P(24), ry + P(58)), lq.fit_text(desc, df, rw - P(48)), font=df, fill=C_SUB)

        meta_parts = []
        stars = repo.get("stars")
        if isinstance(stars, (int, float)):
            meta_parts.append(f"★ {int(stars):,}")
        if repo.get("language"):
            meta_parts.append(str(repo.get("language")))
        if repo.get("license"):
            meta_parts.append(str(repo.get("license")))
        if repo.get("archived"):
            meta_parts.append("已归档")
        d.text((rx + P(24), ry + P(84)), "   ·   ".join(meta_parts) or "—", font=lq.font("reg", P(12)), fill=C_DIM)

        lx, ly, lw, lh, lr = lay["list"]
        lq.draw_glass(scene, frosted, lx, ly, lw, lh, lr, "panel", shadow=True, shadow_blur=P(16), shadow_alpha=28, shadow_dy=P(8))
        d = ImageDraw.Draw(scene)
        header_h = P(46)
        vx = lx + P(12)
        vy = ly + header_h
        vw = lw - P(24)
        vh = lh - header_h - P(10)
        self._list_vp = (vx, vy, vw, vh)

        n = len(self.filtered)
        row_h = P(48)
        gap = P(7)
        step = row_h + gap
        content_h = max(0, n * step - gap) if n else 0
        self._rows_geo = (row_h, gap, n, content_h)
        max_scroll = max(0.0, content_h - vh)
        self._max_scroll = max_scroll
        self.scroll_target = max(0.0, min(max_scroll, self.scroll_target))
        self.scroll = max(0.0, min(max_scroll, self.scroll))

        if not self.tags:
            cxm, cym = lx + lw / 2, ly + lh / 2 - P(6)
            self._draw_empty_box(scene, cxm, cym, P(30))
            d = ImageDraw.Draw(scene)
            d.text((cxm, cym + P(58)), "这个项目还没有发布版本", font=lq.font("bold", P(17)), fill=C_INK, anchor="mm")
            d.text((cxm, cym + P(90)), "作者没有打过版本标签（tag），暂时没有可以下载的版本。", font=lq.font("reg", P(13)), fill=C_SUB, anchor="mm")
            d.text((cxm, cym + P(115)), "可以换一个有版本的项目再试。", font=lq.font("reg", P(12.5)), fill=C_DIM, anchor="mm")
        else:
            tmp = scene.copy()
            td = ImageDraw.Draw(tmp)
            if n == 0:
                td.text((vx + vw / 2, vy + vh / 2), "没有匹配的版本", font=lq.font("reg", P(14)), fill=C_DIM, anchor="mm")
            row_w = vw - P(8)
            for i in range(n):
                tag = self.filtered[i]
                tag_name = str(tag.get("name") or "")
                ry_ = vy - self.scroll + i * step
                if ry_ + row_h < vy - 2 or ry_ > vy + vh + 2:
                    continue
                rid = f"row:{i}"
                hov = self.hover_id == rid or self.hover_vals.get(rid, 0.0) > 0.5
                sel = tag_name == self.selected_tag
                if sel:
                    style = "row_sel_hov" if hov else "row_sel"
                else:
                    style = "row_hov" if hov else "row"
                lq.draw_glass(tmp, frosted, vx, ry_, row_w, row_h, P(15), style, shadow=False)
                if sel:
                    lq.draw_static_rim(tmp, vx, ry_, row_w, row_h, P(15), (255, 255, 255), (255, 255, 255), 132, 44)
                    bar_w = P(3)
                    bar_h = int(row_h * 0.42)
                    bx_ = vx + P(12)
                    by_ = ry_ + (row_h - bar_h) // 2
                    td = ImageDraw.Draw(tmp)
                    td.rounded_rectangle([bx_, by_, bx_ + bar_w, by_ + bar_h], radius=bar_w // 2 + 1, fill=(255, 255, 255))
                tf = lq.font("monobold", P(16))
                inner_x = vx + (P(26) if sel else P(24))
                td.text((inner_x, ry_ + row_h / 2 - P(1)), lq.fit_text(tag_name, tf, row_w - P(214)), font=tf,
                        fill=C_WHITE if sel else C_INK, anchor="lm")
                sha = str(tag.get("short_sha") or str(tag.get("sha") or "")[:7])
                if sha:
                    td.text((vx + row_w - P(88), ry_ + row_h / 2), sha, font=lq.font("mono", P(12)),
                            fill=(212, 214, 222) if sel else C_DIM, anchor="rm")
                icx = vx + row_w - P(38)
                icy = ry_ + row_h / 2
                if sel:
                    ir = P(12)
                    td.ellipse([icx - ir, icy - ir, icx + ir, icy + ir], fill=C_WHITE)
                    self._draw_check(td, icx, icy, ir * 0.56, C_INK, width=max(2, int(P(2.2))))
                else:
                    self._draw_down_arrow(td, icx, icy, P(8), C_INK if hov else (150, 154, 165))
                iy0 = max(vy, ry_)
                iy1 = min(vy + vh, ry_ + row_h)
                if iy1 - iy0 > P(6):
                    self._region(rid, (vx, iy0, row_w, iy1 - iy0), (lambda nm=tag_name: self.select_tag(nm)), dbl=(lambda nm=tag_name: self._row_dbl(nm)))
            clip = tmp.crop((vx, vy, vx + vw, vy + vh))
            scene.paste(clip, (vx, vy))
            d = ImageDraw.Draw(scene)

            if max_scroll > 0:
                sb_x = lx + lw - P(13)
                sb_w = P(4)
                d.rounded_rectangle([sb_x, vy + P(4), sb_x + sb_w, vy + vh - P(4)], radius=sb_w // 2, fill=(228, 230, 235))
                thumb_h = max(P(30), int(vh * (vh / float(content_h))))
                ty_ = vy + P(4) + int((vh - P(8) - thumb_h) * (self.scroll / max_scroll))
                d.rounded_rectangle([sb_x, ty_, sb_x + sb_w, ty_ + thumb_h], radius=sb_w // 2, fill=(150, 154, 165))

        d = ImageDraw.Draw(scene)
        d.text((lx + P(24), ly + P(23)), "选择版本", font=lq.font("bold", P(12.5)), fill=C_DIM, anchor="lm")
        if self.tags and len(self.tags) > 6:
            fw_ = P(190)
            fh_ = P(30)
            fx_ = lx + lw - P(20) - fw_
            fy_ = ly + (header_h - fh_) // 2
            focused_f = False
            try:
                focused_f = self.root.focus_get() is self.filter_entry
            except Exception:
                pass
            lq.draw_glass(scene, frosted, fx_, fy_, fw_, fh_, fh_ // 2, "pill_focus" if focused_f else "pill", shadow=False)
            d = ImageDraw.Draw(scene)
            self._draw_search_icon(d, fx_ + P(17), fy_ + fh_ / 2, P(7), C_DIM)
            ex_, ey_ = fx_ + P(28), fy_ + (fh_ - P(24)) // 2
            ew_ = fw_ - P(40)
            lay["filter_entry"] = (ex_, ey_, ew_, P(24))
            try:
                crop = scene.crop((max(0, ex_), max(0, ey_), min(W, ex_ + ew_), min(H, ey_ + P(24))))
                self._filter_bg_new = _hex(ImageStat.Stat(crop).mean)
            except Exception:
                self._filter_bg_new = ENTRY_BG_FALLBACK
        elif self.tags:
            d.text((lx + lw - P(24), ly + P(23)), "点击选择 · 双击直接下载", font=lq.font("reg", P(11.5)), fill=C_FAINT, anchor="rm")
        if not (self.tags and len(self.tags) > 6):
            lay.pop("filter_entry", None)

        if self.tags:
            label = f"下载 {self.selected_tag} 版本" if self.selected_tag else "先选择一个版本"
            bf = lq.font("bold", P(15))
            bw = max(P(210), int(lq.text_w(label, bf)) + P(68))
            bh = P(48)
            bx = (W - bw) // 2
            by = top + P(656) - bh // 2
            enabled = bool(self.selected_tag) and not self.searching
            nudge = self.time < self.nudge_until
            if enabled:
                ahv = self.hover_vals.get("action", 0.0)
                if ahv > 0.02:
                    lq.paste_halo(scene, bx, by, bw, bh, bh // 2, (128, 132, 144), P(18), int(58 * ahv))
                mask, img = lq.gradient_button(bw, bh, bh // 2, (46, 47, 54), (10, 10, 12))
                scene.paste(img, (bx, by), mask)
                lq.draw_static_rim(scene, bx, by, bw, bh, bh // 2, (255, 255, 255), (255, 255, 255), 72, 20)
                lq.draw_flow_rim(scene, bx, by, bw, bh, bh // 2, phase=(t * 0.09) % 1.0, strength=0.42)
                d = ImageDraw.Draw(scene)
                d.text((W / 2, by + bh / 2 - P(1)), label, font=bf, fill=C_WHITE, anchor="mm")
                self._region("action", (bx, by, bw, bh), self.on_download_clicked)
            else:
                if nudge:
                    k = max(0.0, min(1.0, (self.nudge_until - self.time) / 1.0))
                    bx += int(math.sin(self.time * 52.0) * P(4.5) * k)
                lq.draw_glass(scene, frosted, bx, by, bw, bh, bh // 2, "ghost_hov" if nudge else "ghost", shadow=False)
                if nudge:
                    lq.draw_static_rim(scene, bx, by, bw, bh, bh // 2, (48, 50, 58), (48, 50, 58), 190, 110)
                d = ImageDraw.Draw(scene)
                d.text((bx + bw / 2, by + bh / 2 - P(1)), label, font=bf, fill=C_INK if nudge else C_DIM, anchor="mm")
                self._region("action", (bx, by, bw, bh), self._nudge_select)

    def _draw_empty_box(self, scene: Image.Image, cx: float, cy: float, s: float) -> None:
        lq.paste_glow(scene, cx, cy, s * 4.2, (212, 215, 224), 0.8)
        d = ImageDraw.Draw(scene)
        w = max(2, int(s * 0.075))
        d.rounded_rectangle([cx - s, cy - s * 0.62, cx + s, cy + s * 0.72], radius=s * 0.26, outline=(104, 108, 120), width=w)
        d.line([(cx - s * 0.92, cy - s * 0.12), (cx + s * 0.92, cy - s * 0.12)], fill=(104, 108, 120), width=w)
        d.line([(cx, cy - s * 0.62), (cx, cy + s * 0.28)], fill=(104, 108, 120), width=w)

    def _draw_error_card(self, scene: Image.Image, frosted: Image.Image, t: float, lay: dict) -> None:
        P = lq.p
        err = self.error or {}
        title = str(err.get("title") or "查询没有成功")
        msg = str(err.get("message") or "")
        hint = str(err.get("hint") or "").strip()
        cw = lay["cw"]
        pad_x = P(24)
        text_x = pad_x + P(42)
        inner_w = cw - text_x - pad_x
        msg_lines = lq.wrap_text(msg, "reg", P(13), inner_w) if msg else ()
        hint_lines = lq.wrap_text(hint, "reg", P(12.5), inner_w - P(6)) if hint else ()
        line_h = P(22)
        hint_h = P(21)
        h = P(18) + P(24) + (P(4) + len(msg_lines) * line_h if msg_lines else 0)
        if hint_lines:
            h += P(6) + len(hint_lines) * hint_h
        h += P(18)
        x = lay["x0"]
        y = lay["pill"][1] + lay["pill"][3] + P(18)
        if y + h > self.H - P(16):
            y = max(P(90), self.H - P(16) - h)
        lq.draw_glass(scene, frosted, x, y, cw, h, P(20), "toast", shadow=True, shadow_blur=P(14), shadow_alpha=26, shadow_dy=P(8))
        lq.draw_static_rim(scene, x, y, cw, h, P(20), (60, 62, 70), (168, 171, 181), 92, 26)
        d = ImageDraw.Draw(scene)
        icx, icy = x + pad_x + P(7), y + P(18) + P(12)
        d.ellipse([icx - P(13), icy - P(13), icx + P(13), icy + P(13)], fill=C_INK)
        d.text((icx, icy - P(1)), "!", font=lq.font("bold", P(15)), fill=C_WHITE, anchor="mm")
        d.text((x + text_x, y + P(18) + P(2)), lq.fit_text(title, lq.font("bold", P(15.5)), inner_w), font=lq.font("bold", P(15.5)), fill=C_INK)
        cy = y + P(18) + P(26) + P(4)
        for line in msg_lines:
            d.text((x + text_x, cy), line, font=lq.font("reg", P(13)), fill=C_SUB)
            cy += line_h
        if hint_lines:
            cy += P(6)
            for i, line in enumerate(hint_lines):
                prefix = "→  " if i == 0 else "    "
                d.text((x + text_x, cy), prefix + line, font=lq.font("reg", P(12.5)), fill=(46, 48, 56))
                cy += hint_h

    def _draw_help(self, scene: Image.Image, frosted: Image.Image, t: float, lay: dict) -> Image.Image:
        P = lq.p
        a = self.help_anim
        if a <= 0.004:
            return scene
        W, H = scene.size
        pop_w, pop_h, lines, pad, line_h = self._help_metrics()
        px = W - P(30) - pop_w
        py = lay["head_y"] + P(32) + int((1 - a) * P(10))
        if py + pop_h > H - P(12):
            py = max(P(8), H - P(12) - pop_h)
        tmp = scene.copy()
        soft = scene.resize((max(8, W // 26), max(8, H // 26)), Image.BILINEAR).resize((W, H), Image.BILINEAR)
        lq.paste_halo(tmp, px, py, pop_w, pop_h, P(22), (160, 164, 175), P(20), int(34 * a))
        lq.draw_glass(tmp, soft, px, py, pop_w, pop_h, P(22), "pop", shadow=True, shadow_blur=P(22), shadow_alpha=38, shadow_dy=P(12))
        lq.draw_flow_rim(tmp, px, py, pop_w, pop_h, P(22), phase=(t * 0.06) % 1.0, strength=0.42)
        d = ImageDraw.Draw(tmp)
        d.text((px + pad, py + pad), "怎么用", font=lq.font("bold", P(15)), fill=C_INK)
        cy = py + pad + P(34)
        for line in lines:
            d.ellipse([px + pad + P(2), cy + P(8), px + pad + P(8), cy + P(14)], fill=(38, 39, 45))
            d.text((px + pad + P(18), cy), line, font=lq.font("reg", P(12.5)), fill=C_SUB)
            cy += line_h
        self._region("help_dismiss", (0, 0, W, H), self.close_help)
        self._region("help_panel", (px, py, pop_w, pop_h), None)
        return Image.blend(scene, tmp, a)

    def _draw_overlay(self, scene: Image.Image, t: float, lay: dict) -> Image.Image:
        P = lq.p
        W, H = scene.size
        ov = self.overlay
        a = _smooth(self.sheet)
        base_obj = self._base_scene_cache
        cached_bg = None
        if a >= 0.998 and base_obj is not None and self._overlay_bg is not None:
            if self._overlay_bg[0] is base_obj and self._overlay_bg[1].size == (W, H):
                cached_bg = self._overlay_bg
        if cached_bg is not None:
            scene = cached_bg[1].copy()
            blur = cached_bg[2]
        else:
            blur = scene.resize((max(8, W // 20), max(8, H // 20)), Image.BILINEAR).resize((W, H), Image.BILINEAR)
            scene = Image.blend(scene, blur, 0.88 * a)
            veil = self._veil_light if self._veil_light is not None and self._veil_light.size == (W, H) else Image.new("RGB", (W, H), VEIL_LIGHT)
            scene = Image.blend(scene, veil, 0.52 * a)
            if a >= 0.998 and base_obj is not None:
                self._overlay_bg = (base_obj, scene.copy(), blur)

        mw = P(440)
        mh = max(P(120), self.sheet_h)
        mx = (W - mw) // 2
        my = int((H - mh) / 2 + (1 - a) * P(30))
        frosted2 = blur
        status = ov["status"]
        busy = status in ("preparing", "active")

        lq.draw_glass(scene, frosted2, mx, my, mw, mh, P(36), "modal", shadow=True, shadow_blur=P(30), shadow_alpha=46, shadow_dy=P(16))
        lq.draw_flow_rim(scene, mx, my, mw, mh, P(36), phase=(t * 0.05) % 1.0, strength=0.45)
        lq.draw_static_rim(scene, mx, my, mw, mh, P(36), (255, 255, 255), (198, 201, 210), 240, 170,
                           thickness=max(1, int(round(1.2 * lq.scale()))))

        self._region("veil", (0, 0, W, H), None if busy else self.close_overlay)
        if busy:
            self._region("veil_active", (0, 0, W, H), None)

        d = ImageDraw.Draw(scene)
        cx = W // 2
        cw = mw - P(56)
        top_y = my

        small = f"{ov.get('repo_name') or ov.get('repo')}  ·  {ov.get('tag')}"
        d.text((cx, top_y + P(32)), lq.fit_text(small, lq.font("reg", P(12.5)), cw), font=lq.font("reg", P(12.5)), fill=C_DIM, anchor="mm")

        orb_cy = top_y + P(138)
        orb_r = P(64)
        job = ov.get("job") or {}
        progress = download_progress(job, status) if busy else None

        if busy:
            lq.draw_progress_orb(scene, cx, orb_cy, orb_r, t, progress, state="active", pop=self.orb_pop)
            d = ImageDraw.Draw(scene)
            kind = str((ov.get("asset") or {}).get("kind") or "")
            if status == "preparing":
                title = "正在查找安装包"
                detail = f"正在读取 {ov.get('tag')} 的发布资源…"
            else:
                jstatus = str(job.get("status") or "")
                if kind == "source":
                    title = "正在准备下载源码" if jstatus in ("", "queued") else "正在下载源码压缩包"
                else:
                    title = "正在准备下载" if jstatus in ("", "queued") else "正在下载安装包"
                total = job.get("total_bytes")
                got = int(job.get("bytes") or 0)
                base = str(job.get("message") or "正在连接下载服务器…")
                if got <= 0:
                    detail = base
                elif isinstance(total, (int, float)) and total > 0:
                    detail = f"已接收 {human_size(got)} / {human_size(total)}"
                else:
                    detail = f"{base}  ·  已接收 {human_size(got)}"
            d.text((cx, top_y + P(246)), title, font=lq.font("bold", P(21)), fill=C_INK, anchor="mm")
            d.text((cx, top_y + P(282)), lq.fit_text(detail, lq.font("reg", P(13)), cw), font=lq.font("reg", P(13)), fill=C_SUB, anchor="mm")

            bx_ = mx + P(28)
            bw_ = mw - P(56)
            bh_ = P(5)
            by_ = top_y + P(303)
            d.rounded_rectangle([bx_, by_, bx_ + bw_, by_ + bh_], radius=bh_ // 2 + 1, fill=(228, 230, 235))
            if progress is not None:
                shown = max(0.0, min(1.0, progress + self._bar_jitter))
                fw_ = max(bh_ + 2, int(bw_ * shown))
                fw_ = min(bw_, fw_)
                full_grad = lq.horizontal_gradient(bw_, bh_, (58, 60, 68), (12, 12, 14))
                full_mask = lq.round_mask(bw_, bh_, bh_ // 2)
                scene.paste(full_grad.crop((0, 0, fw_, bh_)), (bx_, by_), full_mask.crop((0, 0, fw_, bh_)))
                band_w = max(P(16), min(fw_, int(bw_ * 0.22)))
                band = self._bar_sheen_band(band_w, bh_)
                phase = (t * 0.95) % 1.0
                sx_ = int((fw_ + band_w) * phase) - band_w
                left_ = max(0, sx_)
                right_ = min(fw_, sx_ + band_w)
                if right_ > left_:
                    part = band.crop((left_ - sx_, 0, right_ - sx_, bh_))
                    region = scene.crop((bx_ + left_, by_, bx_ + right_, by_ + bh_)).convert("RGBA")
                    region.alpha_composite(part)
                    scene.paste(region.convert("RGB"), (bx_ + left_, by_), full_mask.crop((left_, 0, right_, bh_)))
            else:
                seg_w = max(P(36), int(bw_ * 0.32))
                phase = (t * 0.62) % 1.0
                sx_ = bx_ - seg_w + int((bw_ + seg_w) * phase)
                left_ = max(bx_, sx_)
                right_ = min(bx_ + bw_, sx_ + seg_w)
                if right_ > left_:
                    seg = lq.horizontal_gradient(seg_w, bh_, (176, 179, 189), (26, 27, 33))
                    seg_mask = lq.round_mask(seg_w, bh_, bh_ // 2)
                    off_l = left_ - sx_
                    off_r = right_ - sx_
                    scene.paste(seg.crop((off_l, 0, off_r, bh_)), (left_, by_), seg_mask.crop((off_l, 0, off_r, bh_)))
            cbw, cbh = P(136), P(38)
            self._draw_btn(scene, frosted2, cx - cbw // 2, top_y + P(320), cbw, cbh, "取消下载", "ghost", "dl_cancel", self.cancel_download)

        elif status == "choose":
            items = ov.get("installers") or []
            shown = items[:6]
            d.text((cx, top_y + P(78)), "选择要下载的安装包", font=lq.font("bold", P(20)), fill=C_INK, anchor="mm")
            if len(items) <= 6:
                sub = f"这个版本发布了 {len(items)} 个安装包，点一个开始下载"
            else:
                sub = f"这个版本发布了 {len(items)} 个安装包，这里列出前 6 个"
            d.text((cx, top_y + P(106)), sub, font=lq.font("reg", P(12.5)), fill=C_DIM, anchor="mm")
            rw_ = mw - P(56)
            rx_ = mx + P(28)
            ry_ = top_y + P(130)
            rh_ = P(52)
            for i, item in enumerate(shown):
                rid = f"pick:{i}"
                hv = self.hover_vals.get(rid, 0.0)
                lq.draw_glass(scene, frosted2, rx_, ry_, rw_, rh_, P(16), "row_hov" if hv > 0.5 else "row", shadow=False)
                d = ImageDraw.Draw(scene)
                nf = lq.font("bold", P(14))
                d.text((rx_ + P(18), ry_ + rh_ / 2 - P(1)), lq.fit_text(str(item.get("name") or ""), nf, rw_ - P(118)), font=nf, fill=C_INK, anchor="lm")
                d.text((rx_ + rw_ - P(42), ry_ + rh_ / 2), human_size(item.get("size") or 0), font=lq.font("reg", P(11.5)), fill=C_DIM, anchor="rm")
                self._draw_down_arrow(d, rx_ + rw_ - P(22), ry_ + rh_ / 2, P(7), C_INK if hv > 0.5 else C_DIM)
                self._region(rid, (rx_, ry_, rw_, rh_), (lambda idx=i: self._pick_installer(idx)))
                ry_ += P(60)
            if len(items) > 6:
                d.text((cx, ry_ + P(4)), f"还有 {len(items) - 6} 个安装包未列出，可到项目发布页查看", font=lq.font("reg", P(11.5)), fill=C_FAINT, anchor="ma")

        elif status == "done":
            lq.draw_progress_orb(scene, cx, orb_cy, orb_r, t, 1.0, state="done", pop=self.orb_pop)
            d = ImageDraw.Draw(scene)
            is_source = str((ov.get("asset") or {}).get("kind") or "") == "source"
            d.text((cx, top_y + P(244)), "源码已下载" if is_source else "下载完成", font=lq.font("bold", P(21)), fill=C_INK, anchor="mm")
            filename = str(ov.get("filename") or "")
            d.text((cx, top_y + P(290)), lq.fit_text(filename, lq.font("bold", P(15)), cw), font=lq.font("bold", P(15)), fill=C_INK, anchor="mm")
            saved = str(ov.get("saved_path") or "")
            folder_label = downloads_label(Path(saved).parent) if saved else downloads_label(self.download_dir)
            if is_source:
                meta = f"没有安装包，已保存源码到 {folder_label}  ·  {human_size(ov.get('size') or 0)}"
            else:
                meta = f"已保存到 {folder_label} 文件夹  ·  {human_size(ov.get('size') or 0)}"
            d.text((cx, top_y + P(316)), lq.fit_text(meta, lq.font("reg", P(12)), cw), font=lq.font("reg", P(12)), fill=C_DIM, anchor="mm")
            bh = P(44)
            gap = P(8)
            specs = [
                ("dl_open", "打开文件夹", "primary", P(150), self._open_overlay_folder),
                ("dl_file", "打开文件", "ghost", P(104), self._open_overlay_file),
                ("dl_continue", "继续下载", "ghost", P(112), self.close_overlay),
            ]
            total_w = sum(s[3] for s in specs) + gap * (len(specs) - 1)
            bx_ = cx - total_w // 2
            by_ = top_y + P(354)
            for rid, label, kind, bw_, action in specs:
                self._draw_btn(scene, frosted2, bx_, by_, bw_, bh, label, kind, rid, action)
                bx_ += bw_ + gap

        else:
            lq.draw_progress_orb(scene, cx, orb_cy, orb_r, t, 0.0, state="error", pop=self.orb_pop)
            d = ImageDraw.Draw(scene)
            err = ov.get("error") or {}
            title = str(err.get("title") or "没有下载成功")
            msg = str(err.get("message") or "处理过程中遇到了一点问题。")
            hint = str(err.get("hint") or "").strip()
            d.text((cx, top_y + P(236)), lq.fit_text(title, lq.font("bold", P(20)), cw), font=lq.font("bold", P(20)), fill=C_INK, anchor="mm")
            msg_lines = lq.wrap_text(msg, "reg", P(13), cw)
            cy = top_y + P(262)
            for line in msg_lines:
                d.text((cx, cy), line, font=lq.font("reg", P(13)), fill=C_SUB, anchor="ma")
                cy += P(22)
            if hint:
                cy += P(8)
                hint_lines = lq.wrap_text(hint, "reg", P(12), cw - P(10))
                for i, line in enumerate(hint_lines):
                    prefix = "→  " if i == 0 else "    "
                    d.text((cx - cw / 2 + P(5), cy), prefix + line, font=lq.font("reg", P(12)), fill=(46, 48, 56), anchor="la")
                    cy += P(20)
            retryable = bool(err.get("retryable", True))
            bh = P(44)
            by_ = my + mh - P(26) - bh
            specs = []
            if retryable:
                specs.append(("dl_retry", "重试", "primary", P(124), self.retry_download))
            specs.append(("dl_close", "关闭", "ghost" if retryable else "primary", P(104), self.close_overlay))
            gap = P(10)
            total_w = sum(s[3] for s in specs) + gap * (len(specs) - 1)
            bx_ = cx - total_w // 2
            for rid, label, kind, bw_, action in specs:
                self._draw_btn(scene, frosted2, bx_, round(by_), bw_, bh, label, kind, rid, action)
                bx_ += bw_ + gap

        cb = P(30)
        cbx = mx + mw - P(18) - cb
        cby = my + P(18)
        chv = self.hover_vals.get("dl_x", 0.0)
        d = ImageDraw.Draw(scene)
        if chv > 0.03:
            d.ellipse([cbx, cby, cbx + cb, cby + cb], fill=(232, 234, 239))
        dw = max(1, int(P(1.8)))
        icx, icy, s_ = cbx + cb / 2, cby + cb / 2, P(6)
        col = C_INK if chv > 0.5 else C_DIM
        d.line([(icx - s_, icy - s_), (icx + s_, icy + s_)], fill=col, width=dw)
        d.line([(icx - s_, icy + s_), (icx + s_, icy - s_)], fill=col, width=dw)
        self._region("dl_x", (cbx, cby, cb, cb), self.cancel_download if busy else self.close_overlay)
        return scene

    def _bar_sheen_band(self, w: int, h: int) -> Image.Image:
        w, h = max(1, int(w)), max(1, int(h))
        key = ("bar_sheen", w, h)
        img = self._sprites.get(key)
        if img is not None:
            return img
        strip = Image.new("L", (64, 1))
        px = strip.load()
        for x in range(64):
            k = x / 63.0
            px[x, 0] = int(round(150 * (math.sin(math.pi * k) ** 2)))
        img = Image.new("RGBA", (w, h), (255, 255, 255, 0))
        img.putalpha(strip.resize((w, h), Image.BILINEAR))
        self._sprites[key] = img
        return img

    def _draw_btn(self, scene: Image.Image, frosted: Image.Image, x: int, y: int, w: int, h: int, label: str, kind: str, rid: str, action) -> None:
        P = lq.p
        r = h // 2
        hv = self.hover_vals.get(rid, 0.0)
        if kind == "primary":
            if hv > 0.02:
                lq.paste_halo(scene, x, y, w, h, r, (128, 132, 144), P(14), int(54 * hv))
            mask, img = lq.gradient_button(w, h, r, (46, 47, 54), (10, 10, 12))
            scene.paste(img, (x, y), mask)
            lq.draw_static_rim(scene, x, y, w, h, r, (255, 255, 255), (255, 255, 255), 72, 20)
            d = ImageDraw.Draw(scene)
            d.text((x + w / 2, y + h / 2 - P(1)), label, font=lq.font("bold", P(14)), fill=C_WHITE, anchor="mm")
        else:
            lq.draw_glass(scene, frosted, x, y, w, h, r, "ghost_hov" if hv > 0.5 else "ghost", shadow=False)
            d = ImageDraw.Draw(scene)
            d.text((x + w / 2, y + h / 2 - P(1)), label, font=lq.font("bold", P(13.5)), fill=C_INK if hv > 0.5 else C_SUB, anchor="mm")
        self._region(rid, (x, y, w, h), action)

    def _sync_entries(self, lay: dict) -> None:
        hide = (self.overlay is not None and self.sheet > 0.25) or self.help_anim > 0.25
        try:
            if hide:
                self.canvas.itemconfigure(self.repo_win, state="hidden")
            else:
                ex, ey, ew, eh = lay["entry"]
                self.canvas.coords(self.repo_win, ex, ey)
                self.canvas.itemconfigure(self.repo_win, width=ew, height=eh, state="normal")
                bg = self._repo_bg_new or ENTRY_BG_FALLBACK
                if bg != self._repo_bg_applied:
                    self.repo_entry.configure(bg=bg, disabledbackground=bg)
                    self._repo_bg_applied = bg
        except tk.TclError:
            pass

        try:
            fe = lay.get("filter_entry") if (self.mode == "results" and len(self.tags) > 6 and (1 - self.hero) > 0.55) else None
            if fe is None or hide:
                self.canvas.itemconfigure(self.filter_win, state="hidden")
            else:
                fx, fy, fw, fh = fe
                self.canvas.coords(self.filter_win, fx, fy)
                self.canvas.itemconfigure(self.filter_win, width=fw, height=fh, state="normal")
                bg = self._filter_bg_new or ENTRY_BG_FALLBACK
                if bg != self._filter_bg_applied:
                    self.filter_entry.configure(bg=bg, disabledbackground=bg)
                    self._filter_bg_applied = bg
        except tk.TclError:
            pass

DEMO_TAGS = ["v2.1.0", "v2.0.0", "v2.0.0-beta.1", "v1.4.2", "v1.4.0", "v1.3.1", "v1.2.0", "v1.0.0"]
DEMO_ASSETS = {
    "v2.1.0": [("DemoSetup-2.1.0.exe", 8 * 1024 * 1024)],
    "v2.0.0": [("DemoSetup-2.0.0.exe", 9 * 1024 * 1024), ("DemoSetup-2.0.0.msi", 7 * 1024 * 1024)],
    "v2.0.0-beta.1": [],
    "v1.4.2": [("Demo-1.4.2.zip", 3 * 1024 * 1024)],
    "v1.4.0": [("DemoSetup-1.4.0.exe", 6 * 1024 * 1024), ("Demo-1.4.0.zip", 2 * 1024 * 1024)],
    "v1.3.1": [],
    "v1.2.0": [],
    "v1.0.0": [],
}

class FakeGateway:
    DEMO_TAGS = DEMO_TAGS

    def fetch_repo_and_tags(self, raw: str) -> dict:
        owner, repo = normalize_repo_input(raw)
        low = repo.lower()
        if low == "missing":
            raise ServiceError(
                "repo_not_found",
                "没有找到这个公开仓库",
                f"没有名为“{owner}/{repo}”的公开仓库。可能是名字拼错了，也可能它已被删除，或它其实是私有仓库。",
                "检查斜杠前后的拼写；如果确认仓库存在，它可能不是公开仓库——本工具只能读取公开仓库。",
                http_status=404,
            )
        if low == "limited":
            raise ServiceError(
                "rate_limited",
                "GitHub 暂时限制了查询次数",
                "短时间内查询太频繁，这是 GitHub 对匿名访问的保护机制，不是你的操作出错。",
                "等待约 24 分钟后再试；或在启动前设置只读的 GITHUB_TOKEN（把每小时约 60 次提高到约 5000 次）。",
                http_status=429,
                retryable=True,
            )
        names = [] if low in ("empty", "no-versions") else list(self.DEMO_TAGS)
        tags = []
        for name in names:
            sha = hashlib.sha1(name.encode("utf-8")).hexdigest()
            tags.append({"name": name, "sha": sha, "short_sha": sha[:7]})
        repo_info = {
            "full_name": f"{owner}/{repo}",
            "owner": owner,
            "name": repo,
            "description": "演示仓库：一个用来展示安装包下载界面的示例项目。",
            "stars": 1280,
            "language": "JavaScript",
            "license": "MIT",
            "default_branch": "main",
            "archived": False,
            "is_fork": False,
            "size_kb": 2048,
        }
        return {"repo": repo_info, "tags": tags, "tag_count": len(tags), "rate": {"limit": 60, "remaining": 57, "authenticated": False}}

    def fetch_release_installers(self, raw_repo: str, raw_tag: str) -> dict:
        owner, repo = normalize_repo_input(raw_repo)
        tag = str(raw_tag or "").strip()
        raw_assets = DEMO_ASSETS.get(tag, [])
        assets = [
            {
                "name": name,
                "size": size,
                "content_type": "application/octet-stream",
                "browser_download_url": f"https://example.invalid/{owner}/{repo}/releases/download/{tag}/{name}",
            }
            for name, size in raw_assets
        ]
        installers = pick_installers(assets)
        if not installers:
            names = "、".join(name for name, _ in raw_assets)
            if names:
                message = f"“{tag}”的发布资源里只有其他文件（{names}），没有可下载的 .exe / .msi 安装包。"
            else:
                message = f"“{tag}”没有发布可下载的安装包。"
            raise ServiceError(
                "no_installer",
                "这个版本没有安装包",
                message,
                "可以改为下载这个版本的源码压缩包。",
                http_status=404,
            )
        return {
            "repo": f"{owner}/{repo}",
            "tag": tag,
            "release_name": tag,
            "installers": installers,
            "asset_count": len(assets),
            "rate": {"limit": 60, "remaining": 56, "authenticated": False},
        }

class FakeDownloads:
    def __init__(self, download_dir: Path, ticks_to_done: int = 8, fail_first: bool = False, connect_ticks: int = 0) -> None:
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.ticks_to_done = int(ticks_to_done)
        self.fail_first = bool(fail_first)
        self.connect_ticks = max(1, int(connect_ticks))
        self.jobs: dict = {}

    def create(self, raw_repo: str, raw_tag: str, asset: dict | None = None) -> dict:
        owner, repo = normalize_repo_input(raw_repo)
        tag = str(raw_tag or "").strip()
        if not tag:
            raise ServiceError("invalid_tag", "没有选择版本", "请从版本列表中选择一个要下载的版本。", "返回版本列表，点击任意一个版本。")
        if not isinstance(asset, dict) or not str(asset.get("name") or "").lower().endswith((".exe", ".msi", ".zip")):
            raise ServiceError("invalid_asset", "这个文件信息不完整", "文件缺少文件名或下载地址，无法开始下载。", "请关闭后重新选择版本再试。")
        filename = str(asset["name"])
        is_source = str(asset.get("kind") or "") == "source" or filename.lower().endswith(".zip")
        stem, dot, ext = filename.rpartition(".")
        if not dot:
            stem, ext = filename, ""
        candidate = filename
        n = 2
        while (self.download_dir / candidate).exists() or any(
            (st.get("job") or {}).get("filename") == candidate and st["job"]["status"] not in ("error", "cancelled") for st in self.jobs.values()
        ):
            candidate = f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})"
            n += 1
        filename = candidate
        job_id = uuid.uuid4().hex
        job = {
            "id": job_id,
            "repo": f"{owner}/{repo}",
            "owner": owner,
            "repo_name": repo,
            "tag": tag,
            "asset": str(asset["name"]),
            "kind": "source" if is_source else "installer",
            "status": "queued",
            "message": "正在准备下载…",
            "bytes": 0,
            "total_bytes": None,
            "filename": filename,
            "saved_path": None,
            "error": None,
        }
        total = int(asset.get("size") or (3 * 1024 * 1024 if is_source else 8 * 1024 * 1024))
        self.jobs[job_id] = {"job": job, "tick": 0, "fail": self.fail_first, "total": max(2, total), "source": is_source}
        self.fail_first = False
        return copy.deepcopy(job)

    def cancel(self, job_id: str, wait: bool = False) -> bool:
        state = self.jobs.get(job_id)
        if not state:
            return False
        job = state["job"]
        if job["status"] not in ("queued", "downloading"):
            return False
        job.update(status="cancelled", message="已取消下载", finished_at="")
        return True

    def get(self, job_id: str) -> dict | None:
        state = self.jobs.get(job_id)
        if not state:
            return None
        job = state["job"]
        if job["status"] in ("queued", "downloading"):
            state["tick"] += 1
            n = state["tick"]
            total = state["total"]
            if state["fail"] and n >= 2:
                job.update(
                    status="error",
                    message="下载失败",
                    error=ServiceError(
                        "download_network",
                        "下载中断了",
                        "下载到一半时网络连接断开了，可能是网络波动。",
                        "已清理不完整的文件，请检查网络后点“重试”。",
                        http_status=502,
                        retryable=True,
                    ).to_dict(),
                )
            elif n <= self.connect_ticks:
                job.update(status="downloading", message="正在连接下载服务器…", total_bytes=None, bytes=0)
            elif n < self.ticks_to_done:
                label = "源码压缩包" if state.get("source") else "安装包"
                job.update(status="downloading", message=f"正在下载{label}…", total_bytes=total, bytes=int(total * n / float(self.ticks_to_done)))
            else:
                path = self.download_dir / job["filename"]
                if state.get("source"):
                    head = b"PK\x03\x04"
                elif job["filename"].lower().endswith(".exe"):
                    head = b"MZ"
                else:
                    head = b"\xd0\xcf\x11\xe0"
                with open(path, "wb") as handle:
                    handle.write(head)
                    if total > len(head):
                        handle.write(b"\x00" * (total - len(head)))
                job.update(status="done", message="下载完成", total_bytes=total, bytes=total, saved_path=str(path))
        return copy.deepcopy(job)

def _pump(root: tk.Tk, predicate, timeout: float = 8.0, interval: float = 0.012) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        root.update()
        if predicate():
            return True
        time.sleep(interval)
    root.update()
    return bool(predicate())

def run_self_test(report_path: Path | None = None) -> int:
    lines: list = []
    failed = False
    root = None
    tmp = tempfile.TemporaryDirectory(prefix="tag-helper-selftest-")

    def finish(code: int) -> int:
        text = "\n".join(lines) + "\n"
        if report_path is not None:
            try:
                Path(report_path).write_text(text, encoding="utf-8")
            except OSError:
                pass
        try:
            if sys.stdout is not None:
                sys.stdout.write(text)
                sys.stdout.flush()
        except Exception:
            pass
        return code

    try:
        enable_dpi_awareness()
        root = tk.Tk()
        prepare_root(root)
        fit_window(root)
        download_dir = Path(tmp.name) / "downloads"
        app = DesktopApp(root, github=FakeGateway(), downloads=FakeDownloads(download_dir), download_dir=download_dir)
        root.update()

        def check(name: str, cond: bool, detail: str = "") -> None:
            nonlocal failed
            lines.append(("PASS " if cond else "FAIL ") + name + ((" | " + str(detail)) if detail else ""))
            if not cond:
                failed = True
                raise AssertionError(name + " " + str(detail))

        def overlay_status() -> str:
            return str((app.overlay or {}).get("status") or "")

        check("软件名称为 CITHUB++", APP_NAME == "CITHUB++" and app.mode == "home" and abs(app.hero - 1.0) < 0.02, APP_NAME)
        check("窗口图标已加载", app._icon_photo is not None)
        check("占位提示存在", app.get_repo_input() == "" and app._repo_ph)
        check("窗口在可用区域内", app.W >= 1000 and app.H <= 1020 and app.W <= 1920)
        check("连接阶段进度未知(进度条循环动画)", download_progress({"bytes": 0, "total_bytes": 100}, "active") is None)
        check("下载中进度按字节计算", abs((download_progress({"bytes": 50, "total_bytes": 100}, "active") or 0.0) - 0.5) < 1e-9)
        app.render()
        check("首页渲染成功", bool(app._regions) and app._repo_bg_new is not None)
        check("首页已去掉副标题说明", not any(k[0] == "txt" and "输入作者/项目名" in str(k[1]) for k in app._sprites))
        check("窗口有红黄绿三个按钮", all(any(r["id"] == k for r in app._regions) for k in ("win_close", "win_min", "win_max")))
        traffic = sorted(
            (r for r in app._regions if r["id"] in ("win_close", "win_min", "win_max")),
            key=lambda r: r["rect"][0],
        )
        check(
            "标题栏三个按钮等大且热区不小于光标",
            len(traffic) == 3
            and len({(r["rect"][2], r["rect"][3]) for r in traffic}) == 1
            and all(r["rect"][2] >= 32 and r["rect"][3] >= 32 for r in traffic),
            [r["rect"] for r in traffic],
        )
        check(
            "标题栏三个按钮等距且热区不重叠",
            len(traffic) == 3
            and traffic[1]["rect"][0] - traffic[0]["rect"][0] == traffic[2]["rect"][0] - traffic[1]["rect"][0]
            and traffic[0]["rect"][0] + traffic[0]["rect"][2] <= traffic[1]["rect"][0]
            and traffic[1]["rect"][0] + traffic[1]["rect"][2] <= traffic[2]["rect"][0],
            [r["rect"] for r in traffic],
        )
        lay0 = app.compute_layout()
        tb = lay0["titlebar"]
        check(
            "标题栏按钮可见尺寸足够大且整体在标题栏内",
            all(d >= 24 and cy - d // 2 >= 0 and cy + d // 2 <= tb[3] for _cx, cy, d in lay0["traffic"])
            and all(r["rect"][1] >= 0 and r["rect"][1] + r["rect"][3] <= tb[3] for r in traffic),
            lay0["traffic"],
        )
        centers = [(r["rect"][0] + r["rect"][2] // 2, r["rect"][1] + r["rect"][3] // 2) for r in traffic]
        hit_ids = [(app._hit(x, y) or {}).get("id") for x, y in centers]
        check("标题栏按钮点击映射正确", hit_ids == ["win_close", "win_min", "win_max"], hit_ids)
        r0, r2 = traffic[0]["rect"], traffic[2]["rect"]
        check(
            "标题栏按钮热区边缘可点",
            (app._hit(r0[0] + 1, r0[1] + 1) or {}).get("id") == "win_close"
            and (app._hit(r2[0] + r2[2] - 1, r2[1] + r2[3] - 1) or {}).get("id") == "win_max",
        )
        check("顶栏只剩帮助与下载文件夹", all(any(r["id"] == k for r in app._regions) for k in ("help", "folder")))
        check("边缘缩放命中区", app._edge_at(0, 0) == "nw" and app._edge_at(app.W - 1, app.H - 1) == "se" and app._edge_at(app.W // 2, app.H // 2) == "")

        app.on_submit()
        check("空输入给出提示", _pump(root, lambda: not app.searching and app.error is not None, 4.0))
        app.render()
        check(
            "格式校验失败给出人性化提示",
            "还没有填写" in str(app.error.get("title")) and bool(app.error.get("message")) and "不对" not in str(app.error) and "例如" not in str(app.error),
            app.error,
        )
        check("错误卡片已绘制", any(r["id"] == "pill" for r in app._regions))
        app.error = None
        app.set_repo_input("hello")
        app.on_submit()
        check("格式错误提示", _pump(root, lambda: not app.searching and app.error is not None, 4.0))
        app.render()
        check(
            "格式错误提示温和且无示例",
            "少了一部分" in str(app.error.get("title")) and bool(app.error.get("message")) and "不对" not in str(app.error) and "例如" not in str(app.error),
            app.error,
        )

        app.error = None
        app.set_repo_input("OctoCat/Demo-Project")
        app.on_submit()
        check("查询中显示忙碌", app.searching is True or app.mode == "results")
        check("查询完成", _pump(root, lambda: not app.searching and app.mode == "results", 5.0))
        check("列出全部 8 个版本", len(app.tags) == 8 and len(app.filtered) == 8, len(app.tags))
        _pump(root, lambda: app.hero < 0.05, 3.0)
        app.render()
        check("结果页渲染成功", app.hero < 0.1 and any(r["id"] == "action" for r in app._regions))
        check("结果页有行点击区域", any(str(r["id"]).startswith("row:") for r in app._regions))
        check("显示筛选入口(>6 个版本)", app._filter_bg_new is not None)

        app._filter_ph = False
        app.filter_entry.delete(0, "end")
        app.filter_entry.insert(0, "v1.4")
        app._on_filter_key()
        check("筛选 v1.4 命中 2 个", len(app.filtered) == 2, len(app.filtered))
        app._reset_filter_entry()
        app.apply_filter()
        app.select_tag("v2.1.0")
        app._filter_ph = False
        app.filter_entry.delete(0, "end")
        app.filter_entry.insert(0, "v1.4")
        app._on_filter_key()
        check("筛选隐藏已选版本后取消选中", app.selected_tag is None and len(app.filtered) == 2, app.selected_tag)
        app._reset_filter_entry()
        app.apply_filter()
        check("清空筛选恢复 8 个", len(app.filtered) == 8 and app.selected_tag is None)

        app.on_download_clicked()
        check("未选择时点下载不打开弹层", app.overlay is None and app.time < app.nudge_until)
        app.select_tag("v2.1.0")
        app.render()
        check("选中版本", app.selected_tag == "v2.1.0")

        app.on_download_clicked()
        check("打开安装包弹层", app.overlay is not None and overlay_status() in ("preparing", "active"))
        check("查找安装包", _pump(root, lambda: overlay_status() == "active", 4.0), overlay_status())
        check("查询额度随发布查询更新", isinstance(app.rate, dict) and app.rate.get("remaining") == 56, app.rate)
        _pump(root, lambda: app.sheet > 0.5, 3.0)
        app.render()
        check("下载中弹层渲染成功", overlay_status() == "active" and any(r["id"] == "veil_active" for r in app._regions))
        check("下载中弹层有取消按钮", all(any(r["id"] == k for r in app._regions) for k in ("dl_cancel", "dl_x")))
        check("下载完成", _pump(root, lambda: overlay_status() == "done", 8.0), overlay_status())
        _pump(root, lambda: abs(app.sheet_h - app._overlay_metrics(app.W)) < 3, 2.0)
        app.render()
        saved = Path(app.overlay["saved_path"])
        check("下载的是 exe 安装包", saved.is_file() and saved.name == "DemoSetup-2.1.0.exe" and saved.read_bytes()[:2] == b"MZ", saved.name)
        check("完成页显示文件名", app.overlay["filename"] == "DemoSetup-2.1.0.exe", app.overlay["filename"])
        check("完成页按钮齐全", all(any(r["id"] == k for r in app._regions) for k in ("dl_open", "dl_file", "dl_continue", "dl_x")))
        check("完成页为“打开文件”而非“复制路径”", any(r["id"] == "dl_file" for r in app._regions) and not any(r["id"] == "dl_copy" for r in app._regions) and not hasattr(app, "_copy_path"))
        check("打开文件回调存在", callable(getattr(app, "_open_overlay_file", None)))
        app.close_overlay()
        check("关闭弹层", _pump(root, lambda: app.overlay is None, 4.0))

        app.downloads.ticks_to_done = 500
        jobs_before = set(app.downloads.jobs.keys())
        app.select_tag("v1.4.0")
        app.on_download_clicked()
        check("慢速下载进入下载中", _pump(root, lambda: overlay_status() == "active", 4.0), overlay_status())
        _pump(root, lambda: app.sheet > 0.5, 2.0)
        app.render()
        check("下载中显示取消按钮", any(r["id"] == "dl_cancel" for r in app._regions) and any(r["id"] == "dl_x" for r in app._regions))
        _pump(root, lambda: int(((app.overlay or {}).get("job") or {}).get("bytes") or 0) > 0, 2.0)
        samples = []
        sample_end = time.time() + 0.9
        while time.time() < sample_end:
            root.update()
            samples.append(app._bar_jitter)
            time.sleep(0.02)
        check(
            "下载停滞时进度条在 0~5% 内随机小幅变化",
            bool(samples) and all(-1e-9 <= v <= 0.05 + 1e-9 for v in samples) and (max(samples) - min(samples)) > 0.002,
            f"{min(samples):.3f}~{max(samples):.3f}",
        )
        app.cancel_download()
        check("取消后弹层收起", _pump(root, lambda: app.overlay is None, 4.0))
        cancelled_job = [app.downloads.jobs[j]["job"] for j in app.downloads.jobs if j not in jobs_before][0]
        check("任务被标记为已取消", cancelled_job["status"] == "cancelled", cancelled_job["status"])
        check("取消后没有留下文件", not (download_dir / "DemoSetup-1.4.0.exe").exists() and not list(download_dir.glob(".part-*")))
        app.downloads.ticks_to_done = 8
        app.select_tag("v1.4.0")
        app.on_download_clicked()
        check("取消后可重新下载", _pump(root, lambda: overlay_status() == "done", 8.0), overlay_status())
        check("取消不占用文件名", app.overlay["filename"] == "DemoSetup-1.4.0.exe", app.overlay["filename"])
        app.close_overlay()
        _pump(root, lambda: app.overlay is None, 4.0)

        class _SlowLookupGateway(FakeGateway):
            def fetch_release_installers(self, raw_repo: str, raw_tag: str) -> dict:
                time.sleep(2.0)
                return FakeGateway.fetch_release_installers(self, raw_repo, raw_tag)

        real_gateway = app.github
        app.github = _SlowLookupGateway()
        jobs_before = len(app.downloads.jobs)
        app.select_tag("v2.1.0")
        app.on_download_clicked()
        check("查找安装包中", overlay_status() == "preparing", overlay_status())
        _pump(root, lambda: app.sheet > 0.5, 1.0)
        check("查找阶段仍在进行", overlay_status() == "preparing", overlay_status())
        app.render()
        check("查找中也可取消", any(r["id"] == "dl_cancel" for r in app._regions))
        app.cancel_download()
        check("取消查找后弹层收起", _pump(root, lambda: app.overlay is None, 4.0))
        check("取消查找不会开始下载", len(app.downloads.jobs) == jobs_before, f"{len(app.downloads.jobs)} vs {jobs_before}")
        app.github = real_gateway

        app.select_tag("v2.0.0")
        app.on_download_clicked()
        check("多安装包进入选择", _pump(root, lambda: overlay_status() == "choose", 4.0), overlay_status())
        check("列出两个安装包", [i["name"] for i in (app.overlay or {}).get("installers", [])] == ["DemoSetup-2.0.0.exe", "DemoSetup-2.0.0.msi"])
        _pump(root, lambda: abs(app.sheet_h - app._overlay_metrics(app.W)) < 3, 2.0)
        app.render()
        check("选择弹层可点选", all(any(r["id"] == f"pick:{i}" for r in app._regions) for i in (0, 1)) and not any(r["id"] == "veil_active" for r in app._regions))
        app._pick_installer(1)
        check("选择 msi 后开始下载", _pump(root, lambda: overlay_status() == "active", 3.0), overlay_status())
        check("msi 下载完成", _pump(root, lambda: overlay_status() == "done", 8.0), overlay_status())
        saved_msi = Path(app.overlay["saved_path"])
        check("下载的是 msi 安装包", saved_msi.is_file() and saved_msi.name == "DemoSetup-2.0.0.msi" and saved_msi.read_bytes()[:4] == b"\xd0\xcf\x11\xe0", saved_msi.name)
        app.close_overlay()
        _pump(root, lambda: app.overlay is None, 4.0)

        for tag_name, expected_zip in (("v1.4.2", "Demo-Project-v1.4.2.zip"), ("v1.0.0", "Demo-Project-v1.0.0.zip")):
            app.select_tag(tag_name)
            app.on_download_clicked()
            check(f"{tag_name} 没有安装包时自动改下源码", _pump(root, lambda: overlay_status() == "done", 8.0), overlay_status())
            _pump(root, lambda: abs(app.sheet_h - app._overlay_metrics(app.W)) < 3, 2.0)
            app.render()
            ov = app.overlay or {}
            asset = ov.get("asset") or {}
            saved_zip = Path(str(ov.get("saved_path") or ""))
            check(
                f"{tag_name} 下载的是源码 zip",
                asset.get("kind") == "source" and saved_zip.is_file() and saved_zip.name == expected_zip and saved_zip.read_bytes()[:2] == b"PK",
                saved_zip.name,
            )
            check(
                f"{tag_name} 完成页按钮齐全",
                ov.get("fallback") is True and all(any(r["id"] == k for r in app._regions) for k in ("dl_open", "dl_file", "dl_continue", "dl_x")),
            )
            app.close_overlay()
            _pump(root, lambda: app.overlay is None, 4.0)

        app.downloads.fail_first = True
        app.select_tag("v2.1.0")
        app.on_download_clicked()
        check("下载失败进入错误态", _pump(root, lambda: overlay_status() == "error", 6.0), overlay_status())
        _pump(root, lambda: abs(app.sheet_h - app._overlay_metrics(app.W)) < 3, 2.0)
        app.render()
        check("错误页有重试按钮", any(r["id"] == "dl_retry" for r in app._regions))
        app.retry_download()
        check("重试后下载成功", _pump(root, lambda: overlay_status() == "done", 8.0), overlay_status())
        check("同名安装包不覆盖", app.overlay["filename"] == "DemoSetup-2.1.0 (2).exe", app.overlay["filename"])
        app.close_overlay()
        _pump(root, lambda: app.overlay is None, 4.0)

        app.set_repo_input("OctoCat/No-Versions")
        app.on_submit()
        check("无版本仓库查询完成", _pump(root, lambda: not app.searching and app.mode == "results" and app.tags == [], 5.0) or (app.mode == "results" and len(app.tags) == 0))
        _pump(root, lambda: app.hero < 0.1, 3.0)
        app.render()
        check("无版本时不显示下载按钮区域", not any(r["id"] == "action" for r in app._regions))

        app.set_repo_input("OctoCat/Missing")
        app.on_submit()
        check("仓库不存在提示", _pump(root, lambda: not app.searching and app.error is not None and app.mode == "home", 5.0))
        app.render()
        check("仓库不存在文案友好", "没有找到" in str(app.error.get("title")), app.error.get("title"))

        app.error = None
        app.set_repo_input("OctoCat/Limited")
        app.on_submit()
        check("限流提示", _pump(root, lambda: not app.searching and app.error is not None, 5.0))
        app.render()
        check("限流文案", "限制" in str(app.error.get("title")), app.error.get("title"))

        app.error = None
        app.set_repo_input("OctoCat/Demo-Project")
        app.on_submit()
        _pump(root, lambda: not app.searching and app.mode == "results", 5.0)
        _pump(root, lambda: app.hero < 0.05, 3.0)
        app.toggle_help()
        _pump(root, lambda: app.help_anim > 0.9, 2.0)
        app.render()
        check("帮助浮层渲染并拦截点击", any(r["id"] == "help_dismiss" for r in app._regions))
        app.close_help()
        _pump(root, lambda: app.help_anim < 0.05, 2.0)

        app.set_repo_input("https://github.com/HloongDev/Lumedesktop")
        app.on_submit()
        check("结果页可直接再次查询", _pump(root, lambda: app.searching or app.mode == "results", 2.0))
        _pump(root, lambda: not app.searching and app.mode == "results", 5.0)
        _pump(root, lambda: app.hero < 0.05, 3.0)
        app.render()
        check("再次查询后显示版本", len(app.tags) == 8 and any(str(r["id"]).startswith("row:") for r in app._regions))

        perf = app._perf
        if perf["frames"] > 0:
            lines.append(f"INFO 渲染平均 {perf['render_ms']:.1f} ms / 最慢 {perf['max_ms']:.1f} ms")

        _ = failed
        root.destroy()
        root = None
        lines.append("DONE")
        return finish(1 if failed else 0)
    except Exception:
        lines.append("FAIL 自检过程中出现异常:\n" + traceback.format_exc())
        try:
            if report_path is not None:
                Path(report_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
        try:
            if sys.stdout is not None:
                sys.stdout.write("\n".join(lines) + "\n")
                sys.stdout.flush()
        except Exception:
            pass
        try:
            if root is not None:
                root.destroy()
        except Exception:
            pass
        return 2
    finally:
        tmp.cleanup()

def run_live_test(repo: str, tag: str, report_path: Path | None = None, asset_index: int = 0) -> int:
    lines: list = []
    code = 0
    tmp = tempfile.TemporaryDirectory(prefix="tag-helper-live-")
    manager = None
    try:
        service = GitHubService()
        data = service.fetch_repo_and_tags(repo)
        tags = data.get("tags") or []
        full_name = str((data.get("repo") or {}).get("full_name") or repo)
        lines.append(
            f"query ok: repo={full_name} tag_count={data.get('tag_count')} "
            f"first={[t.get('name') for t in tags[:5]]} remaining={(data.get('rate') or {}).get('remaining')}"
        )
        target_tag = tag or (str(tags[0].get("name")) if tags else "")
        if not target_tag:
            lines.append("no tag available to download")
            code = 1
        else:
            asset = None
            try:
                release = service.fetch_release_installers(full_name, target_tag)
                installers = release.get("installers") or []
                lines.append(
                    f"release ok: tag={target_tag} installers={[(i['name'], i['size']) for i in installers]} "
                    f"remaining={(release.get('rate') or {}).get('remaining')}"
                )
                if installers:
                    asset = installers[min(max(0, asset_index), len(installers) - 1)]
            except ServiceError as exc:
                lines.append(f"installer lookup failed: code={exc.code} title={exc.title}")
                if exc.code not in SOURCE_FALLBACK_CODES:
                    raise
            if asset is None:
                asset = build_source_asset(full_name, target_tag)
                lines.append(f"fallback source zip: name={asset['name']} url={asset['url']}")
            manager = DownloadManager(Path(tmp.name) / "downloads")
            started = time.time()
            job = manager.create(full_name, target_tag, asset)
            deadline = time.time() + 240
            while time.time() < deadline:
                current = manager.get(job["id"])
                if current:
                    job = current
                if job.get("status") in ("done", "error"):
                    break
                time.sleep(0.2)
            elapsed = max(0.001, time.time() - started)
            lines.append(
                f"download: status={job.get('status')} kind={job.get('kind')} connections={job.get('connections')} asset={asset['name']} filename={job.get('filename')} "
                f"bytes={job.get('bytes')} elapsed={elapsed:.1f}s saved={job.get('saved_path')} "
                f"error={(job.get('error') or {}).get('code') or (job.get('error') or {}).get('title')}"
            )
            if job.get("status") != "done":
                code = 1
            else:
                path = Path(str(job.get("saved_path") or ""))
                size = path.stat().st_size
                head = path.read_bytes()[:4]
                speed = job.get("bytes", 0) / elapsed / 1024.0
                lines.append(f"file ok: size={size} head={head!r} name={path.name} avg_speed={speed:.1f}KB/s")
                if asset.get("size") and size != asset.get("size"):
                    lines.append("size mismatch with GitHub asset size")
                    code = 1
                if asset.get("kind") == "source" and not head.startswith(b"PK"):
                    lines.append("source archive is not a zip")
                    code = 1
            lines.append(f"browser_module_loaded={'webbrowser' in sys.modules}")
    except ServiceError as exc:
        lines.append(f"service error: code={exc.code} title={exc.title} message={exc.message} hint={exc.hint}")
        code = 1
    except Exception:
        lines.append("unexpected error:\n" + traceback.format_exc())
        code = 1
    finally:
        if manager is not None:
            for _ in range(40):
                alive = [t for t in list(getattr(manager, "_threads", [])) if t.is_alive()]
                if not alive:
                    break
                for t in alive:
                    t.join(timeout=0.25)
        for _ in range(6):
            try:
                tmp.cleanup()
                break
            except Exception:
                time.sleep(0.25)
    text = "\n".join(lines) + "\n"
    if report_path is not None:
        try:
            Path(report_path).write_text(text, encoding="utf-8")
        except OSError:
            pass
    try:
        if sys.stdout is not None:
            sys.stdout.write(text)
            sys.stdout.flush()
    except Exception:
        pass
    return code

def run_demo(state: str) -> int:
    enable_dpi_awareness()
    root = tk.Tk()
    prepare_root(root)
    fit_window(root)
    demo_dir = Path(tempfile.mkdtemp(prefix="tag-helper-demo-")) / "downloads"
    if state == "download" or state == "preparing" or state == "source":
        dl = FakeDownloads(demo_dir, ticks_to_done=50, fail_first=False)
    elif state == "connecting":
        dl = FakeDownloads(demo_dir, ticks_to_done=50, fail_first=False, connect_ticks=80)
    elif state == "download-error":
        dl = FakeDownloads(demo_dir, ticks_to_done=50, fail_first=True)
    elif state == "done":
        dl = FakeDownloads(demo_dir, ticks_to_done=2)
    else:
        dl = FakeDownloads(demo_dir, ticks_to_done=6)
    gateway = FakeGateway()
    if state == "search":
        class _SlowGateway(FakeGateway):
            def fetch_repo_and_tags(self, raw: str) -> dict:
                time.sleep(8.0)
                return FakeGateway.fetch_repo_and_tags(self, raw)

        gateway = _SlowGateway()
    elif state == "preparing":
        class _SlowLookup(FakeGateway):
            def fetch_release_installers(self, raw: str, tag: str) -> dict:
                time.sleep(9.0)
                return FakeGateway.fetch_release_installers(self, raw, tag)

        gateway = _SlowLookup()
    app = DesktopApp(root, github=gateway, downloads=dl, download_dir=demo_dir)

    if state == "home":
        return _mainloop(root)
    if state == "help":
        root.after(600, lambda: setattr(app, "help_open", True))
        return _mainloop(root)

    repo_input = "OctoCat/Demo-Project"
    if state == "empty":
        repo_input = "OctoCat/No-Versions"
    elif state == "error":
        repo_input = "OctoCat/Missing"
    elif state == "limited":
        repo_input = "OctoCat/Limited"
    elif state == "invalid":
        repo_input = "hello"

    def trigger():
        app.set_repo_input(repo_input)
        app.on_submit()

    root.after(350, trigger)
    if state in ("search", "empty", "error", "limited", "invalid"):
        return _mainloop(root)

    tag_by_state = {
        "choose": "v2.0.0",
        "no-installer": "v2.0.0-beta.1",
        "source": "v2.0.0-beta.1",
        "download-error": "v2.1.0",
        "download": "v2.1.0",
        "connecting": "v2.1.0",
        "preparing": "v2.1.0",
        "done": "v2.1.0",
        "select": "v2.1.0",
    }

    def drive():
        if app.searching:
            root.after(100, drive)
            return
        if not app.tags:
            return
        app.select_tag(tag_by_state.get(state, "v2.1.0"))
        if state == "select":
            return
        app.on_download_clicked()

    root.after(650, drive)
    return _mainloop(root)

def _mainloop(root: tk.Tk) -> int:
    root.mainloop()
    return 0

def install_exception_hook(root: tk.Tk) -> None:
    def report(exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        log_path = write_error_log("界面回调发生未预期的错误：\n" + text)
        lines = ["软件遇到了一点意外情况，已经记录下来。", "", "可以关闭后重新打开再试一次。"]
        if log_path:
            lines += ["", "错误日志保存在：", log_path]
        try:
            messagebox.showerror(APP_NAME, "\n".join(lines), parent=root)
        except Exception:
            pass

    root.report_callback_exception = report

def run_app(download_dir: Path) -> int:
    enable_dpi_awareness()
    root = tk.Tk()
    prepare_root(root)
    install_exception_hook(root)
    fit_window(root)
    downloads = DownloadManager(download_dir)
    app = DesktopApp(root, downloads=downloads, download_dir=download_dir)
    root.after(220, app._focus_repo)
    root.mainloop()
    return 0

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="desktop_app.py", description=APP_NAME)
    parser.add_argument("--download-dir", default="", help="指定安装包保存目录（默认是系统的“下载”文件夹）")
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--report", default="", help=argparse.SUPPRESS)
    parser.add_argument("--demo", default="", help=argparse.SUPPRESS)
    parser.add_argument("--live-test", default="", help=argparse.SUPPRESS)
    parser.add_argument("--tag", default="", help=argparse.SUPPRESS)
    parser.add_argument("--asset-index", type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test(Path(args.report) if args.report else None)
    if args.live_test:
        return run_live_test(args.live_test, args.tag, Path(args.report) if args.report else None, args.asset_index)
    if args.demo:
        return run_demo(args.demo)
    download_dir = Path(args.download_dir).expanduser() if args.download_dir else default_download_dir()
    return run_app(download_dir)

if __name__ == "__main__":
    sys.exit(main())
