# -*- coding: utf-8 -*-
"""得物博主作品采集器 —— 入口。

python main.py            正常启动
python main.py --selftest 环境自检（不开窗口）
python main.py --probe    只构造界面后退出（定位原生崩溃）
"""
from __future__ import annotations

import os
import sys
import traceback


def _app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _patch_std() -> None:
    """windowed 打包时 stdout/stderr 是 None，任何 print 都会崩。"""
    devnull = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = devnull
    if sys.stderr is None:
        sys.stderr = devnull

_FAULT_FILE = None


def _enable_faultlog() -> None:
    """把原生崩溃（0xC0000005）的 Python 栈写到 data/fault.log，便于定位。"""
    global _FAULT_FILE
    try:
        import faulthandler
        d = os.path.join(_app_dir(), 'data')
        os.makedirs(d, exist_ok=True)
        _FAULT_FILE = open(os.path.join(d, 'fault.log'), 'w', encoding='utf-8', buffering=1)
        faulthandler.enable(file=_FAULT_FILE, all_threads=True)
    except Exception:
        pass


def _enable_thread_hook() -> None:
    """子线程未捕获异常也留痕。"""
    try:
        import threading
        def _hook(args):
            _crash_log('THREAD %s\n%s' % (getattr(args.thread, 'name', '?'),
                                         ''.join(__import__('traceback').format_exception(
                                             args.exc_type, args.exc_value, args.exc_traceback))))
        threading.excepthook = _hook
    except Exception:
        pass

def _crash_log(text: str) -> None:
    try:
        d = os.path.join(_app_dir(), "data")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "crash.log"), "a", encoding="utf-8") as f:
            f.write("\n===== %s =====\n" % __import__("time").strftime("%Y-%m-%d %H:%M:%S"))
            f.write(text)
    except Exception:
        pass


def _fatal(msg: str) -> None:
    _crash_log(msg)
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("启动失败", msg[:1500])
        r.destroy()
    except Exception:
        pass


def _selftest() -> int:
    from app import config
    print("FROZEN      :", getattr(sys, "frozen", False))
    print("EXE         :", sys.executable)
    print("PYTHON      :", sys.version.replace("\n", " "))
    print("BASE_DIR    :", config.BASE_DIR)
    print("DATA_DIR    :", config.DATA_DIR)
    print("DATA_WRITE  :", os.access(str(config.DATA_DIR), os.W_OK))
    try:
        import tkinter
        print("TK          :", tkinter.TkVersion)
    except Exception as e:
        print("TK          : FAIL", e)
    try:
        import PIL
        print("PILLOW      :", PIL.__version__)
    except Exception as e:
        print("PILLOW      : FAIL", e)
    try:
        from app import db
        db.init(config.DB_FILE)
        print("DB          : ok", config.DB_FILE)
        import tempfile
        print("TEMP_DIR    :", tempfile.gettempdir())
        try:
            fd, tp = tempfile.mkstemp(prefix="dewu_probe_"); os.close(fd); os.remove(tp)
            print("TEMP_WRITE  : ok")
        except Exception as te:
            print("TEMP_WRITE  : FAIL", te)
        mad = db.conn().execute("PRAGMA temp_store").fetchone()[0]
        print("TEMP_STORE  :", mad)
        try:
            print("PENDING     : ok", len(db.pending_feeds(0)))
        except Exception as pe:
            print("PENDING     : FAIL", type(pe).__name__, pe)
    except Exception as e:
        print("DB          : FAIL", e)
    try:
        from app import api
        c = api.Credential.from_file(config.CRED_FILE) if config.CRED_FILE.exists() else None
        print("CRED        :", "loaded " + c.masked() if c else "none")
    except Exception as e:
        print("CRED        : FAIL", e)
    try:
        from app.browser_login import process_integrity_rid
        rid = process_integrity_rid()
        print("INTEGRITY   :", ("%#x" % rid) if rid is not None else "unknown")
    except Exception as e:
        print("INTEGRITY   : FAIL", e)
    try:
        from app import emu
        st = emu.status()
        print("EMU         : root=%s emu=%s sysimg=%s running=%s free=%sGB"
              % (st["root"], st["emulator"], st["sysimg"], st["running"], st["disk_free_gb"]))
    except Exception as e:
        print("EMU         : FAIL", e)
    return 0


