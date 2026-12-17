# -*- coding: utf-8 -*-
"""运行期钩子：让 Tcl/Tk 从磁盘库目录加载，绕开 Python 3.15 把 tcl/tk 库内嵌进 DLL 的 zipfs。

背景：Python 3.15 的 Windows 官方构建把 tcl_library / tk_library 打进
tcl90.dll / tcl9tk90.dll 的 zipfs（`//zipfs:/lib/tcl/tcl_library`）。
PyInstaller 只复制 DLL 不复制库脚本，且 zipfs 在打包环境里会在数秒后
触发 0xC0000005 访问违规。把库导出为普通文件并显式指定 TCL_LIBRARY /
TK_LIBRARY 即可稳定运行。
"""
import os
import sys


def _base() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _setup() -> None:
    root = os.path.join(_base(), "_tcl")
    tcl = os.path.join(root, "tcl_library")
    tk = os.path.join(root, "tk_library")
    if os.path.isdir(tcl):
        os.environ["TCL_LIBRARY"] = tcl
    if os.path.isdir(tk):
        os.environ["TK_LIBRARY"] = tk


_setup()