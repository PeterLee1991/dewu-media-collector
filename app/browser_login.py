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
    """打开浏览器等用户登录，抓到可用 token 后返回 headers。"""
    from . import device

    logs: List[str] = []

    def say(msg: str) -> None:
        logs.append(msg)
        if on_status:
            try:
                on_status(msg)
            except Exception:
                pass

    name, exe = find_browser()
    if not exe:
        return None, "本机没找到 Edge/Chrome，可改用「从手机/模拟器抓取」或手工粘贴。"
    port = _free_port()
    prof = Path(profile_dir or (Path(__file__).resolve().parent.parent / "data" / "browser"))
    try:
        prof.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    say("用 %s 打开登录页…" % name)
    args = [exe, "--remote-debugging-port=%d" % port,
            "--user-data-dir=" + str(prof), "--no-first-run",
            "--no-default-browser-check", "--deny-permission-prompts",
            "--disable-blink-features=AutomationControlled", LOGIN_URL]
    try:
        proc = subprocess.Popen(args, creationflags=_hide())
    except Exception as e:
        return None, "浏览器启动失败：%s" % e

    ws_url = ""
    pages: List[Dict[str, Any]] = []
    for _ in range(40):
        time.sleep(1.0)
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port,
                                        timeout=3) as r:
                pages = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            continue
        cand = [t for t in pages if t.get("type") == "page"
                and "dewu.com" in str(t.get("url") or "")]
        if cand:
            ws_url = str(cand[0].get("webSocketDebuggerUrl") or "")
            break
    if not ws_url:
        try:
            proc.terminate()
        except Exception:
            pass
        return None, "\n".join(logs + ["浏览器没起来（端口 %d 没响应）" % port])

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
    deadline = time.time() + max(30, int(timeout))
    headers: Optional[Dict[str, str]] = None
    last_hint = 0.0
    tried = ""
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
        cookies: List[Dict[str, Any]] = []
        storage: Dict[str, str] = {}
        try:
            res = device.cdp_call(ws_url, "Storage.getCookies")
            cookies = (res or {}).get("cookies") or []
        except Exception:
            # 页面里的 target 失效就重连一次
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port,
                                            timeout=3) as r:
                    pages = json.loads(r.read().decode("utf-8", "replace"))
                cand = [t for t in pages if t.get("type") == "page"
                        and "dewu.com" in str(t.get("url") or "")]
                if cand:
                    ws_url = str(cand[0].get("webSocketDebuggerUrl") or "")
            except Exception:
                pass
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
    try:
        proc.terminate()
    except Exception:
        pass
    if not headers:
        return None, "\n".join(logs + ["超时没等到可用登录态。"])
    say("凭证已就绪")
    return headers, "\n".join(logs)
