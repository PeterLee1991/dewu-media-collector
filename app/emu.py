# -*- coding: utf-8 -*-
"""内置 Android 模拟器：下载 / 安装 / 建 AVD / 启动 / 等开机。

设计要点（已实测）：
- Android 11 (API 30) x86_64 镜像内置 ARM 转译（libndk_translation），
  abilist = x86_64,x86,arm64-v8a,armeabi-v7a,armeabi，可直接安装 arm64-only 的得物 APK。
- WHPX 硬件加速（本机 emulator-check: WHPX is installed and usable），冷启动约 20 秒。
- 得物 6.3.0 在模拟器上能正常启动到登录页。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import config, device

EMU_BUILD = "17110731"
EMU_ZIP = "emulator-windows_x64-%s.zip" % EMU_BUILD
EMU_URL = "https://dl.google.com/android/repository/" + EMU_ZIP
SYSIMG_ZIP = "x86_64-30_r16.zip"
SYSIMG_URL = "https://dl.google.com/android/repository/sys-img/google_apis/" + SYSIMG_ZIP
SYSIMG_KEY = "system-images;android-30;google_apis;x86_64"
SYSIMG_TOP = "x86_64"
SYSIMG_REL_STR = "system-images/android-30/google_apis/x86_64"
AVD_NAME = "dewu"
AVD_PORT = 5554
NEED_BYTES = 7 * 1024 ** 3

Log = Callable[[str], None]
Progress = Callable[[int, int, str], None]

_PROC: Optional[subprocess.Popen] = None
_LOCK = threading.RLock()


def _hide() -> int:
    """隐藏子进程控制台窗口。GUI 里每次调 adb 若不加，就会一路闪黑框。"""
    if os.name != "nt":
        return 0
    return 0x08000000  # CREATE_NO_WINDOW


def log_path() -> Path:
    """模拟器 stdout/stderr 都写到这里，起不来时看尾部就知道原因。"""
    d = Path(config.LOG_DIR)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d / "emulator.log"


def tail_log(n: int = 12) -> List[str]:
    p = log_path()
    if not p.exists():
        return []
    try:
        txt = p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []
    lines = [ln for ln in txt.splitlines() if ln.strip()]
    return lines[-n:]


def accel_check(timeout: int = 25) -> tuple:
    """emulator -accel-check → (ok, 原始描述)。

    accel: 0 = 有可用的硬件加速（WHPX / AEHD）；非 0 = 没有，x86_64 镜像根本起不来。
    """
    exe = emu_exe()
    if not exe:
        return False, "还没安装内置模拟器"
    try:
        p = subprocess.run([exe, "-accel-check"], capture_output=True, text=True,
                           timeout=timeout, creationflags=_hide(), env=_env(),
                           cwd=str(emu_dir()))
        out = ((p.stdout or "") + (p.stderr or "")).strip()
    except Exception as exc:
        return False, "检测失败：%s" % exc
    m = re.search(r"accel:\s*(\d+)", out)
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    # emulator.exe 会转调 emulator-check.exe；路径含空格时会多出 "Unknown argument" 噪音，过滤掉
    ver = [ln for ln in lines if ("WHPX" in ln or "AEHD" in ln or "HAXM" in ln)]
    clean = [ln for ln in lines
             if "Unknown argument" not in ln and not ln.endswith("emulator-check.exe")]
    if m and m.group(1) == "0":
        return True, (ver[-1] if ver else "可用")
    return False, (ver[-1] if ver else (" / ".join(clean[-3:]) or "没有输出"))


def fix_accel() -> tuple:
    """以管理员身份启用「Windows 虚拟机监控程序平台」(WHPX)，返回 (已发起, 提示)。

    emulator 在 Windows 上的加速后端有两个：WHPX（系统自带功能）和 AEHD（要另装驱动）。
    accel 检查报 "hypervisor driver is not installed" 时，九成是 WHPX 这个 Windows 功能没开，
    而不是 BIOS/VMware 的 VT-x 没开 —— 把功能打开、重启就好。
    """
    if os.name != "nt":
        return False, "只在 Windows 上需要"
    args = ("/c dism /Online /Enable-Feature /FeatureName:HypervisorPlatform /All /NoRestart"
            " & echo. & echo 完成，重启电脑后生效 & pause")
    try:
        import ctypes
        rc = int(ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", args, None, 1))
    except Exception as exc:
        return False, "调用失败：%s" % exc
    if rc <= 32:
        return False, "没拿到管理员权限（代码 %s）：先关掉本软件，右键「以管理员身份运行」再试" % rc
    return True, "已用管理员权限打开修复窗口，等它显示「完成」后重启电脑"


NETSIMD = "netsimd.exe"
NETSIMD_OFF = "netsimd.exe.disabled"


def disable_netsimd() -> Optional[str]:
    """把 emulator 目录里的 netsimd.exe 改名，从根上掐掉那个黑窗口。

    emulator 启动时会在自己目录里找 netsimd.exe，用 CREATE_NEW_CONSOLE 拉起它做
    「网络模拟」。那个控制台窗口没有命令行参数能关（`-feature -Netsim` 实测会报
    `[FeatureControl] Bad feature name: 'Netsim'`），创建标志也管不到它。
    而它连不上时 emulator 只打一行 WARNING 就回退旧网络栈（日志实测：
    `Unable to establish gRPC connection with netsim.` /
    `Failed to init netsim Wifi packet stream, fall back to previous network stack.`），
    所以改名最干净：窗口没了，上网仍走默认的 slirp NAT。
    """
    src = Path(emu_dir()) / NETSIMD
    dst = Path(emu_dir()) / NETSIMD_OFF
    try:
        if dst.is_file() and not src.is_file():
            return str(dst)          # 之前已经改过
        if not src.is_file():
            return None
        if dst.exists():
            dst.unlink()
        src.rename(dst)
        return str(dst)
    except Exception:
        return None


def restore_netsimd() -> bool:
    """把 netsimd.exe 改回去（万一模拟器在它缺席时起不来）。"""
    src = Path(emu_dir()) / NETSIMD
    dst = Path(emu_dir()) / NETSIMD_OFF
    try:
        if dst.is_file() and not src.is_file():
            dst.rename(src)
            return True
    except Exception:
        pass
    return False


CONSOLE_CLASSES = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")


def _sweep_console(keyword: str = "netsimd") -> List[str]:
    """枚举可见的控制台窗口，隐藏标题里带 keyword 的，返回被隐藏的标题。"""
    if os.name != "nt":
        return []
    hits: List[str] = []
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]

        def _cb(hwnd, _lp):
            try:
                if not u32.IsWindowVisible(hwnd):
                    return True
                cls = ctypes.create_unicode_buffer(80)
                u32.GetClassNameW(hwnd, cls, 80)
                # Win11 默认终端是 Windows Terminal，控制台窗口类名不是
                # ConsoleWindowClass 而是 CASCADIA_HOSTING_WINDOW_CLASS，两个都认。
                if cls.value not in CONSOLE_CLASSES:
                    return True
                buf = ctypes.create_unicode_buffer(600)
                u32.GetWindowTextW(hwnd, buf, 600)
                title = buf.value.strip()
                if title and keyword in title.lower():
                    u32.ShowWindow(hwnd, 0)      # SW_HIDE
                    hits.append(title)
            except Exception:
                pass
            return True

        u32.EnumWindows(enum_proc(_cb), 0)
    except Exception:
        pass
    return hits


def watch_console_windows(seconds: float = 40.0, on_log: Optional[Log] = None) -> None:
    """盯着几秒：emulator 一旦拉起 netsimd，就把它的控制台窗口藏掉。"""
    if os.name != "nt":
        return
    deadline = time.time() + seconds
    seen = set()
    while time.time() < deadline:
        for title in _sweep_console():
            if title not in seen:
                seen.add(title)
                if on_log:
                    on_log("已隐藏模拟器附带的控制台窗口：%s" % title)
        time.sleep(0.5)


def root_dir() -> Path:
    """模拟器运行时根目录：data/runtime/android（可用 DEWU_EMU_ROOT 覆盖）。"""
    env = os.environ.get("DEWU_EMU_ROOT", "").strip()
    if env:
        return Path(env)
    return Path(config.DATA_DIR) / "runtime" / "android"


def emu_dir() -> Path:
    return root_dir() / "emulator"


def sysimg_dir() -> Path:
    return root_dir() / "system-images" / "android-30" / "google_apis" / SYSIMG_TOP


def avd_home() -> Path:
    return Path(config.DATA_DIR) / "runtime" / "avd"


def platform_tools() -> Path:
    """emulator 判定 SDK root 是否有效，必须有 platform-tools 子目录。"""
    return root_dir() / "platform-tools"


def _ensure_platform_tools() -> None:
    pt = platform_tools()
    try:
        pt.mkdir(parents=True, exist_ok=True)
    except Exception:
        return
    src: Optional[Path] = None
    try:
        adb = device.adb_path()
        if adb:
            src = Path(adb).parent
    except Exception:
        src = None
    if src is None or not src.is_dir():
        for cand in (Path(device.app_dir()) / "vendor" / "adb", Path("vendor") / "adb"):
            if cand.is_dir():
                src = cand
                break
    if src is None:
        return
    for name in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll"):
        s = src / name
        d = pt / name
        if s.exists() and not d.exists():
            try:
                shutil.copy2(str(s), str(d))
            except Exception:
                pass


def cache_dir() -> Path:
    return Path(config.DATA_DIR) / "runtime" / "download"


def tmp_dir() -> Path:
    """模拟器与 adb 都要求可写的 TEMP（百分比路径 / 8.3 短名会报 Permission denied）。"""
    return Path(config.DATA_DIR) / "runtime" / "tmp"


def emu_exe() -> Optional[str]:
    exe = emu_dir() / "emulator.exe"
    return str(exe) if exe.exists() else None


def has_emulator() -> bool:
    return emu_exe() is not None


def has_sysimg() -> bool:
    img = sysimg_dir() / "system.img"
    return img.exists() and img.stat().st_size > 100 * 1024 ** 2


def ready() -> bool:
    return has_emulator() and has_sysimg()


def disk_free_gb() -> float:
    try:
        return shutil.disk_usage(str(root_dir().anchor or "C:\\")).free / 1024 ** 3
    except Exception:
        return 0.0


def _env() -> Dict[str, str]:
    """模拟器进程环境：SDK 根、AVD 目录、TEMP 全部指向可写目录。"""
    r = root_dir()
    t = tmp_dir()
    for d in (r, avd_home(), t, cache_dir()):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    env = dict(os.environ)
    env["ANDROID_SDK_ROOT"] = str(r)
    env["ANDROID_HOME"] = str(r)
    env["ANDROID_AVD_HOME"] = str(avd_home())
    env["ANDROID_EMULATOR_HOME"] = str(avd_home())
    env["ANDROID_USER_HOME"] = str(avd_home())
    env["TEMP"] = str(t)
    env["TMP"] = str(t)
    return env


def _download(url: str, dst: Path, on_progress: Optional[Progress] = None,
              stop: Optional[threading.Event] = None, label: str = "") -> Path:
    """分块下载（带进度），已存在且大小一致则跳过。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 1024:
        if on_progress:
            on_progress(1, 1, "%s 已存在，跳过下载" % label)
        return dst
    import urllib.request
    part = dst.with_suffix(dst.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "DewuCollector/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(part, "wb") as fp:
            while True:
                if stop is not None and stop.is_set():
                    raise RuntimeError("已取消")
                chunk = resp.read(1024 * 512)
                if not chunk:
                    break
                fp.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total, label)
    if part.exists():
        part.replace(dst)
    return dst


