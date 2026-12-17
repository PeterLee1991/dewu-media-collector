# -*- coding: utf-8 -*-
"""对话框：设置、凭证、搜索添加、作品列表。"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional

from .. import config, db, paths
from ..imagefmt import TARGETS
from . import theme
from .widgets import (CoverStore, HoverPreview, ScrollArea, human_count, human_size,
                      human_time, one_line)

CHECK_OFF = "☐"
CHECK_ON = "☑"
QUALITY_ITEMS = [("original", "原图"), ("high", "高清 1080"), ("medium", "中等"), ("small", "小图")]
THEME_ITEMS = [("dark", "深色"), ("light", "浅色"), ("auto", "跟随系统")]


class _Base(tk.Toplevel):
    def __init__(self, master, title: str, size: str = "620x520") -> None:
        super().__init__(master)
        self.title(title)
        self.geometry(size)
        self.minsize(480, 360)
        self.transient(master)
        self.configure(bg=theme.BG)
        self.resizable(True, True)
        self._init_ui()
        self.bind("<Escape>", lambda e: self.destroy())

    def center(self) -> None:
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        x = (self.winfo_screenwidth() - w) // 2
        y = (self.winfo_screenheight() - h) // 3
        self.geometry("+%d+%d" % (x, y))

    def _init_ui(self) -> None:
        """建立线程安全的 UI 队列（tkinter 只能在主线程操作）。"""
        self._uiq: "queue.Queue" = queue.Queue()
        self._pump_ui()

    def ui(self, fn) -> None:
        """从任意线程把一个回调交给主线程执行。"""
        try:
            self._uiq.put(fn)
        except Exception:
            pass

    def _pump_ui(self) -> None:
        try:
            while True:
                fn = self._uiq.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self.after(80, self._pump_ui)
        except Exception:
            pass

    def _text(self, parent, **kw) -> tk.Text:
        """统一风格的 tk.Text（ttk 没有多行文本控件）。"""
        t = tk.Text(parent, font=(theme.MONO, 10), **kw)
        _paint_text(t)
        try:
            theme.on_change(lambda: _paint_text(t))
        except Exception:
            pass
        return t


def _paint_text(txt: tk.Text) -> None:
    try:
        txt.configure(bg=theme.PANEL, fg=theme.FG, insertbackground=theme.FG,
                      selectbackground=theme.SEL_BG, selectforeground=theme.SEL_FG,
                      relief="flat", highlightthickness=1,
                      highlightbackground=theme.BORDER, highlightcolor=theme.ACCENT,
                      padx=8, pady=6)
    except Exception:
        pass


def _prompt_close_builtin_emu(serial: str) -> bool:
    """凭证抓取成功后，按设置询问是否关闭内置模拟器。

    只关闭本软件内置的 `dewu` AVD（校验 serial 和 AVD 名），
    MuMu、雷电等第三方模拟器不会被误关；停止时不 kill adb server。
    返回是否实际执行了关闭。
    """
    try:
        if not serial:
            return False
        cfg = config.load_config()
        if not cfg.get("prompt_close_emu", True):
            return False
        from .. import emu
        if serial != emu.serial() or not emu.is_running():
            return False
        if not emu.owned_serial(serial):
            return False
        if not messagebox.askyesno(
                "释放计算机资源",
                "登录态/凭证已抓取成功。\n\n"
                "是否关闭软件内置的安卓模拟器以释放内存和 CPU？\n"
                "只有本软件内置模拟器会被关闭，MuMu、雷电等第三方模拟器不受影响。"):
            return False
        return bool(emu.stop(on_log=lambda m: None, kill_server=False))
    except Exception:
        return False



class SettingsDialog(_Base):
    def __init__(self, master, engine) -> None:
        super().__init__(master, "设置", "720x640")
        self.engine = engine
        self.cfg = config.load_config()
        self.vars: Dict[str, Any] = {}
        self._build()
        self.center()

    def _row(self, parent, row: int, label: str, widget) -> None:
        ttk.Label(parent, text=label, style="Muted.TLabel").grid(row=row, column=0,
                                                                 sticky="w", padx=(0, 10), pady=5)
        widget.grid(row=row, column=1, sticky="ew", pady=5)
        parent.columnconfigure(1, weight=1)

    def _build(self) -> None:
        head = ttk.Frame(self, style="TFrame")
        head.pack(fill="x", padx=14, pady=(12, 4))
        ttk.Label(head, text="设置", style="H1.TLabel").pack(side="left")

        area = ScrollArea(self)
        area.pack(fill="both", expand=True, padx=10, pady=6)
        body = area.inner
        c = self.cfg

        r = 0
        th = ttk.Combobox(body, values=[n for _k, n in THEME_ITEMS], state="readonly")
        th.set(self._label_of(THEME_ITEMS, str(c.get("theme") or "dark")))
        th.bind("<<ComboboxSelected>>", lambda e: self.vars.__setitem__(
            "theme", self._key_of(THEME_ITEMS, th.get())))
        self.vars["theme"] = str(c.get("theme") or "dark")
        self._row(body, r, "界面主题", th); r += 1
        self._row(body, r, "存储目录", self._path_widget(body, "save_root")); r += 1

        q = ttk.Combobox(body, values=[n for _k, n in QUALITY_ITEMS], state="readonly")
        q.set(self._label_of(QUALITY_ITEMS, c.get("quality") or "high"))
        q.bind("<<ComboboxSelected>>", lambda e: self.vars.__setitem__(
            "quality", self._key_of(QUALITY_ITEMS, q.get())))
        self.vars["quality"] = c.get("quality") or "high"
        self._row(body, r, "图片质量", q); r += 1

        f = ttk.Combobox(body, values=[n for _k, n in TARGETS], state="readonly")
        f.set(self._label_of(TARGETS, c.get("save_format") or "original"))
        f.bind("<<ComboboxSelected>>", lambda e: self.vars.__setitem__(
            "save_format", self._key_of(TARGETS, f.get())))
        self.vars["save_format"] = c.get("save_format") or "original"
        self._row(body, r, "保存格式", f); r += 1

        self.vars["download_images"], w1 = self._check(body, "下载图片", c.get("download_images", True))
        self._row(body, r, "内容", w1); r += 1
        self.vars["download_video"], w2 = self._check(body, "下载视频", c.get("download_video", True))
        self._row(body, r, "内容", w2); r += 1

        self.vars["save_text"], w_txt = self._check(body, "保存作品文案（写入 文案.txt）",
                                                   c.get("save_text", True))
        self._row(body, r, "文案", w_txt); r += 1
        self.vars["title_filename"], w_title = self._check(
            body, "图片/视频按作品标题命名（标题_01.jpg）", c.get("title_filename", False))
        self._row(body, r, "文件名", w_title); r += 1

        self.vars["workers"], w3 = self._spin(body, c.get("workers") or 6, 1, 16)
        self._row(body, r, "并发线程", w3); r += 1
        self.vars["delay"], w4 = self._spin(body, c.get("delay") or 0.6, 0.0, 10.0, 0.1, "%.1f")
        self._row(body, r, "请求间隔(秒)", w4); r += 1
        self.vars["page_size"], w5 = self._spin(body, c.get("page_size") or 20, 10, 50)
        self._row(body, r, "每页条数", w5); r += 1
        self.vars["monitor_interval"], w6 = self._spin(body, int(c.get("monitor_interval") or 1800) // 60, 5, 360)
        self._row(body, r, "监控间隔(分)", w6); r += 1

        self.vars["auto_download"], w7 = self._check(body, "采集后自动下载", c.get("auto_download", True))
        self._row(body, r, "自动", w7); r += 1

        self.vars["prompt_close_emu"], w8 = self._check(
            body, "凭证抓取成功后询问是否关闭内置模拟器（不影响 MuMu/雷电）",
            c.get("prompt_close_emu", True))
        self._row(body, r, "模拟器", w8); r += 1

        fl = ttk.Combobox(body, values=[n for n, _t in paths.FAV_LAYOUTS], state="readonly")
        fl.set(str(c.get("fav_layout") or paths.FAV_LAYOUTS[0][0]))
        self.vars["fav_layout"] = tk.StringVar(value=fl.get())
        fl.bind("<<ComboboxSelected>>", lambda e: self.vars["fav_layout"].set(fl.get()))
        self._row(body, r, "下载分类方式", fl); r += 1

        tpl = ttk.Entry(body)
        tpl.insert(0, str(c.get("naming") or paths.DEFAULT_TEMPLATE))
        self.vars["naming"] = tpl
        self._row(body, r, "命名模板", tpl); r += 1

        prev = ttk.Label(body, text="", style="Muted.TLabel")
        self._row(body, r, "示例", prev); r += 1

        self.lbl_txt_prev = ttk.Label(body, text="", style="Muted.TLabel")
        self._row(body, r, "文案文件", self.lbl_txt_prev); r += 1

        def update_prev(*_a) -> None:
            try:
                t = tpl.get() or paths.DEFAULT_TEMPLATE
                root = str(self.vars["save_root"].get() or "")
                use_title = bool(self.vars["title_filename"].get())
                prev.configure(text=paths.preview(root, t, title_filename=use_title))
                d = paths.build_dir(root, t, "示例博主", "10000001",
                                    "12345678", 0, "示例标题")
                flat = (os.path.normcase(os.path.abspath(d))
                        == os.path.normcase(os.path.abspath(root)))
                if self.vars["save_text"].get():
                    cname = "文案_12345678.txt" if flat else "文案.txt"
                    self.lbl_txt_prev.configure(text="%s/%s" % (d, cname))
                else:
                    self.lbl_txt_prev.configure(text="未开启，不写文案文件")
            except Exception as e:
                prev.configure(text="模板有误：%s" % e)
        tpl.bind("<KeyRelease>", update_prev)
        w_txt.configure(command=lambda: update_prev())
        w_title.configure(command=lambda: update_prev())
        update_prev()

        tips = ttk.Label(body, style="Muted.TLabel", justify="left",
                         text="模板变量：{nickname} 博主昵称  {user_id} 得物号  {YYYY} {MM} {DD}  "
                              "{content_id} 作品 id  {idx} 序号  {ext} 扩展名  {title} 作品标题\n"
                              "例：{nickname}/{title}_{content_id}/{idx}.{ext}")
        tips.grid(row=r, column=0, columnspan=2, sticky="w", pady=(10, 4))

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(4, 12))
        ttk.Button(foot, text="保存", style="Accent.TButton", command=self._save).pack(side="right")
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(foot, text="打开数据目录",
                   command=lambda: os.startfile(str(config.DATA_DIR))).pack(side="left")

    @staticmethod
    def _label_of(items, key: str) -> str:
        for k, n in items:
            if k == key:
                return n
        return items[0][1]

    @staticmethod
    def _key_of(items, label: str) -> str:
        for k, n in items:
            if n == label:
                return k
        return items[0][0]

    def _path_widget(self, parent, key: str):
        w = ttk.Frame(parent, style="TFrame")
        w.columnconfigure(0, weight=1)
        var = tk.StringVar(value=str(self.cfg.get(key) or config.DEFAULT_SAVE_ROOT))
        self.vars[key] = var
        e = ttk.Entry(w, textvariable=var)
        e.grid(row=0, column=0, sticky="ew")

        def pick() -> None:
            d = filedialog.askdirectory(title="选择目录", initialdir=var.get() or None)
            if d:
                var.set(os.path.normpath(d))
        ttk.Button(w, text="浏览…", style="Tiny.TButton", command=pick).grid(row=0, column=1, padx=(6, 0))
        return w

    def _check(self, parent, text: str, value: bool):
        var = tk.BooleanVar(value=bool(value))
        cb = ttk.Checkbutton(parent, text=text, variable=var)
        return var, cb

    def _spin(self, parent, value, lo, hi, step=1, fmt=""):
        var = tk.StringVar(value=(fmt % float(value)) if fmt else str(int(value)))
        sp = ttk.Spinbox(parent, from_=lo, to=hi, increment=step, textvariable=var, width=10)
        return var, sp

    def _save(self) -> None:
        cfg = config.load_config()
        for k, v in self.vars.items():
            if k == "naming":
                cfg[k] = paths.normalize_template(v.get().strip())
            elif isinstance(v, tk.StringVar):
                raw = v.get().strip()
                try:
                    cfg[k] = float(raw) if k in ("delay",) else int(float(raw))
                except ValueError:
                    cfg[k] = raw
            elif isinstance(v, tk.BooleanVar):
                cfg[k] = bool(v.get())
            else:
                cfg[k] = v
        cfg["monitor_interval"] = max(5, int(cfg.get("monitor_interval") or 30)) * 60
        try:
            config.save_config(cfg)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))
            return
        self.engine.reload_config()
        self.destroy()



class CredDialog(_Base):
    def __init__(self, master, engine) -> None:
        super().__init__(master, "导入凭证", "760x600")
        self.engine = engine
        self._build()
        self._fit()

    def _fit(self) -> None:
        """按内容所需高度定窗口尺寸（兼容 DPI 缩放），避免底部按钮被裁掉。"""
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = max(680, min(900, sw - 80))
        need = self.winfo_reqheight()
        h = min(max(560, need + 24), max(420, sh - 100))
        self.minsize(520, min(420, h))
        self.geometry("%dx%d" % (w, h))
        self.update_idletasks()
        self.center()

    def _build(self) -> None:
        head = ttk.Frame(self, style="TFrame")
        head.pack(fill="x", padx=14, pady=(12, 4))
        ttk.Label(head, text="导入凭证", style="H1.TLabel").pack(side="left")

        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="最可靠：点「② 从手机/模拟器抓取」——有已连接设备就直接抓；没有会自动启动软件内置模拟器，\n"
                       "装好并打开得物，在模拟器窗口里登录后再点一次即可把真实 H5 请求头整份抄下来。\n"
                       "抓完会立刻打一次作品接口自检，日志出现「接口自检：通过」就能直接采作品。\n"
                       "「① 浏览器登录」是网页版登录，字段可能不全，作为备选。"
                  ).pack(fill="x", padx=14)

        auto = ttk.Frame(self, style="TFrame")
        auto.pack(fill="x", padx=14, pady=(8, 0))
        ttk.Button(auto, text="① 浏览器登录自动获取",
                   command=self._login_browser).pack(side="left")
        ttk.Button(auto, text="② 从手机/模拟器抓取（推荐）", style="Accent.TButton",
                   command=self._grab_device).pack(side="left", padx=8)
        self.lbl_status = ttk.Label(auto, text="", style="Muted.TLabel")
        self.lbl_status.pack(side="left", padx=10)

        wrap = ttk.Frame(self, style="TFrame")
        wrap.pack(fill="both", expand=True, padx=14, pady=8)
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        # height 给个小值，否则 Text 默认 24 行会把底部按钮挤出窗口；长行自动折行避免横向被裁
        self.txt = self._text(wrap, wrap="char", height=8, width=40)
        self.txt.grid(row=0, column=0, sticky="nsew")
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=vs.set)
        vs.grid(row=0, column=1, sticky="ns")

        cur = self.engine._cred or self.engine._load_cred()
        if cur is not None:
            try:
                self.txt.insert("1.0", json.dumps({"headers": cur.headers},
                                                  ensure_ascii=False, indent=2))
            except Exception:
                pass

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Button(foot, text="保存并自检", style="Accent.TButton",
                   command=self._save).pack(side="right")
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(foot, text="从文件导入…", command=self._load_file).pack(side="left")
        ttk.Button(foot, text="清空", command=lambda: self.txt.delete("1.0", "end")).pack(side="left", padx=6)

    # ---- 自动获取登录态 ----

    def _status(self, msg: str) -> None:
        try:
            self.lbl_status.config(text=(msg or "")[:90])
        except Exception:
            pass

    def _login_browser(self) -> None:
        if not messagebox.askokcancel(
                "浏览器登录",
                "会打开一个浏览器窗口，用手机号+验证码登录得物创作者平台。\n"
                "登录完成后自动读取登录态填入下方，不用手动复制。\n\n继续吗？"):
            return
        self._status("正在打开浏览器…")

        def work() -> None:
            try:
                from .. import browser_login
                h, log = browser_login.login_and_grab(
                    on_status=lambda m: self.ui(lambda: self._status(m)))
            except Exception as e:
                h, log = None, "登录过程出错：%s" % e
            self.ui(lambda: self._fill_headers(h, log))

        threading.Thread(target=work, daemon=True).start()

    def _grab_device(self) -> None:
        from .. import device
        if not device.adb_ok():
            messagebox.showerror("没有 adb", "程序目录下应有 vendor\\adb\\adb.exe")
            return
        devs = [d for d in device.devices() if d.get("state") == "device"]
        if devs:
            self._grab_serial(devs[0]["serial"])
            return
        # 没有已连接的设备：自动使用软件内置模拟器
        from .. import emu
        if not emu.ready():
            if not messagebox.askyesno(
                    "使用内置模拟器",
                    "没有检测到已连接的手机/模拟器。\n\n"
                    "可以自动下载并安装软件内置的安卓模拟器（约 1.9 GB），"
                    "装好后自动启动并打开得物，再抓取登录凭证。\n\n"
                    "现在开始吗？\n（也可以直接插一台开了 USB 调试的手机）"):
                return
        self._status("正在准备内置模拟器…")
        threading.Thread(target=self._prepare_emu_and_grab, daemon=True).start()

    def _grab_serial(self, serial: str) -> None:
        self._status("正在从 %s 抓取…" % serial)

        def work() -> None:
            try:
                from .. import device
                h, log = device.grab_credential(serial, timeout=60.0)
            except Exception as e:
                h, log = None, "抓取出错：%s" % e
            self.ui(lambda: self._fill_headers(h, log, serial))

        threading.Thread(target=work, daemon=True).start()

    def _prepare_emu_and_grab(self) -> None:
        """没有外接设备时：启动内置模拟器 → 装/开得物 → 抓凭证。"""
        from .. import device, emu

        def status(msg: str) -> None:
            self.ui(lambda: self._status(str(msg)))

        def warn(title: str, msg: str) -> None:
            self.ui(lambda: messagebox.showwarning(title, msg))

        try:
            if not emu.ready():
                status("下载安装内置模拟器（约 1.9 GB，请稍候）…")

                def prog(done, total, label=""):
                    pct = int(done * 100 / total) if total else 0
                    status("正在下载 %s %d%%（%.0f / %.0f MB）"
                           % (label or "内置模拟器", pct,
                              done / 1048576.0, (total or 0) / 1048576.0))

                if not emu.install(on_log=status, on_progress=prog):
                    warn("内置模拟器安装失败",
                         "可在主界面「工具 ▾」→「内置模拟器」查看日志后重试。")
                    self.ui(lambda: self._status("内置模拟器安装失败"))
                    return
            if not emu.is_running():
                status("启动内置模拟器（首次约 30~60 秒）…")
                ok, _logs = emu.start(on_log=status)
                if not ok:
                    warn("内置模拟器启动失败",
                         "常见原因：硬件加速不可用，或虚拟机未开嵌套虚拟化。\n"
                         "可在主界面「工具 ▾」→「内置模拟器」里点「修复加速」或查看运行日志。")
                    self.ui(lambda: self._status("内置模拟器启动失败"))
                    return
            # 若模拟器是上一次启动但还没开机完成，这里补等一次开机
            emu.wait_boot(on_log=status, timeout=120)
            serial = emu.serial()
            info = None
            for _ in range(40):
                for d in device.devices():
                    if d.get("serial") == serial and d.get("state") == "device":
                        info = d
                        break
                if info is not None:
                    break
                status("等待内置模拟器上线…")
                time.sleep(1.5)
            if info is None:
                warn("模拟器没有上线",
                     "内置模拟器已启动，但 adb 还没识别到 %s。\n"
                     "可以稍等片刻再点一次「② 从手机/模拟器抓取」。" % serial)
                self.ui(lambda: self._status("内置模拟器还没上线"))
                return
            if not info.get("pkg"):
                status("模拟器里还没装得物，准备安装…")
                apks = device.find_apks()
                if not apks:
                    status("本地没有得物安装包，自动下载（约 132 MB）…")

                    def aprog(done, total, spd):
                        pct = int(done * 100 / total) if total else 0
                        status("下载得物 %d%%（%.0f MB / %s）"
                               % (pct, done / 1048576.0,
                                  ("%.0f MB" % (total / 1048576.0)) if total else "?"))

                    ok, msg = device.download_apk(on_log=status, on_progress=aprog)
                    if not ok:
                        warn("下载得物安装包失败", msg)
                        self.ui(lambda: self._status("得物安装包下载失败"))
                        return
                    apks = device.find_apks()
                if not apks:
                    warn("找不到得物安装包",
                         "请把 apk 放到 %s 后重试。" % device.apk_dir())
                    self.ui(lambda: self._status("找不到得物安装包"))
                    return
                status("正在安装得物（约 1 分钟）…")
                ok, msg = device.install_dewu(serial, apks)
                if not ok:
                    warn("安装得物失败", msg)
                    self.ui(lambda: self._status("安装得物失败"))
                    return
            try:
                device.launch_app(serial)
            except Exception:
                pass
            status("正在读取登录态（未登录时请在模拟器窗口登录后再点一次）…")
            time.sleep(3.0)
            h, log = device.grab_credential(serial, timeout=60.0)
            if not h and "请先在得物 App 里完成登录" in (log or ""):
                self.ui(lambda: messagebox.showinfo(
                    "请先在模拟器里登录得物",
                    "内置模拟器已启动并打开得物。\n\n"
                    "请在弹出的模拟器窗口里完成得物登录，\n"
                    "登录完成后回到这里，再点一次「② 从手机/模拟器抓取」，\n"
                    "程序会直接读取登录态并自动填入下方（不会打开网页）。"))
                self.ui(lambda: self._status("等待在模拟器里登录得物…"))
                return
            self.ui(lambda: self._fill_headers(h, log, serial))
        except Exception as e:
            self.ui(lambda e=e: messagebox.showerror("内置模拟器抓取失败", str(e)))
            self.ui(lambda: self._status("内置模拟器抓取失败"))

    def _fill_headers(self, h: Optional[Dict[str, str]], log: str,
                      serial: str = "") -> None:
        if not h:
            self._status("没拿到登录态")
            if "请先在得物 App 里完成登录" in (log or ""):
                messagebox.showinfo(
                    "请先登录得物",
                    "读取到得物 App 目前还没有登录。\n\n"
                    "如果用的是内置模拟器：在弹出的模拟器窗口里打开得物并完成登录，\n"
                    "登录完成后再点一次「② 从手机/模拟器抓取」，程序会自动读取并验证凭证。")
                return
            messagebox.showwarning(
                "没抓到凭证",
                (log or "未知原因")[-700:] +
                "\n\n如果用的是内置模拟器：请在弹出的模拟器窗口里打开得物并登录，"
                "登录完成后再点一次「② 从手机/模拟器抓取」。")
            return
        self._status("已获取登录态")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", json.dumps({"method": "HEADERS", "headers": h},
                                          ensure_ascii=False, indent=2))
        self.txt.see("1.0")
        try:
            msg = self.engine.set_credential(
                json.dumps({"method": "HEADERS", "headers": h}, ensure_ascii=False))
        except Exception as e:
            msg = str(e)
        messagebox.showinfo("已获取并导入", msg)
        if "解析失败" not in str(msg):
            if _prompt_close_builtin_emu(serial):
                self._status("已关闭内置模拟器")

    def _load_file(self) -> None:
        p = filedialog.askopenfilename(title="选择凭证文件",
                                       filetypes=[("JSON", "*.json"), ("全部", "*.*")])
        if not p:
            return
        try:
            txt = open(p, "r", encoding="utf-8", errors="replace").read()
        except OSError as e:
            messagebox.showerror("读取失败", str(e))
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", txt)

    def _save(self) -> None:
        text = self.txt.get("1.0", "end").strip()
        if not text:
            messagebox.showwarning("提示", "内容为空")
            return
        msg = self.engine.set_credential(text)
        if "解析失败" in msg:
            messagebox.showerror("导入失败", msg)
            return
        messagebox.showinfo("结果", msg)
        self.destroy()



class SearchDialog(_Base):
    """搜索博主，勾选加入。"""

    def __init__(self, master, engine) -> None:
        super().__init__(master, "添加博主", "720x560")
        self.engine = engine
        self.picked: List[Dict[str, Any]] = []
        self._items: List[Dict[str, Any]] = []
        self._sel: set = set()
        self._build()
        self.center()

    def _build(self) -> None:
        top = ttk.Frame(self, style="TFrame")
        top.pack(fill="x", padx=14, pady=(12, 6))
        top.columnconfigure(0, weight=1)
        self.var_kw = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.var_kw)
        e.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        e.bind("<Return>", lambda ev: self._search())
        ttk.Button(top, text="搜索", style="Accent.TButton",
                   command=self._search).grid(row=0, column=1)
        e.focus_set()

        top2 = ttk.Frame(self, style="TFrame")
        top2.pack(fill="x", padx=14, pady=(0, 6))
        top2.columnconfigure(0, weight=1)
        self.var_uid = tk.StringVar()
        ttk.Entry(top2, textvariable=self.var_uid).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Button(top2, text="按 id 直接添加", style="Tiny.TButton",
                   command=self._add_by_id).grid(row=0, column=1)
        ttk.Label(top2, text="也可以直接输得物号 / userId", style="Muted.TLabel").grid(
            row=1, column=0, sticky="w")

        wrap = ttk.Frame(self, style="TFrame")
        wrap.pack(fill="both", expand=True, padx=14, pady=6)
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(wrap, columns=("sel", "uid", "fans", "n", "sign"),
                                 show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="昵称")
        self.tree.heading("sel", text="")
        self.tree.heading("uid", text="得物号")
        self.tree.heading("fans", text="粉丝")
        self.tree.heading("n", text="作品")
        self.tree.heading("sign", text="简介")
        self.tree.column("#0", width=170, stretch=True)
        self.tree.column("sel", width=28, anchor="center", stretch=False)
        self.tree.column("uid", width=110, anchor="center", stretch=False)
        self.tree.column("fans", width=72, anchor="e", stretch=False)
        self.tree.column("n", width=60, anchor="e", stretch=False)
        self.tree.column("sign", width=200, anchor="w", stretch=True)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Button-1>", self._click, add="+")
        self.tree.bind("<Double-1>", lambda e: self._click(e))

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Button(foot, text="加入选中", style="Accent.TButton",
                   command=self._ok).pack(side="right")
        ttk.Button(foot, text="关闭", command=self.destroy).pack(side="right", padx=6)
        self.lbl = ttk.Label(foot, text="输入关键词后回车", style="Muted.TLabel")
        self.lbl.pack(side="left")

    def _search(self) -> None:
        kw = (self.var_kw.get() or "").strip()
        if not kw:
            return
        self.lbl.configure(text="搜索中…")
        self.engine.call("search", keyword=kw)

    def feed(self, items: List[Dict[str, Any]]) -> None:
        self._items = items or []
        self._sel = set()
        self.tree.delete(*self.tree.get_children(""))
        for it in self._items:
            self.tree.insert("", "end", iid=it["user_id"],
                             text=one_line(it.get("name") or it["user_id"], 20),
                             values=(CHECK_OFF, it.get("user_id"),
                                     human_count(it.get("fans") or 0),
                                     human_count(it.get("contents") or 0),
                                     one_line(it.get("sign") or "", 26)))
        self.lbl.configure(text="搜到 %d 位，点方框勾选" % len(self._items))

    def _click(self, event):
        iid = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not iid or col != "#1":
            return None
        if iid in self._sel:
            self._sel.discard(iid)
            vals = (CHECK_OFF,) + tuple(self.tree.item(iid, "values")[1:])
        else:
            self._sel.add(iid)
            vals = (CHECK_ON,) + tuple(self.tree.item(iid, "values")[1:])
        self.tree.item(iid, values=vals)
        self.lbl.configure(text="已选 %d 位" % len(self._sel))
        return "break"

    def _add_by_id(self) -> None:
        uid = (self.var_uid.get() or "").strip()
        if not uid:
            return
        self.engine.call("add_author", user_id=uid, source="manual")
        self.lbl.configure(text="已提交添加 %s" % uid)

    def _ok(self) -> None:
        self.picked = [it for it in self._items if it["user_id"] in self._sel]
        if not self.picked:
            messagebox.showinfo("提示", "还没有勾选博主")
            return
        self.destroy()



class FeedsDialog(_Base):
    """某个博主的作品列表：勾选 → 加入下载队列。"""

    KINDS = {("image", "both"): "图文", ("video", "both"): "视频", ("both",): "图文+视频"}

    def __init__(self, master, engine, user_id: str, name: str = "") -> None:
        super().__init__(master, "作品列表 · %s" % (name or user_id), "900x640")
        self.engine = engine
        self.user_id = str(user_id)
        self.name = name or str(user_id)
        self.queued = False
        self._rows: List[Dict[str, Any]] = []
        self._sel: set = set()
        self._fill_job = None
        self._fill_q: List[Dict[str, Any]] = []
        self._fill_n = 0
        self._fill_total = 0
        self._filter_job = None
        self.covers = CoverStore(46, 26, 400)
        self._cover_ph = None
        self._cover_map: Dict[str, str] = {}
        self._shown_img: Dict[str, Any] = {}
        self._cover_job = None
        self._poll_job = None
        self._collect_evt = None
        self._page_job = None
        self._page_evt = None
        self._page_box = None
        self._loading_page = False
        self._next_last = 0
        self._page_no = 0
        self._total = 0
        self._no_more = False
        self._first_merge_done = False
        self._all_mode = False
        self._build()
        self._tick_covers()
        self.center()
        self._load()
        self.after(150, self._load_next_page)

    def _build(self) -> None:
        top = ttk.Frame(self, style="TFrame")
        top.pack(fill="x", padx=14, pady=(12, 6))
        ttk.Label(top, text="作品列表", style="H1.TLabel").pack(side="left")
        self.lbl = ttk.Label(top, text="", style="Muted.TLabel")
        self.lbl.pack(side="right")

        bar = ttk.Frame(self, style="TFrame")
        bar.pack(fill="x", padx=14, pady=(0, 6))
        ttk.Button(bar, text="采集选中", style="Accent.TButton",
                   command=self._collect).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="下载选中", command=self._download).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="全选",
                   command=lambda: self._all(True)).pack(side="left")
        ttk.Button(bar, text="取消全选",
                   command=lambda: self._all(False)).pack(side="left", padx=6)
        ttk.Button(bar, text="刷新列表",
                   command=lambda: (self.engine.call("refresh_stats"), self._load())
                   ).pack(side="right")
        self.var_q = tk.StringVar()
        self.var_undone = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="只看未下载", variable=self.var_undone,
                        command=self._render).pack(side="right", padx=(0, 8))
        qent = ttk.Entry(bar, textvariable=self.var_q, width=16)
        qent.pack(side="right", padx=(0, 10))
        qent.bind("<KeyRelease>", lambda e: self._queue_filter())
        ttk.Label(bar, text="搜索", style="Muted.TLabel").pack(side="right", padx=(0, 4))

        wrap = ttk.Frame(self, style="TFrame")
        wrap.pack(fill="both", expand=True, padx=14)
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(wrap, columns=("sel", "time", "kind", "n", "stat"),
                                 show="tree headings", selectmode="browse",
                                 style="Feed.Treeview")
        self.tree.heading("#0", text="标题")
        self.tree.heading("sel", text="")
        self.tree.heading("time", text="发布时间")
        self.tree.heading("kind", text="类型")
        self.tree.heading("n", text="媒体")
        self.tree.heading("stat", text="状态")
        self.tree.column("#0", width=380, stretch=True)
        self.tree.column("sel", width=40, anchor="center", stretch=False)
        self.tree.column("time", width=145, anchor="center", stretch=False)
        self.tree.column("kind", width=80, anchor="center", stretch=False)
        self.tree.column("n", width=56, anchor="center", stretch=False)
        self.tree.column("stat", width=80, anchor="center", stretch=False)
        self.tree.heading("sel", text=CHECK_OFF)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.vs = vs
        self.tree.configure(yscrollcommand=self._on_yscroll)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Button-1>", self._click, add="+")
        self.tree.bind("<Double-1>", lambda e: self._open_one(e))
        self.tree.bind("<Configure>", self._fit_title_col, add="+")
        self.hover = HoverPreview(self.tree, self._cover_of, zone=54,
                                  size=(300, 400), max_cache=24)

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(6, 12))
        ttk.Button(foot, text="关闭", command=self.destroy).pack(side="right")

    def _queue_filter(self) -> None:
        if self._filter_job is not None:
            try:
                self.after_cancel(self._filter_job)
            except Exception:
                pass
        self._filter_job = self.after(180, self._render)

    def _load(self) -> None:
        self._rows = db.list_feeds(self.user_id)
        self._render()

    def _fit_title_col(self, event=None) -> None:
        """窗口变宽/变窄时让标题列自动吃掉剩余宽度，其他列保持固定。"""
        try:
            total = int(self.tree.winfo_width())
        except Exception:
            return
        if total <= 0:
            return
        other = 40 + 145 + 80 + 56 + 80 + 4
        w = max(220, total - other)
        try:
            cur = int(self.tree.column("#0", "width") or 0)
            if abs(cur - w) > 2:
                self.tree.column("#0", width=w, minwidth=160, stretch=True)
        except Exception:
            pass

    def _on_yscroll(self, first, last) -> None:
        try:
            self.vs.set(first, last)
        except Exception:
            pass
        try:
            if float(last) >= 0.985:
                self._load_next_page()
        except Exception:
            pass

    def _load_next_page(self) -> None:
        if self._loading_page or self._no_more:
            return
        if self._total and len(self._rows) >= self._total:
            self._no_more = True
            return
        self._loading_page = True
        box: Dict[str, Any] = {}
        self._page_box = box
        evt = threading.Event()
        self._page_evt = evt
        self.lbl.configure(text="正在加载作品…" if not self._rows else "正在加载更多作品…")
        try:
            self.engine.call("load_page", user_id=self.user_id,
                             last_id=self._next_last, page_size=0,
                             box=box, _done=evt.set)
        except Exception as e:
            self._loading_page = False
            self.lbl.configure(text="加载失败：%s" % e)
            return
        self._page_job = self.after(200, self._poll_page)

    def _poll_page(self) -> None:
        self._page_job = None
        if not self.winfo_exists():
            return
        evt = self._page_evt
        if evt is None or not evt.is_set():
            self._page_job = self.after(200, self._poll_page)
            return
        box = self._page_box or {}
        self._page_evt = None
        self._page_box = None
        self._loading_page = False
        if not box.get("ok"):
            self.lbl.configure(text="加载失败：%s（滚动到底部重试）" % (box.get("error") or "未知错误"))
            return
        self._page_no += 1
        try:
            self._total = int(box.get("total") or 0) or self._total
            nid = int(box.get("last_id") or 0)
        except Exception:
            nid = 0
        self._next_last = nid if box.get("has_more") else 0
        if not box.get("has_more"):
            self._no_more = True
        self._merge_new_rows()
        if self._total and len(self._rows) >= self._total:
            self._no_more = True
        if not self._no_more:
            self._page_job = self.after(120, self._auto_fill)

    def _auto_fill(self) -> None:
        self._page_job = None
        if not self.winfo_exists() or self._no_more or self._loading_page:
            return
        try:
            self.tree.update_idletasks()
            _, last = self.tree.yview()
        except Exception:
            return
        if float(last) >= 0.995:
            self._load_next_page()

    def _merge_new_rows(self) -> None:
        rows = db.list_feeds(self.user_id)
        self._rows = rows
        self._cover_map = {str(r["content_id"]): str(r.get("cover") or "")
                           for r in rows}
        visible = self._visible_rows()
        self._fill_total = len(visible)
        if not self.tree.get_children("") or not self._first_merge_done:
            self._first_merge_done = True
            self._render()
            return
        if (self.var_q.get() or "").strip() or self.var_undone.get():
            self._render()
            return
        if self._all_mode:
            self._sel.update(str(r["content_id"]) for r in visible)
        kinds = {"image": "图文", "video": "视频", "both": "图文+视频"}
        stats = {"done": "已下载", "pending": "待下载", "partial": "部分",
                 "empty": "无媒体"}
        existing = set(self.tree.get_children(""))
        for r in visible:
            cid = str(r["content_id"])
            if cid in existing:
                continue
            cover = self._cover_map.get(cid, "")
            img = self.covers.get(cover) if cover else None
            if img is None:
                img = self._cover_ph
            kw = {"image": img} if img is not None else {}
            self.tree.insert("", "end", iid=cid,
                             text=one_line(r.get("title") or r.get("text") or cid, 34),
                             values=(CHECK_ON if cid in self._sel else CHECK_OFF,
                                     human_time(r.get("create_at") or 0),
                                     kinds.get(r.get("kind") or "", r.get("kind") or ""),
                                     r.get("n_media") or 0,
                                     stats.get(r.get("status") or "", r.get("status") or "")),
                             **kw)
            self._shown_img[cid] = img
        self._update_heading()
        self._set_count()

    def _start_fetch(self, mode: str, hint: str) -> None:
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        evt = threading.Event()
        self._collect_evt = evt
        self.lbl.configure(text=hint)
        try:
            self.engine.call("collect", uids=[self.user_id], mode=mode,
                             limit=0, download=False, _done=evt.set)
        except Exception as e:
            self.lbl.configure(text="提交失败：%s" % e)
            return
        self._poll_job = self.after(400, self._poll_feeds)

    def _poll_feeds(self) -> None:
        self._poll_job = None
        if not self.winfo_exists():
            return
        rows = db.list_feeds(self.user_id)
        done = self._collect_evt is not None and self._collect_evt.is_set()
        if done:
            self._load()
            if not rows:
                self.lbl.configure(text="未取到作品：请检查凭证后点「采集选中」")
            elif self._total and len(rows) >= self._total:
                self._no_more = True
            return
        if len(rows) != len(self._rows):
            self._load()
            if rows:
                self.lbl.configure(text="已拿到 %d 篇，仍在继续…" % len(rows))
        self._poll_job = self.after(500, self._poll_feeds)

    def _visible_rows(self) -> List[Dict[str, Any]]:
        q = (self.var_q.get() or "").strip().lower()
        only_new = bool(self.var_undone.get())
        out = []
        for r in self._rows:
            if only_new and r.get("status") == "done":
                continue
            if q and q not in (" ".join(str(x or "") for x in (
                    r.get("title"), r.get("text"), r.get("content_id")))).lower():
                continue
            out.append(r)
        return out

    def _set_count(self, shown: Optional[int] = None) -> None:
        if shown is None:
            shown = self._fill_total or len(self.tree.get_children(""))
        extra = (" · 主页共 %d 篇" % self._total
                 if self._total and self._total > len(self._rows) else "")
        try:
            self.lbl.configure(text="%d / %d 篇 · 已选 %d%s"
                               % (shown, len(self._rows), len(self._sel), extra))
        except Exception:
            pass

    def _update_heading(self) -> None:
        vis = self._visible_rows()
        all_on = bool(vis) and all(str(r["content_id"]) in self._sel for r in vis)
        self._all_mode = all_on
        try:
            self.tree.heading("sel", text=CHECK_ON if all_on else CHECK_OFF)
        except Exception:
            pass

    def _render(self) -> None:
        """分块渲染（每拍 100 行）：3000 篇的作品列表打开也不再卡顿。"""
        self._filter_job = None
        if self._fill_job is not None:
            try:
                self.after_cancel(self._fill_job)
            except Exception:
                pass
            self._fill_job = None
        try:
            self.hover.stop()
        except Exception:
            pass
        rows = self._visible_rows()
        self._cover_map = {str(r["content_id"]): str(r.get("cover") or "")
                           for r in self._rows}
        self._shown_img = {}
        if self._cover_ph is None:
            self._cover_ph = self.covers.placeholder()
        self.tree.delete(*self.tree.get_children(""))
        self._fill_q = rows
        self._fill_n = 0
        self._fill_total = len(rows)
        self._update_heading()
        self._set_count(len(rows))
        self._fill_step()

    def _fill_step(self) -> None:
        self._fill_job = None
        batch, self._fill_q = self._fill_q[:400], self._fill_q[400:]
        kinds = {"image": "图文", "video": "视频", "both": "图文+视频"}
        stats = {"done": "已下载", "pending": "待下载", "partial": "部分",
                 "empty": "无媒体"}
        for r in batch:
            cid = r["content_id"]
            if self.tree.exists(cid):
                continue
            cover = self._cover_map.get(cid, "")
            img = self.covers.get(cover) if cover else None
            if img is None:
                img = self._cover_ph
            kw = {"image": img} if img is not None else {}
            self.tree.insert("", "end", iid=cid,
                             text=one_line(r.get("title") or r.get("text") or cid, 34),
                             values=(CHECK_ON if cid in self._sel else CHECK_OFF,
                                     human_time(r.get("create_at") or 0),
                                     kinds.get(r.get("kind") or "", r.get("kind") or ""),
                                     r.get("n_media") or 0,
                                     stats.get(r.get("status") or "", r.get("status") or "")),
                             **kw)
            self._shown_img[cid] = img
            self._fill_n += 1
        if self._fill_q:
            self._fill_job = self.after(1, self._fill_step)

    # ------------------------------------------------------------ 缩略图

    def _visible_iids(self) -> List[str]:
        out: List[str] = []
        seen = set()
        try:
            height = int(self.tree.winfo_height())
        except Exception:
            height = 0
        for y in range(0, max(0, height), 12):
            try:
                iid = self.tree.identify_row(y)
            except Exception:
                iid = ""
            if iid and iid not in seen:
                seen.add(iid)
                out.append(iid)
        return out

    def _sync_visible_covers(self) -> None:
        for iid in self._visible_iids():
            cover = self._cover_map.get(iid) or ""
            if not cover:
                continue
            img = self.covers.get(cover)
            if img is None:
                self.covers.request(cover)
                continue
            if self._shown_img.get(iid) is img:
                continue
            try:
                self.tree.item(iid, image=img)
                self._shown_img[iid] = img
            except Exception:
                pass

    def _tick_covers(self) -> None:
        self._cover_job = None
        try:
            self.covers.pump(8)
            self._sync_visible_covers()
        except Exception:
            pass
        try:
            self._cover_job = self.after(120, self._tick_covers)
        except Exception:
            self._cover_job = None

    def _cover_of(self, iid: str) -> str:
        return self._cover_map.get(iid, "")

    def _refresh_sel_labels(self) -> None:
        for cid in self.tree.get_children(""):
            cur = self.tree.item(cid, "values")
            want = CHECK_ON if cid in self._sel else CHECK_OFF
            if cur and cur[0] != want:
                self.tree.item(cid, values=(want,) + tuple(cur[1:]))
        self._update_heading()
        self._set_count()

    def _click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        if region == "heading":
            if col == "#1":
                try:
                    x0 = int(self.tree.column("#0", "width") or 0)
                    sw = int(self.tree.column("sel", "width") or 0)
                    if x0 + 2 <= event.x <= x0 + sw - 2:
                        self._all(not self._all_mode)
                        return "break"
                except Exception:
                    pass
            return None
        iid = self.tree.identify_row(event.y)
        if not iid or col != "#1":
            return None
        if iid in self._sel:
            self._sel.discard(iid)
            self._all_mode = False
            vals = (CHECK_OFF,) + tuple(self.tree.item(iid, "values")[1:])
        else:
            self._sel.add(iid)
            vals = (CHECK_ON,) + tuple(self.tree.item(iid, "values")[1:])
        self.tree.item(iid, values=vals)
        self._update_heading()
        self._set_count()
        return "break"

    def _all(self, on: bool) -> None:
        if on:
            # 按当前可见/筛选后的全部作品选择，不依赖分块渲染是否已画完
            self._sel.update(str(r["content_id"]) for r in self._visible_rows())
            self._all_mode = True
        else:
            self._sel = set()
            self._all_mode = False
        self._refresh_sel_labels()

    def destroy(self) -> None:
        try:
            if self._page_job is not None:
                self.after_cancel(self._page_job)
                self._page_job = None
        except Exception:
            pass
        try:
            if self._poll_job is not None:
                self.after_cancel(self._poll_job)
                self._poll_job = None
        except Exception:
            pass
        try:
            if self._cover_job is not None:
                self.after_cancel(self._cover_job)
                self._cover_job = None
        except Exception:
            pass
        try:
            self.hover.destroy()
        except Exception:
            pass
        try:
            self.covers.shutdown()
        except Exception:
            pass
        super().destroy()

    def _collect(self) -> None:
        self._start_fetch("new", "正在采集全部作品，请稍候…")

    def _download(self) -> None:
        ids = list(self._sel)
        if not ids:
            messagebox.showinfo("提示", "先勾选作品")
            return
        for cid in ids:
            db.set_feed_status(cid, "pending")
        self.queued = True
        self.destroy()

    def _open_one(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        row = db.get_feed(iid) or {}
        d = (row.get("directory") or "").replace("/", os.sep)
        if d and os.path.isdir(d):
            try:
                os.startfile(d)
            except Exception:
                pass


class EnvDialog(_Base):
    """运行环境：检测/启动模拟器、装得物、抓凭证。"""

    def __init__(self, master, engine=None) -> None:
        super().__init__(master, "运行环境", "820x620")
        self.engine = engine
        self._busy = False
        self._build()
        self.center()
        self._say("正在检测环境…")
        self.after(120, self._refresh)

    def _build(self) -> None:
        head = ttk.Frame(self, style="TFrame")
        head.pack(fill="x", padx=14, pady=(12, 4))
        ttk.Label(head, text="运行环境", style="H1.TLabel").pack(side="left")
        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="这里管的是「外接设备」：真机、或你自己装的 MuMu / 雷电 / BlueStacks。"
                  ).pack(fill="x", padx=14)
        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="软件自带的内置模拟器在顶栏「模拟器」里，不用另装，开箱可用。"
                  ).pack(fill="x", padx=14)

        bar = ttk.Frame(self, style="TFrame")
        bar.pack(fill="x", padx=14, pady=(10, 6))
        ttk.Button(bar, text="刷新", style="Tiny.TButton",
                   command=self._refresh).pack(side="left")
        ttk.Button(bar, text="启动模拟器并连接", style="Accent.TButton",
                   command=self._launch).pack(side="left", padx=8)
        ttk.Button(bar, text="安装得物到设备",
                   command=self._install).pack(side="left")
        ttk.Button(bar, text="一键抓凭证",
                   command=self._grab).pack(side="left", padx=8)

        wrap = ttk.Frame(self, style="TFrame")
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.txt = self._text(wrap, wrap="word", height=18)
        self.txt.grid(row=0, column=0, sticky="nsew")
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=vs.set)
        vs.grid(row=0, column=1, sticky="ns")

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Button(foot, text="关闭", command=self.destroy).pack(side="right")
        ttk.Label(foot, style="Muted.TLabel",
                  text="抓不到凭证的常见原因：设备里没登录 / 得物没打开过网页 / 模拟器没开 ADB 调试"
                  ).pack(side="left")

    def _say(self, text: str) -> None:
        try:
            self.txt.insert("end", text.rstrip() + "\n")
            self.txt.see("end")
        except Exception:
            pass

    def _run(self, fn) -> None:
        if self._busy:
            return
        self._busy = True

        def work() -> None:
            try:
                fn()
            except Exception as e:
                self.ui(lambda: self._say("出错：%s" % e))
            finally:
                self._busy = False

        threading.Thread(target=work, daemon=True).start()

    def _refresh(self) -> None:
        def job() -> None:
            from .. import device
            self.ui(lambda: self._say("── 环境检测 ──"))
            if not device.adb_ok():
                self.ui(lambda: self._say("没找到 adb：应有 vendor\\adb\\adb.exe"))
                return
            self.ui(lambda: self._say("adb：%s" % device.adb_path()))
            emus = device.emulators()
            if emus:
                for e in emus:
                    self.ui(lambda e=e: self._say("模拟器：%s  %s" % (e["name"], e["dir"])))
            else:
                self.ui(lambda: self._say(
                    "没检测到第三方模拟器。内置模拟器请用顶栏「模拟器」，不用另装。"))
            devs = device.devices()
            if not devs:
                self.ui(lambda: self._say("当前没有已连接设备"))
            for d in devs:
                self.ui(lambda d=d: self._say(
                    "设备：%s  安卓 %s  %s" % (d["serial"], d["android"] or "?",
                                               "已装得物" if d["pkg"] else "未装得物")))
        self._run(job)

    def _launch(self) -> None:
        def job() -> None:
            from .. import device
            emus = device.emulators()
            if not emus:
                self.ui(lambda: self._say(
                    "没检测到模拟器。先装一个（MuMu 12 最省事），再回来点这个按钮。"))
                return
            self.ui(lambda: self._say("启动 %s，最多等 90 秒…" % emus[0]["name"]))
            ok, msg = device.launch_emulator(emus[0])
            self.ui(lambda: self._say(msg))
            if ok:
                self.ui(lambda: self._say("下一步：点「安装得物到设备」，装好后在模拟器里登录一次"))
        self._run(job)

    def _install(self) -> None:
        def job() -> None:
            from .. import device
            devs = device.devices()
            if not devs:
                self.ui(lambda: self._say("没有设备，先启动模拟器"))
                return
            self.ui(lambda: self._say("开始安装（260MB 大包，几分钟）…"))
            ok, msg = device.install_dewu(devs[0]["serial"])
            self.ui(lambda: self._say(msg))
        self._run(job)

    def _grab(self) -> None:
        def job() -> None:
            from .. import device
            devs = device.devices()
            if not devs:
                self.ui(lambda: self._say("没有设备"))
                return
            self.ui(lambda: self._say("正在读取登录态…（会自动打开 App/H5 页触发）"))
            h, log = device.grab_credential(devs[0]["serial"], timeout=60.0)
            self.ui(lambda: self._say(log))
            if not h:
                self.ui(lambda: self._say("失败：先在模拟器里打开得物并登录"))
                return
            if self.engine is not None:
                try:
                    msg = self.engine.set_credential(json.dumps(
                        {"method": "HEADERS", "headers": h}, ensure_ascii=False))
                    self.ui(lambda: self._say("凭证已导入，可以回主界面开始采集"))
                    if "解析失败" not in str(msg):
                        self.ui(lambda s=devs[0]["serial"]: _prompt_close_builtin_emu(s))
                except Exception as e:
                    self.ui(lambda e=e: self._say("导入失败：%s" % e))
        self._run(job)


class SsrDialog(_Base):
    """免凭证下载：粘贴作品链接/ID，不需要登录。"""

    def __init__(self, master, engine) -> None:
        super().__init__(master, "免凭证下载", "820x600")
        self.engine = engine
        self._build()
        self.center()

    def _build(self) -> None:
        head = ttk.Frame(self, style="TFrame")
        head.pack(fill="x", padx=14, pady=(12, 4))
        ttk.Label(head, text="免凭证下载", style="H1.TLabel").pack(side="left")
        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="不需要登录、不需要模拟器：贴作品链接或纯数字 ID，一行一个（也可以贴一大段分享文案，自动挑出 ID）。"
                  ).pack(fill="x", padx=14)
        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="原理是得物分享页对匿名开放。只能逐篇下，拿不到「博主的全部作品列表」。"
                  ).pack(fill="x", padx=14)
        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="要整号采集仍需凭证（用凭证窗口里的「浏览器登录自动获取」）。"
                  ).pack(fill="x", padx=14)

        wrap = ttk.Frame(self, style="TFrame")
        wrap.pack(fill="both", expand=True, padx=14, pady=8)
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.txt = self._text(wrap, wrap="none")
        self.txt.grid(row=0, column=0, sticky="nsew")
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=vs.set)
        vs.grid(row=0, column=1, sticky="ns")

        opt = ttk.Frame(self, style="TFrame")
        opt.pack(fill="x", padx=14)
        ttk.Label(opt, text="并发", style="Muted.TLabel").pack(side="left")
        self.var_workers = tk.StringVar(value="6")
        ttk.Spinbox(opt, from_=1, to=12, width=4, textvariable=self.var_workers
                    ).pack(side="left", padx=(4, 14))
        self.var_dl = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="顺手下载图片/视频", variable=self.var_dl
                        ).pack(side="left")

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(8, 12))
        ttk.Button(foot, text="开始免凭证下载", style="Accent.TButton",
                   command=self._go).pack(side="right")
        ttk.Button(foot, text="取消", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(foot, text="粘贴示例",
                   command=self._demo).pack(side="left")

    def _demo(self) -> None:
        self.txt.insert("1.0",
                        "https://m.dewu.com/rn-activity/community-share?trendId=306737863\n"
                        "306737863\n")

    def _go(self) -> None:
        text = self.txt.get("1.0", "end").strip()
        if not text:
            messagebox.showwarning("提示", "先贴几条链接或 ID")
            return
        try:
            workers = int(self.var_workers.get() or 6)
        except Exception:
            workers = 6
        self.engine.call("ssr_collect", links=text, workers=workers,
                         download=bool(self.var_dl.get()))
        self.destroy()

class EmuDialog(_Base):
    """内置模拟器：下载安装、启动、画面预览遥控、装得物、抓凭证。"""

    PREVIEW_W = 300

    def __init__(self, master, engine=None) -> None:
        super().__init__(master, "内置模拟器", "1000x825")
        self.engine = engine
        self._busy = False
        self._alive = True
        self._shot_busy = False
        self._photo = None
        self._src_wh = (1080, 1920)
        self._build()
        self.center()
        try:
            self.protocol("WM_DELETE_WINDOW", self._close)
        except Exception:
            pass
        self._say("正在检测内置模拟器…")
        self.after(150, self._refresh)
        self.after(900, self._tick)

    def _build(self) -> None:
        head = ttk.Frame(self, style="TFrame")
        head.pack(fill="x", padx=14, pady=(12, 2))
        ttk.Label(head, text="内置模拟器", style="H1.TLabel").pack(side="left")
        self.lbl_state = ttk.Label(head, style="Muted.TLabel", text="检测中…")
        self.lbl_state.pack(side="left", padx=12)

        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="软件自带一套安卓模拟器（Android 11 · x86_64 · 自带 ARM 转译），不用另装 MuMu / 雷电 / BlueStacks。"
                  ).pack(fill="x", padx=14)
        ttk.Label(self, style="Muted.TLabel", justify="left",
                  text="首次点「下载并安装」要下约 1.9 GB；装好后点「启动」，画面会出现在左边，点画面等于点手机，可以直接在里面登录得物。",
                  ).pack(fill="x", padx=14)

        bar = ttk.Frame(self, style="TFrame")
        bar.pack(fill="x", padx=14, pady=(8, 4))
        self.btn_dl = ttk.Button(bar, text="下载并安装", style="Accent.TButton",
                                 command=self._download)
        self.btn_dl.pack(side="left")
        ttk.Button(bar, text="启动", command=self._start).pack(side="left", padx=6)
        ttk.Button(bar, text="停止", command=self._stop).pack(side="left")
        ttk.Button(bar, text="安装得物", command=self._install_app).pack(side="left", padx=6)
        ttk.Button(bar, text="打开得物", command=self._open_app).pack(side="left")
        ttk.Button(bar, text="抓凭证", command=self._grab).pack(side="left", padx=6)
        self.btn_fix = ttk.Button(bar, text="修复加速", command=self._fix_accel,
                                  state="disabled")
        self.btn_fix.pack(side="left", padx=6)

        self.pb = ttk.Progressbar(self, mode="determinate", maximum=100, value=0)
        self.pb.pack(fill="x", padx=14, pady=(0, 8))

        body = ttk.Frame(self, style="TFrame")
        body.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        body.columnconfigure(0, weight=0)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body, style="TFrame")
        left.grid(row=0, column=0, sticky="n")
        box = tk.Frame(left, width=self.PREVIEW_W,
                       height=int(self.PREVIEW_W * 1920 / 1080), bg=theme.PANEL2)
        box.pack_propagate(False)
        box.pack()
        self.img = tk.Label(box, bg=theme.PANEL2, fg=theme.MUTED,
                            text="模拟器未运行\n点「启动」", justify="center",
                            font=(theme.FONT, 10), highlightthickness=1,
                            highlightbackground=theme.BORDER)
        self.img.pack(fill="both", expand=True)
        self.img.bind("<Button-1>", self._on_click)
        ttk.Label(left, style="Muted.TLabel", text="点画面 = 点手机").pack(pady=(4, 0))

        def repaint() -> None:
            try:
                box.configure(bg=theme.PANEL2)
                self.img.configure(bg=theme.PANEL2, fg=theme.MUTED)
            except Exception:
                pass

        try:
            theme.on_change(repaint)
        except Exception:
            pass

        right = ttk.Frame(body, style="TFrame")
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        self.txt = self._text(right, wrap="word", height=18)
        self.txt.grid(row=0, column=0, sticky="nsew")
        vs = ttk.Scrollbar(right, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=vs.set)
        vs.grid(row=0, column=1, sticky="ns")

        pad = ttk.Frame(self, style="TFrame")
        pad.pack(fill="x", padx=14, pady=(0, 4))
        ttk.Label(pad, style="Muted.TLabel", text="输入到手机：").pack(side="left")
        self.var_text = tk.StringVar()
        ent = ttk.Entry(pad, textvariable=self.var_text, width=26)
        ent.pack(side="left", padx=6)
        ent.bind("<Return>", lambda e: self._send_text())
        ttk.Button(pad, text="输入", command=self._send_text).pack(side="left")
        ttk.Button(pad, text="返回", command=lambda: self._key("4")).pack(side="left", padx=6)
        ttk.Button(pad, text="主页", command=lambda: self._key("3")).pack(side="left")

        foot = ttk.Frame(self, style="TFrame")
        foot.pack(fill="x", padx=14, pady=(0, 10))
        ttk.Button(foot, text="关闭", command=self._close).pack(side="right")
        ttk.Button(foot, text="查看运行日志", style="Tiny.TButton",
                   command=self._open_log).pack(side="left")
        ttk.Label(foot, style="Muted.TLabel",
                  text="模拟器独立运行，关掉软件它也在；起不来时点左边看日志。"
                  ).pack(side="left", padx=8)

    def _close(self) -> None:
        self._alive = False
        self.destroy()

    def _say(self, text: str) -> None:
        try:
            self.txt.insert("end", str(text).rstrip() + "\n")
            self.txt.see("end")
        except Exception:
            pass

    def _fix_accel(self) -> None:
        from .. import emu
        if not messagebox.askyesno(
                "修复硬件加速",
                "将以管理员身份执行：\n"
                "dism /Online /Enable-Feature /FeatureName:HypervisorPlatform /All\n\n"
                "这就是 Windows 自带的「虚拟机监控程序平台」功能，模拟器的硬件加速靠它。\n"
                "跑完必须重启电脑才生效。继续？"):
            return
        ok, msg = emu.fix_accel()
        self._say(msg)
        if ok:
            self._say("重启后重新打开本页，状态行要显示「加速可用」再点启动。")

    def _open_log(self) -> None:
        from .. import emu
        p = emu.log_path()
        if not p.exists():
            self._say("还没有日志：%s（先点一次「启动」）" % p)
            return
        try:
            os.startfile(str(p))
        except Exception as e:
            self._say("打不开：%s（路径：%s）" % (e, p))

    def _set_state(self, text: str) -> None:
        try:
            self.lbl_state.configure(text=text)
        except Exception:
            pass

    def _pb(self, pct: int) -> None:
        try:
            self.pb.configure(value=max(0, min(100, int(pct))))
        except Exception:
            pass

    def _run(self, fn) -> None:
        if self._busy:
            return
        self._busy = True

        def work() -> None:
            try:
                fn()
            except Exception as e:
                self.ui(lambda: self._say("出错：%s" % e))
            finally:
                self._busy = False

        threading.Thread(target=work, daemon=True).start()

    def _tick(self) -> None:
        if not self._alive:
            return
        try:
            self.after(1200, self._tick)
        except Exception:
            return
        if self._shot_busy:
            return

        def job() -> None:
            data = None
            try:
                from .. import emu
                if emu.is_running():
                    data = emu.screencap()
            except Exception:
                data = None
            self.ui(lambda: self._show(data))

        self._shot_busy = True
        threading.Thread(target=job, daemon=True).start()

    def _show(self, data) -> None:
        self._shot_busy = False
        if not data:
            return
        try:
            from io import BytesIO
            from PIL import Image, ImageTk
            im = Image.open(BytesIO(data)).convert("RGB")
            self._src_wh = im.size
            w = self.PREVIEW_W
            h = max(1, int(im.size[1] * w / im.size[0]))
            im = im.resize((w, h), Image.LANCZOS)
            ph = ImageTk.PhotoImage(im)
            self._photo = ph
            self.img.configure(image=ph, text="")
        except Exception as e:
            self._say("预览失败：%s" % e)

    def _on_click(self, ev) -> None:
        if not self._photo:
            return
        sw, sh = self._src_wh
        pw = self.PREVIEW_W
        ph = max(1, int(sh * pw / sw))
        x = int(ev.x * sw / pw)
        y = int(ev.y * sh / ph)

        def job() -> None:
            try:
                from .. import emu
                emu.tap(x, y)
            except Exception:
                pass

        threading.Thread(target=job, daemon=True).start()

    def _send_text(self) -> None:
        s = self.var_text.get()
        if not s:
            return

        def job() -> None:
            try:
                from .. import emu
                emu.text(s)
            except Exception:
                pass

        threading.Thread(target=job, daemon=True).start()

    def _key(self, code: str) -> None:
        def job() -> None:
            try:
                from .. import emu
                emu.key(code)
            except Exception:
                pass

        threading.Thread(target=job, daemon=True).start()

    def _refresh(self) -> None:
        def job() -> None:
            from .. import emu
            st = emu.status()
            ok = bool(st.get("emulator") and st.get("sysimg"))
            run = bool(st.get("running"))
            acc = bool(st.get("accel"))
            state = ("已装好" if ok else "未安装") + " · " + ("运行中" if run else "未运行")
            if ok:
                state += " · 加速" + ("可用" if acc else "不可用")
            self.ui(lambda: self._set_state(state))
            self.ui(lambda: self.btn_dl.configure(state="disabled" if ok else "normal"))
            self.ui(lambda: self.btn_fix.configure(
                state="normal" if (ok and not acc) else "disabled"))
            self.ui(lambda: self._say("模拟器 %s · 镜像 %s · %s · 分配 %s 核" % (
                "有" if st.get("emulator") else "缺",
                "有" if st.get("sysimg") else "缺",
                "运行中 " + str(st.get("serial")) if run else "未运行",
                st.get("cores"))))
            self.ui(lambda: self._say("磁盘剩余 %.1f GB（下载约 1.9 GB，解压后占约 5 GB）"
                                      % float(st.get("disk_free_gb") or 0)))
            self.ui(lambda: self._say("运行日志：%s" % st.get("log")))
            if ok:
                self.ui(lambda: self._say("硬件加速：%s" % (st.get("accel_desc") or "未知")))
                if not acc:
                    self.ui(lambda: self._say(
                        "加速不可用 → 点上面的「修复加速」：会弹管理员窗口启用 Windows「虚拟机监控程序平台」，跑完重启电脑。"))
                    self.ui(lambda: self._say(
                        "重启后还不行，再查虚拟机：关机 → 虚拟机设置 → 处理器 → 勾「虚拟化 Intel VT-x/EPT 或 AMD-V/RVI」。"))

        threading.Thread(target=job, daemon=True).start()

    def _download(self) -> None:
        def job() -> None:
            from .. import emu
            st = emu.status()
            if st.get("emulator") and st.get("sysimg"):
                self.ui(lambda: self._say("已经装好了，直接点「启动」就行"))
                return
            self.ui(lambda: self._say("开始下载安装…（约 1.9 GB，快的话几分钟）"))

            def prog(cur, total, label) -> None:
                pct = int(cur * 100 / total) if total else 0
                self.ui(lambda: self._pb(pct))

            ok = emu.install(on_log=lambda m: self.ui(lambda: self._say(m)),
                             on_progress=prog)
            self.ui(lambda: self._pb(0))
            self.ui(lambda: self._say("安装完成，可以点「启动」了" if ok else "安装没成功，看上面的日志"))
            if ok:
                self.ui(self._refresh)

        self._run(job)

    def _start(self) -> None:
        def job() -> None:
            from .. import emu
            if not emu.ready():
                self.ui(lambda: self._say("还没装好，先点「下载并安装」"))
                return
            self.ui(lambda: self._say("启动中（首次 30~60 秒）…"))
            ok, _ = emu.start(on_log=lambda m: self.ui(lambda: self._say(m)))
            self.ui(lambda: self._say("已启动。等桌面出来就能点左边画面操作了。" if ok else "启动失败，看上面的日志"))
            self.ui(self._refresh)

        self._run(job)

    def _stop(self) -> None:
        def job() -> None:
            from .. import emu
            ok = emu.stop(on_log=lambda m: self.ui(lambda: self._say(m)))
            self.ui(lambda: self._say("已停止" if ok else "停止失败"))
            self.ui(self._refresh)

        self._run(job)

    def _install_app(self) -> None:
        from .. import device, emu
        if not emu.is_running():
            self._say("先点「启动」")
            return
        apks = device.find_apks()
        if apks:
            self._run(lambda: self._do_install(apks))
            return
        d = device.apk_dir()
        self._say("没找到得物安装包，本地目录：%s" % d)
        if not messagebox.askyesno(
                "下载得物安装包",
                "本地没有得物安装包：\n%s\n\n"
                "要现在自动下载吗？\n"
                "· 国内应用汇：约 132 MB，实测 4 MB/s 左右\n"
                "· 失败自动换 APKPure 的 XAPK：约 366 MB\n"
                "下完自动装进模拟器。\n\n"
                "不想下载也行：把得物 apk（文件名不限）放进上面这个目录，"
                "再点一次「安装得物」。" % d):
            return
        self._run(self._download_and_install)

    def _download_and_install(self) -> None:
        from .. import device

        def log(m: str) -> None:
            self.ui(lambda: self._say(m))

        def prog(done: int, total: int, spd: float) -> None:
            pct = int(done * 100 / total) if total else 0
            self.ui(lambda: self._pb(pct))
            self.ui(lambda: self._set_state(
                "下载中 %d%%（%.0f MB / %s，%.1f MB/s）"
                % (pct, done / 1048576.0,
                   ("%.0f MB" % (total / 1048576.0)) if total else "?",
                   spd / 1048576.0)))

        ok, msg = device.download_apk(on_log=log, on_progress=prog)
        self.ui(lambda: self._pb(0))
        self.ui(lambda: self._set_state(""))
        self.ui(lambda: self._say(msg))
        if not ok:
            return
        apks = device.find_apks()
        if not apks:
            self.ui(lambda: self._say("下载完仍找不到 apk，检查 %s" % device.apk_dir()))
            return
        self._do_install(apks)

    def _do_install(self, apks) -> None:
        from .. import device, emu
        self.ui(lambda: self._say("安装得物（%d 个包，约 1 分钟）…" % len(apks)))
        for p in apks:
            self.ui(lambda name=p: self._say("  " + os.path.basename(name)))
        _, msg = device.install_dewu(emu.serial(), apks)
        self.ui(lambda: self._say(msg))

    def _open_app(self) -> None:
        def job() -> None:
            from .. import device, emu
            if not emu.is_running():
                self.ui(lambda: self._say("先点「启动」"))
                return
            self.ui(lambda: self._say(device.launch_app(emu.serial())))

        self._run(job)

    def _grab(self) -> None:
        def job() -> None:
            from .. import device, emu
            if not emu.is_running():
                self.ui(lambda: self._say("先点「启动」"))
                return
            self.ui(lambda: self._say("正在读取登录态…"))
            h, log = device.grab_credential(emu.serial(), timeout=60.0)
            self.ui(lambda: self._say(log))
            if not h:
                self.ui(lambda: self._say("没读到：先在模拟器里打开得物并登录"))
                return
            if self.engine is not None:
                try:
                    msg = self.engine.set_credential(json.dumps(
                        {"method": "HEADERS", "headers": h}, ensure_ascii=False))
                    self.ui(lambda: self._say("凭证已导入，可以回主界面开始采集"))
                    if "解析失败" not in str(msg):
                        def done():
                            _prompt_close_builtin_emu(emu.serial())
                            self._refresh()
                        self.ui(done)
                except Exception as e:
                    self.ui(lambda e=e: self._say("导入失败：%s" % e))

        self._run(job)
