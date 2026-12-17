# -*- coding: utf-8 -*-
"""从 Python 自带的 Tcl/Tk（zipfs 内嵌）导出库脚本到 vendor\tcl。

Python 3.13+ 的 Windows 官方构建把 tcl_library / tk_library 打包进
tcl90.dll / tcl9tk90.dll 的 zipfs，PyInstaller 只复制 DLL 不复制脚本，
打包后的程序会在创建窗口数秒后触发 0xC0000005。本脚本把两个库目录
复制成普通文件，配合 rth_tcl.py 设置 TCL_LIBRARY / TK_LIBRARY 即可。
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST = os.path.join(HERE, 'vendor', 'tcl')


def main() -> int:
    import tkinter
    if os.path.isdir(DEST):
        shutil.rmtree(DEST)
    os.makedirs(DEST, exist_ok=True)
    root = tkinter.Tk()
    root.withdraw()
    ok = True
    for src, name in (('//zipfs:/lib/tcl/tcl_library', 'tcl_library'),
                      ('//zipfs:/lib/tk/tk_library', 'tk_library')):
        target = os.path.join(DEST, name)
        try:
            root.tk.eval('file copy -force {%s} {%s}' % (src, target))
        except Exception as exc:
            print('[fail] %s: %s' % (name, exc))
            ok = False
            continue
        files = sum(len(f) for _, _, f in os.walk(target))
        size = sum(os.path.getsize(os.path.join(dp, f))
                   for dp, _, fs in os.walk(target) for f in fs)
        print('[ok] %-12s %d files, %.2f MB' % (name, files, size / 1048576.0))
    root.destroy()
    if not ok:
        print('导出失败：请确认 Python 为官方 Windows 构建且带有 Tk。')
        return 1
    print('导出到：' + DEST)
    return 0


if __name__ == '__main__':
    sys.exit(main())