def _extract(zip_path: Path, dest: Path, on_progress: Optional[Progress] = None,
             label: str = "", flatten: Optional[str] = None) -> None:
    """解压；flatten 指定顶层目录名，若解压后出现嵌套则上移一层。"""
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(zip_path)) as z:
        names = z.namelist()
        total = len(names)
        for i, n in enumerate(names, 1):
            z.extract(n, str(dest))
            if on_progress and (i % 40 == 0 or i == total):
                on_progress(i, total, "%s 解压 %d/%d" % (label, i, total))
    if flatten:
        inner = dest / flatten / flatten
        if inner.is_dir():
            for child in list(inner.iterdir()):
                target = dest / flatten / child.name
                if target.exists():
                    if target.is_dir():
                        shutil.rmtree(str(target), ignore_errors=True)
                    else:
                        target.unlink()
                child.replace(target)
            shutil.rmtree(str(inner), ignore_errors=True)


def install(on_log: Optional[Log] = None, on_progress: Optional[Progress] = None,
            stop: Optional[threading.Event] = None) -> bool:
    """下载并解压 emulator + 系统镜像。离线包放在 data/runtime/download 下可跳过下载。"""
    say = on_log or (lambda m: None)
    root_dir().mkdir(parents=True, exist_ok=True)
    _ensure_platform_tools()
    free = disk_free_gb()
    say("安装目录：%s" % root_dir())
    say("剩余空间：%.1f GB（需要约 7 GB）" % free)
    if free and free < 7:
        say("空间不足，先清理磁盘再来。")
        return False
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    try:
        if not has_emulator():
            say("① 下载 Android Emulator（约 431 MB）…")
            z = _download(EMU_URL, cache / EMU_ZIP, on_progress, stop, "emulator")
            say("② 解压 emulator …")
            _extract(z, root_dir(), on_progress, "emulator")
            if not has_emulator():
                say("emulator 解压后没找到 emulator.exe")
                return False
            say("emulator 就绪")
        else:
            say("emulator 已安装，跳过")
        if not has_sysimg():
            say("③ 下载 Android 11 (API 30) x86_64 镜像（约 1.44 GB，内置 ARM 转译）…")
            z = _download(SYSIMG_URL, cache / SYSIMG_ZIP, on_progress, stop, "系统镜像")
            say("④ 解压系统镜像（system.img 约 3 GB，需要几分钟）…")
            _extract(z, sysimg_dir().parent, on_progress, "系统镜像", flatten=SYSIMG_TOP)
            if not has_sysimg():
                say("系统镜像解压后没找到 system.img")
                return False
            say("系统镜像就绪")
        else:
            say("系统镜像已安装，跳过")
    except Exception as exc:
        say("安装失败：%s" % exc)
        return False
    say("内置模拟器安装完成。")
    return True


