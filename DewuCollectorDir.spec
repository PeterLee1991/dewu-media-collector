# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（目录版 / onedir）：免单文件自解压，兼容性最好。"""
block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('vendor\\tcl', '_tcl'), ('vendor\\adb', '_adb')],
    hiddenimports=['PIL._tkinter_finder', 'app.browser_login', 'app.device', 'app.emu', 'app.ssr', 'requests'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['rth_tcl.py'],
    excludes=['numpy', 'scipy', 'pandas', 'matplotlib', 'pytest', 'setuptools', 'pip', 'sqlite3.test'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DewuCollector',
    icon='assets\\dewu.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# 先输出到 dist\_stage\DewuCollector，再由 build.ps1 覆盖到 dist\DewuCollector。
# 直接输出到 dist\DewuCollector 会让 PyInstaller 清空该目录 —— 那里有用户的
# data\（模拟器镜像、数据库、日志），而且是 emulator.exe 正在写的文件。
import os as _os
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='DewuCollector',
)
