# -*- coding: utf-8 -*-
"""给文本文件补 UTF-8 BOM（PowerShell 5.1 按 GBK 解析无 BOM 脚本会乱码）。"""
import sys
from pathlib import Path

BOM = b"\xef\xbb\xbf"

for arg in sys.argv[1:]:
    p = Path(arg)
    if not p.exists():
        print("跳过（不存在）：%s" % p)
        continue
    raw = p.read_bytes()
    if raw.startswith(BOM):
        print("已有 BOM：%s" % p)
        continue
    p.write_bytes(BOM + raw)
    print("已加 BOM：%s（%d 字节）" % (p, len(raw) + 3))
