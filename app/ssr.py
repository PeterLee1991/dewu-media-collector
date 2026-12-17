# -*- coding: utf-8 -*-
"""免凭证采集通道：m.dewu.com 的 community-share SSR 页。

原理：得物 H5 作品分享页是 Next.js SSR，只要 trendId 就能拿到
正文 + 全部原图直链 + 作者昵称/头像，不需要登录、不需要签名、不需要模拟器。
（实测 6 并发 16.8 篇/秒）

局限：SSR 只能按 contentId 逐篇取，拿不到博主的作品列表；
列表仍要走 /sns-rec/ 接口（需要 x-auth-token）。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Iterable, List, Optional

from .models import Feed

UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36")
SSR_URL = "https://m.dewu.com/rn-activity/community-share?trendId=%s"
NEXT_RE = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)

ID_RE = re.compile(r"(?:trendId|contentId|trend_id|content_id)=([0-9]{6,})")
BARE_RE = re.compile(r"(?<![0-9])([0-9]{7,20})(?![0-9])")
SHORT_RE = re.compile(r"https?://[A-Za-z0-9.]*(?:dw4\.co|dewu\.com)/[^\s<>)]+", re.I)


class SsrError(RuntimeError):
    pass


def _get(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def resolve_short(url: str, timeout: int = 15) -> str:
    """短链 -> contentId。dw4.co 会 302 到 m.dewu.com 的分享页。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA}, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            final = r.geturl() or ""
            body = r.read(200000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        final = getattr(e, "url", "") or ""
        body = ""
    except Exception as e:
        raise SsrError("短链解析失败：%s" % e)
    for blob in (final, body):
        m = ID_RE.search(blob)
        if m:
            return m.group(1)
    raise SsrError("短链里没找到 trendId：%s" % url)


def extract_ids(text: str) -> List[str]:
    """从任意文本里抽出所有 contentId，保持顺序去重。

    支持混排：一行一个 id / 一堆链接 / 含 trendId= 的 URL / dw4.co 短链。
    """
    text = text or ""
    out: List[str] = []
    seen = set()

    def push(v: str) -> None:
        v = str(v or "").strip()
        if len(v) >= 6 and v not in seen:
            seen.add(v)
            out.append(v)

    for m in ID_RE.finditer(text):
        push(m.group(1))
    for m in SHORT_RE.finditer(text):
        u = m.group(0)
        if "trendId=" in u or "contentId=" in u:
            continue
        try:
            push(resolve_short(u))
        except Exception:
            pass
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        for m in BARE_RE.finditer(line):
            push(m.group(1))
    return out


def fetch_one(content_id: str, timeout: int = 20) -> Feed:
    """取单篇：contentId -> Feed（含全部原图直链）。"""
    cid = str(content_id or "").strip()
    if not cid.isdigit():
        raise SsrError("contentId 不合法：%r" % content_id)
    html = _get(SSR_URL % cid, timeout)
    m = NEXT_RE.search(html)
    if not m:
        raise SsrError("页面结构变了：没找到 __NEXT_DATA__")
    try:
        props = json.loads(m.group(1))["props"]["pageProps"]
    except Exception as e:
        raise SsrError("__NEXT_DATA__ 解析失败：%s" % e)
    meta = props.get("metaOGInfo") or {}
    code = meta.get("code")
    if code != 200:
        raise SsrError("接口 code=%s %s" % (code, meta.get("msg") or ""))
    data = meta.get("data") or []
    if not data:
        raise SsrError("返回为空（作品可能已删除或仅粉丝可见）")
    item = data[0] if isinstance(data, list) else data
    raw = {"feed": {"content": item.get("content") or {},
                    "userInfo": item.get("userInfo") or {},
                    "counter": item.get("counter") or {},
                    "interact": item.get("interact") or {}}}
    f = Feed.from_raw(raw)
    if not f or not f.content_id:
        raise SsrError("解析不出 contentId")
    if not f.author_name:
        f.author_name = "unknown"
    return f


def fetch_many(content_ids: Iterable[str], workers: int = 6,
               stop: Optional[Callable[[], bool]] = None,
               on_one: Optional[Callable[[str, Optional[Feed], str], None]] = None
               ) -> List[Feed]:
    """并发抓多篇。on_one(cid, feed, err) 每篇回调一次，用于进度。"""
    ids = [c for c in content_ids if c]
    out: List[Feed] = []
    if not ids:
        return out
    workers = max(1, min(int(workers or 6), 16))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_one, cid): cid for cid in ids}
        for fut in as_completed(futs):
            cid = futs[fut]
            if stop and stop():
                break
            try:
                f = fut.result()
                out.append(f)
                if on_one:
                    on_one(cid, f, "")
            except Exception as e:
                if on_one:
                    on_one(cid, None, str(e)[:160])
    return out