def _auto_cores() -> int:
    """虚拟机里可能只给 2 核，不能让 AVD 报 4 核。"""
    n = os.cpu_count() or 2
    return max(1, min(4, n))


def ensure_avd(name: str = AVD_NAME, ram: int = 2048, cores: int = 0) -> Path:
    """手写 AVD 配置（不依赖 avdmanager / JDK）。"""
    if cores <= 0:
        cores = _auto_cores()
    home = avd_home()
    avd = home / (name + ".avd")
    avd.mkdir(parents=True, exist_ok=True)
    cfg = [
        "AvdId=%s" % name,
        "avd.ini.encoding=UTF-8",
        "abi.type=x86_64",
        "hw.cpu.arch=x86_64",
        "hw.cpu.ncore=%d" % cores,
        "hw.ramSize=%d" % ram,
        "vm.heapSize=256",
        "hw.lcd.width=1080",
        "hw.lcd.height=1920",
        "hw.lcd.density=420",
        "image.sysdir.1=%s/" % SYSIMG_REL_STR,
        "tag.id=google_apis",
        "tag.display=Google APIs",
        "hw.device.name=pixel_5",
        "hw.gpu.enabled=yes",
        "hw.gpu.mode=swiftshader_indirect",
        "hw.keyboard=yes",
        "hw.audioInput=no",
        "hw.audioOutput=no",
        "disk.dataPartition.size=6G",
        "showDeviceFrame=no",
        "PlayStore.enabled=false",
    ]
    (avd / "config.ini").write_text("\r\n".join(cfg), encoding="utf-8")
    ini = [
        "avd.ini.encoding=UTF-8",
        "path=%s" % avd,
        "path.rel=avd\\%s.avd" % name,
        "target=android-30",
    ]
    (home / (name + ".ini")).write_text("\r\n".join(ini), encoding="utf-8")
    return avd


