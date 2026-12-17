# -*- coding: utf-8 -*-
"""浏览器登录：打开系统 Edge/Chrome，用户自己登录一次，程序读登录态。

为什么用 creator.dewu.com：它是得物唯一有网页登录入口的地方（手机号+验证码或
密码）。登录后 cookie / localStorage 里的 token 与 App 内 WebView 同一套账号体系，
可直接用于 app.dewu.com 的作品接口。

实现走 Chrome DevTools Protocol（自己发 WebSocket，零第三方依赖）：
  msedge.exe --remote-debugging-port=N --user-data-dir=<data/browser>
  → /json/list 拿页面 → Storage.getCookies（能读 httpOnly）+ Runtime.evaluate
不需要 root、不需要抓包、不需要装证书，也不依赖 playwright。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

LOGIN_URL = "https://creator.dewu.com/"
VERIFY_URL = "https://app.dewu.com/sns-rec/v1/uhomepage/contents?userId=%s&pageSize=2"

BROWSERS: List[Tuple[str, str]] = [
    ("Edge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ("Edge", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ("Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ("Chrome", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


def find_browser() -> Tuple[str, str]:
    for name, p in BROWSERS:
        if os.path.exists(p):
            return name, p
    return "", ""


def _jwt_payload(tok: str) -> Dict[str, Any]:
    parts = (tok or "").split(".")
    if len(parts) < 2:
        return {}
    s = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(s).decode("utf-8", "replace"))
    except Exception:
        return {}


def _hide() -> int:
    return 0x08000000 if os.name == "nt" else 0


def _free_port() -> int:
    import socket as _s
    s = _s.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def process_integrity_rid() -> Optional[int]:
    """当前进程的完整性级别 RID：Low=0x1000 / Medium=0x2000 / High=0x3000。

    Windows 上可执行文件若继承了 Low 完整性标签（例如目录带
    `Mandatory Label\\Low Mandatory Level`），双击运行时进程也会是 Low，
    它启动的 Edge/Chrome 渲染进程会被系统拦死（页面空白、Crashpad dump）。
    非 Windows 或读取失败返回 None。
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.HANDLE)]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                 ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD)]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        class SID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

        class TOKEN_MANDATORY_LABEL(ctypes.Structure):
            _fields_ = [("Label", SID_AND_ATTRIBUTES)]

        TOKEN_QUERY = 0x0008
        TokenIntegrityLevel = 25
        h_token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
                kernel32.GetCurrentProcess(), TOKEN_QUERY,
                ctypes.byref(h_token)):
            return None
        try:
            need = wintypes.DWORD(0)
            advapi32.GetTokenInformation(h_token, TokenIntegrityLevel,
                                         None, 0, ctypes.byref(need))
            if not need.value:
                return None
            buf = ctypes.create_string_buffer(need.value)
            if not advapi32.GetTokenInformation(
                    h_token, TokenIntegrityLevel, buf, need.value,
                    ctypes.byref(need)):
                return None
            tml = ctypes.cast(buf, ctypes.POINTER(TOKEN_MANDATORY_LABEL)).contents
            p_count = advapi32.GetSidSubAuthorityCount(tml.Label.Sid)
            if not p_count:
                return None
            count = int(p_count.contents.value)
            if count <= 0:
                return None
            p_rid = advapi32.GetSidSubAuthority(tml.Label.Sid, count - 1)
            if not p_rid:
                return None
            return int(p_rid.contents.value)
        finally:
            kernel32.CloseHandle(h_token)
    except Exception:
        return None


