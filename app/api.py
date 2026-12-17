# -*- coding: utf-8 -*-
"""得物接口层。

只用一条已验证的通道：app.dewu.com + /_vm/h5headers.json 里的签名头。
（h5headers.json 由模拟器抓包刷新，见 tools/refresh_headers.py）
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import config
from .models import Author, Feed

BASE = "https://app.dewu.com"
PATH_SEARCH_USER = "/sns-rec/v1/search/user-list"
PATH_UHOME = "/sns-rec/v1/uhomepage/contents"
PATH_ATTENTION = "/sns-rec/v1/attention/feed"
PATH_PROFILE = "/sns-user-biz/v1/user/profile"
PATH_MY_CONTENTS = "/sns-user-biz/v1/h5/draft/data-center/content-list"
PATH_SPACE_INFO = "/sns-rec/v1/common/h5/user-space/info"
PATH_FAV = {
    "liked": "/sns-rec/v1/like/contents",
    "collected": "/sns-rec/v1/collect/contents",
}

QUALITY_PARAMS = {
    "original": "",
    "high": "?x-oss-process=image/resize,w_1080",
    "medium": "?x-oss-process=image/resize,w_1080/quality,q_80",
    "small": "?x-oss-process=image/resize,w_720",
}
QUALITY_DESC = {
    "original": "原图（最大，约 2 MB/张）",
    "high": "高清 1080 宽（约 1 MB/张）",
    "medium": "中等 1080 宽 + q80（约 0.26 MB/张）",
    "small": "小图 720 宽（约 0.5 MB/张）",
}
QUALITY_KEYS = ["original", "high", "medium", "small"]


def quality_url(url: str, quality: str) -> str:
    if not url or "?" in url:
        return url
    return url + QUALITY_PARAMS.get(quality, "")


def thumb_url(url: str, w: int = 240) -> str:
    """列表缩略图：只对 OSS 图加 resize 参数。"""
    if not url or "?" in url:
        return url
    return url + "?x-oss-process=image/resize,w_%d" % w

class Credential:
    """一份可用的请求头集合。"""

    def __init__(self, headers: Dict[str, str], url: str = "", saved_at: float = 0.0):
        self.headers = {k: v for k, v in (headers or {}).items()
                        if k.lower() not in ("content-length", "content-type")}
        self.url = url
        self.saved_at = saved_at or time.time()

    @property
    def age_hours(self) -> float:
        return max(0.0, (time.time() - self.saved_at) / 3600.0)

    def masked(self) -> str:
        tok = self.headers.get("x-auth-token") or ""
        if tok.startswith("Bearer "):
            tok = tok[7:]
        return (tok[:12] + "..." + tok[-6:]) if len(tok) > 24 else ("已载入" if tok else "无 token")

    @classmethod
    def from_file(cls, path: Path) -> "Credential":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        hdr = raw.get("headers") if isinstance(raw, dict) else None
        if not isinstance(hdr, dict):
            hdr = raw if isinstance(raw, dict) else {}
        mtime = Path(path).stat().st_mtime if Path(path).exists() else time.time()
        return cls(hdr, str(raw.get("url") or "") if isinstance(raw, dict) else "", mtime)

    @classmethod
    def from_text(cls, text: str) -> "Credential":
        text = (text or "").strip()
        if not text:
            raise ValueError("内容为空")
        try:
            raw = json.loads(text)
        except Exception:
            hdr: Dict[str, str] = {}
            for line in text.splitlines():
                if ":" in line:
                    k, _, v = line.partition(":")
                    hdr[k.strip()] = v.strip()
            if not hdr:
                raise ValueError("无法解析：既不是 JSON 也不是 k: v 行")
            return cls(hdr)
        hdr = (raw.get("headers") if isinstance(raw, dict) else None) or raw
        if not isinstance(hdr, dict):
            raise ValueError("结构不对：需要 headers 字段")
        return cls(hdr, str(raw.get("url") or "") if isinstance(raw, dict) else "")

class ApiError(RuntimeError):
    def __init__(self, msg: str, code: Any = None, kind: str = "api"):
        super().__init__(msg)
        self.msg = msg
        self.code = code
        self.kind = kind


class Api:
    """一条连接复用一个 Credential；所有请求串行限速。"""

    def __init__(self, cred: Credential, delay: float = 0.6, timeout: int = 25,
                 log: Optional[Callable[[str, str], None]] = None):
        self.cred = cred
        self.delay = max(0.0, float(delay))
        self.timeout = timeout
        self.calls = 0
        self._last = 0.0
        self._log = log

    def _throttle(self) -> None:
        if self.delay <= 0:
            return
        gap = time.time() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.time()

    def _request(self, url: str, body: Optional[Dict] = None,
                 retries: int = 3) -> Dict[str, Any]:
        h = dict(self.cred.headers)
        data = None
        method = "GET"
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            h["Content-Type"] = "application/json"
            method = "POST"
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        last = ""
        for attempt in range(retries):
            self._throttle()
            self.calls += 1
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read().decode("utf-8", "replace")
                try:
                    d = json.loads(raw)
                except Exception:
                    raise ApiError("返回不是 JSON：%s" % raw[:120], kind="format")
                code = d.get("code")
                if code == 200:
                    return d
                if code in (401, 403):
                    raise ApiError(str(d.get("msg") or "签名/登录失效"),
                                   code=code, kind="auth")
                raise ApiError("code=%s msg=%s" % (code, d.get("msg")), code=code)
            except urllib.error.HTTPError as e:
                last = "HTTP %s" % e.code
                if e.code in (401, 403):
                    raise ApiError("HTTP %s 凭证失效" % e.code, code=e.code, kind="auth")
                if e.code == 404:
                    raise ApiError("接口 404" , code=404)
            except urllib.error.URLError as e:
                last = "网络：%s" % (getattr(e, "reason", e),)
            except ApiError:
                raise
            except Exception as e:
                last = "%s: %s" % (type(e).__name__, str(e)[:100])
            if attempt < retries - 1:
                time.sleep(1.1 * (attempt + 1))
        raise ApiError("请求失败：%s" % last, kind="net")

    @staticmethod
    def _qs(params: Dict[str, Any]) -> str:
        return "&".join("%s=%s" % (k, urllib.parse.quote(str(v), safe=""))
                        for k, v in params.items() if v is not None and v != "")

    def get(self, path: str, params: Dict[str, Any] = None, base: str = BASE) -> Dict[str, Any]:
        url = base + path
        if params:
            qs = self._qs(params)
            if qs:
                url += "?" + qs
        return self._request(url)

    def post(self, path: str, body: Dict[str, Any] = None,
             params: Dict[str, Any] = None) -> Dict[str, Any]:
        url = BASE + path
        if params:
            qs = self._qs(params)
            if qs:
                url += "?" + qs
        return self._request(url, body or {})

    def search_user(self, keyword: str, limit: int = 20,
                    page_size: int = 20) -> List[Author]:
        """POST /sns-rec/v1/search/user-list —— 实测可用，一次直接回 50 条。

        返回项字段：userId / userName / vIcon / icon / sex / idiograph /
        isFollow / talentType / fans / acm / authInfo / contentNum /
        relatedBrandInfo / isAI；data 里还有 lastId（页码）、config、
        recommendWords。GET 同路径 404，必须 POST。
        """
        out: List[Author] = []
        seen = set()
        page = 0
        last_id: Any = ""
        want = int(limit or 20)
        while len(out) < want:
            body: Dict[str, Any] = {"keyword": keyword, "pageSize": int(page_size)}
            if page:
                body["lastId"] = last_id
            d = self.post(PATH_SEARCH_USER, body)
            data = d.get("data") or {}
            lst = data.get("list") or []
            page += 1
            for raw in lst:
                a = Author.from_search(raw, "search")
                if a and str(a.user_id) not in seen:
                    seen.add(str(a.user_id))
                    out.append(a)
                    if len(out) >= want:
                        break
            nid = data.get("lastId")
            if not lst or not nid or nid == last_id:
                break
            last_id = nid
        return out

    def collect_feeds(self, author: Author, limit: int = 0, page_size: int = 20,
                      stop=None, on_page=None,
                      total_hint: int = 0) -> List[Feed]:
        """按页拉一个博主的作品，直到 limit 或没有更多。"""
        out: List[Feed] = []
        seen = set()
        last_id = 0
        page = 0
        while True:
            if stop and stop():
                break
            d = self.uhome_page(author.user_id, last_id, page_size)
            data = d.get("data") or {}
            lst = data.get("list") or []
            page += 1
            for item in lst:
                f = Feed.from_raw(item, author)
                if not f or f.content_id in seen:
                    continue
                seen.add(f.content_id)
                out.append(f)
                if limit and len(out) >= limit:
                    break
            if on_page:
                on_page(page, len(out))
            if limit and len(out) >= limit:
                break
            nid = data.get("lastId")
            if not lst or not nid or nid == last_id:
                break
            last_id = nid
        return out

    def fav_page(self, source: str = "liked", last_id: int = 0,
                 page_size: int = 20) -> Dict[str, Any]:
        """我的喜欢 / 收藏：得物未开公开列表接口。

        实测 /sns-rec/v1/{like,collect}/contents 等 30 余条候选全部 404，
        收藏空间只有 info（/sns-rec/v1/common/h5/user-space/info）。
        这里退化为「我的作品」（创作者数据中心），页签文案同步改成「我的作品」。
        """
        return self.my_contents(page=1, page_size=int(page_size))

    def my_contents(self, page: int = 1, page_size: int = 20) -> Dict[str, Any]:
        """创作者数据中心 · 我的作品（实测 page/pageSize 两个参数即有效）。"""
        return self.post(PATH_MY_CONTENTS, {"page": int(page),
                                           "pageSize": int(page_size)})

    def attention_page(self, page_size: int = 20, last_id: int = 0) -> Dict[str, Any]:
        """关注动态流（GET，实测有效；POST 一律 404）。"""
        return self.get(PATH_ATTENTION, {"lastId": int(last_id),
                                         "pageSize": int(page_size)})

    def uhome_page(self, user_id, last_id: int = 0, page_size: int = 20,
                   tab: str = "all") -> Dict[str, Any]:
        """博主主页作品列表（GET，实测有效）。"""
        p = {"userId": str(user_id), "lastId": int(last_id),
             "pageSize": int(page_size)}
        if tab and tab != "all":
            p["tab"] = tab
        return self.get(PATH_UHOME, p)

    def profile(self, user_id) -> Dict[str, Any]:
        """尽力取博主资料（粉丝/作品数）；接口不通就返回空。"""
        for path in (PATH_PROFILE, "/sns-user/v1/user/profile"):
            try:
                d = self.get(path, {"userId": str(user_id)})
                data = d.get("data") or {}
                if isinstance(data, dict) and (data.get("userInfo") or data.get("userId")):
                    return data.get("userInfo") or data
            except Exception:
                continue
        return {}

    def probe(self) -> str:
        """自检：先本地校验结构，再打一次接口探网络。

        能打通的前提是**整套 H5 请求头**齐全：x-auth-token + duToken + cookieToken +
        SK + uuid + deviceId + shumeiid（实证见 README「凭证能干什么」）。缺字段时接口回
        700「请先登录」，这时不要判凭证坏，而是提示重新抓一份完整头。
        """
        h = self.cred.headers or {}
        tok = h.get("x-auth-token") or h.get("duToken") or ""
        if tok.lower().startswith("bearer "):
            tok = tok[7:]
        if not tok:
            return "凭证里没有 x-auth-token / duToken"
        uid = ""
        parts = tok.split("|")
        if len(parts) >= 2 and parts[1].isdigit():
            uid = parts[1]
        if not uid and tok.count(".") == 2:      # JWT：直接从 payload 里取 userId
            try:
                seg = tok.split(".")[1]
                seg += "=" * (-len(seg) % 4)
                pl = json.loads(base64.urlsafe_b64decode(seg).decode("utf-8", "replace"))
                uid = str(pl.get("userId") or pl.get("uid") or "")
            except Exception:
                uid = ""
        tail = ("，userId %s" % uid) if uid else ""
        head = "ok 已载入（%s%s）" % (self.cred.masked(), tail)
        try:
            d = self.get(PATH_PROFILE, {"userId": uid or "0"})
            if isinstance(d, dict) and (d.get("data") or d.get("code") in (0, 200)):
                return "ok 凭证可用（%s%s）" % (self.cred.masked(), tail)
            return head + "；接口暂无数据"
        except ApiError as e:
            if e.kind == "auth":
                return head + "；这套头不完整（cookieToken / SK / uuid / deviceId / shumeiid 缺项），重新「抓凭证」"
            return head + "；自检：%s" % str(e)[:70]
        except Exception as e:
            return head + "；自检：%s" % str(e)[:70]

    def following_authors(self, pages: int = 6, page_size: int = 20,
                          stop: Optional[Callable[[], bool]] = None,
                          on_page: Optional[Callable[[int, int], None]] = None
                          ) -> List[Author]:
        """从关注流里聚合出「我关注的博主」。

        得物没有独立的「关注列表」接口（/search/follow-list 恒返回 900），
        但 /attention/feed 是登录态下的关注动态流，翻几页就能把有更新的
        关注对象都聚出来 —— 这是目前唯一稳定的入口。
        """
        out: List[Author] = []
        seen: Dict[str, Author] = {}
        last_id = 0
        for i in range(max(1, pages)):
            if stop and stop():
                break
            d = self.attention_page(page_size, last_id)
            data = d.get("data") or {}
            lst = data.get("list") or []
            for item in lst:
                ui = (item.get("feed") or {}).get("userInfo") or {}
                uid = ui.get("userId")
                if not uid or str(uid) in seen:
                    continue
                a = Author(user_id=uid, name=ui.get("userName") or "",
                           icon=ui.get("icon") or "", v_icon=ui.get("vIcon") or "",
                           fans=0, contents=0, source="follow", followed=1)
                seen[str(uid)] = a
                out.append(a)
                if on_page:
                    on_page(i + 1, len(out))
            nid = data.get("lastId")
            if not lst or not nid or nid == last_id:
                break
            last_id = nid
        for idx, a in enumerate(out, 1):
            a.rank = idx
        return out