def serial(port: int = AVD_PORT) -> str:
    return "emulator-%d" % port


def is_running(port: int = AVD_PORT) -> bool:
    global _PROC
    if _PROC is not None and _PROC.poll() is None:
        return True
    try:
        for d in device.devices():
            if d.get("serial") == serial(port) and d.get("state") == "device":
                return True
    except Exception:
        pass
    return False


def owned_serial(serial_value: str, port: int = AVD_PORT) -> bool:
    """判断 serial 是否属于本软件内置的 `dewu` 模拟器。

    用于抓取成功后询问关闭模拟器时避免误关 MuMu/雷电等第三方模拟器：
    即使第三方也占用了 emulator-5554，AVD 名也不是 `dewu`。
    """
    global _PROC
    if serial_value != serial(port):
        return False
    if _PROC is not None and _PROC.poll() is None:
        return True
    adb = device.adb_path()
    if not adb:
        return False
    for prop in ("ro.boot.qemu.avd_name", "ro.kernel.qemu.avd_name"):
        try:
            p = subprocess.run([adb, "-s", serial_value, "shell", "getprop", prop],
                               capture_output=True, text=True, timeout=8,
                               creationflags=_hide())
            if (p.stdout or "").strip() == AVD_NAME:
                return True
        except Exception:
            pass
    return False


