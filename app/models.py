# -*- coding: utf-8 -*-
"""得物数据模型：博主（Author）与作品（Feed）。"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional


def _int(v: Any, default: int = 0) -> int:
    try:
        n = int(float(v))
        return n
    except (TypeError, ValueError):
        return default


def parse_count(text: Any) -> int:
    """把「1.2万」「3亿」「286」这类计数文本转成整数。"""
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text or "").strip().replace(",", "").replace("+", "")
    if not s:
        return 0
    mult = 1
    if s.endswith("万") or s.endswith("w") or s.endswith("W"):
        mult, s = 10000, s[:-1]
    elif s.endswith("亿"):
        mult, s = 100000000, s[:-1]
    elif s.endswith("k") or s.endswith("K"):
        mult, s = 1000, s[:-1]
    try:
        return int(float(s) * mult)
    except (TypeError, ValueError):
        return 0


class Author:
    __slots__ = ("user_id", "name", "icon", "fans", "contents", "sign", "v_icon",
                 "source", "rank", "monitor", "joined_at", "followed")

    def __init__(self, user_id: Any = 0, name: str = "", icon: str = "",
                 fans: int = 0, contents: int = 0, sign: str = "",
                 v_icon: str = "", source: str = "manual", rank: int = 0,
                 monitor: int = 0, joined_at: int = 0, followed: int = 0):
        self.user_id = str(user_id or "")
        self.name = (name or "").strip()
        self.icon = icon or ""
        self.fans = _int(fans)
        self.contents = _int(contents)
        self.sign = sign or ""
        self.v_icon = v_icon or ""
        self.source = source
        self.rank = _int(rank)
        self.monitor = _int(monitor)
        self.joined_at = _int(joined_at) or int(time.time() * 1000)
        self.followed = _int(followed)

    @property
    def display(self) -> str:
        return self.name or self.user_id

    @classmethod
    def from_search(cls, raw: Dict[str, Any], source: str = "search") -> Optional["Author"]:
        uid = raw.get("userId") or raw.get("id") or raw.get("uid")
        if not uid:
            return None
        return cls(user_id=uid, name=raw.get("userName") or raw.get("name") or "",
                   icon=raw.get("icon") or raw.get("vIcon") or "",
                   fans=parse_count(raw.get("fans")),
                   contents=parse_count(raw.get("contentNum")),
                   sign=raw.get("idiograph") or "", v_icon=raw.get("vIcon") or "",
                   source=source)

    def to_row(self) -> Dict[str, Any]:
        return {
            "user_id": self.user_id, "name": self.name, "icon": self.icon,
            "fans": self.fans, "contents": self.contents, "sign": self.sign,
            "v_icon": self.v_icon, "source": self.source, "rank": self.rank,
            "monitor": self.monitor, "joined_at": self.joined_at,
            "followed": self.followed,
        }


KIND_BOTH = "both"
KIND_IMAGE = "image"
KIND_VIDEO = "video"


class Feed:
    __slots__ = ("content_id", "author_id", "author_name", "author_icon", "title",
                 "text", "create_at", "fmt_time", "is_top", "like", "comment",
                 "collect", "read", "share", "images", "videos", "cover",
                 "kind", "n_media", "images_n", "videos_n")

    def __init__(self, content_id: Any = 0, author_id: Any = 0, author_name: str = "",
                 author_icon: str = "", title: str = "", text: str = "",
                 create_at: int = 0, fmt_time: str = "", is_top: int = 0,
                 like: int = 0, comment: int = 0, collect: int = 0, read: int = 0,
                 share: int = 0, images: Optional[List[str]] = None,
                 videos: Optional[List[str]] = None, cover: str = ""):
        self.content_id = str(content_id or "")
        self.author_id = str(author_id or "")
        self.author_name = author_name or ""
        self.author_icon = author_icon or ""
        self.title = title or ""
        self.text = text or ""
        self.create_at = _int(create_at)
        self.fmt_time = fmt_time or ""
        self.is_top = _int(is_top)
        self.like = _int(like)
        self.comment = _int(comment)
        self.collect = _int(collect)
        self.read = _int(read)
        self.share = _int(share)
        self.images = list(images or [])
        self.videos = list(videos or [])
        self.cover = cover or ""
        self.images_n = len(self.images)
        self.videos_n = len(self.videos)
        self.n_media = self.images_n + self.videos_n
        if self.images_n and self.videos_n:
            self.kind = KIND_BOTH
        elif self.videos_n:
            self.kind = KIND_VIDEO
        elif self.images_n:
            self.kind = KIND_IMAGE
        else:
            self.kind = KIND_IMAGE

    @property
    def caption(self) -> str:
        t = " ".join((self.title or self.text or "").split())
        return t or ("作品 " + self.content_id)

    @classmethod
    def from_raw(cls, item: Dict[str, Any], author: Optional[Author] = None) -> Optional["Feed"]:
        """把 /uhomepage/contents 的一条 item 转成 Feed。"""
        feed = item.get("feed") or {}
        c = feed.get("content") or {}
        ui = feed.get("userInfo") or {}
        cnt = feed.get("counter") or {}
        inter = feed.get("interact") or {}
        cid = c.get("contentId") or c.get("trendId")
        if not cid:
            return None
        media = (c.get("media") or {}).get("list") or []
        imgs: List[str] = []
        vids: List[str] = []
        for m in media:
            url = m.get("url")
            if not url:
                continue
            if m.get("mediaType") == "video":
                vids.append(url)
            elif m.get("mediaType") == "img":
                imgs.append(url)
        cover = (c.get("cover") or {}).get("url") or ""
        if not imgs and cover and (c.get("cover") or {}).get("mediaType") == "img":
            imgs = [cover]
        return cls(
            content_id=cid,
            author_id=ui.get("userId") or (author.user_id if author else ""),
            author_name=ui.get("userName") or (author.name if author else ""),
            author_icon=ui.get("icon") or "",
            title=c.get("title") or "", text=c.get("content") or "",
            create_at=c.get("createAt") or 0, fmt_time=c.get("formatTime") or "",
            is_top=inter.get("isProfileTop") or 0,
            like=cnt.get("lightNum") or 0, comment=cnt.get("replyNum") or 0,
            collect=cnt.get("collectNum") or 0, read=cnt.get("readNum") or 0,
            share=cnt.get("shareNum") or 0,
            images=imgs, videos=vids, cover=cover)

    def to_row(self) -> Dict[str, Any]:
        return {
            "content_id": self.content_id, "author_id": self.author_id,
            "author_name": self.author_name, "author_icon": self.author_icon,
            "title": self.title, "text": self.text, "create_at": self.create_at,
            "fmt_time": self.fmt_time, "is_top": self.is_top, "like": self.like,
            "comment": self.comment, "collect": self.collect, "read": self.read,
            "share": self.share, "images": self.images, "videos": self.videos,
            "cover": self.cover, "kind": self.kind, "n_media": self.n_media,
        }

    def media_urls(self, want_images: bool = True, want_videos: bool = True) -> List[str]:
        out: List[str] = []
        if want_images:
            out.extend(self.images)
        if want_videos:
            out.extend(self.videos)
        return out
