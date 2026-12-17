# -*- coding: utf-8 -*-
"""主窗口：博主列表 + 日志 + 下载进度 + 关注动态/我的作品。"""
from __future__ import annotations

import os
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional

from .. import config, db, paths
from ..engine import CollectEngine, EV_AUTHOR, EV_FEED, EV_FAV, EV_JOB, EV_LOG, EV_PROGRESS, EV_STATE, EV_STATS
from ..eventbus import EventBus
from . import theme
from .dialogs import (CredDialog, EmuDialog, EnvDialog, FeedsDialog, SearchDialog,
                     SettingsDialog, SsrDialog)
from .widgets import (AvatarStore, CoverStore, HoverPreview, LogView, ScrollArea,
                      Tooltip, human_count, human_rate, human_size, human_time,
                      one_line, pct_bar)

_TRACE_ON = bool(os.environ.get("DEWU_TRACE"))


def _tr(msg: str) -> None:
    if not _TRACE_ON:
        return
    try:
        p = os.path.join(str(config.BASE_DIR), "data", "trace.log")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write("%.3f %s\n" % (time.time(), msg))
    except Exception:
        pass

CHECK_OFF = "\u2610"
CHECK_ON = "\u2611"
SORT_LABELS = ["关注先后", "昵称", "粉丝数", "作品数", "加入时间"]