def wait_boot(port: int = AVD_PORT, timeout: int = 240,
              on_log: Optional[Log] = None) -> tuple:
    """轮询 sys.boot_completed，返回 (ok, logs)。"""
    logs: List[str] = []

    def say(m: str) -> None:
        logs.append(m)
        if on_log:
            on_log(m)

    adb = device.adb_path()
    if not adb:
        return False, ["找不到 adb"]
    ser = serial(port)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _PROC is not None and _PROC.poll() is not None:
            say("模拟器进程已退出（代码 %s），最后几行日志：" % _PROC.returncode)
            for ln in tail_log(12):
                say("  " + ln)
            return False, logs
        try:
            out = subprocess.run([adb, "-s", ser, "shell", "getprop", "sys.boot_completed"],
                                 capture_output=True, text=True, timeout=12,
                                 creationflags=_hide())
            if "1" in (out.stdout or ""):
                say("模拟器已开机：%s（%d 秒）" % (ser, int(time.time() - t0)))
                return True, logs
        except Exception:
            pass
        time.sleep(2)
    say("等待开机超时（%d 秒），最后几行日志：" % timeout)
    for ln in tail_log(12):
        say("  " + ln)
    return False, logs


def start(name: str = AVD_NAME, port: int = AVD_PORT, gpu: str = "swiftshader_indirect",
          window: bool = True, on_log: Optional[Log] = None, wait: bool = True,
          timeout: int = 240) -> tuple:
    """启动模拟器：独立窗口，主程序退出后仍继续运行（DETACHED_PROCESS）。"""
    global _PROC
    logs: List[str] = []

    def say(m: str) -> None:
        logs.append(m)
        if on_log:
            on_log(m)

    with _LOCK:
        if is_running(port):
            say("模拟器已在运行：%s" % serial(port))
            return True, logs
        exe = emu_exe()
        if not exe:
            say("还没安装内置模拟器，请先点「下载并安装」。")
            return False, logs
        if not has_sysimg():
            say("缺少系统镜像，请先点「下载并安装」。")
            return False, logs
        _ensure_platform_tools()
        ensure_avd(name)
        ok_acc, desc = accel_check()
        if not ok_acc:
            low = desc.lower()
            say("模拟器起不来：这台机器没有可用的硬件加速（x86_64 镜像必须开加速）。")
            say("检测结果：%s" % desc)
            if "hypervisor driver" in low or "whpx" in low or "aehd" in low:
                say("缺的是 Windows「虚拟机监控程序平台」(WHPX)，不是 BIOS 的 VT-x。")
                say("点「修复加速」会自动以管理员身份启用，然后重启电脑；也可以手动执行：")
                say("    dism /Online /Enable-Feature /FeatureName:HypervisorPlatform /All")
            else:
                say("VT-x 没透传到这台系统：实体机进 BIOS 开 Virtualization；")
                say("VMware 关机 → 编辑虚拟机设置 → 处理器 → 勾「虚拟化 Intel VT-x/EPT 或 AMD-V/RVI」。")
            say("另外内存至少 4 GB、CPU 至少 2 核，否则同样起不来。")
            return False, logs
        if desc:
            say("硬件加速：%s" % desc)
        hid = disable_netsimd()
        if hid:
            say("已停用 netsimd（那个会弹黑窗口的辅助进程）：%s" % hid)
        args = [exe, "-avd", name, "-port", str(port), "-gpu", gpu,
                "-no-boot-anim", "-no-snapshot", "-netdelay", "none",
                "-netspeed", "full", "-no-audio"]
        if not window:
            args.append("-no-window")
        say("启动模拟器（%s，端口 %d）…" % (name, port))
        say("启动日志：%s" % log_path())
        fp = None
        try:
            fp = open(str(log_path()), "ab")
        except Exception:
            fp = None
        try:
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0) | _hide()) if os.name == "nt" else 0
            _PROC = subprocess.Popen(args, env=_env(), stdin=subprocess.DEVNULL,
                                     stdout=fp if fp else subprocess.DEVNULL,
                                     stderr=subprocess.STDOUT if fp else subprocess.DEVNULL,
                                     creationflags=flags)
        except Exception as exc:
            say("启动失败：%s" % exc)
            return False, logs
        finally:
            if fp is not None:
                try:
                    fp.close()
                except Exception:
                    pass
    # 兜底：万一 netsimd.exe 改名失败（被占用或用户还原），emulator 仍会拉起它，
    # 那就把那个控制台窗口找出来隐藏掉。
    try:
        threading.Thread(target=watch_console_windows, args=(40.0, say),
                         daemon=True).start()
    except Exception:
        pass
    # 进程活过 20 秒才算真的起来了；立刻退出就是环境问题，把日志尾部打给用户看
    t0 = time.time()
    while time.time() - t0 < 20:
        if _PROC is not None and _PROC.poll() is not None:
            say("模拟器启动后立即退出（代码 %s），日志尾部：" % _PROC.returncode)
            for ln in tail_log(14):
                say("  " + ln)
            if hid and restore_netsimd():
                say("已把 netsimd.exe 改回去（这台机器上它缺席时起不来），再点一次「启动」。")
            return False, logs
        time.sleep(0.5)
    if not wait:
        return True, logs
    ok, _more = wait_boot(port, timeout=timeout, on_log=say)  # say 已把 more 收进 logs
    return ok, logs


