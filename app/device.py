# -*- coding: utf-8 -*-
"""设备桥：探测 Android 设备/模拟器，从得物 App 的 WebView 自动抓凭证。

为什么这样抓：得物 App 的 WebView 没关 devtools（webview_devtools_remote_<pid>），
而 duToken / x-auth-token 就在该 WebView 的 document.cookie 里。
用 adb forward + CDP Runtime.evaluate 读一次就能拿到完整请求头，
不需要 root、不装 Frida、不破 SSL Pinning、不抓包。

依赖：只要求 adb（内置在 vendor/adb，或系统 PATH / android-sdk 里）。
CDP 的 WebSocket 用本文件内的极简实现，不引入第三方库。
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PKG = "com.shizhuang.duapp"

# 设备/App 常量头：不随登录态变化
FIXED_HEADERS = {
    "appId": "h5",
    "platform": "android",
    "appVersion": "6.3.0",
    "ua": "duapp/6.3.0(android;14)",
    "deviceTrait": "sdk_gphone64_x86_64",
    "isProxy": "0",
    "isRoot": "0",
    "emu": "1",
    "channel": "google",
    "User-Agent": ("Mozilla/5.0 (Linux; Android 14; sdk_gphone64_x86_64 Build/UE1A.230829.050; wv) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.0.0 "
                   "Mobile Safari/537.36/duapp/6.3.0(android;14)"),
}

# 常见模拟器安装位置（用于"检测到但没连上"时的引导）
EMU_PATHS = [
    ("MuMu 12", [r"C:\Program Files\Netease\MuMuPlayer-12.0", r"D:\Program Files\Netease\MuMuPlayer-12.0",
                 r"C:\Program Files\Netease\MuMuPlayer-6.0", r"D:\MuMuPlayer-12.0"], r"shell\MuMuPlayer.exe"),
    ("MuMu 6", [r"C:\Program Files\Netease\MuMu", r"D:\Program Files\Netease\MuMu"], r"emulator\MuMuPlayer.exe"),
    ("雷电 9", [r"C:\LDPlayer\LDPlayer9", r"D:\LDPlayer\LDPlayer9", r"D:\leidian\LDPlayer9"], r"dnplayer.exe"),
    ("雷电 5", [r"C:\LDPlayer\LDPlayer5", r"D:\LDPlayer\LDPlayer5"], r"dnplayer.exe"),
    ("BlueStacks 5", [r"C:\Program Files\BlueStacks_nxt", r"D:\Program Files\BlueStacks_nxt"], r"HD-Player.exe"),
    ("夜神", [r"C:\Program Files\Nox", r"D:\Nox", r"D:\Program Files\Nox"], r"bin\Nox.exe"),
    ("逍遥", [r"C:\Program Files\Microvirt\MEmu", r"D:\Microvirt\MEmu"], r"MEmu.exe"),
    ("WSA", [r"C:\Program Files\WindowsApps"], r"MicrosoftCorporationII.WindowsSubsystemForAndroid"),
]


def _hide() -> int:
    if os.name == "nt":
        return 0x08000000  # CREATE_NO_WINDOW
    return 0


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(os.path.dirname(os.path.abspath(sys.executable)))
    return Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def adb_path() -> str:
    """先找随包内置的 adb，再找 PATH，最后找 android-sdk。"""
    cands: List[Path] = []
    base = app_dir()
    meipass = getattr(sys, "_MEIPASS", "")
    for root in [base, Path(meipass) if meipass else base]:
        cands.append(root / "vendor" / "adb" / "adb.exe")
        cands.append(root / "_adb" / "adb.exe")
    for p in cands:
        if p.exists():
            return str(p)
    exe = shutil.which("adb")
    if exe:
        return exe
    for p in [r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
              r"C:\LDPlayer\LDPlayer9\adb.exe", r"D:\LDPlayer\LDPlayer9\adb.exe",
              r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe"]:
        if os.path.exists(p):
            return p
    return ""


def adb_ok() -> bool:
    return bool(adb_path())


def _adb(serial: str, *args: str, timeout: int = 40) -> Tuple[int, str]:
    exe = adb_path()
    if not exe:
        return 1, "找不到 adb"
    cmd = [exe] + (["-s", serial] if serial else []) + [str(a) for a in args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, creationflags=_hide())
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 1, "adb 超时"
    except Exception as e:
        return 1, str(e)


def devices() -> List[Dict[str, str]]:
    """adb devices -l，返回可用的已连接设备。"""
    rc, out = _adb("", "devices", "-l", timeout=15)
    if rc != 0 and "adb" in out:
        return []
    res: List[Dict[str, str]] = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        info = {"serial": serial, "state": state, "model": "", "android": "", "pkg": ""}
        for kv in parts[2:]:
            if ":" in kv:
                k, _, v = kv.partition(":")
                if k in ("model", "device", "product"):
                    info["model"] = v.replace("_", " ")
        if state == "device":
            rc2, ver = _adb(serial, "shell", "getprop", "ro.build.version.release", timeout=15)
            info["android"] = ver.strip() if rc2 == 0 else ""
            rc3, pk = _adb(serial, "shell", "pm", "path", PKG, timeout=15)
            info["pkg"] = "已装" if "package:" in (pk or "") else ""
        res.append(info)
    return res


def emulators() -> List[Dict[str, str]]:
    """扫描本机已安装的模拟器（只检测，不启动）。"""
    out: List[Dict[str, str]] = []
    for name, paths, rel in EMU_PATHS:
        for p in paths:
            exe = Path(p) / rel
            if exe.exists():
                out.append({"name": name, "path": str(exe), "dir": p})
                break
    return out


# ---------------- 极简 WebSocket（CDP 用，零依赖） ----------------

def _ws_open(ws_url: str, timeout: float = 10.0) -> socket.socket:
    m = re.match(r"wss?://([^/:]+)(?::(\d+))?(/.*)?$", ws_url)
    if not m:
        raise RuntimeError("bad ws url: %s" % ws_url)
    host = m.group(1)
    port = int(m.group(2) or (443 if ws_url.startswith("wss") else 80))
    path = m.group(3) or "/"
    s = socket.create_connection((host, port), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
           "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
           "Sec-WebSocket-Version: 13\r\n\r\n") % (path, host, port, key)
    s.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    head = buf.split(b"\r\n\r\n")[0].decode("latin-1", "replace")
    if "101" not in head.split("\r\n")[0]:
        s.close()
        raise RuntimeError("ws handshake failed: %s" % head.split("\r\n")[0])
    return s


def _ws_send(s: socket.socket, text: str) -> None:
    data = text.encode("utf-8")
    n = len(data)
    hdr = bytearray([0x81])
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr += struct.pack("!H", n)
    else:
        hdr.append(0x80 | 127)
        hdr += struct.pack("!Q", n)
    mask = os.urandom(4)
    hdr += mask
    body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    s.sendall(bytes(hdr) + body)


def _ws_read(s: socket.socket) -> str:
    def _recvn(n: int) -> bytes:
        b = b""
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c:
                raise RuntimeError("ws closed")
            b += c
        return b

    pieces: List[bytes] = []
    while True:
        h = _recvn(2)
        fin = h[0] & 0x80
        op = h[0] & 0x0F
        ln = h[1] & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", _recvn(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", _recvn(8))[0]
        payload = _recvn(ln) if ln else b""
        if op == 0x9:  # ping -> pong
            s.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
            continue
        if op == 0x8:
            raise RuntimeError("ws closed by peer")
        pieces.append(payload)
        if fin:
            return b"".join(pieces).decode("utf-8", "replace")


def cdp_call(ws_url: str, method: str, params: Optional[Dict[str, Any]] = None,
             timeout: float = 12.0) -> Any:
    """连一个 CDP target，调一次任意方法，返回 result。"""
    s = _ws_open(ws_url, timeout)
    try:
        _ws_send(s, json.dumps({"id": 1, "method": method,
                                "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = _ws_read(s)
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("id") != 1:
                continue
            if msg.get("error"):
                raise RuntimeError(str(msg["error"])[:200])
            return msg.get("result")
        raise RuntimeError("CDP 超时")
    finally:
        try:
            s.close()
        except Exception:
            pass


def cdp_eval(ws_url: str, expr: str, timeout: float = 12.0) -> Any:
    """跑一次 Runtime.evaluate，返回 returnByValue 的结果。"""
    res = cdp_call(ws_url, "Runtime.evaluate",
                   {"expression": expr, "returnByValue": True,
                    "awaitPromise": False}, timeout)
    return (res or {}).get("result", {}).get("value")


# ---------------- adb forward / devtools 枚举 ----------------

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def list_sockets(serial: str) -> List[str]:
    """找 WebView 的 devtools unix socket 名。"""
    rc, out = _adb(serial, "shell", "cat", "/proc/net/unix", timeout=20)
    if rc != 0:
        rc, out = _adb(serial, "shell", "su", "-c", "cat /proc/net/unix", timeout=20)
    names: List[str] = []
    for line in (out or "").splitlines():
        m = re.search(r"(@?\S*webview_devtools_remote_\d+)", line)
        if m:
            nm = m.group(1)
            if nm not in names:
                names.append(nm)
    return names


def forward_abstract(serial: str, sock_name: str) -> Tuple[int, str]:
    port = _free_port()
    name = sock_name[1:] if sock_name.startswith("@") else sock_name
    rc, out = _adb(serial, "forward", "tcp:%d" % port, "localabstract:%s" % name, timeout=20)
    return (port if rc == 0 else 0), out.strip()


def cdp_targets(port: int, timeout: float = 6.0) -> List[Dict[str, Any]]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return [t for t in data if isinstance(t, dict) and t.get("webSocketDebuggerUrl")]
    except Exception:
        return []


# ---------------- 凭证抓取 ----------------

FALLBACK_PAGE = "https://m.dewu.com/rn-activity/community-share?trendId=306737863"


def launch_app(serial: str) -> str:
    rc, out = _adb(serial, "shell", "monkey", "-p", PKG,
                  "-c", "android.intent.category.LAUNCHER", "1", timeout=25)
    return "已尝试启动得物" if rc == 0 else out[:120]


BROWSER_ACTIVITY = PKG + "/com.shizhuang.duapp.modules.web.ui.BrowserActivity"


def open_app_webview(serial: str, url: str) -> str:
    """在得物 App 自带 WebView 里打开 H5 页，不要用系统浏览器。

    系统浏览器（Chrome）没有得物的登录态，打开的页面抓不到 x-auth-token；
    得物内置的 BrowserActivity 用 `--es loadUrl <url>` 接收地址，页面会在
    App 进程的 WebView 里加载，CDP 才能截到带登录态的 H5 请求头。
    BrowserActivity 未导出，需要模拟器 adb root 后才能显式启动。
    """
    _adb(serial, "root", timeout=15)
    time.sleep(1.0)
    rc, out = _adb(serial, "shell", "am", "start", "-n", BROWSER_ACTIVITY,
                   "--es", "loadUrl", url, timeout=25)
    txt = (out or "").strip().replace("\r", "")
    bad = (rc != 0 or "Error" in txt or "Exception" in txt
           or "Permission Denial" in txt or "does not exist" in txt)
    if bad:
        return "在得物内置 WebView 打开页面失败：%s" % (txt[:120] or ("adb rc=%s" % rc))
    return "已在得物内置 WebView 打开 H5 页"


def open_url(serial: str, url: str) -> str:
    """兼容旧名字：一律走 App 内置 WebView，不打开系统浏览器。"""
    return open_app_webview(serial, url)


def _parse_cookie(ck: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in (ck or "").split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        k, _, v = part.partition("=")
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if "%" in v:
            try:
                v = urllib.request.unquote(v)
            except Exception:
                pass
        out.setdefault(k, v)
    return out


def build_headers(cookie_str: str) -> Dict[str, str]:
    """从 cookie 串拼出可直接用的请求头。缺 x-auth-token 就报错。"""
    ck = _parse_cookie(cookie_str)
    du = ck.get("duToken") or ck.get("dutoken") or ""
    token = ck.get("x-auth-token") or ck.get("x-auth-Token") or du
    if not token:
        raise RuntimeError("cookie 里既没有 x-auth-token 也没有 duToken（可能还没登录）")
    h = dict(FIXED_HEADERS)
    h["x-auth-token"] = token
    if du:
        h["duToken"] = du
    return h


# ---------------- 从 App 私有目录直读登录态（需要 root，模拟器默认可用） ----------------
# 得物把登录态写在 files/mmkv/du_account 里，MMKV 默认不加密，是明文 key-value。
# 比 WebView cookie 稳：H5 页面没加载成功时 WebView 里根本没有 cookie，但这里一定有。

ACCOUNT_MMKV = "/data/data/%s/files/mmkv/du_account" % PKG


def _adb_bytes(serial: str, *args: str, timeout: float = 40.0):
    """跑 adb 并拿原始字节（exec-out 不做 CRLF 转换，读二进制必须用它）。"""
    exe = adb_path()
    if not exe:
        return 1, b"", b"adb not found"
    cmd = [exe]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, timeout=timeout,
                           creationflags=_hide())
        return p.returncode, p.stdout, p.stderr
    except Exception as e:
        return 1, b"", str(e).encode("utf-8", "replace")


def _read_varint(b: bytes, i: int) -> Tuple[int, int]:
    shift = 0
    val = 0
    n = len(b)
    while i < n:
        c = b[i]
        i += 1
        val |= (c & 0x7F) << shift
        if not (c & 0x80):
            return val, i
        shift += 7
    return val, i


def parse_mmkv(data: bytes) -> Dict[str, bytes]:
    """解析 MMKV 单文件：头 8 字节，之后重复 varint(keyLen)+key+varint(valLen)+val。"""
    out: Dict[str, bytes] = {}
    if len(data) < 12:
        return out
    n = int.from_bytes(data[0:4], "little")
    if not (0 < n <= len(data)):
        n = len(data)
    i = 8
    while i < n:
        try:
            kl, i = _read_varint(data, i)
            if kl <= 0 or i + kl > n:
                break
            k = data[i:i + kl].decode("utf-8", "ignore")
            i += kl
            vl, i = _read_varint(data, i)
            if i + vl > n:
                break
            out[k] = data[i:i + vl]
            i += vl
        except Exception:
            break
    return out


def _mmkv_str(v: bytes) -> str:
    """MMKV 的字符串值 = varint 长度 + utf8；不是字符串就返回空串。"""
    if not v:
        return ""
    try:
        ln, i = _read_varint(v, 0)
        if ln > 0 and ln == len(v) - i:
            return v[i:].decode("utf-8", "replace")
    except Exception:
        pass
    return ""


def _jwt_payload(jwt: str) -> Dict[str, Any]:
    """去掉 Bearer 前缀，解 JWT 第二段，拿 userId / isGuest / SK。"""
    try:
        tok = (jwt or "").split(" ", 1)[-1].strip()
        part = tok.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part.encode("ascii")).decode("utf-8", "replace"))
    except Exception:
        return {}


VERIFY_URL = "https://app.dewu.com/sns-rec/v1/uhomepage/contents?userId=%s&pageSize=2"


def verify_headers(h: Dict[str, str], user_id: str = "") -> Tuple[bool, str]:
    """用一整套请求头打一次作品接口，code==200 才算真能用。"""
    hh = {k: v for k, v in (h or {}).items() if k.lower() != "host"}
    tok = hh.get("x-auth-token") or hh.get("duToken") or ""
    pay = _jwt_payload(tok) or _jwt_payload(hh.get("Authorization") or "")
    if pay.get("isGuest"):
        return False, "当前是游客态（isGuest=true），请在 App 里登录后再试"
    uid = str(user_id or hh.get("x-user-id") or pay.get("userId") or "")
    if not uid:
        return False, "请求头里没有 userId"
    try:
        req = urllib.request.Request(VERIFY_URL % uid, headers=hh)
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return False, "HTTP %s" % e.code
    except Exception as e:
        return False, "网络异常：%s" % str(e)[:70]
    if d.get("code") == 200:
        n = len((d.get("data") or {}).get("list") or [])
        return True, "通过（作品接口返回 %d 篇）" % n
    return False, "接口返回 %s %s" % (d.get("code"), str(d.get("msg") or "")[:30])

def grab_cred_root(serial: str) -> Tuple[Optional[Dict[str, str]], str]:
    """adb root + 直读 du_account（MMKV 明文）。拿不到就返回 None。"""
    logs: List[str] = []
    rc, out, err = _adb_bytes(serial, "root", timeout=20)
    msg = (out + err).decode("utf-8", "replace").strip().replace("\r", "") or "ok"
    logs.append("adb root：%s" % msg[:90])
    time.sleep(1.5)
    rc, data, err = _adb_bytes(serial, "exec-out", "cat", ACCOUNT_MMKV, timeout=30)
    if rc != 0 or len(data) < 32:
        logs.append("读不到 %s（模拟器/已 root 真机才读得到）" % ACCOUNT_MMKV)
        return None, "\n".join(logs)
    kv = parse_mmkv(data)
    logs.append("du_account：%d 个键 / %d 字节" % (len(kv), len(data)))
    token = _mmkv_str(kv.get("sp_users_token", b""))
    jwt = _mmkv_str(kv.get("sp_users_jwt", b""))
    cookie = _mmkv_str(kv.get("sp_users_cookie", b""))
    info_raw = _mmkv_str(kv.get("sp_userinfo_json", b""))
    if not token:
        logs.append("du_account 里没有 sp_users_token —— App 里还没登录，或登录态还没落盘")
        return None, "\n".join(logs)
    info: Dict[str, Any] = {}
    if info_raw:
        try:
            info = json.loads(info_raw)
        except Exception:
            info = {}
    pay = _jwt_payload(jwt)
    uid = str(pay.get("userId") or info.get("userId") or "")
    name = str(info.get("userName") or "")
    logs.append("账号：%s（userId=%s，手机 %s）"
                % (name or "(昵称未取到)", uid or "?", info.get("mobile") or "?"))
    if pay.get("isGuest"):
        logs.append("注意：这个账号还是游客态（isGuest=true），App 里点「登录」再看一次")
    h = dict(FIXED_HEADERS)
    h["x-auth-token"] = token
    h["duToken"] = token
    if jwt:
        h["Authorization"] = jwt if jwt.lower().startswith("bearer ") else "Bearer " + jwt
    if uid:
        h["x-user-id"] = uid
    if cookie:
        h["Cookie"] = cookie.split(";", 1)[0].strip()
    logs.append("x-auth-token：%s…（%d 字符）" % (token[:18], len(token)))
    if cookie:
        logs.append("Set-Cookie：%s…" % cookie[:56])
    return h, "\n".join(logs)

H5_CRED_PAGE = "https://m.dewu.com/h5-sociality/community/creator-center"


def _webview_pages(serial: str, socks: List[str]) -> List[Dict[str, str]]:
    """把所有 WebView devtools socket 下的 page target 展平，dewu.com 页面排前。"""
    pages: List[Dict[str, str]] = []
    for sn in socks:
        port, err = forward_abstract(serial, sn)
        if not port:
            continue
        for t in cdp_targets(port):
            if str(t.get("type")) != "page":
                continue
            ws = str(t.get("webSocketDebuggerUrl") or "")
            if not ws:
                continue
            pages.append({"ws": ws, "url": str(t.get("url") or ""),
                          "title": str(t.get("title") or "")})
    pages.sort(key=lambda p: (0 if "dewu.com" in p["url"] else 1,
                              0 if p["url"].startswith("http") else 1))
    return pages


def grab_cred_webview(serial: str, timeout: float = 45.0,
                      auto_open: bool = True) -> Tuple[Optional[Dict[str, str]], str]:
    """在得物 App 的 WebView 里抓一条真实 H5 请求的完整头 —— 这才是能用的凭证。

    两个关键点：
    1. CDP 的 Network 事件只推给「发起 Network.enable 的那条 WebSocket」，
       必须同一条连接上 enable 再读；另开连接读会一条都收不到（这就是旧版
       永远 0 个请求的原因）。
    2. H5 页请求 app.dewu.com 时带的是 `x-auth-token: Bearer <JWT>`，配合
       cookieToken / SK / uuid / deviceId / duid / shumeiid 才通得过校验 ——
       不需要 sks 签名，也不需要 root。
    """
    logs: List[str] = []
    socks = list_sockets(serial)
    pages = _webview_pages(serial, socks)
    # 必须是 App 内置 WebView 里的 dewu 页面；没有就显式启动 BrowserActivity 开 H5 页。
    # 绝不使用系统浏览器（Chrome 没有得物登录态，抓不到 x-auth-token）。
    if auto_open and not any("dewu.com" in p["url"] for p in pages):
        logs.append(open_url(serial, H5_CRED_PAGE))
        time.sleep(5.5)
        socks = list_sockets(serial)
        pages = _webview_pages(serial, socks)
    if not socks:
        logs.append("没发现 WebView devtools（先确认已安装并打开得物 App）")
        return None, "\n".join(logs)
    if not pages:
        logs.append("WebView 里没有可用的页面")
        return None, "\n".join(logs)
    pg = pages[0]
    ws = str(pg.get("ws") or "")
    logs.append("监听 WebView：%s" % str(pg.get("url") or "")[:64])
    try:
        sk = _ws_open(ws, 15)
    except Exception as e:
        logs.append("连不上 WebView：%s" % str(e)[:60])
        return None, "\n".join(logs)
    try:
        _ws_send(sk, json.dumps({"id": 1, "method": "Network.enable", "params": {}}))
        _ws_send(sk, json.dumps({"id": 2, "method": "Page.enable", "params": {}}))
        _ws_send(sk, json.dumps({"id": 3, "method": "Page.reload", "params": {}}))
    except Exception:
        pass
    try:
        sk.settimeout(2.0)
    except Exception:
        pass
    end = time.time() + max(8.0, float(timeout))
    best: Optional[Dict[str, str]] = None
    while time.time() < end:
        try:
            raw = _ws_read(sk)
        except Exception:
            continue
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
        best = hdr
        logs.append("命中请求：%s" % url.split("?")[0][-56:])
        break
    try:
        sk.close()
    except Exception:
        pass
    if not best:
        logs.append("这段时间没抓到带 x-auth-token 的 H5 请求（确认 App 已登录，且页面在得物内置 WebView 里打开）")
        return None, "\n".join(logs)
    drop = ("host", "content-length", "content-type", "connection", "accept-encoding",
            "referer", "traceparent", "origin", "accept-language")
    h = {k: v for k, v in best.items() if k.lower() not in drop}
    tok = h.get("x-auth-token") or h.get("X-Auth-Token") or ""
    logs.append("x-auth-token：%s…（%d 字符）" % (tok[:20], len(tok)))
    logs.append("字段：%s" % ", ".join(sorted(h.keys())))
    return h, "\n".join(logs)

def _collect_cookies(serial: str, socks: List[str]) -> Tuple[List[Dict[str, str]], List[str]]:
    """遍历所有 WebView target，收集 [{cookie,title,url,ws}]。"""
    found: List[Dict[str, str]] = []
    logs: List[str] = []
    for sn in socks:
        port, err = forward_abstract(serial, sn)
        if not port:
            logs.append("forward 失败 %s: %s" % (sn, err))
            continue
        tgts = cdp_targets(port)
        logs.append("%s -> %d 个页面" % (sn, len(tgts)))
        for t in tgts:
            url = str(t.get("url") or "")
            if url.startswith("devtools://") or url.startswith("chrome-error"):
                continue
            try:
                ck = cdp_eval(str(t["webSocketDebuggerUrl"]), "document.cookie") or ""
            except Exception as e:
                logs.append("  eval 失败 %s: %s" % (url[:40], str(e)[:60]))
                continue
            if ck and ("x-auth-token" in ck or "duToken" in ck):
                found.append({"cookie": ck, "title": str(t.get("title") or ""), "url": url})
    return found, logs


def grab_credential(serial: str, auto_open: bool = True,
                    timeout: float = 25.0) -> Tuple[Optional[Dict[str, str]], str]:
    """从已连接的设备抓凭证。返回 (headers|None, 日志)。

    顺序：先 root 直读 MMKV（模拟器/已 root 真机，一定有）→ 再退回 WebView cookie。
    """
    logs: List[str] = []
    # ① 先读登录态：adb root 直读 MMKV，不打开任何页面 / 系统浏览器。
    h0, lg0 = grab_cred_root(serial)
    if lg0:
        logs.extend(lg0.splitlines())
    if h0:
        ok, msg = verify_headers(h0)
        logs.append("接口自检：%s" % msg)
        if ok:
            return h0, "\n".join(logs)
        if "游客态" in msg:
            logs.append("请先在得物 App 里完成登录，再点一次抓取（不会打开网页）。")
            return None, "\n".join(logs)
        logs.append("MMKV 里的 token 单独用不通（缺 H5 那套头），改从 App 内置 WebView 截完整请求头…")
    else:
        if "没有 sp_users_token" in (lg0 or ""):
            logs.append("请先在得物 App 里完成登录，再点一次抓取（不会打开网页）。")
            return None, "\n".join(logs)
        logs.append("当前读不到 App 的 MMKV 登录态，改从 App 内置 WebView 抓取自检…")
    # ② 有登录态但缺 H5 头：在 App 内置 WebView 里抓一条真实 H5 请求头（不是系统浏览器）
    h1, lg1 = grab_cred_webview(serial, timeout=max(20.0, float(timeout)),
                                auto_open=auto_open)
    if h1:
        logs.extend(lg1.splitlines())
        ok, msg = verify_headers(h1)
        logs.append("接口自检：%s" % msg)
        if ok:
            return h1, "\n".join(logs)
        if "游客态" in msg:
            logs.append("请先在得物 App 里完成登录，再点一次抓取。")
            return None, "\n".join(logs)
        logs.append("这套头没过自检，继续翻 cookie…")
    elif lg1:
        logs.extend(lg1.splitlines())
    # ③ 兜底：已经打开的 WebView 页面里的 cookie（不主动打开系统浏览器）
    socks = list_sockets(serial)
    logs.append("WebView devtools 进程：%d 个" % len(socks))
    if not socks:
        if auto_open:
            logs.append(launch_app(serial))
            time.sleep(6)
            socks = list_sockets(serial)
            logs.append("重试后：%d 个" % len(socks))
        if not socks:
            logs.append("得物还没开过任何网页，先打开一个 H5 页再试")
            if auto_open:
                open_url(serial, FALLBACK_PAGE)
                time.sleep(7)
                socks = list_sockets(serial)
                logs.append("打开 H5 后：%d 个" % len(socks))
    if not socks:
        return None, "\n".join(logs)
    found, lg = _collect_cookies(serial, socks)
    logs.extend(lg)
    if not found and auto_open:
        logs.append("当前页面没有登录态，打开 H5 页刷新一次")
        open_url(serial, FALLBACK_PAGE)
        time.sleep(6)
        found, lg = _collect_cookies(serial, list_sockets(serial))
        logs.extend(lg)
    if not found:
        return None, "\n".join(logs + ["没抓到带 x-auth-token 的 cookie。请在手机/模拟器里打开得物并登录后再试。"])
    found.sort(key=lambda x: len(x["cookie"]), reverse=True)
    best = found[0]
    try:
        h = build_headers(best["cookie"])
    except Exception as e:
        return None, "\n".join(logs + [str(e)])
    logs.append("命中：%s（cookie %d 字符）" % (best["url"][:60], len(best["cookie"])))
    logs.append("x-auth-token：%s…" % h.get("x-auth-token", "")[:18])
    return h, "\n".join(logs)


# ---------------- 装包 ----------------

APK_URL = "https://d.apkpure.com/b/APK/com.shizhuang.duapp?version=latest"
APK_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
APK_SEARCH = [
    "apk", "vendor/apk", "_vm/apk", "_vm/apk/dewu-xapk",
]


def apk_dir() -> Path:
    """放安装包的目录：exe 同级的 apk\\。找不到会自动建。"""
    d = app_dir() / "apk"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def _has_native(apk: str) -> bool:
    """包内自带 lib/*.so 就说明是能独立安装的 universal 包。"""
    import zipfile
    try:
        with zipfile.ZipFile(apk) as z:
            for n in z.namelist():
                if n.startswith("lib/") and n.endswith(".so"):
                    return True
    except Exception:
        pass
    return False


def find_apks() -> List[str]:
    """找本地的得物安装包（主包 + config split）。

    文件名不强求带 dewu —— 用户自己从手机导出来的常常叫「得物.apk」。
    规则：目录里有 dewu/shizhuang 字样的优先，没有就用目录里所有 apk；
    主包取体积最大的那个（得物主包约 260 MB，config split 只有几 MB）。
    """
    base = app_dir()
    for rel in APK_SEARCH:
        d = base / rel
        if not d.is_dir():
            continue
        files = sorted(str(p) for p in d.rglob("*.apk"))
        if not files:
            continue
        named = [f for f in files
                 if "shizhuang" in os.path.basename(f).lower()
                 or "dewu" in os.path.basename(f).lower()]
        splits = [f for f in files if "config." in os.path.basename(f).lower()]
        mains = [f for f in files if f not in splits]
        pool = [f for f in mains if f in named] or mains
        if pool:
            pool.sort(key=lambda p: os.path.getsize(p), reverse=True)
            main = pool[0]
            # 6.6.0 起国内商店发的是 universal 单包（lib/arm64-v8a + armeabi-v7a 都在里面），
            # 这时再混进别的版本的 config split 反而会让 install-multiple 报版本不符。
            if _has_native(main):
                return [main]
            return [main] + splits
    return []


def extract_xapk(xapk: str, on_log=None) -> List[str]:
    """XAPK 就是个 zip：把里面的 *.apk 解到 apk\\ 目录。"""
    import zipfile
    say = on_log or (lambda m: None)
    out: List[str] = []
    try:
        with zipfile.ZipFile(xapk) as z:
            for info in z.infolist():
                name = os.path.basename(info.filename)
                if not name.lower().endswith(".apk"):
                    continue
                target = apk_dir() / name
                if target.exists():
                    target = apk_dir() / ("%s-%d.apk"
                                          % (Path(name).stem, int(time.time())))
                with z.open(info) as src, open(str(target), "wb") as fp:
                    shutil.copyfileobj(src, fp)
                out.append(str(target))
                say("  解出 %s（%.1f MB）"
                    % (name, target.stat().st_size / 1048576.0))
    except Exception as exc:
        say("  解包失败：%s" % exc)
    return out


APPCHINA_PAGE = "http://www.appchina.com/app/com.shizhuang.duapp"


def _http_get(url, timeout: int = 30, referer: str = "", limit: int = 1 << 20) -> bytes:
    """带浏览器 UA 的 GET，自动解 gzip。"""
    import gzip as _gzip
    h = {"User-Agent": APK_UA, "Accept-Language": "zh-CN,zh;q=0.9",
         "Accept-Encoding": "gzip, deflate"}
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(limit)
        if "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
            try:
                raw = _gzip.decompress(raw)
            except Exception:
                pass
        return raw


def resolve_appchina(timeout: int = 30) -> Tuple[str, str]:
    """应用汇（国内 CDN）直链，返回 (url, 版本号)。"""
    html = _http_get(APPCHINA_PAGE, timeout=timeout,
                     limit=900000).decode("utf-8", "ignore")
    ver = ""
    m = re.search(r"版本[：:]\s*([0-9][0-9.]{1,10})", html)
    if m:
        ver = m.group(1)
    m = re.search(r"mobile\.d\.appchina\.com/McDonald/r/'\s*\+\s*(\d+)", html)
    if m:
        return ("http://mobile.d.appchina.com/McDonald/r/%s/com.shizhuang.duapp.vapk"
                % m.group(1)), ver
    m = re.search(r"freeDownload\(this,\s*'([^']+\.(?:apk|vapk)[^']*)'", html)
    if m:
        return m.group(1), ver
    m = re.search(r"""(https?://[^"' <>]+\.(?:apk|vapk)[^"' <>]*)""", html)
    if m:
        return m.group(1), ver
    return "", ver


def _download_one(url: str, say, on_progress, timeout: int = 60):
    """下载到 apk\\_download.pkg，返回 (ok, 路径, 错误)。"""
    tmp = apk_dir() / "_download.pkg"
    t0 = time.time()
    got = 0
    nxt = 0.0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": APK_UA,
                                                   "Referer": APPCHINA_PAGE})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            say("开始下载（%s）…" % (("%.0f MB" % (total / 1048576.0)) if total else "大小未知"))
            with open(str(tmp), "wb") as fp:
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    fp.write(chunk)
                    got += len(chunk)
                    now = time.time()
                    if on_progress and (now - nxt >= 0.5):
                        nxt = now
                        on_progress(got, total, got / max(now - t0, 0.001))
    except Exception as exc:
        try:
            tmp.unlink()
        except Exception:
            pass
        return False, "", "%s" % exc
    if got < 1048576:
        try:
            tmp.unlink()
        except Exception:
            pass
        return False, "", "只下到 %.0f KB，不像完整包" % (got / 1024.0)
    say("下载完成：%.1f MB，用时 %.0f 秒（%.1f MB/s）"
        % (got / 1048576.0, time.time() - t0,
           got / 1048576.0 / max(time.time() - t0, 0.001)))
    return True, str(tmp), ""


def install_pkg(pkg: str, say) -> List[str]:
    """下载到的文件转成 apk\\ 下的安装包：XAPK 解包，纯 apk 直接留下。"""
    import zipfile
    names: List[str] = []
    try:
        with zipfile.ZipFile(pkg) as z:
            names = z.namelist()
    except Exception as exc:
        say("  不是有效安装包：%s" % exc)
        return []
    if any(n.lower().endswith(".apk") for n in names):
        return extract_xapk(pkg, on_log=say)
    target = apk_dir() / "com.shizhuang.duapp.apk"
    try:
        if target.exists():
            target = apk_dir() / ("dewu-%d.apk" % int(time.time()))
        shutil.move(pkg, str(target))
    except Exception as exc:
        say("  保存安装包失败：%s" % exc)
        return []
    say("  解出 %s（%.1f MB）" % (target.name, target.stat().st_size / 1048576.0))
    return [str(target)]


def download_apk(on_log=None, on_progress=None, source: str = "auto",
                 custom_url: str = "", timeout: int = 60) -> Tuple[bool, str]:
    """多源下载得物安装包，成功后放进 apk\\ 目录。

    source: auto（应用汇 → APKPure）/ appchina / apkpure
    custom_url: 自定地址，也认环境变量 DEWU_APK_URL
    on_progress(done_bytes, total_bytes, speed_bps) 每 0.5 秒回调。
    """
    say = on_log or (lambda m: None)
    custom = (custom_url or os.environ.get("DEWU_APK_URL") or "").strip()
    plan = []
    if custom:
        plan.append(("自定义地址", lambda: (custom, "")))
    if source in ("auto", "appchina"):
        plan.append(("应用汇（国内 CDN）", lambda: resolve_appchina()))
    if source in ("auto", "apkpure"):
        plan.append(("APKPure", lambda: (APK_URL, "")))
    if not plan:
        return False, "未知的下载源：%s" % source
    fails = []
    for name, resolve in plan:
        say("来源：%s" % name)
        try:
            url, ver = resolve()
        except Exception as exc:
            say("  取不到下载地址：%s" % exc)
            fails.append(name)
            continue
        if not url:
            say("  取不到下载地址")
            fails.append(name)
            continue
        if ver:
            say("  版本：%s" % ver)
        say("  地址：%s" % url)
        ok, pkg, err = _download_one(url, say, on_progress, timeout=timeout)
        if not ok:
            say("  下载失败：%s" % err)
            fails.append(name)
            continue
        apks = install_pkg(pkg, say)
        if not apks:
            fails.append(name)
            continue
        return True, "已准备好 %d 个安装包（%s）" % (len(apks), apk_dir())
    return False, ("所有源都没成功（%s）。可以手工把 apk 放进 %s，"
                   "或设环境变量 DEWU_APK_URL 指向自己的下载地址。"
                   % ("、".join(fails), apk_dir()))


def install_dewu(serial: str, apks: Optional[List[str]] = None) -> Tuple[bool, str]:
    files = apks or find_apks()
    if not files:
        return False, "本地没找到得物安装包（放到 apk/ 目录下即可）"
    logs = ["安装 %d 个包：" % len(files)]
    if len(files) == 1:
        rc, out = _adb(serial, "install", "-r", "-d", files[0], timeout=600)
    else:
        rc, out = _adb(serial, "install-multiple", "-r", "-d", *files, timeout=900)
    ok = "Success" in (out or "")
    logs.append(("成功" if ok else "失败") + "：" + (out or "").strip()[-300:])
    return ok, "\n".join(logs)


# ---------------- 模拟器启动 ----------------

EMU_PORTS = {
    "MuMu 12": [16384, 16416, 16448],
    "MuMu 6": [7555],
    "雷电 9": [5555, 5557, 5559],
    "雷电 5": [5555, 5557],
    "BlueStacks 5": [5555, 5565, 5575],
    "夜神": [62001, 62025],
    "逍遥": [21503],
}


def adb_connect(host_port: str) -> Tuple[bool, str]:
    rc, out = _adb("", "connect", host_port, timeout=15)
    ok = "connected" in (out or "").lower() and "cannot" not in (out or "").lower()
    return ok, (out or "").strip()


def launch_emulator(emu: Dict[str, str], wait: int = 90) -> Tuple[bool, str]:
    """启动模拟器并等它 adb 上线。返回 (成功, 日志)。"""
    logs: List[str] = []
    exe = emu.get("path") or ""
    name = emu.get("name") or ""
    if not exe or not os.path.exists(exe):
        return False, "找不到模拟器程序：%s" % exe
    try:
        subprocess.Popen([exe], cwd=os.path.dirname(exe),
                         creationflags=_hide() | getattr(subprocess, "DETACHED_PROCESS", 0))
        logs.append("已启动 %s" % name)
    except Exception as e:
        return False, "启动失败：%s" % e
    ports = EMU_PORTS.get(name) or [5555, 16384, 21503, 62001]
    deadline = time.time() + max(20, int(wait))
    while time.time() < deadline:
        for p in ports:
            ok, out = adb_connect("127.0.0.1:%d" % p)
            if ok:
                logs.append("adbd 已连上 127.0.0.1:%d" % p)
                for _ in range(20):
                    if devices():
                        logs.append("设备就绪")
                        return True, "\n".join(logs)
                    time.sleep(1.5)
                return True, "\n".join(logs + ["adbd 连上但设备列表还没刷新"])
        time.sleep(2.0)
    return False, "\n".join(logs + ["等了 %d 秒没连上；请手动开一次模拟器，" % wait,
                                    "或确认模拟器设置里已开启「USB 调试 / ADB 调试」"])
