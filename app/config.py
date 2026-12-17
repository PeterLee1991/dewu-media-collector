# -*- coding: utf-8 -*-
"""运行目录、配置文件与默认设置。"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict


def _writable(path: Path) -> bool:
    """目录存在且可写。"""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("1", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def _resolve_base_dir() -> Path:
    """打包后优先用 exe 同级目录（便携）；只读安装（如 Program Files）退回 %LOCALAPPDATA%。"""
    if getattr(sys, "frozen", False):
        exe_dir = Path(os.path.dirname(os.path.abspath(sys.executable)))
        if _writable(exe_dir):
            return exe_dir
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
        fallback = Path(base) / "DewuCollector"
        if _writable(fallback):
            return fallback
        return exe_dir
    return Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


APP_VERSION = "1.2.12"

BASE_DIR = _resolve_base_dir()
DATA_DIR = BASE_DIR / "data"
CONFIG_FILE = DATA_DIR / "config.json"
DB_FILE = DATA_DIR / "library.db"
LOG_DIR = DATA_DIR / "logs"
CACHE_DIR = DATA_DIR / "cache"
CRED_FILE = DATA_DIR / "credential.json"
DEFAULT_SAVE_ROOT = str(Path.home() / "Pictures" / "DewuCollector")

_LOCK = threading.RLock()

DEFAULTS: Dict[str, Any] = {
    "save_root": DEFAULT_SAVE_ROOT,
    "quality": "high",
    "download_video": True,
    "download_images": True,
    "save_format": "original",
    "naming": "{nickname}/{title}_{content_id}/{idx}.{ext}",
    "naming_v": 2,
    "save_text": True,
    "title_filename": False,
    "workers": 6,
    "delay": 0.6,
    "page_size": 20,
    "theme": "dark",
    "monitor_interval": 1800,
    "monitor_enabled": False,
    "auto_download": True,
    "auto_open_dir": False,
    "prompt_close_emu": True,
    "fav_layout": "按博主分类",
    "cred_file": "",
    "max_bytes": 0,
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, LOG_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def load_config() -> Dict[str, Any]:
    ensure_dirs()
    cfg = dict(DEFAULTS)
    raw_nv = 0  # 磁盘上原本的 naming_v（老配置没有这个键）
    try:
        if CONFIG_FILE.exists():
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update({k: v for k, v in raw.items() if k in DEFAULTS or True})
                raw_nv = raw.get("naming_v") or 0
    except Exception:
        pass
    try:
        # 老配置里命名模板只写了目录段（如 "{nickname}"）→ 自动补文件名段和 {content_id}，
        # 否则同博主/同作品的所有图会写到同一个路径互相覆盖。改掉的值顺手存回磁盘。
        from . import paths as _paths
        raw_naming = str(cfg.get("naming") or "")
        fixed = _paths.normalize_template(raw_naming)
        cfg["naming"] = fixed
        if fixed != raw_naming:
            try:
                save_config(cfg)
            except Exception:
                pass
        # 老配置迁移：只有还停留在旧默认模板时才换成「按作品标题建文件夹」的新默认，
        # 用户自己改过的模板不动。
        try:
            nv = int(raw_nv or 0)
        except (TypeError, ValueError):
            nv = 0
        if nv < 2:
            legacy_defaults = (
                _paths.normalize_template("{nickname}/{YYYY}-{MM}/{content_id}_{idx}.{ext}"),
                _paths.normalize_template("{nickname}/{content_id}/{idx}.{ext}"),
            )
            cur = str(cfg.get("naming") or "")
            if not cur or cur in legacy_defaults:
                cfg["naming"] = _paths.normalize_template(_paths.DEFAULT_TEMPLATE)
            cfg["naming_v"] = 2
            try:
                save_config(cfg)
            except Exception:
                pass
    except Exception:
        pass
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    ensure_dirs()
    with _LOCK:
        tmp = CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CONFIG_FILE)


def get(key: str, default: Any = None) -> Any:
    return load_config().get(key, default)


def set_value(key: str, value: Any) -> None:
    cfg = load_config()
    cfg[key] = value
    save_config(cfg)


def save_root_resolved() -> Path:
    root = Path(str(get("save_root") or DEFAULT_SAVE_ROOT))
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        root = Path(DEFAULT_SAVE_ROOT)
        root.mkdir(parents=True, exist_ok=True)
    return root


def source_root() -> Path:
    """工程根：Windows 下 data 与源码同级，打包后同样。"""
    return BASE_DIR
