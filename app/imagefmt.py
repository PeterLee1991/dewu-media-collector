# -*- coding: utf-8 -*-
"""图片格式转换（Pillow 可选）。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

try:
    from PIL import Image
    HAS_PIL = True
except Exception:
    Image = None
    HAS_PIL = False

TARGETS = [
    ("original", "保持原格式"),
    ("jpg", "统一转 JPG"),
    ("png", "统一转 PNG"),
    ("webp", "统一转 WebP"),
]
EXT_OF = {"jpg": "jpg", "png": "png", "webp": "webp"}
SUPPORTED = ("jpg", "png", "webp")
ORIGINAL = ("original", "raw", "none", "")
JPEG_QUALITY = 92
WEBP_QUALITY = 95

_SNIFF = [
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF8", "gif"),
    (b"BM", "bmp"),
]


def ext_for(key: str) -> str:
    return EXT_OF.get((key or "").lower(), "")


def fmt_of(path: str) -> str:
    return (os.path.splitext(str(path))[1] or "").lstrip(".").lower()


def sniff(path: str) -> str:
    """按文件头判断真实格式，比扩展名可靠。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return ""
    for magic, name in _SNIFF:
        if head.startswith(magic):
            return name
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return ""


def needs_convert(path: str, key: str) -> bool:
    k = (key or "").lower()
    if k in ORIGINAL:
        return False
    real = sniff(path) or fmt_of(path)
    return real != k


def convert(src: str, key: str, dst: Optional[str] = None) -> str:
    """把 src 转成 key 指定的格式；返回最终文件路径。

    已经一致、或 Pillow 不可用、或转换失败时，原样返回 src。
    """
    k = (key or "").lower()
    if k in ORIGINAL or not HAS_PIL:
        return src
    if k not in SUPPORTED:
        return src
    if not needs_convert(src, k):
        return src
    target = dst or (os.path.splitext(src)[0] + "." + EXT_OF[k])
    try:
        with Image.open(src) as im:
            if k == "jpg":
                if im.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    img = im.convert("RGBA")
                    bg.paste(img, mask=img.split()[-1])
                    im2 = bg
                else:
                    im2 = im.convert("RGB")
                im2.save(target, "JPEG", quality=JPEG_QUALITY, optimize=True)
            elif k == "png":
                im.save(target, "PNG", optimize=True)
            else:
                im.save(target, "WEBP", quality=WEBP_QUALITY, method=4)
        if target != src and os.path.exists(target):
            try:
                os.remove(src)
            except OSError:
                pass
        return target
    except Exception:
        return src