def _tkprobe() -> int:
    """打包环境里验证 tkinter + Pillow ImageTk 是否原生崩溃。"""
    import tkinter as tk
    from PIL import Image, ImageDraw, ImageTk
    r = tk.Tk()
    r.withdraw()
    print('[tkprobe] Tk ok', tk.TkVersion)
    imgs = []
    for i in range(200):
        im = Image.new('RGBA', (28, 28), (i % 255, 40, 60, 255))
        imgs.append(ImageTk.PhotoImage(im))
        if i % 50 == 0:
            print('[tkprobe] PhotoImage', i, flush=True)
    print('[tkprobe] PhotoImage ok', len(imgs), flush=True)
    lab = tk.Label(r, image=imgs[0])
    lab.pack()
    print('[tkprobe] Label ok', flush=True)
    r.after(1500, r.destroy)
    r.mainloop()
    print('[tkprobe] done', flush=True)
    return 0

def _idle() -> int:
    """不建窗口，只做一些打包环境里的基础动作，用于区分「运行时问题」与「窗口问题」。"""
    import time as _t
    import tkinter as tk
    print('[idle] import tkinter ok, TkVersion=%s' % tk.TkVersion, flush=True)
    for i in range(6):
        _t.sleep(1)
        print('[idle] tick', i + 1, flush=True)
    print('[idle] done', flush=True)
    return 0

def _tkbare() -> int:
    """最简 Tk 窗口：验证打包环境里 Tk 自身是否稳定。"""
    import tkinter as tk
    r = tk.Tk()
    r.geometry("420x200")
    tk.Label(r, text="hello tk", font=("Microsoft YaHei", 16)).pack(expand=True)
    print("[tkbare] shown", flush=True)
    r.after(int(os.environ.get('DEWU_TKBARE_MS', '8000')), r.destroy)
    r.mainloop()
    print("[tkbare] closed", flush=True)
    return 0

def _probe() -> int:
    from app.ui.main_window import MainWindow
    ms = int(os.environ.get("DEWU_PROBE_MS", "200"))
    print("[probe] 构造窗口…", flush=True)
    win = MainWindow()
    print("[probe] 窗口已构造，%d ms 后销毁" % ms, flush=True)
    win.after(ms, win.destroy)
    win.mainloop()
    print("[probe] 完成")
    return 0


def _logintest() -> int:
    """诊断：按界面相同流程拉起浏览器登录页并等 N 秒（默认 30），只验启动与探活。"""
    from app import browser_login
    secs = 30
    try:
        i = sys.argv.index("--logintest")
        if i + 1 < len(sys.argv):
            secs = max(1, int(sys.argv[i + 1]))
    except Exception:
        pass

    def on_status(s: str) -> None:
        print("[logintest] " + str(s), flush=True)

    headers, logs = browser_login.login_and_grab(timeout=secs, on_status=on_status)
    rid = browser_login.process_integrity_rid()
    print("[logintest] INTEGRITY=%s" % (("%#x" % rid) if rid is not None else "unknown"), flush=True)
    print("[logintest] RESULT=%s" % ("OK" if headers else "NO_CRED"), flush=True)
    if headers:
        print("[logintest] KEYS=" + ",".join(sorted(headers.keys())), flush=True)
    print("[logintest] LOGS_START\n" + logs + "\n[logintest] LOGS_END", flush=True)
    return 0 if headers else 2


def main() -> int:
    _patch_std()
    _enable_faultlog()
    _enable_thread_hook()
    if "--selftest" in sys.argv:
        return _selftest()
    if "--logintest" in sys.argv:
        return _logintest()
    if "--idle" in sys.argv:
        return _idle()
    if "--tkbare" in sys.argv:
        return _tkbare()
    if "--tkprobe" in sys.argv:
        return _tkprobe()
    try:
        if "--probe" in sys.argv:
            return _probe()
        from app.ui.main_window import run
        run()
    except Exception:
        _crash_log(traceback.format_exc())
        _fatal(traceback.format_exc())
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
