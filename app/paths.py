# -*- coding: utf-8 -*-
"""目录与文件名模板。"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Dict

_ILLEGAL = re.compile(r'[\\/:*?"<>|\r\n\t\x00-\x1f]')

DEFAULT_TEMPLATE = "{nickname}/{title}_{content_id}/{idx}.{ext}"

TEMPLATE_VARS = ["nickname", "user_id", "YYYY", "MM", "DD", "content_id",
                 "kind", "idx", "ext", "title"]

PRESETS = [
    ("按博主 + 作品标题", "{nickname}/{title}_{content_id}/{idx}.{ext}"),
    ("按博主 + 月份", "{nickname}/{YYYY}-{MM}/{content_id}_{idx}.{ext}"),
    ("按博主 + 日期", "{nickname}/{YYYY}-{MM}-{DD}/{content_id}_{idx}.{ext}"),
    ("按月份 + 博主", "{YYYY}-{MM}/{nickname}/{content_id}_{idx}.{ext}"),
    ("全部平铺", "{nickname}_{content_id}_{idx}.{ext}"),
    ("按作品单文件夹", "{nickname}/{content_id}/{idx}.{ext}"),
]

# 得物没有公开的「喜欢 / 收藏」列表接口（30 余条候选路径全部 404），
# 实际能做的是：关注动态（attention/feed，实测可用）与我的作品（creator 数据中心）。
FAV_DIRS = {"liked": "喜欢", "collected": "收藏",
            "following": "关注动态", "mine": "我的作品"}
FAV_LAYOUTS = [
    ("按博主分类", "{nickname}/{YYYY}-{MM}/{content_id}_{idx}.{ext}"),
    ("按时间分类", "{YYYY}-{MM}-{DD}/{nickname}_{content_id}_{idx}.{ext}"),
    ("不分类", "{content_id}_{idx}.{ext}"),
]


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def sanitize(name: str, max_len: int = 60) -> str:
    """目录名清洗：去掉非法字符与首尾空白/点。"""
    s = _ILLEGAL.sub("_", str(name or "")).strip().strip(".")
    s = re.sub(r"_+", "_", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        s = "未命名"
    return s[:max_len]


def sanitize_filename(name: str, max_len: int = 150) -> str:
    s = _ILLEGAL.sub("_", str(name or "")).strip().strip(".")
    if not s:
        s = "file"
    return s[:max_len]


def _ts_parts(ts: Any) -> Dict[str, str]:
    """create_at 可能是秒也可能是毫秒。"""
    try:
        n = float(ts or 0)
    except (TypeError, ValueError):
        n = 0.0
    if n > 1e12:
        n /= 1000.0
    if n <= 0:
        n = time.time()
    dt = datetime.fromtimestamp(n)
    return {"YYYY": "%04d" % dt.year, "MM": "%02d" % dt.month,
            "DD": "%02d" % dt.day}


def _ctx(nickname: str, user_id: Any, content_id: Any, ts: Any,
         kind: str = "img", title: str = "") -> Dict[str, str]:
    ctx = {"nickname": sanitize(nickname), "user_id": str(user_id or ""),
           "content_id": str(content_id or ""), "kind": kind,
           "title": sanitize(title or "", 40)}
    ctx.update(_ts_parts(ts))
    return ctx


def build_dir(root: Any, template: str, nickname: str, user_id: Any,
              content_id: Any, ts: Any, title: str = "") -> str:
    """只算目录部分（模板里最后一段之前的所有段）。"""
    tpl = normalize_template(template or DEFAULT_TEMPLATE)
    segs = [s for s in tpl.replace("\\", "/").split("/") if s]
    dir_segs = segs[:-1]
    head = str(root).replace("\\", "/").rstrip("/")
    if not dir_segs:
        return head
    ctx = _SafeDict(_ctx(nickname, user_id, content_id, ts, title=title))
    parts = [sanitize(str(s).format_map(ctx), 80) for s in dir_segs]
    return "/".join([head] + parts)

def normalize_template(template: str) -> str:
    """把用户写的模板修成「每篇作品、每张媒体各占一个路径」。

    三道保险，缺一道就会互相覆盖：
      1. 末段没有 {ext} → 补 "_{idx}.{ext}"（"{nickname}" → "{nickname}_{idx}.{ext}"）
      2. 末段有 {ext} 没 {idx} → 在 {ext} 前插 "{idx}."
      3. 整条路径没有 {content_id} → 在文件名段前插入 "{content_id}/" 目录
         （"{nickname}/{idx}.{ext}" → "{nickname}/{content_id}/{idx}.{ext}"）
    """
    tpl = (template or "").strip().replace("\\", "/") or DEFAULT_TEMPLATE
    segs = [s for s in tpl.split("/") if s]
    if not segs:
        return DEFAULT_TEMPLATE
    last = segs[-1]
    if "{ext}" not in last:
        last = last + ("_{idx}.{ext}" if "{idx}" not in last else ".{ext}")
    elif "{idx}" not in last:
        last = last.replace("{ext}", "{idx}.{ext}", 1)
    segs[-1] = last
    if "{content_id}" not in "/".join(segs):
        segs.insert(len(segs) - 1, "{content_id}")
    return "/".join(segs)


def build_file_path(root: Any, template: str, nickname: str, user_id: Any,
                    content_id: Any, ts: Any, idx: int, ext: str,
                    kind: str = "img", title: str = "",
                    title_filename: bool = False) -> str:
    """完整文件路径：模板逐段展开，目录段做目录名清洗，末段做文件名清洗。

    title_filename=True 且标题非空时，文件名固定为「标题_序号.扩展名」。
    """
    tpl = normalize_template(template or DEFAULT_TEMPLATE)
    ctx = _SafeDict(_ctx(nickname, user_id, content_id, ts, kind, title))
    ctx["idx"] = "%02d" % int(idx or 1)
    ctx["ext"] = (ext or "jpg").lstrip(".")
    ctx["title"] = sanitize(title or "", 40)
    segs = [s for s in tpl.replace("\\", "/").split("/") if s]
    head = str(root).replace("\\", "/").rstrip("/")
    parts = [sanitize(str(s).format_map(ctx), 80) for s in segs[:-1]]
    if title_filename and (title or "").strip():
        last = sanitize_filename("%s_%02d.%s" % (ctx["title"], int(idx or 1), ctx["ext"]), 150)
    else:
        last = sanitize_filename(str(segs[-1]).format_map(ctx), 150)
    return "/".join([head] + parts + [last])

def fav_root(root: Any, source: str, own_folder: bool = True) -> str:
    """喜欢 / 收藏 的下载目录：<存储根>/喜欢 或 <存储根>/收藏。"""
    base = str(root).replace("\\", "/").rstrip("/")
    if not own_folder:
        return base
    return base + "/" + FAV_DIRS.get(source, "收藏")


def fav_template(layout: str) -> str:
    for name, tpl in FAV_LAYOUTS:
        if name == layout:
            return tpl
    return FAV_LAYOUTS[0][1]


def preview(root: Any, template: str, nickname: str = "示例博主",
            content_id: str = "12345678", ts: Any = 0,
            title_filename: bool = False, title: str = "示例标题",
            user_id: str = "10000001") -> str:
    """设置页里的示例路径。"""
    ts = ts or int(time.time())
    return build_file_path(root, template, nickname, user_id, content_id, ts,
                           1, "jpg", "img", title or "示例标题",
                           title_filename=title_filename)