def _kill_runtime_processes() -> None:
    """兜底结束内置模拟器进程（只匹配本软件 runtime 目录下的 emulator/qemu）。

    App 重启后 `_PROC` 会丢失，此时 `adb emu kill` 可能无效；按可执行文件路径
    匹配可避免误杀 MuMu/雷电等第三方模拟器。
    """
    if os.name != "nt":
        return
    try:
        root = os.path.normcase(os.path.abspath(str(emu_dir())))
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='qemu-system-x86_64.exe' OR Name='emulator.exe'\" | "
             "ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }"],
            capture_output=True, text=True, timeout=20, creationflags=_hide())
        for line in (ps.stdout or "").splitlines():
            pid_s, _, path = line.partition("|")
            pid_s = pid_s.strip()
            path = path.strip()
            if not pid_s.isdigit() or not path:
                continue
            exe = os.path.normcase(os.path.abspath(path))
            if exe == root or exe.startswith(root + os.sep):
                try:
                    subprocess.run(["taskkill", "/PID", pid_s, "/T", "/F"],
                                   capture_output=True, timeout=10, creationflags=_hide())
                except Exception:
                    pass
    except Exception:
        pass


def stop(port: int = AVD_PORT, on_log: Optional[Log] = None,
         kill_server: bool = True) -> bool:
    global _PROC
    say = on_log or (lambda m: None)
    with _LOCK:
        try:
            if _PROC is not None and _PROC.poll() is None:
                _PROC.terminate()
                try:
                    _PROC.wait(timeout=10)
                except Exception:
                    _PROC.kill()
            _PROC = None
        except Exception:
            pass
    adb = device.adb_path()
    if adb:
        try:
            subprocess.run([adb, "-s", serial(port), "emu", "kill"],
                           capture_output=True, timeout=15, creationflags=_hide())
        except Exception:
            pass
        if kill_server:
            try:
                subprocess.run([adb, "kill-server"], capture_output=True, timeout=15,
                               creationflags=_hide())
            except Exception:
                pass
    time.sleep(1.5)
    if is_running(port):
        # 旧会话里启动的模拟器 `_PROC` 已丢失，adb emu kill 也可能无效：按路径结束内置进程
        _kill_runtime_processes()
        for _ in range(12):
            if not is_running(port):
                break
            time.sleep(0.5)
    ok = not is_running(port)
    say("模拟器已停止" if ok else "模拟器仍在运行，可用任务管理器结束 qemu-system-x86_64")
    return ok