def _page_targets(port: int) -> Optional[List[Dict[str, Any]]]:
    """CDP 的 /json/list；端口还没起来时返回 None。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port,
                                    timeout=2) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data if isinstance(data, list) else None
    except Exception:
        return None


def _kill_proc_tree(proc: Any) -> None:
    """结束本次拉起的浏览器及其子进程。"""
    if proc is None:
        return
    pid = getattr(proc, "pid", None)
    if pid and os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=10,
                           creationflags=_hide())
        except Exception:
            pass
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass


def _kill_profile_browsers(prof: Path) -> None:
    """只结束用本软件专用配置目录的 Edge/Chrome，清掉上次残留的卡死进程。"""
    if os.name != "nt":
        return
    ps = (
        "$needle=[Environment]::GetEnvironmentVariable('DEWU_BROWSER_PROFILE');"
        "if(-not $needle){exit 0};"
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($needle,[StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    env = dict(os.environ)
    env["DEWU_BROWSER_PROFILE"] = str(prof)
    try:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive",
                        "-Command", ps], env=env, capture_output=True,
                       timeout=15, creationflags=_hide())
    except Exception:
        pass


def _wait_login_page(device: Any, port: int, timeout: float) -> Tuple[str, str]:
    """等登录页真正能响应脚本；渲染进程崩溃时 Chrome 仍会留着空白 target，
    所以必须用 Runtime.evaluate 探活，不能只看 /json/list 里的 URL。
    若命令行 URL 没被浏览器打开（例如停在 about:blank），用 Page.navigate 补一次。
    """
    deadline = time.time() + max(4.0, timeout)
    last_nav = 0.0
    while time.time() < deadline:
        pages = _page_targets(port)
        if pages is not None:
            pts = [t for t in pages if t.get("type") == "page"]
            good = [t for t in pts
                    if "dewu.com" in str(t.get("url") or "")]
            if not good:
                good = [t for t in pts
                        if not str(t.get("url") or "").startswith(
                            ("chrome-extension:", "extension:", "devtools:"))]
            if good:
                ws = str(good[0].get("webSocketDebuggerUrl") or "")
                if ws:
                    try:
                        href = device.cdp_eval(ws, "location.href", timeout=3)
                    except Exception:
                        href = ""
                    if isinstance(href, str) and "dewu.com" in href:
                        return ws, ""
                    if isinstance(href, str) and time.time() - last_nav >= 4.0:
                        last_nav = time.time()
                        try:
                            device.cdp_call(ws, "Page.navigate",
                                            {"url": LOGIN_URL}, timeout=3)
                        except Exception:
                            pass
        time.sleep(0.5)
    return "", "页面无响应或停在空白页"


def verify_token(token: str, user_id: str = "") -> Tuple[bool, str]:
    """打一次作品接口，200 才算真可用。"""
    from .device import FIXED_HEADERS
    uid = str(user_id or _jwt_payload(token).get("userId") or "")
    if not uid:
        return False, "token 里取不到 userId"
    h = dict(FIXED_HEADERS)
    h["x-auth-token"] = token
    try:
        r = requests.get(VERIFY_URL % uid, headers=h, timeout=15)
        d = r.json()
    except Exception as e:
        return False, "验证请求失败：%s" % str(e)[:80]
    if d.get("code") == 200:
        n = len((d.get("data") or {}).get("list") or [])
        return True, "验证通过（作品接口返回 %d 篇）" % n
    return False, "接口返回 %s %s" % (d.get("code"), d.get("msg") or "")


def verify_headers(h: Dict[str, str], user_id: str = "") -> Tuple[bool, str]:
    """用一整套真实请求头打一次作品接口，code==200 才算通过。

    这条才是能采数据的凭证：页面自己发的 XHR 带 sks / sign 等 App 端签名，
    光有 cookie 里的 token 一定回 700「请先登录」。
    """
    from .device import FIXED_HEADERS
    hh = dict(FIXED_HEADERS)
    hh.update({str(k): str(v) for k, v in (h or {}).items()})
    low = {k.lower(): v for k, v in hh.items()}
    tok = low.get("x-auth-token", "")
    uid = str(user_id or low.get("x-user-id", "") or _jwt_payload(tok).get("userId") or "")
    if not uid:
        return False, "请求头里取不到 userId"
    try:
        r = requests.get(VERIFY_URL % uid, headers=hh, timeout=15)
        d = r.json()
    except Exception as e:
        return False, "验证请求失败：%s" % str(e)[:80]
    if d.get("code") == 200:
        n = len((d.get("data") or {}).get("list") or [])
        return True, "验证通过（作品接口返回 %d 篇）" % n
    return False, "接口返回 %s %s" % (d.get("code"), (d.get("msg") or "")[:40])

def _candidates(cookies: List[Dict[str, Any]], storage: Dict[str, str]
                ) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for c in cookies or []:
        name = str(c.get("name") or "")
        val = str(c.get("value") or "")
        if len(val) < 20:
            continue
        if name in ("x-auth-token", "duToken", "du-token", "X-Auth-Token"):
            out.append((name, val))
    for k, v in (storage or {}).items():
        if len(str(v or "")) < 20:
            continue
        if any(w in k.lower() for w in ("token", "auth", "ticket")):
            out.append(("ls:" + k, str(v)))
    seen = set()
    uniq: List[Tuple[str, str]] = []
    for k, v in out:
        if v in seen:
            continue
        seen.add(v)
        uniq.append((k, v))
    return uniq


def login_and_grab(timeout: int = 300,
                   on_status: Optional[Callable[[str], None]] = None,
                   profile_dir: Optional[str] = None) -> Tuple[Optional[Dict[str, str]], str]:
    """打开浏览器等用户登录，抓到可用 token 后返回 headers。

    Edge/Chrome 渲染进程偶尔首次启动就崩溃，CDP 里只剩一个空白 target，
    /json/list 却仍会响应。这里用 Runtime.evaluate 探活，打不开或中途崩溃就
    自动重启（最多 3 次），浏览器 stderr 写入 data/logs/browser-login.log。
    """
    from . import device

    logs: List[str] = []

    def say(msg: str) -> None:
        logs.append(msg)
        if on_status:
            try:
                on_status(msg)
            except Exception:
                pass

    rid = process_integrity_rid()
    if rid is not None and rid < 0x2000:
        try:
            from .config import BASE_DIR
            where = str(BASE_DIR)
        except Exception:
            where = ""
        say("当前程序以低完整性级别（Low，0x%x）运行，Windows 会拦截它启动的 "
            "Edge/Chrome 渲染进程，登录页会空白或崩溃。原因是程序所在目录带 Low "
            "完整性标签%s。请把便携版解压到桌面或其他普通目录后再运行；"
            "或用管理员身份执行：icacls \"<程序目录>\" /setintegritylevel "
            "\"(OI)(CI)M\" /T"
            % (rid, ("（当前目录：%s）" % where) if where else ""))
        return None, "\n".join(logs)

    name, exe = find_browser()
    if not exe:
        return None, "本机没找到 Edge/Chrome，可改用「从手机/模拟器抓取」或手工粘贴。"
    try:
        from .config import DATA_DIR, LOG_DIR, ensure_dirs
        ensure_dirs()
        prof = Path(profile_dir) if profile_dir else (DATA_DIR / "browser")
        log_path = LOG_DIR / "browser-login.log"
    except Exception:
        prof = Path(profile_dir or (Path(__file__).resolve().parent.parent / "data" / "browser"))
        log_path = prof.parent / "browser-login.log"
    try:
        prof.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return None, "创建浏览器配置目录失败：%s" % e

    deadline = time.time() + max(30, int(timeout))
    max_attempts = 3
    headers: Optional[Dict[str, str]] = None
    last_reason = ""

    for attempt in range(1, max_attempts + 1):
        if time.time() >= deadline:
            break
        if attempt == 1:
            say("用 %s 打开登录页…" % name)
        else:
            say("登录页异常，正在重新打开 %s（第 %d 次）…" % (name, attempt))

        # 上次尝试残留的专用浏览器可能占着同一个配置目录，先清掉
        _kill_profile_browsers(prof)
        time.sleep(0.35)
        port = _free_port()
        args = [exe, "--remote-debugging-port=%d" % port,
                "--user-data-dir=" + str(prof), "--no-first-run",
                "--no-default-browser-check", "--deny-permission-prompts",
                "--disable-blink-features=AutomationControlled",
                "--disable-gpu", "--new-window", LOGIN_URL]
        logf = None
        proc = None
        try:
            if log_path.exists() and log_path.stat().st_size > 2_000_000:
                log_path.write_text("", encoding="utf-8")
            logf = open(log_path, "ab")
            proc = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT,
                                    creationflags=_hide())
        except Exception as e:
            last_reason = "浏览器启动失败：%s" % e
            say(last_reason)
        finally:
            try:
                if logf is not None:
                    logf.close()
            except Exception:
                pass
        if proc is None:
            time.sleep(0.5)
            continue

        ws_url, reason = _wait_login_page(
            device, port, timeout=min(18.0, max(5.0, deadline - time.time() - 5)))
        if not ws_url:
            last_reason = reason
            say("登录页没起来（%s），重启浏览器重试…" % reason)
            _kill_proc_tree(proc)
            continue
        try:
            device.cdp_call(ws_url, "Page.bringToFront", timeout=2)
        except Exception:
            pass

        # 并行监听页面自己发出的 XHR：登录后的请求头里有 sks 签名，那才是能用的凭证
        import queue as _queue
        import threading as _threading

        state: Dict[str, Any] = {"h": {}, "u": "", "k": ""}
        frames: "_queue.Queue[str]" = _queue.Queue()

        def _reader() -> None:
            try:
                sock = device._ws_open(ws_url, 12)
                device._ws_send(sock, json.dumps({"id": 1, "method": "Network.enable",
                                                  "params": {}}))
                device._ws_send(sock, json.dumps({"id": 2, "method": "Page.enable",
                                                  "params": {}}))
            except Exception:
                return
            while True:
                try:
                    frames.put(device._ws_read(sock))
                except Exception:
                    return

        _threading.Thread(target=_reader, daemon=True).start()

        def _drain() -> None:
            """把已到达的 CDP 事件过一遍，挑出带 token + 签名的业务请求头。"""
            for _ in range(300):
                try:
                    raw = frames.get_nowait()
                except _queue.Empty:
                    return
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if msg.get("method") != "Network.requestWillBeSent":
                    continue
                req = (msg.get("params") or {}).get("request") or {}
                url = str(req.get("url") or "")
                if "dewu.com" not in url:
                    continue
                hdr = {str(k): str(v) for k, v in (req.get("headers") or {}).items()}
                low = {k.lower(): v for k, v in hdr.items()}
                if not low.get("x-auth-token"):
                    continue
                if not any(k in low for k in ("sks", "sign", "skc", "adi", "ltk", "appid")):
                    continue
                state["h"] = hdr
                state["u"] = url
                state["k"] = (low.get("sks") or low.get("sign") or "")[:24] + low.get("x-auth-token", "")[-12:]

        say("请在这个窗口里用手机号+验证码登录（登录后自动继续，窗口可留可关）")
        say("已在监听页面请求：登录后直接取带签名的真实请求头")
        last_hint = 0.0
        tried = ""
        aborted = False
        user_closed = False
        last_alive = time.time()
        misses = 0

        while time.time() < deadline:
            _drain()
            if state["h"] and state["k"] != tried:
                tried = state["k"]
                ok, msg = verify_headers(state["h"])
                if ok:
                    headers = dict(state["h"])
                    say("拿到真实请求头（%s），%s" % (state["u"].split("?")[0][-46:], msg))
                    break
                say("页面请求头暂不可用（%s），继续等登录…" % msg[:50])

            if time.time() - last_alive >= 4.0:
                last_alive = time.time()
                pages_now = _page_targets(port)
                if pages_now is not None:
                    pts = [t for t in pages_now if t.get("type") == "page"]
                    dpages = [t for t in pts if "dewu.com" in str(t.get("url") or "")]
                    live = False
                    if dpages:
                        pws = str(dpages[0].get("webSocketDebuggerUrl") or ws_url)
                        try:
                            href = device.cdp_eval(pws, "location.href", timeout=2.0)
                            live = "dewu.com" in str(href or "")
                        except Exception:
                            live = False
                    if live:
                        misses = 0
                    elif not pts:
                        user_closed = True
                        say("浏览器窗口已关闭，登录已取消")
                        break
                    else:
                        misses += 1
                        if misses >= 2:
                            aborted = True
                            last_reason = "登录页面已关闭或渲染进程崩溃"
                            say("登录页面失效，正在重新打开…")
                            break
                elif proc.poll() is not None:
                    user_closed = True
                    say("浏览器窗口已关闭，登录已取消")
                    break

            cookies: List[Dict[str, Any]] = []
            storage: Dict[str, str] = {}
            try:
                res = device.cdp_call(ws_url, "Storage.getCookies")
                cookies = (res or {}).get("cookies") or []
            except Exception:
                # 页面里的 target 失效就重连一次
                pages = _page_targets(port) or []
                cand = [t for t in pages if t.get("type") == "page"
                        and "dewu.com" in str(t.get("url") or "")]
                if cand:
                    ws_url = str(cand[0].get("webSocketDebuggerUrl") or "")
                time.sleep(2.0)
                continue
            try:
                raw = device.cdp_eval(
                    ws_url, "JSON.stringify(Object.assign({}, localStorage))")
                storage = json.loads(raw or "{}")
            except Exception:
                pass
            cands = _candidates(cookies, storage)
            if not cands and time.time() - last_hint > 10:
                say("等待登录中…（已读到 %d 个 cookie）" % len(cookies))
                last_hint = time.time()
            for cname, tok in cands:
                ok, msg = verify_token(tok)
                if ok:
                    from .device import FIXED_HEADERS
                    h = dict(FIXED_HEADERS)
                    h["x-auth-token"] = tok
                    du = next((c["value"] for c in cookies
                               if c.get("name") == "duToken"), "")
                    if du:
                        h["duToken"] = str(du)
                    headers = h
                    say("抓到 %s，%s" % (cname, msg))
                    break
                if time.time() - last_hint > 10:
                    say("还没检测到可用登录态（%s）" % msg[:40])
                    last_hint = time.time()
            if headers:
                break
            time.sleep(2.0)

        _kill_proc_tree(proc)
        if headers:
            say("凭证已就绪")
            return headers, "\n".join(logs)
        if user_closed:
            return None, "\n".join(logs)
        if aborted and attempt < max_attempts and time.time() + 10 < deadline:
            continue
        if not aborted:
            break

    if not headers:
        if time.time() >= deadline:
            tail = "超时没等到可用登录态。"
        elif last_reason:
            tail = "没能打开可用的登录页（%s）。" % last_reason
        else:
            tail = "没有拿到可用登录态。"
        logs.append(tail)
        logs.append("浏览器日志：%s" % log_path)
        return None, "\n".join(logs)
    return headers, "\n".join(logs)