class MainWindow(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        config.ensure_dirs()
        db.init(config.DB_FILE)
        self.cfg = config.load_config()

        self.title("得物博主作品采集器  ·  Dewu Collector")
        self.geometry("1340x860")
        self.minsize(1120, 700)
        try:
            self.iconbitmap(default="")
        except Exception:
            pass

        theme.apply(self, str(self.cfg.get("theme") or "dark"))
        self.fnt_main = tkfont.Font(font=(theme.FONT, 11))
        self.fnt_small = tkfont.Font(font=(theme.FONT, 10))
        self.fnt_bold = tkfont.Font(font=(theme.FONT, 11, "bold"))

        self.bus = EventBus()
        self.engine = CollectEngine(self.bus)
        self.avatars = AvatarStore(28)
        self.covers = CoverStore(88, 50)
        self.selected: set = set()
        self._authors: List[Dict[str, Any]] = []
        self._prog_text = ""
        self._prog_pct = 0.0
        self._jobs: Dict[int, Dict[str, Any]] = {}
        self._fav_rows: Dict[str, List[Dict[str, Any]]] = {"following": [], "mine": []}
        self._sort = SORT_LABELS[0]
        self._last_refresh = 0.0
        self._flash_until = 0.0

        # ---- 性能相关状态：列表/统计节流，下载事件按作品合并 ----
        self._authors_dirty = False
        self._stats_dirty = False
        self._job_state: Dict[str, str] = {}
        self._job_run = 0
        self._job_done = 0
        self._pending_jobs: Dict[str, Dict[str, Any]] = {}
        self._last_dl_paint = 0.0
        self._dl_active_seen = False
        self._last_stats = 0.0
        self._recent_dirty = True
        self._fav_dirty = True
        self._recent_rows: List[Dict[str, Any]] = []
        self.cover_small = CoverStore(46, 26, 400)
        self._search_job = None
        self._idle_ticks = 0
        self._recent_fill_job = None
        self._pending_clear = False
        self._author_map: Dict[str, Dict[str, Any]] = {}
        self._author_fill_job = None

        self._build()
        self.engine.start()
        self.after(80, self._pump)
        self.after(30, self._on_ui_ready)
        self.protocol("WM_DELETE_WINDOW", self._on_close)


    # ------------------------------------------------------------------ 布局

    def _build(self) -> None:
        self.configure(bg=theme.BG)
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self._build_header()
        body = ttk.Frame(self, style="TFrame")
        body.grid(row=1, column=0, sticky="nsew", padx=10, pady=(6, 0))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=0, minsize=620)
        body.columnconfigure(1, weight=1)
        self._build_left(body)
        self._build_right(body)
        self._build_status()

    def _build_header(self) -> None:
        head = tk.Frame(self, bg=theme.PANEL, height=66)
        head.grid(row=0, column=0, sticky="ew")
        head.grid_propagate(False)
        tk.Frame(head, bg=theme.BORDER, height=1).place(relx=0, rely=1, relwidth=1, anchor="sw")

        left = tk.Frame(head, bg=theme.PANEL)
        left.pack(side="left", padx=16, pady=10)
        tk.Label(left, text="【得】", bg=theme.PANEL, fg=theme.ACCENT,
                 font=(theme.FONT, 16, "bold")).pack(side="left")
        box = tk.Frame(left, bg=theme.PANEL)
        box.pack(side="left", padx=(8, 0))
        tk.Label(box, text="得物博主作品采集器",
                 bg=theme.PANEL, fg=theme.FG,
                 font=(theme.FONT, 15, "bold")).pack(side="left")
        tk.Label(box, text="v%s" % config.APP_VERSION, bg=theme.PANEL, fg=theme.MUTED,
                 font=(theme.FONT, 9)).pack(side="left", padx=(8, 0), pady=(5, 0))

        right = tk.Frame(head, bg=theme.PANEL)
        right.pack(side="right", padx=14)

        self._cred_detail = ""
        self.lbl_login = self._mk_pill(right, "● 未登录", theme.MUTED)
        self.lbl_login.pack(side="right", padx=(0, 10))
        Tooltip(self.lbl_login, lambda _e: (self._cred_detail or "", None))

        ttk.Button(right, text="设置", style="Accent.TButton",
                   command=self._on_settings).pack(side="right", padx=(6, 0))
        ttk.Button(right, text="工具 \u25be",
                   command=self._on_tools_menu).pack(side="right", padx=(6, 0))
        ttk.Button(right, text="凭证", style="Accent.TButton",
                   command=self._on_cred).pack(side="right", padx=(6, 0))

    def _mk_pill(self, parent, text: str, fg: str) -> tk.Label:
        """顶栏状态胶囊：小圆点 + 文字，比裸标签更像「状态」。"""
        return tk.Label(parent, text=text, bg=theme.PILL_BG, fg=fg,
                        font=(theme.FONT, 9), padx=10, pady=4,
                        highlightthickness=1, highlightbackground=theme.BORDER)

    def _on_tools_menu(self) -> None:
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="免凭证下载", command=self._on_ssr)
        menu.add_command(label="内置模拟器", command=self._on_emu)
        menu.add_command(label="运行环境 / 抓凭证", command=self._on_env)
        menu.add_separator()
        menu.add_command(label="打开存储目录", command=self._open_save_root)
        menu.add_command(label="打开数据目录",
                         command=lambda: self.engine.call("open_dir",
                                                          path=str(config.DATA_DIR)))
        menu.add_command(label="更换存储目录\u2026", command=self._pick_root)
        menu.add_separator()
        menu.add_command(label="切换深浅色", command=self._on_theme)
        menu.add_command(label="清除凭证", command=self._on_exit_cred)
        try:
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            menu.grab_release()

    def _build_status(self) -> None:
        bar = tk.Frame(self, bg=theme.PANEL, height=30)
        bar.grid(row=2, column=0, sticky="ew")
        bar.grid_propagate(False)
        tk.Frame(bar, bg=theme.BORDER, height=1).place(relx=0, rely=0, relwidth=1, anchor="nw")
        self.lbl_stats = tk.Label(bar, text="就绪", bg=theme.PANEL, fg=theme.MUTED,
                                  font=(theme.FONT, 9), anchor="w")
        self.lbl_stats.pack(side="left", padx=14)
        self.lbl_rate = tk.Label(bar, text="", bg=theme.PANEL, fg=theme.MUTED,
                                 font=(theme.FONT, 9), anchor="e")
        self.lbl_rate.pack(side="right", padx=14)
        self.lbl_task = tk.Label(bar, text="", bg=theme.PANEL, fg=theme.CYAN,
                                 font=(theme.FONT, 9), anchor="center")
        self.lbl_task.pack(side="left", padx=14, expand=True, fill="x")


    # ------------------------------------------------------------- 左：博主

    def _build_left(self, parent: ttk.Frame) -> None:
        box = ttk.Frame(parent, style="Panel.TFrame")
        box.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        box.rowconfigure(2, weight=1)
        box.columnconfigure(0, weight=1)

        bar = ttk.Frame(box, style="Panel.TFrame")
        bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        ttk.Label(bar, text="博主列表", style="H1.TLabel").pack(side="left")
        self.lbl_sel = ttk.Label(bar, text="已选 0", style="MutedPanel.TLabel")
        self.lbl_sel.pack(side="right")

        tools = ttk.Frame(box, style="Panel.TFrame")
        tools.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        ttk.Button(tools, text="+ 添加", style="Accent.TButton",
                   command=self._on_add).pack(side="left", padx=(0, 6))
        ttk.Button(tools, text="获取关注列表",
                   command=self._on_following).pack(side="left", padx=(0, 6))
        ttk.Button(tools, text="移除", style="Tiny.TButton",
                   command=self._on_delete).pack(side="left")
        self.cmb_sort = ttk.Combobox(tools, values=SORT_LABELS, width=10, state="readonly")
        self.cmb_sort.set(self._sort)
        self.cmb_sort.pack(side="right")
        self.cmb_sort.bind("<<ComboboxSelected>>", lambda e: self._on_sort())

        search = ttk.Frame(box, style="Panel.TFrame")
        search.grid(row=2, column=0, sticky="new", padx=10)
        search.columnconfigure(0, weight=1)
        self.var_q = tk.StringVar()
        ent = ttk.Entry(search, textvariable=self.var_q)
        ent.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ent.bind("<KeyRelease>", lambda e: self._queue_render_authors())
        ttk.Label(search, text="搜索昵称 / 得物号", style="MutedPanel.TLabel").grid(row=1, column=0, sticky="w")

        wrap = ttk.Frame(box, style="Panel.TFrame")
        wrap.grid(row=3, column=0, sticky="nsew", padx=10, pady=(6, 0))
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        box.rowconfigure(3, weight=1)

        cols = ("sel", "rank", "stat", "sign", "prog", "mon")
        self.tree = ttk.Treeview(wrap, columns=cols, show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="博主")
        self.tree.heading("sel", text="")
        self.tree.heading("rank", text="#")
        self.tree.heading("stat", text="作品 / 文件")
        self.tree.heading("sign", text="简介")
        self.tree.heading("prog", text="已采")
        self.tree.heading("mon", text="监控")
        self.tree.column("#0", width=186, minwidth=140, stretch=True)
        self.tree.column("sel", width=28, anchor="center", stretch=False)
        self.tree.column("rank", width=36, anchor="center", stretch=False)
        self.tree.column("stat", width=104, anchor="center", stretch=False)
        self.tree.column("sign", width=118, anchor="w", stretch=True)
        self.tree.column("prog", width=46, anchor="center", stretch=False)
        self.tree.column("mon", width=46, anchor="center", stretch=False)
        self.tree.tag_configure("on", background=theme.ROW_ON)
        self.tree.tag_configure("odd", background=theme.ROW_ALT)
        self.tree.tag_configure("run", foreground=theme.CYAN)
        self.tree.tag_configure("ok", foreground=theme.OK)
        self.tree.tag_configure("off", foreground=theme.MUTED)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")
        self.tree.bind("<Double-1>", self._on_tree_dbl, add="+")
        self.tree.bind("<space>", lambda e: self._toggle_selected())

        Tooltip(self.tree, self._tip_author)
        HoverPreview(self.tree, self._cover_of, zone=26, size=(200, 260), max_cache=24)

        # 空列表引导：没有博主时压在列表上方，加人后自动消失
        self.lbl_empty = tk.Label(wrap, bg=theme.PANEL, fg=theme.MUTED,
                                  font=(theme.FONT, 10), justify="center",
                                  text="还没有博主\n\n点「+ 添加」搜索得物号\n或点「获取关注列表」同步关注")
        self.lbl_empty.place(relx=0.5, rely=0.42, anchor="center")
        self.lbl_empty.lower()

        foot = ttk.Frame(box, style="Panel.TFrame")
        foot.grid(row=4, column=0, sticky="ew", padx=10, pady=8)
        ttk.Button(foot, text="全选", style="Tiny.TButton",
                   command=lambda: self._select_all(True)).pack(side="left")
        ttk.Button(foot, text="反选", style="Tiny.TButton",
                   command=self._invert).pack(side="left", padx=4)
        ttk.Button(foot, text="清空", style="Tiny.TButton",
                   command=lambda: self._select_all(False)).pack(side="left")
        self.lbl_tip = ttk.Label(foot, text="双击看作品", style="MutedPanel.TLabel")
        self.lbl_tip.pack(side="right")


    # ------------------------------------------------------------- 右：功能区

    def _build_right(self, parent: ttk.Frame) -> None:
        box = ttk.Frame(parent, style="Panel.TFrame")
        box.grid(row=0, column=1, sticky="nsew")
        box.rowconfigure(1, weight=1)
        box.columnconfigure(0, weight=1)

        act = ttk.Frame(box, style="Panel.TFrame")
        act.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))
        ttk.Button(act, text="采集选中", style="Accent.TButton",
                   command=self._on_collect).pack(side="left", padx=(0, 6))
        ttk.Button(act, text="仅最新", command=lambda: self._on_collect("latest")).pack(side="left", padx=(0, 6))
        ttk.Button(act, text="全部博主", command=lambda: self._on_collect("all")).pack(side="left", padx=(0, 6))
        self.btn_pause = ttk.Button(act, text="‖ 暂停", command=self._on_pause)
        self.btn_pause.pack(side="left", padx=(10, 6))
        ttk.Button(act, text="■ 全部停止", command=self._on_stop).pack(side="left", padx=(0, 6))
        self.btn_mon = ttk.Button(act, text="开启监控", command=self._on_monitor)
        self.btn_mon.pack(side="right")

        nb = ttk.Notebook(box)
        nb.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 6))
        self.nb = nb

        f_log = ttk.Frame(nb, style="Panel.TFrame")
        f_log.rowconfigure(0, weight=1)
        f_log.columnconfigure(0, weight=1)
        self.log_view = LogView(f_log)
        self.log_view.grid(row=0, column=0, sticky="nsew")
        nb.add(f_log, text="运行日志")

        f_dl = ttk.Frame(nb, style="Panel.TFrame")
        f_dl.rowconfigure(1, weight=1)
        f_dl.columnconfigure(0, weight=1)
        tb = ttk.Frame(f_dl, style="Panel.TFrame")
        tb.grid(row=0, column=0, sticky="ew", pady=(4, 6))
        ttk.Button(tb, text="继续", style="Tiny.TButton",
                   command=lambda: self._dl_action("resume")).pack(side="left", padx=(0, 4))
        ttk.Button(tb, text="暂停", style="Tiny.TButton",
                   command=lambda: self._dl_action("pause")).pack(side="left", padx=(0, 4))
        ttk.Button(tb, text="取消选中", style="Tiny.TButton",
                   command=lambda: self._dl_action("cancel")).pack(side="left", padx=(0, 4))
        ttk.Button(tb, text="续传待下载", style="Tiny.TButton",
                   command=lambda: self.engine.call("download_pending")).pack(side="left", padx=(0, 4))
        ttk.Button(tb, text="清空", style="Tiny.TButton",
                   command=lambda: self.engine.call("clear_jobs")).pack(side="left")
        self.lbl_dl = ttk.Label(tb, text="", style="MutedPanel.TLabel")
        self.lbl_dl.pack(side="right")

        dlw = ttk.Frame(f_dl, style="Panel.TFrame")
        dlw.grid(row=1, column=0, sticky="nsew")
        dlw.rowconfigure(0, weight=1)
        dlw.columnconfigure(0, weight=1)
        self.dl_tree = ttk.Treeview(dlw, columns=("pct", "files", "size", "state"),
                                    show="tree headings", selectmode="extended",
                                    style="Feed.Treeview")
        self.dl_tree.heading("#0", text="博主 / 作品")
        self.dl_tree.heading("pct", text="进度")
        self.dl_tree.heading("files", text="文件")
        self.dl_tree.heading("size", text="大小")
        self.dl_tree.heading("state", text="状态")
        self.dl_tree.column("#0", width=260, stretch=True)
        self.dl_tree.column("pct", width=126, anchor="w", stretch=False)
        self.dl_tree.column("files", width=90, anchor="center", stretch=False)
        self.dl_tree.column("size", width=88, anchor="e", stretch=False)
        self.dl_tree.column("state", width=76, anchor="center", stretch=False)
        self.dl_tree.tag_configure("run", foreground=theme.CYAN)
        self.dl_tree.tag_configure("ok", foreground=theme.OK)
        self.dl_tree.tag_configure("err", foreground=theme.ERR)
        self.dl_tree.tag_configure("pause", foreground=theme.WARN)
        self.dl_tree.tag_configure("cancel", foreground=theme.MUTED)
        vs2 = ttk.Scrollbar(dlw, orient="vertical", command=self.dl_tree.yview)
        self.dl_tree.configure(yscrollcommand=vs2.set)
        self.dl_tree.grid(row=0, column=0, sticky="nsew")
        vs2.grid(row=0, column=1, sticky="ns")
        self.dl_tree.bind("<Double-1>", self._on_dl_dbl)
        nb.add(f_dl, text="下载进度")

        f_aw = ttk.Frame(nb, style="Panel.TFrame")
        f_aw.rowconfigure(1, weight=1)
        f_aw.columnconfigure(0, weight=1)

        awbar = ttk.Frame(f_aw, style="Panel.TFrame")
        awbar.grid(row=0, column=0, sticky="ew", pady=(4, 6))
        ttk.Label(awbar, text="已入库作品", style="Panel.TLabel",
                  font=(theme.FONT, 10, "bold")).pack(side="left")
        ttk.Button(awbar, text="刷新", style="Tiny.TButton",
                   command=self._reload_recent).pack(side="left", padx=(8, 6))
        ttk.Button(awbar, text="打开目录", style="Tiny.TButton",
                   command=self._aw_open_sel).pack(side="left")
        self.lbl_aw = ttk.Label(awbar, text="", style="MutedPanel.TLabel")
        self.lbl_aw.pack(side="right")
        self.var_awq = tk.StringVar()
        awq = ttk.Entry(awbar, textvariable=self.var_awq, width=18)
        awq.pack(side="right", padx=(0, 10))
        awq.bind("<KeyRelease>", lambda e: self._queue_filter_recent())
        ttk.Label(awbar, text="搜索", style="MutedPanel.TLabel").pack(side="right", padx=(0, 4))

        self.aw_tree = ttk.Treeview(f_aw, columns=("time", "kind", "n", "size"),
                                    show="tree headings", selectmode="browse",
                                    style="Feed.Treeview")
        self.aw_tree.heading("#0", text="作品")
        self.aw_tree.heading("time", text="发布时间")
        self.aw_tree.heading("kind", text="类型")
        self.aw_tree.heading("n", text="文件")
        self.aw_tree.heading("size", text="大小")
        self.aw_tree.column("#0", width=300, stretch=True)
        self.aw_tree.column("size", width=80, anchor="e", stretch=False)
        self.aw_tree.column("time", width=130, anchor="center", stretch=False)
        self.aw_tree.column("kind", width=70, anchor="center", stretch=False)
        self.aw_tree.column("n", width=60, anchor="center", stretch=False)
        vs3 = ttk.Scrollbar(f_aw, orient="vertical", command=self.aw_tree.yview)
        self.aw_tree.configure(yscrollcommand=vs3.set)
        self.aw_tree.grid(row=1, column=0, sticky="nsew")
        vs3.grid(row=1, column=1, sticky="ns")
        self.aw_tree.bind("<Double-1>", self._on_aw_dbl)
        # 悬停左侧封面缩略图 → 延迟弹放大图（300x400，原始封面居中裁切）
        self.aw_hover = HoverPreview(self.aw_tree, self._aw_cover_of, zone=54,
                                     size=(300, 400), max_cache=24)
        nb.add(f_aw, text="已入库作品")

        self._build_fav(nb)

        pbar_box = ttk.Frame(box, style="Panel.TFrame")
        pbar_box.grid(row=2, column=0, sticky="ew", padx=10, pady=(0, 10))
        pbar_box.columnconfigure(0, weight=1)
        self.pbar = ttk.Progressbar(pbar_box, style="Accent.Horizontal.TProgressbar",
                                    mode="determinate", maximum=100)
        self.pbar.grid(row=0, column=0, sticky="ew")
        self.lbl_prog = ttk.Label(pbar_box, text="", style="MutedPanel.TLabel", anchor="w")
        self.lbl_prog.grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.lbl_pct = ttk.Label(pbar_box, text="", style="MutedPanel.TLabel", anchor="e")
        self.lbl_pct.grid(row=1, column=0, sticky="e", pady=(4, 0))

        nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)


    def _build_fav(self, nb: ttk.Notebook) -> None:
        f = ttk.Frame(nb, style="Panel.TFrame")
        f.rowconfigure(1, weight=1)
        f.columnconfigure(0, weight=1)
        f.columnconfigure(1, weight=1)

        top = ttk.Frame(f, style="Panel.TFrame")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(4, 6))
        ttk.Button(top, text="刷新", style="Tiny.TButton",
                   command=self._on_fav_refresh).pack(side="left", padx=(0, 4))
        ttk.Button(top, text="下载选中", style="Tiny.TButton",
                   command=lambda: self._on_fav_download()).pack(side="left", padx=(0, 4))
        ttk.Button(top, text="全选", style="Tiny.TButton",
                   command=lambda: self._fav_select_all(True)).pack(side="left", padx=(0, 4))
        ttk.Button(top, text="清空", style="Tiny.TButton",
                   command=lambda: self._fav_select_all(False)).pack(side="left")
        self.lbl_fav = ttk.Label(top, text="", style="MutedPanel.TLabel")
        self.lbl_fav.pack(side="right")

        self.fav_trees: Dict[str, ttk.Treeview] = {}
        self.fav_sel: Dict[str, set] = {"following": set(), "mine": set()}
        for col, (src, title) in enumerate((("following", "关注动态"), ("mine", "我的作品"))):
            w = ttk.Frame(f, style="Panel.TFrame")
            w.grid(row=1, column=col, sticky="nsew", padx=(0, 6) if col == 0 else (6, 0))
            w.rowconfigure(1, weight=1)
            w.columnconfigure(0, weight=1)
            ttk.Label(w, text=title, style="Panel.TLabel",
                      font=(theme.FONT, 10, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 4))
            tv = ttk.Treeview(w, columns=("sel", "au"), show="tree headings",
                              selectmode="browse")
            tv.heading("#0", text="作品")
            tv.heading("sel", text="")
            tv.heading("au", text="博主")
            tv.column("#0", width=190, stretch=True)
            tv.column("sel", width=26, anchor="center", stretch=False)
            tv.column("au", width=90, anchor="w", stretch=False)
            vs = ttk.Scrollbar(w, orient="vertical", command=tv.yview)
            tv.configure(yscrollcommand=vs.set)
            tv.grid(row=1, column=0, sticky="nsew")
            vs.grid(row=1, column=1, sticky="ns")
            tv.bind("<Button-1>", lambda e, s=src: self._fav_click(e, s), add="+")
            self.fav_trees[src] = tv
        nb.add(f, text="关注动态")

    # ---------------------------------------------------------------- 事件泵

    def _pump(self) -> None:
        n = 0
        try:
            n = self._drain()
        except Exception as e:
            self.log_view.log("界面事件异常：%s" % e, "err")
        # 空闲时把唤醒间隔拉长（虚拟机里省 CPU），有事件立刻回到 60ms
        self._idle_ticks = 0 if n else min(self._idle_ticks + 1, 100)
        delay = 60 if self._idle_ticks < 3 else 150
        self.after(delay, self._pump)

    def _drain(self) -> int:
        events = self.bus.drain(800)
        dirty_authors = False
        dirty_stats = False
        pending = self._pending_jobs
        for kind, payload in events:
            if kind == EV_LOG:
                if payload:
                    self.log_view.log(payload.get("text", ""), payload.get("level", "info"))
            elif kind == EV_STATS:
                dirty_stats = True
                if payload:
                    self._apply_stats(payload)
            elif kind == EV_PROGRESS:
                if payload:
                    self._apply_progress(payload)
            elif kind == EV_JOB:
                if payload:
                    if payload.get("kind") == "clear":
                        pending.clear()
                        self._pending_clear = True
                    else:
                        cid = str(payload.get("content_id") or "")
                        if cid:
                            pending[cid] = payload   # 同一篇作品一帧内只落一次
            elif kind in (EV_AUTHOR, EV_FEED):
                dirty_authors = True
                if kind == EV_AUTHOR and payload:
                    if payload.get("kind") == "search_results":
                        self._show_search(payload)
            elif kind == EV_FAV:
                if payload and payload.get("kind") == "refresh":
                    self._fav_dirty = True
            elif kind == EV_STATE:
                pass
        if getattr(self, "_pending_clear", False):
            self._pending_clear = False
            self._apply_job({"kind": "clear"})
        if pending:
            for p in pending.values():
                self._apply_job(p)
            pending.clear()
        now = time.time()
        if dirty_authors:
            self._authors_dirty = True
        if dirty_stats:
            self._stats_dirty = True
        if self._authors_dirty and now - self._last_refresh >= 0.6:
            _tr("refresh_authors")
            self._authors_dirty = False
            self._last_refresh = now
            self._refresh_authors()
        if self._stats_dirty and now - self._last_stats >= 0.5:
            self._stats_dirty = False
            self._last_stats = now
            self._refresh_rate()
        if self._recent_dirty and self._tab_is("已入库作品"):
            self._recent_dirty = False
            self._load_recent()
        if self._fav_dirty and self._tab_is("关注动态"):
            self._fav_dirty = False
            self._load_fav_from_db()
        self.log_view.flush()
        na = self.avatars.pump(6)
        self.covers.pump(6)
        nc = self.cover_small.pump(6)
        if na:
            self._refresh_avatar_images()
        if nc:
            self._refresh_cover_images()
        self._paint_jobs()
        return len(events)

    def _tab_is(self, name: str) -> bool:
        """当前页签标题是否等于 name（懒加载用）。"""
        try:
            cur = self.nb.nametowidget(self.nb.select())
            return str(self.nb.tab(cur, "text")) == name
        except Exception:
            return False

    def _on_tab_changed(self, _e=None) -> None:
        hv = getattr(self, "aw_hover", None)
        if hv is not None:
            try:
                hv.hide()
            except Exception:
                pass
        if self._tab_is("已入库作品") and self._recent_dirty:
            self._recent_dirty = False
            self._load_recent()
        elif self._tab_is("关注动态") and self._fav_dirty:
            self._fav_dirty = False
            self._load_fav_from_db()

    def _apply_stats(self, st: Dict[str, Any]) -> None:
        _tr("apply_stats")
        txt = ("博主 %d  ·  作品 %d  ·  文件 %d  ·  %s  ·  关注 %d / 我的 %d"
               % (st.get("authors", 0), st.get("feeds", 0), st.get("files", 0),
                  human_size(st.get("bytes", 0)), st.get("following", 0), st.get("mine", 0)))
        if st.get("running"):
            txt += "  ·  运行中"
        self.lbl_stats.configure(text=txt)
        paused = self.engine._pause.is_set()
        self.btn_pause.configure(text="▶ 继续" if paused else "‖ 暂停")
        self.btn_mon.configure(text="关闭监控" if self.engine._monitor_on else "开启监控")

    def _apply_progress(self, p: Dict[str, Any]) -> None:
        text = str(p.get("text") or "")
        if text:
            self._prog_text = text
            self.lbl_prog.configure(text=text)
        pct = p.get("pct")
        if isinstance(pct, (int, float)):
            self._prog_pct = float(pct)
            self.pbar.configure(value=self._prog_pct)
            self.lbl_pct.configure(text="%.0f%%" % self._prog_pct)

    def _refresh_rate(self) -> None:
        try:
            st = db.stats()
            tail = ""
            if self._job_run:
                tail = "  ·  下载中 %d 篇" % self._job_run
            if st.get("pending"):
                tail += "  ·  待下载 %d" % st["pending"]
            self.lbl_rate.configure(text=tail)
        except Exception:
            pass

    def _queue_render_authors(self) -> None:
        """搜索框输入防抖：停 180ms 再重画，避免每敲一个字重建整张表。"""
        if self._search_job is not None:
            try:
                self.after_cancel(self._search_job)
            except Exception:
                pass
        self._search_job = self.after(180, self._do_search_render)

    def _do_search_render(self) -> None:
        self._search_job = None
        self._render_authors()

    def _queue_filter_recent(self) -> None:
        if getattr(self, "_recent_search_job", None) is not None:
            try:
                self.after_cancel(self._recent_search_job)
            except Exception:
                pass
        self._recent_search_job = self.after(180, self._do_filter_recent)

    def _do_filter_recent(self) -> None:
        self._recent_search_job = None
        self._render_recent()


    # ------------------------------------------------------------ 博主渲染

    def _refresh_authors(self) -> None:
        self._authors = db.list_authors(self._sort)
        self._author_map = {a["user_id"]: a for a in self._authors}
        self._render_authors()

    def _render_authors(self) -> None:
        _tr("render_authors begin")
        if not hasattr(self, "_avatar_ph"):
            self._avatar_ph = self.avatars.placeholder()
        q = (self.var_q.get() or "").strip().lower()
        self.tree.delete(*self.tree.get_children(""))
        n = 0
        if len(self._authors) > 400:
            # 大列表先画前 400 行，其余在下一拍补上，窗口立刻可交互
            rows = self._authors[:400]
            rest = self._authors[400:]
        else:
            rows, rest = self._authors, []
        self._insert_author_rows(rows, q, 0)
        if rest:
            if getattr(self, "_author_fill_job", None) is not None:
                try:
                    self.after_cancel(self._author_fill_job)
                except Exception:
                    pass
            self._author_rest = (rest, q, len(rows))
            self._author_fill_job = self.after(30, self._fill_author_rows)
        self._finish_author_header(q)

    def _insert_author_rows(self, rows, q: str, start: int) -> int:
        n = start
        for a in rows:
            hay = (str(a.get("name") or "") + " " + str(a.get("user_id") or "")).lower()
            if q and q not in hay:
                continue
            uid = a["user_id"]
            sel = uid in self.selected
            tags = ["on"] if sel else (["odd"] if (n % 2 == 1) else [])
            if a.get("monitor"):
                tags.append("run")
            feeds_n = a.get("feeds_n") or 0
            files_n = a.get("files_n") or 0
            stat = "%s / %s" % (human_count(feeds_n), human_count(files_n))
            sign = one_line(a.get("sign") or "")
            prog = "" if not feeds_n else "✓"
            mon = "◉" if a.get("monitor") else ""
            icon = str(a.get("icon") or "")
            img = self.avatars.get(icon) if icon else None
            if icon and img is None:
                self.avatars.request(icon)
                img = self._avatar_ph
            elif img is None:
                img = self._avatar_ph
            self.tree.insert("", "end", iid=uid,
                             text=one_line(a.get("name") or uid, 18),
                             image=img,
                             values=(CHECK_ON if sel else CHECK_OFF, n + 1, stat,
                                     sign, prog, mon), tags=tags)
            n += 1
        self._shown_n = n
        return n

    def _fill_author_rows(self) -> None:
        self._author_fill_job = None
        rest, q, start = getattr(self, "_author_rest", ([], "", 0))
        if not rest:
            return
        n = self._insert_author_rows(rest[:400], q, start)
        if len(rest) > 400:
            self._author_rest = (rest[400:], q, n)
            self._author_fill_job = self.after(30, self._fill_author_rows)
        self._finish_author_header(q)

    def _finish_author_header(self, q: str) -> None:
        n = getattr(self, "_shown_n", 0)
        shown = "已选 %d / %d" % (len(self.selected), len(self._authors))
        if q:
            shown += "  匹配 %d" % n
        self.lbl_sel.configure(text=shown)
        self.lbl_tip.configure(text="双击看作品")
        if len(self._authors) == 0:
            self.lbl_empty.lift()
        else:
            self.lbl_empty.lower()
        # 大表一次插入上千行后强制刷新布局，避免 VM 里出现白块
        try:
            self.tree.update_idletasks()
        except Exception:
            pass


    def _refresh_avatar_images(self) -> None:
        """头像加载完后把可见行贴上去（只在 avatars.pump 有新图时调用）。"""
        amap = getattr(self, "_author_map", {})
        if not amap:
            return
        for uid, a in amap.items():
            icon = str(a.get("icon") or "")
            if not icon or not self.tree.exists(uid):
                continue
            img = self.avatars.get(icon)
            if img is not None:
                try:
                    self.tree.item(uid, image=img)
                except Exception:
                    pass

    def _tip_author(self, event=None):
        region = ""
        col = ""
        if event is not None:
            try:
                region = self.tree.identify_region(event.x, event.y)
                col = self.tree.identify_column(event.x)
            except Exception:
                region = ""
                col = ""
        if region == "heading":
            if col == "#5":
                return ("已采：✓ 表示本地库已有该博主的作品（已采集过），空白表示还没有采到作品。\n"
                        "它只表示有没有采到作品，不是下载进度；下载情况看「作品 / 文件」列。",
                        "head:#5")
            if col == "#6":
                return ("监控：◉ 表示已开启自动监控，空白表示未开启。\n"
                        "开启后软件会按设置的间隔自动检查该博主的新作品。", "head:#6")
            return ("", None)
        iid = self._hover_iid(event)
        a = self._author_of(iid)
        if not a:
            return ("", None)
        if col == "#5":
            on = bool(a.get("feeds_n") or 0)
            return (("已采：✓ 本地已有作品，表示已采集过；空白表示还没有采到作品。\n这不是下载进度。"
                     if on else
                     "已采：空白，表示本地库还没有该博主的作品。"), "cell:#5:" + iid)
        if col == "#6":
            on = bool(a.get("monitor"))
            return (("监控：◉ 已开启自动监控。\n软件会按设置的间隔自动检查该博主的新作品。"
                     if on else
                     "监控：空白，表示未开启自动监控。"), "cell:#6:" + iid)
        text = "%s\nID: %s\n作品 %s · 文件 %s · %s\n粉丝 %s\n简介：%s" % (
            a.get("name") or "", a.get("user_id"), human_count(a.get("feeds_n") or 0),
            human_count(a.get("files_n") or 0), human_size(a.get("bytes") or 0),
            human_count(a.get("fans") or 0), one_line(a.get("sign") or "—"))
        return (text, "row:" + iid)

    def _hover_iid(self, event=None) -> str:
        try:
            if event is not None:
                iid = self.tree.identify_row(event.y)
            else:
                x, y = self.tree.winfo_pointerxy()
                iid = self.tree.identify_row(y - self.tree.winfo_rooty())
            return iid or ""
        except Exception:
            return ""

    def _author_of(self, iid: str) -> Optional[Dict[str, Any]]:
        a = getattr(self, "_author_map", {}).get(iid)
        if a is not None:
            return a
        for a in self._authors:
            if a["user_id"] == iid:
                return a
        return None

    def _cover_of(self, iid: str) -> str:
        a = self._author_of(iid)
        return str(a.get("icon") or "") if a else ""

    def _aw_cover_of(self, iid: str) -> str:
        """已入库作品行的封面原图地址（悬停放大用）。"""
        mp = getattr(self, "_recent_cover", None) or {}
        if iid in mp:
            return mp.get(iid) or ""
        try:
            row = db.get_feed(iid) or {}
            return str(row.get("cover") or "")
        except Exception:
            return ""

    def _on_tree_click(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not iid:
            return
        if col == "#1":
            self._toggle(iid)
            return "break"

    def _toggle(self, iid: str) -> None:
        if iid in self.selected:
            self.selected.discard(iid)
        else:
            self.selected.add(iid)
        self._render_authors()

    def _toggle_selected(self) -> None:
        for iid in self.tree.selection():
            self._toggle(iid)

    def _select_all(self, on: bool) -> None:
        if on:
            for iid in self.tree.get_children(""):
                self.selected.add(iid)
        else:
            self.selected.clear()
        self._render_authors()

    def _invert(self) -> None:
        cur = set(self.tree.get_children(""))
        self.selected = {i for i in cur if i not in self.selected}
        self._render_authors()


    # ------------------------------------------------------------ 动作回调

    def _on_add(self) -> None:
        dlg = SearchDialog(self, self.engine)
        self._search_dlg = dlg
        try:
            self.wait_window(dlg)
        finally:
            self._search_dlg = None
        if dlg.picked:
            for it in dlg.picked:
                self.engine.call("add_author", user_id=it["user_id"], name=it.get("name") or "",
                                 icon=it.get("icon") or "", source="search")

    def _on_following(self) -> None:
        self.engine.call("refresh_following", pages=6)

    def _on_delete(self) -> None:
        ids = list(self.selected) or list(self.tree.selection())
        if not ids:
            self.log_view.log("先勾选要移除的博主", "warn")
            return
        if not messagebox.askyesno("移除", "确定移除 %d 位博主？\n（库内作品记录保留）" % len(ids)):
            return
        for uid in ids:
            self.engine.call("delete_author", user_id=uid)
            self.selected.discard(uid)
        self._render_authors()

    def _on_sort(self) -> None:
        self._sort = self.cmb_sort.get() or SORT_LABELS[0]
        self._refresh_authors()

    def _on_collect(self, mode: str = "new") -> None:
        if mode == "all" or mode == "latest":
            uids = list(self.selected) if mode == "latest" and self.selected else None
            if mode == "all":
                if not messagebox.askyesno("全量采集", "对全部博主做全量扫描，可能耗时较长，继续？"):
                    return
                self.engine.call("collect_all", mode="all")
                return
            if not uids:
                uids = [a["user_id"] for a in self._authors]
            self.engine.call("collect", uids=uids, mode="latest")
            return
        uids = list(self.selected)
        if not uids:
            self.log_view.log("先在左侧勾选博主（点最前面的方框）", "warn")
            return
        self.engine.call("collect", uids=uids, mode="new")

    def _on_pause(self) -> None:
        on = not self.engine._pause.is_set()
        self.engine.call("pause", on=on)

    def _on_stop(self) -> None:
        self.engine.call("stop_all")
        self.after(1200, lambda: self.engine.call("reset_cancel"))

    def _on_monitor(self) -> None:
        on = not self.engine._monitor_on
        self.engine.call("toggle_monitor_all", on=on)

    def _on_open_dir(self) -> None:
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="打开存储目录", command=self._open_save_root)
        menu.add_command(label="打开数据目录", command=lambda: self.engine.call("open_dir",
                                                                             path=str(config.DATA_DIR)))
        menu.add_separator()
        menu.add_command(label="更换存储目录…", command=self._pick_root)
        try:
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            menu.grab_release()

    def _open_save_root(self) -> None:
        self.engine.call("open_dir", path=str(config.save_root_resolved()))

    def _pick_root(self) -> None:
        d = filedialog.askdirectory(title="选择存储目录", initialdir=str(config.save_root_resolved()))
        if d:
            config.set_value("save_root", os.path.normpath(d))
            self.engine.reload_config()
            self.log_view.log("存储目录已改为 %s" % d, "ok")

    def _on_theme(self) -> None:
        cur = theme.current()
        nxt = "light" if cur == "dark" else "dark"
        self.cfg["theme"] = nxt
        config.set_value("theme", nxt)
        theme.apply(self, nxt)
        self.log_view.log("已切换到%s主题" % ("浅色" if nxt == "light" else "深色"), "ok")

    def _on_settings(self) -> None:
        dlg = SettingsDialog(self, self.engine)
        self.wait_window(dlg)
        self.cfg = config.load_config()
        self.engine.reload_config()
        try:
            theme.apply(self, str(self.cfg.get("theme") or "dark"))
        except Exception:
            pass

    def _on_cred(self) -> None:
        dlg = CredDialog(self, self.engine)
        self.wait_window(dlg)
        self._refresh_cred()

    def _on_ssr(self) -> None:
        SsrDialog(self, self.engine)

    def _on_emu(self) -> None:
        dlg = EmuDialog(self, self.engine)
        self.wait_window(dlg)
        self._refresh_cred()

    def _on_env(self) -> None:
        dlg = EnvDialog(self, self.engine)
        self.wait_window(dlg)
        self._refresh_cred()

    def _on_exit_cred(self) -> None:
        if not messagebox.askyesno("清除凭证", "清除已保存的凭证？清除后无法继续采集。"):
            return
        try:
            if config.CRED_FILE.exists():
                config.CRED_FILE.unlink()
        except OSError as e:
            self.log_view.log("删除失败：%s" % e, "err")
            return
        self.engine._cred = None
        self.engine._api = None
        config.set_value("cred_file", "")
        self.engine.reload_config()
        self._refresh_cred()
        self.log_view.log("凭证已清除", "warn")

    def _refresh_cred(self) -> None:
        st = self.engine.cred_status()
        ok = bool(st.get("ok"))
        # 状态位只显示「已登录 / 未登录」，详细 token 片段放 tooltip —— 完整串会把顶栏撑爆
        self._cred_detail = str(st.get("text") or "") if ok else "未导入凭证"
        self.lbl_login.configure(text="● 已登录" if ok else "● 未登录",
                                 fg=theme.OK if ok else theme.MUTED)


    # ------------------------------------------------------------ 下载渲染

    def _apply_job(self, p: Dict[str, Any]) -> None:
        kind = p.get("kind")
        if kind == "clear":
            self._jobs.clear()
            self._job_run = 0
            self._job_done = 0
            self._dl_active_seen = False
            self.dl_tree.delete(*self.dl_tree.get_children(""))
            self.lbl_dl.configure(text="进行中 0 · 完成 0 · 共 0")
            self.pbar.configure(value=0)
            return
        cid = str(p.get("content_id") or "")
        if not cid:
            return
        old = self._jobs.get(cid) or {}
        if old.get("state") == "run":
            self._job_run = max(0, self._job_run - 1)
        elif old.get("state") == "done":
            self._job_done = max(0, self._job_done - 1)
        # 事件没带 jid 时保留旧值，暂停/取消要用它
        if not p.get("jid") and old.get("jid"):
            p = dict(p)
            p["jid"] = old["jid"]
        self._jobs[cid] = p
        state = p.get("state") or "run"
        if state == "run":
            self._job_run += 1
        elif state == "done":
            self._job_done += 1
        label = {"run": "下载中", "done": "完成", "err": "失败",
                 "pause": "暂停", "cancel": "已取消"}.get(state, state)
        files = "%d/%d" % (p.get("done", 0), p.get("total", 0))
        pct = float(p.get("pct") or 0)
        pct_text = "%s %d%%" % (pct_bar(pct), int(round(pct)))
        size = human_size(p.get("bytes") or 0)
        text = "%s  %s" % (one_line(p.get("nickname") or "", 12), cid)
        values = (pct_text, files, size, label)
        if self.dl_tree.exists(cid):
            self.dl_tree.item(cid, text=text, values=values, tags=(state,))
        else:
            self.dl_tree.insert("", 0, iid=cid, text=text, values=values, tags=(state,))

    def _paint_jobs(self, force: bool = False) -> None:
        """下载汇总刷新：节流到 120ms，避免每条进度事件都重算整张表。"""
        now = time.time()
        if not force and now - getattr(self, "_last_dl_paint", 0.0) < 0.12:
            return
        self._last_dl_paint = now
        self.lbl_dl.configure(text="进行中 %d · 完成 %d · 共 %d"
                              % (self._job_run, self._job_done, len(self._jobs)))
        if self._job_run:
            total = 0.0
            for j in self._jobs.values():
                if j.get("state") == "run":
                    total += float(j.get("pct") or 0)
            avg = total / self._job_run
            self._dl_active_seen = True
            self.pbar.configure(value=avg)
            self.lbl_pct.configure(text="%.0f%%" % avg)
        elif self._dl_active_seen:
            # 全部下载任务刚结束：把全局进度补满，不能停在上一次节流采样的百分比。
            # 暂停中的任务不算结束；采集命令还在跑时回退到采集进度，不提前显示 100%。
            paused = any(j.get("state") == "pause" for j in self._jobs.values())
            if not paused:
                self._dl_active_seen = False
                if getattr(self.engine, "_running", False):
                    pct = float(getattr(self, "_prog_pct", 100.0) or 0.0)
                else:
                    pct = 100.0
                self.pbar.configure(value=pct)
                self.lbl_pct.configure(text="%.0f%%" % pct)

    def _on_dl_dbl(self, event) -> None:
        iid = self.dl_tree.identify_row(event.y)
        if not iid:
            return
        j = self._jobs.get(iid) or {}
        row = db.get_feed(iid) or {}
        d = row.get("directory") or ""
        if d and os.path.isdir(d.replace("/", os.sep)):
            self.engine.call("open_dir", path=d.replace("/", os.sep))
        else:
            messagebox.showinfo("任务", "%s\n状态：%s\n进度：%d/%d · %.0f%%\n已下载 %s" % (
                row.get("title") or iid, j.get("state") or "-",
                j.get("done", 0), j.get("total", 0), float(j.get("pct") or 0),
                human_size(j.get("bytes") or 0)), parent=self)

    def _dl_action(self, what: str) -> None:
        ids = list(self.dl_tree.selection())
        if not ids:
            self.log_view.log("先在下载列表里选中任务", "warn")
            return
        for cid in ids:
            p = self._jobs.get(cid) or {}
            jid = p.get("jid") or 0
            if what == "pause":
                self.engine.call("pause_job", jid=jid, pause=True)
            elif what == "resume":
                self.engine.call("pause_job", jid=jid, pause=False)
            else:
                self.engine.call("cancel_job", jid=jid)

    # ------------------------------------------------------------ 作品渲染

    def _on_tree_dbl(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        a = self._author_of(iid) or {}
        dlg = FeedsDialog(self, self.engine, iid, a.get("name") or iid)
        self.wait_window(dlg)
        if dlg.queued:
            self.engine.call("download_pending")
        self._refresh_authors()

    def _on_aw_dbl(self, event) -> None:
        iid = self.aw_tree.identify_row(event.y)
        if not iid:
            return
        row = db.get_feed(iid)
        if not row:
            return
        d = row.get("directory") or ""
        if d and os.path.isdir(d.replace("/", os.sep)):
            self.engine.call("open_dir", path=d.replace("/", os.sep))
        else:
            self.log_view.log("该作品还没有下载到本地", "warn")

    def _reload_recent(self) -> None:
        self._load_recent()

    def _aw_open_sel(self) -> None:
        sel = self.aw_tree.selection()
        if not sel:
            self.log_view.log("先在列表里选中一篇作品", "warn")
            return
        row = db.get_feed(sel[0]) or {}
        d = row.get("directory") or ""
        if d and os.path.isdir(d.replace("/", os.sep)):
            self.engine.call("open_dir", path=d.replace("/", os.sep))
        else:
            self.log_view.log("该作品还没有下载到本地", "warn")

    def _load_recent(self) -> None:
        self._recent_rows = db.recent_feeds(300)
        self._render_recent()

    def _render_recent(self) -> None:
        if getattr(self, "_recent_fill_job", None) is not None:
            try:
                self.after_cancel(self._recent_fill_job)
            except Exception:
                pass
            self._recent_fill_job = None
        if not hasattr(self, "_cover_ph"):
            self._cover_ph = self.cover_small.placeholder()
        hv = getattr(self, "aw_hover", None)
        if hv is not None:
            try:
                hv.stop()
            except Exception:
                pass
        self.aw_tree.delete(*self.aw_tree.get_children(""))
        q = (self.var_awq.get() or "").strip().lower()
        rows = list(getattr(self, "_recent_rows", []))
        if q:
            rows = [r for r in rows if q in (" ".join(str(x or "") for x in (
                r.get("title"), r.get("text"), r.get("author_name"), r.get("content_id")))).lower()]
        self._recent_cover = {str(r["content_id"]): str(r.get("cover") or "")
                              for r in getattr(self, "_recent_rows", [])}
        self._recent_queue = rows
        self._recent_count = len(rows)
        self.lbl_aw.configure(text="最近 %d 篇%s" % (
            len(getattr(self, "_recent_rows", [])),
            ("  ·  匹配 %d" % len(rows)) if q else ""))
        self._recent_fill_step()

    def _recent_fill_step(self) -> None:
        """分块插入（每拍 80 行），3076 篇也不卡界面。"""
        self._recent_fill_job = None
        q = self._recent_queue
        if not q:
            return
        batch, self._recent_queue = q[:150], q[150:]
        kind_label = {"image": "图文", "video": "视频", "both": "图文+视频"}
        for r in batch:
            cid = r["content_id"]
            t = human_time(r.get("create_at") or 0)
            n, sz = db.feed_file_counts(cid)
            cover = str(r.get("cover") or "")
            img = self.cover_small.get(cover) if cover else None
            if cover and img is None:
                self.cover_small.request(cover)
                img = self._cover_ph
            elif img is None:
                img = self._cover_ph
            if self.aw_tree.exists(cid):
                continue
            self.aw_tree.insert("", "end", iid=cid, image=img,
                                text=one_line(r.get("title") or r.get("text") or cid, 40),
                                values=(t, kind_label.get(r.get("kind"), r.get("kind") or ""),
                                        n, human_size(sz)))
        if self._recent_queue:
            self._recent_fill_job = self.after(1, self._recent_fill_step)

    def _refresh_cover_images(self) -> None:
        for r in getattr(self, "_recent_rows", []):
            cid = r["content_id"]
            if not self.aw_tree.exists(cid):
                continue
            img = self.cover_small.get(str(r.get("cover") or ""))
            if img is None:
                continue
            try:
                self.aw_tree.item(cid, image=img)
            except Exception:
                pass

    # ------------------------------------------------------------ 收藏渲染

    def _on_fav_refresh(self) -> None:
        # 得物没有公开的喜欢/收藏列表接口，能拉的是关注动态与我的作品
        self.engine.call("refresh_fav", source="following", pages=3)
        self.engine.call("refresh_fav", source="mine", pages=3)

    def _load_fav_from_db(self) -> None:
        for src, tv in self.fav_trees.items():
            rows = db.list_fav(src, 300)
            self._fav_rows[src] = rows
            tv.delete(*tv.get_children(""))
            for r in rows:
                cid = r["content_id"]
                sel = cid in self.fav_sel[src]
                tv.insert("", "end", iid=cid,
                          text=one_line(r.get("title") or cid, 26),
                          values=(CHECK_ON if sel else CHECK_OFF,
                                  one_line(r.get("author_name") or "", 8)))
        self._update_fav_label()

    def _update_fav_label(self) -> None:
        self.lbl_fav.configure(text="关注动态 %d · 我的作品 %d · 已选 %d/%d"
                               % (len(self._fav_rows["following"]), len(self._fav_rows["mine"]),
                                  len(self.fav_sel["following"]), len(self.fav_sel["mine"])))

    def _fav_click(self, event, src: str) -> Optional[str]:
        tv = self.fav_trees[src]
        iid = tv.identify_row(event.y)
        col = tv.identify_column(event.x)
        if not iid or col != "#1":
            return None
        if iid in self.fav_sel[src]:
            self.fav_sel[src].discard(iid)
            tv.item(iid, values=(CHECK_OFF,) + tuple(tv.item(iid, "values")[1:]))
        else:
            self.fav_sel[src].add(iid)
            tv.item(iid, values=(CHECK_ON,) + tuple(tv.item(iid, "values")[1:]))
        self._update_fav_label()
        return "break"

    def _fav_select_all(self, on: bool) -> None:
        for src, tv in self.fav_trees.items():
            if on:
                self.fav_sel[src] = set(tv.get_children(""))
            else:
                self.fav_sel[src] = set()
        self._load_fav_from_db()

    def _on_fav_download(self) -> None:
        src = ("following" if self.fav_sel["following"]
               else ("mine" if self.fav_sel["mine"] else "following"))
        if not self.fav_sel[src]:
            self.log_view.log("先勾选要下载的条目", "warn")
            return
        layout = str(config.load_config().get("fav_layout") or "按博主分类")
        self.engine.call("download_fav", source=src, layout=layout)


    # ------------------------------------------------------------ 启动/关闭

    def _on_ui_ready(self) -> None:
        _tr("ui_ready begin")
        self._refresh_authors()
        _tr("ui_ready authors")
        self._refresh_cred()
        _tr("ui_ready cred")
        # 已入库作品 / 关注动态 改为切到该页签时才查库（启动更快）
        self._recent_dirty = True
        self._fav_dirty = True
        self.engine.call("refresh_stats")
        _tr("ui_ready stats")
        self.log_view.log("界面就绪。首次使用请先「导入凭证」，再「获取关注列表」或「+ 添加」。", "ok")

    def _show_search(self, payload: Dict[str, Any]) -> None:
        dlg = getattr(self, "_search_dlg", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.feed(payload.get("items") or [])

    def _on_close(self) -> None:
        try:
            self.engine.shutdown()
        except Exception:
            pass
        try:
            self.avatars.shutdown()
            self.covers.shutdown()
            self.cover_small.shutdown()
            hv = getattr(self, "aw_hover", None)
            if hv is not None:
                hv.destroy()
        except Exception:
            pass
        self.destroy()


def run() -> None:
    win = MainWindow()
    win.mainloop()