def screencap(port: int = AVD_PORT) -> Optional[bytes]:
    """截取模拟器画面（PNG 字节）。"""
    adb = device.adb_path()
    if not adb:
        return None
    try:
        p = subprocess.run([adb, "-s", serial(port), "exec-out", "screencap", "-p"],
                           capture_output=True, timeout=12, creationflags=_hide())
        data = p.stdout or b""
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return data
    except Exception:
        pass
    return None


def screenshot_to(path, port: int = AVD_PORT) -> bool:
    data = screencap(port)
    if not data:
        return False
    try:
        Path(path).write_bytes(data)
        return True
    except Exception:
        return False


def tap(x: int, y: int, port: int = AVD_PORT) -> bool:
    adb = device.adb_path()
    if not adb:
        return False
    try:
        subprocess.run([adb, "-s", serial(port), "shell", "input", "tap", str(x), str(y)],
                       capture_output=True, timeout=20, creationflags=_hide())
        return True
    except Exception:
        return False


def key(code: str, port: int = AVD_PORT) -> bool:
    """按键：back / home / enter / 数字键码等。"""
    adb = device.adb_path()
    if not adb:
        return False
    try:
        subprocess.run([adb, "-s", serial(port), "shell", "input", "keyevent", str(code)],
                       capture_output=True, timeout=20, creationflags=_hide())
        return True
    except Exception:
        return False


def text(s: str, port: int = AVD_PORT) -> bool:
    """往当前焦点输入框输入文字（adb input text 只支持 ASCII，空格转 %s）。"""
    adb = device.adb_path()
    if not adb:
        return False
    safe = str(s).replace(" ", "%s")
    if not safe:
        return False
    try:
        subprocess.run([adb, "-s", serial(port), "shell", "input", "text", safe],
                       capture_output=True, timeout=25, creationflags=_hide())
        return True
    except Exception:
        return False


def status(port: int = AVD_PORT) -> Dict[str, object]:
    if has_emulator():
        ok_acc, desc = accel_check()
    else:
        ok_acc, desc = False, "还没安装内置模拟器"
    return {
        "installed": ready(),
        "emulator": has_emulator(),
        "sysimg": has_sysimg(),
        "running": is_running(port),
        "serial": serial(port),
        "root": str(root_dir()),
        "disk_free_gb": round(disk_free_gb(), 1),
        "accel": bool(ok_acc),
        "accel_desc": desc,
        "log": str(log_path()),
        "cores": _auto_cores(),
    }