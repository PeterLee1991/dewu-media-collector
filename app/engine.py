# -*- coding: utf-8 -*-
"""采集引擎：命令队列 + 限速请求 + 并发下载 + 事件回传界面。"""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import api as api_mod
from . import config, db, imagefmt, net, paths
from .eventbus import EventBus
from .models import Author, Feed

EV_LOG = "log"
EV_STATS = "stats"
EV_AUTHOR = "author"
EV_FEED = "feed"
EV_JOB = "job"
EV_PROGRESS = "progress"
EV_FAV = "fav"
EV_STATE = "state"


class ApiError(RuntimeError):
    pass


class DlJob:
    """一个下载任务（一篇作品）。"""

    __slots__ = ("jid", "content_id", "nickname", "total", "done", "failed",
                 "bytes", "state", "started", "paused", "cancelled", "files")

    def __init__(self, jid: int, content_id: str, nickname: str, total: int):
        self.jid = jid
        self.content_id = str(content_id)
        self.nickname = nickname or ""
        self.total = int(total)
        self.done = 0
        self.failed = 0
        self.bytes = 0
        self.state = "run"
        self.started = time.time()
        self.paused = False
        self.cancelled = False
        self.files: List[str] = []

    @property
    def pct(self) -> float:
        if self.total <= 0:
            return 0.0
        return min(100.0, 100.0 * self.done / self.total)

    def payload(self) -> Dict[str, Any]:
        return {"jid": self.jid, "content_id": self.content_id,
                "nickname": self.nickname, "total": self.total, "done": self.done,
                "failed": self.failed, "bytes": self.bytes, "state": self.state,
                "pct": self.pct, "elapsed": time.time() - self.started}



class CollectEngine:
    """所有耗时操作都在后台线程；界面只负责 drain 事件。"""

    def __init__(self, bus: EventBus):
        self.bus = bus
        self.cfg: Dict[str, Any] = config.load_config()
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pool: Optional[ThreadPoolExecutor] = None
        self._api: Optional[api_mod.Api] = None
        self._cred: Optional[api_mod.Credential] = None
        self._lock = threading.RLock()
        self._jobs: Dict[int, DlJob] = {}
        self._jid = 0
        self._monitor_on = False
        self._monitor_thread: Optional[threading.Thread] = None
        self._running = False
        self._task_id = 0
        self._sess = net.make_session()
        self._fav_seen: Dict[str, set] = {"following": set(), "mine": set()}

    # ---------------------------------------------------------------- 基础

    def log(self, text: str, level: str = "info") -> None:
        self.bus.emit(EV_LOG, {"text": text, "level": level,
                               "ts": time.strftime("%H:%M:%S")})

    def emit_stats(self) -> None:
        try:
            st = db.stats()
        except Exception:
            st = {}
        st["jobs"] = len([j for j in self._jobs.values() if j.state == "run"])
        st["running"] = self._running
        st["monitor"] = self._monitor_on
        self.bus.emit(EV_STATS, st)

    def _pool_get(self) -> ThreadPoolExecutor:
        n = max(1, int(self.cfg.get("workers") or 6))
        if self._pool is None or self._pool._max_workers != n:
            if self._pool is not None:
                self._pool.shutdown(wait=False)
            self._pool = ThreadPoolExecutor(max_workers=n, thread_name_prefix="dl")
        return self._pool

    def reload_config(self) -> None:
        self.cfg = config.load_config()
        self._sess = net.make_session()

    # ------------------------------------------------------------ 凭证/接口

    def _load_cred(self) -> Optional[api_mod.Credential]:
        path = str(self.cfg.get("cred_file") or "").strip()
        cands: List[Path] = []
        if path:
            cands.append(Path(path))
        cands.append(config.CRED_FILE)
        cands.append(Path.home() / "Desktop" / "h5headers.json")
        for p in cands:
            try:
                if p and Path(p).exists():
                    c = api_mod.Credential.from_file(Path(p))
                    if c.headers:
                        return c
            except Exception:
                continue
        return None

    def _api_get(self) -> api_mod.Api:
        with self._lock:
            if self._api is not None:
                return self._api
            cred = self._cred or self._load_cred()
            if cred is None:
                raise ApiError("没有可用凭证：请先在「设置 → 凭证」导入 h5headers.json")
            self._cred = cred
            self._api = api_mod.Api(cred, delay=float(self.cfg.get("delay") or 0.6),
                                    log=lambda t, lv="info": self.log(t, lv))
            return self._api

    def set_credential(self, text: str) -> str:
        try:
            cred = api_mod.Credential.from_text(text)
        except Exception as e:
            return "解析失败：%s" % e
        self._cred = cred
        self._api = None
        config.ensure_dirs()
        Path(config.CRED_FILE).write_text(
            __import__("json").dumps({"headers": cred.headers}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        config.set_value("cred_file", str(config.CRED_FILE))
        self.reload_config()
        try:
            a = self._api_get()
            msg = a.probe()
        except Exception as e:
            msg = "载入成功但自检失败：%s" % e
        self.log("凭证已保存：" + msg, "ok" if "ok" in msg else "warn")
        return msg

    def cred_status(self) -> Dict[str, Any]:
        cred = self._cred or self._load_cred()
        if cred is None:
            return {"ok": False, "text": "● 未载入凭证"}
        return {"ok": True, "text": "● 凭证 " + cred.masked(),
                "age_h": round(cred.age_hours, 1)}


    # ---------------------------------------------------------------- 命令

    def call(self, name: str, **kw) -> None:
        """界面线程投递命令；立即返回。"""
        self._q.put((name, kw))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        self._cancel.set()
        self._monitor_on = False
        if self._pool is not None:
            self._pool.shutdown(wait=False)
        self.bus.emit(EV_LOG, {"text": "引擎已停止", "level": "warn",
                               "ts": time.strftime("%H:%M:%S")})

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                name, kw = self._q.get(timeout=0.4)
            except queue.Empty:
                continue
            done = kw.pop("_done", None)
            fn = getattr(self, "_cmd_" + name, None)
            if fn is None:
                self.log("未知命令：" + name, "warn")
                continue
            try:
                self._running = True
                self.bus.emit(EV_STATE, {"running": True, "cmd": name})
                fn(**kw)
            except ApiError as e:
                self.log("接口错误：%s" % e, "err")
            except Exception as e:
                self.log("命令 %s 失败：%s: %s" % (name, type(e).__name__, e), "err")
                self.log(traceback.format_exc(limit=4), "err")
            finally:
                self._running = False
                self.bus.emit(EV_STATE, {"running": False, "cmd": name})
                self.emit_stats()
                if done is not None:
                    try:
                        done()
                    except Exception:
                        pass

    # ------------------------------------------------------------ 控制开关

    def _wait_pause(self) -> bool:
        """暂停中阻塞；返回 True 表示应当中止。"""
        while self._pause.is_set():
            if self._cancel.is_set() or self._stop.is_set():
                return True
            time.sleep(0.2)
        return self._cancel.is_set() or self._stop.is_set()

    def _cmd_pause(self, on: bool = True) -> None:
        if on:
            self._pause.set()
            self.log("已暂停（当前请求完成后停下）", "warn")
        else:
            self._pause.clear()
            self.log("已继续", "ok")
        self.bus.emit(EV_STATE, {"paused": on})
        with self._lock:
            for j in self._jobs.values():
                j.paused = on
        self.emit_stats()

    def _cmd_stop_all(self) -> None:
        self._cancel.set()
        self._pause.clear()
        with self._lock:
            for j in self._jobs.values():
                if j.state in ("run", "pause"):
                    j.state = "cancel"
                    j.cancelled = True
        self.log("已发出全部停止", "warn")
        self.emit_stats()

    def _cmd_reset_cancel(self) -> None:
        self._cancel.clear()
        self._pause.clear()
        self.log("已复位，可继续使用", "ok")


    # -------------------------------------------------------- 博主 / 关注

    def _cmd_search(self, keyword: str = "") -> None:
        kw = (keyword or "").strip()
        if not kw:
            self.log("请输入昵称或得物号", "warn")
            return
        a = self._api_get()
        self.log("搜索「%s」..." % kw)
        lst = a.search_user(kw)
        out = []
        for x in lst:
            out.append({"user_id": x.user_id, "name": x.name, "icon": x.icon,
                        "fans": x.fans, "contents": x.contents, "sign": x.sign})
        self.bus.emit(EV_AUTHOR, {"kind": "search_results", "keyword": kw, "items": out})
        self.log("搜索到 %d 位博主" % len(out), "ok" if out else "warn")

    def _cmd_add_author(self, user_id: str = "", name: str = "",
                        icon: str = "", source: str = "manual") -> None:
        uid = str(user_id or "").strip()
        if not uid:
            self.log("博主 id 为空", "warn")
            return
        a = Author(user_id=uid, name=name, icon=icon, source=source)
        if not a.name:
            try:
                p = self._api_get().profile(uid)
                a.name = p.get("userName") or ""
                a.icon = a.icon or p.get("icon") or ""
                a.fans = p.get("fansNum") or p.get("fans") or 0
                a.contents = p.get("contentNum") or 0
                a.sign = p.get("idiograph") or ""
            except Exception as e:
                self.log("取资料失败（不影响采集）：%s" % e, "warn")
        if not a.name:
            a.name = uid
        db.upsert_author(a)
        self.log("已加入博主：%s (%s)" % (a.name, uid), "ok")
        self.bus.emit(EV_AUTHOR, {"kind": "added", "user_id": uid, "name": a.name})
        self.emit_stats()

    def _cmd_refresh_following(self, pages: int = 6) -> None:
        a = self._api_get()
        self.log("拉取关注动态（最多 %d 页）..." % pages)

        def on_page(p: int, n: int) -> None:
            self.bus.emit(EV_PROGRESS, {"text": "关注列表 第 %d 页，已聚合 %d 人" % (p, n),
                                        "pct": None})

        lst = a.following_authors(pages=pages, stop=lambda: self._cancel.is_set(),
                                  on_page=on_page)
        if not lst:
            self.log("没聚合到关注对象：确认凭证是登录态，且关注的人近期有动态", "warn")
            return
        for x in lst:
            db.upsert_author(x)
        gone = db.prune_following([x.user_id for x in lst])
        self.log("关注列表：%d 位博主（新增/更新），移除 %d 位已取关" % (len(lst), gone), "ok")
        self.bus.emit(EV_AUTHOR, {"kind": "following_done", "n": len(lst)})
        self.emit_stats()

    def _cmd_delete_author(self, user_id: str = "") -> None:
        db.delete_author(user_id)
        self.log("已移除博主 %s（库内作品保留）" % user_id, "warn")
        self.bus.emit(EV_AUTHOR, {"kind": "deleted", "user_id": user_id})
        self.emit_stats()

    def _cmd_set_monitor(self, user_id: str = "", on: bool = True) -> None:
        db.set_monitor(user_id, on)
        self.bus.emit(EV_AUTHOR, {"kind": "monitor", "user_id": user_id, "on": on})
        self.emit_stats()

    def _cmd_toggle_monitor_all(self, on: bool = True) -> None:
        self._monitor_on = bool(on)
        if on:
            self._start_monitor()
            self.log("自动监控已开启（每 %d 分钟检查一次）"
                     % max(1, int(self.cfg.get("monitor_interval") or 1800) // 60), "ok")
        else:
            self.log("自动监控已关闭", "warn")
        self.emit_stats()

    def _start_monitor(self) -> None:
        if self._monitor_thread and self._monitor_thread.is_alive():
            return

        def loop() -> None:
            while self._monitor_on and not self._stop.is_set():
                iv = max(300, int(self.cfg.get("monitor_interval") or 1800))
                for _ in range(iv):
                    if not self._monitor_on or self._stop.is_set():
                        return
                    time.sleep(1)
                if self._monitor_on:
                    self.call("collect_monitored")

        self._monitor_thread = threading.Thread(target=loop, name="monitor", daemon=True)
        self._monitor_thread.start()


    # ---------------------------------------------------------------- 采集

    def _cmd_collect(self, uids: List[str] = None, mode: str = "new",
                     limit: int = 0, download: bool = True) -> None:
        """mode: new=只要新作品；all=全量；latest=只要最新一页。"""
        uids = [str(u) for u in (uids or []) if str(u)]
        if not uids:
            self.log("没有选中博主", "warn")
            return
        self._cancel.clear()
        a = self._api_get()
        self.log("开始采集 %d 位博主（mode=%s）" % (len(uids), mode), "ok")
        total_new = 0
        for idx, uid in enumerate(uids, 1):
            if self._wait_pause():
                self.log("已中止采集", "warn")
                return
            row = db.get_author(uid) or {"user_id": uid, "name": uid}
            nick = row.get("name") or uid
            self.bus.emit(EV_PROGRESS, {"text": "采集 %d/%d %s" % (idx, len(uids), nick),
                                        "pct": 100.0 * (idx - 1) / len(uids)})
            try:
                feeds = self._fetch_feeds(a, row, mode, limit, nick)
            except ApiError as e:
                self.log("%s 采集失败：%s" % (nick, e), "err")
                continue
            # 作者信息回填：手工按 uid 添加时 name 就是 uid，采到作品后用真实昵称/头像替换
            real_name = next((f.author_name for f in feeds if f.author_name), "")
            real_icon = next((f.author_icon for f in feeds if f.author_icon), "")
            if real_name or real_icon:
                old = row.get("name") or ""
                use_name = real_name if (real_name and (not old or old == uid)) else old
                db.upsert_author({"user_id": uid, "name": use_name or uid,
                                  "icon": real_icon or row.get("icon") or "",
                                  "sign": row.get("sign") or "",
                                  "source": row.get("source") or "manual"})
                if use_name and use_name != nick:
                    nick = use_name
                    row["name"] = use_name
            new = 0
            prev = db.existing_ids(uid)
            for f in feeds:
                is_new = db.upsert_feed(f, "pending")
                if is_new:
                    new += 1
                if mode != "latest" or True:
                    self.bus.emit(EV_FEED, {"kind": "upsert",
                                            "content_id": f.content_id,
                                            "author_id": uid, "name": nick})
            total_new += new
            db.touch_sync(uid)
            self.log("%s：拿到 %d 篇，其中新增 %d 篇" % (nick, len(feeds), new), "ok")
            if download and self.cfg.get("auto_download", True) and feeds:
                self._spawn_downloads(feeds, nick)
        self.bus.emit(EV_PROGRESS, {"text": "采集完成，新增 %d 篇" % total_new, "pct": 100.0})
        self.log("采集完成：新增 %d 篇作品" % total_new, "ok")
        self.emit_stats()

    def _cmd_load_page(self, user_id: str = "", last_id: int = 0,
                       page_size: int = 0, box: Dict[str, Any] = None) -> None:
        """浏览作品列表时按页加载：只取一页、立即入库，并把游标写回 box。"""
        uid = str(user_id or "")
        if box is None:
            box = {}
        try:
            if not uid:
                raise ApiError("缺少博主 ID")
            self._cancel.clear()
            a = self._api_get()
            row = db.get_author(uid) or {"user_id": uid, "name": uid}
            nick = row.get("name") or uid
            ps = int(page_size or self.cfg.get("page_size") or 20)
            d = a.uhome_page(uid, int(last_id or 0), ps)
            data = d.get("data") or {}
            lst = data.get("list") or []
            total_all = 0
            try:
                total_all = int((data.get("trendsTotalInfo") or {}).get("allTotal") or 0)
            except Exception:
                pass
            feeds: List[Feed] = []
            for item in lst:
                f = Feed.from_raw(item, None)
                if f:
                    feeds.append(f)
            new = 0
            for f in feeds:
                if db.upsert_feed(f, "pending"):
                    new += 1
                self.bus.emit(EV_FEED, {"kind": "upsert",
                                        "content_id": f.content_id,
                                        "author_id": uid, "name": nick})
            real_name = next((f.author_name for f in feeds if f.author_name), "")
            real_icon = next((f.author_icon for f in feeds if f.author_icon), "")
            if real_name or real_icon:
                old = row.get("name") or ""
                use_name = real_name if (real_name and (not old or old == uid)) else old
                db.upsert_author({"user_id": uid, "name": use_name or uid,
                                  "icon": real_icon or row.get("icon") or "",
                                  "sign": row.get("sign") or "",
                                  "source": row.get("source") or "manual"})
            nid = int(data.get("lastId") or 0)
            has_more = bool(lst and nid and nid != int(last_id or 0))
            db.touch_sync(uid)
            self.log("%s：浏览加载 %d 篇（新增 %d 篇）" % (nick, len(feeds), new), "ok")
            box.update(ok=True, count=len(feeds), new=new, last_id=nid,
                       has_more=has_more, total=total_all, error="")
        except Exception as e:
            box.update(ok=False, count=0, new=0, last_id=int(last_id or 0),
                       has_more=False, total=0, error=str(e))
            raise
        finally:
            self.emit_stats()

    def _fetch_feeds(self, a: api_mod.Api, row: Dict[str, Any], mode: str,
                     limit: int, nick: str) -> List[Feed]:
        uid = str(row.get("user_id") or row.get("uid") or "")
        page_size = int(self.cfg.get("page_size") or 20)
        known = db.existing_ids(uid)
        # 只有「翻到过最后一页」的博主（full_synced=1）才允许整页都已知就提前收工。
        # 库里只有最新 1 页（之前点过「仅最新」）时提前停，就永远补不齐老作品。
        exhaustive = bool(row.get("full_synced"))
        out: List[Feed] = []
        last_id = 0
        page = 0
        total_all = 0
        stopped = False
        reached_end = False
        max_pages = 1 if mode == "latest" else (0 if not limit else 9999)

        def on_page(p: int, n: int) -> None:
            hint = (" / 主页共 %d 篇" % total_all) if total_all else ""
            self.bus.emit(EV_PROGRESS,
                          {"text": "%s 第 %d 页 / 新取 %d 篇%s" % (nick, p, n, hint),
                           "pct": None})

        while True:
            if self._wait_pause():
                stopped = True
                break
            d = a.uhome_page(uid, last_id, page_size)
            data = d.get("data") or {}
            lst = data.get("list") or []
            try:
                t = int((data.get("trendsTotalInfo") or {}).get("allTotal") or 0)
                if t > total_all:
                    total_all = t
            except Exception:
                pass
            page += 1
            fresh = 0
            for item in lst:
                f = Feed.from_raw(item, None)
                if not f or f.content_id in known:
                    continue
                fresh += 1
                out.append(f)
                if limit and len(out) >= limit:
                    break
            on_page(page, len(out))
            if limit and len(out) >= limit:
                break
            if mode == "new" and exhaustive and lst and fresh == 0:
                break
            if max_pages and page >= max_pages:
                break
            nid = data.get("lastId")
            if not lst or not nid or nid == last_id:
                reached_end = True
                break
            last_id = nid

        done_scan = (reached_end and not stopped and page > 0
                     and not self._cancel.is_set()
                     and not (limit and len(out) >= limit))
        if mode in ("all", "new") and done_scan:
            db.set_full_synced(uid, True)
            local_n = len(known) + len(out)
            if total_all and local_n < total_all:
                self.log("%s：本地 %d 篇，主页显示 %d 篇（接口只返回了这么多）"
                         % (nick, local_n, total_all), "warn")
        return out

    def _cmd_collect_monitored(self) -> None:
        rows = [r for r in db.list_authors() if r.get("monitor")]
        if not rows:
            self.log("监控列表为空", "warn")
            return
        self._cmd_collect([r["user_id"] for r in rows], "new")

    def _cmd_collect_all(self, mode: str = "new", limit: int = 0) -> None:
        rows = db.list_authors()
        self._cmd_collect([r["user_id"] for r in rows], mode, limit)

    # ------------------------------------------------- 免凭证 / 设备通道

    def _cmd_ssr_collect(self, links: str = "", workers: int = 6,
                         download: bool = True) -> None:
        """免凭证通道：粘贴作品链接/ID，直接抓正文+原图。

        走 m.dewu.com 的 SSR 分享页，不需要任何凭证、不需要模拟器。
        代价：只能逐篇取，拿不到博主作品列表。
        """
        from . import ssr as ssr_mod
        ids = ssr_mod.extract_ids(links)
        if not ids:
            self.log("没解析到作品 ID（贴链接或纯数字 ID 都行）", "warn")
            return
        self._cancel.clear()
        workers = max(1, min(int(workers or 6), 12))
        self.log("免凭证抓取：%d 个作品，%d 并发" % (len(ids), workers), "ok")
        got = {"n": 0, "ok": 0, "err": 0}
        total = len(ids)

        def on_one(cid: str, feed, err: str) -> None:
            got["n"] += 1
            pct = 100.0 * got["n"] / max(1, total)
            if feed is None:
                got["err"] += 1
                self.log("%s 失败：%s" % (cid, err), "err")
            else:
                got["ok"] += 1
                db.upsert_feed(feed, "pending" if download else "done")
                self.bus.emit(EV_FEED, {"kind": "upsert",
                                        "content_id": feed.content_id,
                                        "author_id": "", "name": feed.author_name})
            self.bus.emit(EV_PROGRESS, {"text": "免凭证 %d/%d 成功 %d 失败 %d"
                                        % (got["n"], total, got["ok"], got["err"]),
                                        "pct": pct})

        feeds = ssr_mod.fetch_many(ids, workers,
                                   stop=lambda: self._cancel.is_set(),
                                   on_one=on_one)
        self.log("免凭证抓取完成：成功 %d 篇，失败 %d 篇" % (got["ok"], got["err"]),
                 "ok" if got["ok"] else "warn")
        if download and feeds and not self._cancel.is_set():
            self._spawn_downloads(feeds, "")
        self.emit_stats()

    def _cmd_detect_env(self) -> None:
        from . import device
        if not device.adb_ok():
            self.log("没找到 adb（vendor\\adb 应随包带上）", "err")
            return
        devs = device.devices()
        emus = device.emulators()
        if emus:
            self.log("本机模拟器：" + "、".join(e["name"] for e in emus), "ok")
        else:
            self.log("本机没装安卓模拟器（MuMu/雷电/BlueStacks 都行）", "warn")
        if not devs:
            self.log("当前没有已连接的设备。装好模拟器后点「启动模拟器」或手动开一次。", "warn")
            return
        for d in devs:
            self.log("设备 %s 安卓 %s %s" % (d["serial"], d["android"] or "?",
                                             "（已装得物）" if d["pkg"] else "（未装得物）"))

    def _cmd_install_dewu(self, serial: str = "") -> None:
        from . import device
        s = serial or (device.devices() or [{}])[0].get("serial", "")
        if not s:
            self.log("没有已连接的设备", "err")
            return
        self.log("开始安装得物到 %s…（大包，可能要几分钟）" % s, "ok")
        ok, msg = device.install_dewu(s)
        self.log(msg, "ok" if ok else "err")

    def _cmd_grab_cred(self, serial: str = "") -> None:
        """一键抓凭证：从设备/模拟器的 WebView 读 cookie，直接写入凭证。"""
        from . import device
        if not device.adb_ok():
            self.log("没找到 adb", "err")
            return
        devs = device.devices()
        s = serial or (devs[0].get("serial", "") if devs else "")
        if not s:
            self.log("没有已连接的设备：先开模拟器（或插手机开 USB 调试）", "err")
            return
        self.log("正在从 %s 抓取登录凭证…" % s, "ok")
        h, log = device.grab_credential(s, timeout=60.0)
        for line in (log or "").splitlines():
            if line.strip():
                self.log("  " + line, "info")
        if not h:
            self.log("抓取失败：请在设备里打开得物并登录后重试", "err")
            return
        import json as _json
        self.set_credential(_json.dumps({"method": "HEADERS", "headers": h},
                                        ensure_ascii=False))
        self.log("凭证已导入，可以直接采集了", "ok")
        self.bus.emit(EV_STATE, {"cred": self.cred_status()})


    # ---------------------------------------------------------------- 下载

    def _new_job(self, content_id: str, nick: str, total: int) -> DlJob:
        with self._lock:
            self._jid += 1
            j = DlJob(self._jid, content_id, nick, total)
            self._jobs[j.jid] = j
        self.bus.emit(EV_JOB, {"kind": "start", **j.payload()})
        return j

    def _job_emit(self, j: DlJob) -> None:
        self.bus.emit(EV_JOB, {"kind": "update", **j.payload()})

    def _spawn_downloads(self, feeds: List[Feed], nick: str) -> None:
        pool = self._pool_get()
        for f in feeds:
            n = f.n_media
            if n <= 0:
                db.set_feed_status(f.content_id, "empty")
                continue
            j = self._new_job(f.content_id, nick, n)
            pool.submit(self._download_feed, f, j)

    def _download_feed(self, f: Feed, j: DlJob, root_override: str = "",
                       tpl_override: str = "") -> None:
        root = root_override or config.save_root_resolved()
        tpl = tpl_override or str(self.cfg.get("naming") or paths.DEFAULT_TEMPLATE)
        ext_key = str(self.cfg.get("save_format") or "original")
        quality = str(self.cfg.get("quality") or "high")
        want_img = bool(self.cfg.get("download_images", True))
        want_vid = bool(self.cfg.get("download_video", True))
        save_text = bool(self.cfg.get("save_text", True))
        title_filename = bool(self.cfg.get("title_filename", False))
        urls: List[tuple] = []
        if want_img:
            urls += [("img", u) for u in f.images]
        if want_vid:
            urls += [("vid", u) for u in f.videos]
        total = len(urls)
        j.total = total
        if total <= 0:
            j.state = "done"
            db.set_feed_status(f.content_id, "done")
            self._job_emit(j)
            return
        directory = paths.build_dir(root, tpl, j.nickname, f.author_id,
                                    f.content_id, f.create_at, f.caption)
        try:
            if os.path.isfile(directory):
                # 旧版命名模板只写了目录段时，正好比所有图都写到这里，留下一个同名文件挡住建目录
                try:
                    os.replace(directory, directory + ".old")
                except OSError:
                    pass
            Path(directory).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            j.state = "err"
            j.failed = total
            self.log("建目录失败 %s：%s" % (directory, e), "err")
            self._job_emit(j)
            return
        db.set_feed_dirs(f.content_id, directory)
        ok_n = 0
        for idx, (kind, url) in enumerate(urls, 1):
            while j.paused and not j.cancelled:
                time.sleep(0.2)
            if j.cancelled or self._cancel.is_set():
                j.state = "cancel"
                db.set_feed_status(f.content_id, "partial")
                self._job_emit(j)
                return
            real = api_mod.quality_url(url, quality) if kind == "img" else url
            ext = (os.path.splitext(url.split("?")[0])[1] or ".jpg").lstrip(".")
            if kind == "vid":
                ext = "mp4"
            dst = paths.build_file_path(root, tpl, j.nickname, f.author_id,
                                        f.content_id, f.create_at, idx,
                                        ext, kind, f.caption,
                                        title_filename=title_filename)
            try:
                if os.path.exists(dst) and os.path.getsize(dst) > 0:
                    size = os.path.getsize(dst)
                    j.done += 1
                    j.bytes += size
                    ok_n += 1
                    db.record_file(f.content_id, dst.replace("/", os.sep), size, kind)
                    self._job_emit(j)
                    continue
            except OSError:
                pass
            try:
                res = net.download_file(self._sess, [real], Path(dst.replace("/", os.sep)),
                                        timeout=40, retry=2,
                                        cancel=lambda: (j.cancelled or self._cancel.is_set()),
                                        pause=lambda: j.paused)
            except Exception as e:
                res = None
                self.log("下载异常 %s：%s" % (os.path.basename(dst), e), "err")
            if res is not None and getattr(res, "ok", False):
                final = dst
                if kind == "img" and ext_key and ext_key != "original":
                    try:
                        final = imagefmt.convert(dst, ext_key)
                    except Exception:
                        final = dst
                try:
                    size = os.path.getsize(final)
                except OSError:
                    size = 0
                j.done += 1
                j.bytes += size
                ok_n += 1
                j.files.append(final)
                db.record_file(f.content_id, final.replace("/", os.sep), size, kind)
            else:
                j.failed += 1
            self._job_emit(j)
        if save_text:
            self._save_caption(f, directory, root, j)
        j.state = "done" if j.failed == 0 else ("partial" if ok_n else "err")
        db.set_feed_status(f.content_id, "done" if j.failed == 0 else "partial")
        self._job_emit(j)
        self.log("完成 %s：%d/%d 张，%.1f MB" % (f.caption[:16], j.done, j.total,
                                              j.bytes / 1048576.0),
                 "ok" if j.failed == 0 else "warn")
        self.emit_stats()


    def _save_caption(self, f: Feed, directory: str, root: str, j: DlJob) -> None:
        """把作品标题+正文写进作品目录的 文案.txt（平铺模板用 文案_<id>.txt 防覆盖）。"""
        title = (f.title or "").strip()
        text = (f.text or "").strip()
        if not title and not text:
            return
        try:
            if title and text and title != text:
                body = title + "\n\n" + text
            else:
                body = title or text
            d = Path(directory)
            d.mkdir(parents=True, exist_ok=True)
            flat = (os.path.normcase(os.path.abspath(str(directory)))
                    == os.path.normcase(os.path.abspath(str(root))))
            name = ("文案_%s.txt" % f.content_id) if flat else "文案.txt"
            p = d / name
            tmp = d / (name + ".tmp")
            with open(str(tmp), "w", encoding="utf-8-sig", newline="\n") as fp:
                fp.write(body + "\n")
            os.replace(str(tmp), str(p))
            size = os.path.getsize(str(p))
            sp = str(p).replace("/", os.sep)
            db.record_file(f.content_id, sp, size, "txt")
            if sp not in j.files:
                j.files.append(sp)
        except Exception as e:
            self.log("保存文案失败 %s：%s" % (f.content_id, e), "warn")

    def _cmd_download_pending(self, limit: int = 0) -> None:
        rows = db.pending_feeds(limit)
        if not rows:
            self.log("没有待下载作品", "ok")
            return
        self.log("开始补下 %d 篇待下载作品" % len(rows), "ok")
        self._cancel.clear()
        pool = self._pool_get()
        for r in rows:
            if self._cancel.is_set():
                break
            f = Feed(content_id=r["content_id"], author_id=r["author_id"],
                     author_name=r["author_name"], author_icon=r.get("author_icon") or "",
                     title=r.get("title") or "", text=r.get("text") or "",
                     create_at=r.get("create_at") or 0, fmt_time=r.get("fmt_time") or "",
                     like=r.get("likes") or 0, comment=r.get("comments") or 0,
                     collect=r.get("collects") or 0,
                     images=r.get("images") or [], videos=r.get("videos") or [],
                     cover=r.get("cover") or "")
            n = f.n_media
            if n <= 0:
                db.set_feed_status(f.content_id, "empty")
                continue
            j = self._new_job(f.content_id, r["author_name"] or "", n)
            pool.submit(self._download_feed, f, j)

    def _cmd_pause_job(self, jid: int = 0, pause: bool = True) -> None:
        j = self._jobs.get(int(jid))
        if j:
            j.paused = bool(pause)
            j.state = "pause" if pause else "run"
            self._job_emit(j)

    def _cmd_cancel_job(self, jid: int = 0) -> None:
        j = self._jobs.get(int(jid))
        if j:
            j.cancelled = True
            j.paused = False
            j.state = "cancel"
            self._job_emit(j)
            self.log("已取消：%s" % (j.nickname or j.content_id), "warn")

    def _cmd_clear_jobs(self) -> None:
        with self._lock:
            self._jobs.clear()
        self.bus.emit(EV_JOB, {"kind": "clear"})
        self.emit_stats()

    def jobs_snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [j.payload() for j in self._jobs.values()]

    def _cmd_pause_jobs_all(self, on: bool = True) -> None:
        with self._lock:
            for j in self._jobs.values():
                if j.state in ("run", "pause"):
                    j.paused = bool(on)
                    j.state = "pause" if on else "run"
                    self._job_emit(j)

    # ------------------------------------------------------- 关注动态/我的作品

    def _cmd_refresh_fav(self, source: str = "following", pages: int = 3) -> None:
        """拉「关注动态」或「我的作品」。

        得物 30 余条喜欢/收藏候选路径全部 404，能用的只有：
          following → GET /sns-rec/v1/attention/feed（一页 21 条）
          mine      → POST /sns-user-biz/v1/h5/draft/data-center/content-list
        """
        src = source if source in ("following", "mine") else "following"
        label = paths.FAV_DIRS.get(src, src)
        a = self._api_get()
        self.log("拉取%s..." % label)
        got = 0
        seen = set()
        last_id = 0
        for p in range(max(1, pages)):
            if self._cancel.is_set():
                break
            try:
                if src == "following":
                    d = a.attention_page(20, last_id)
                else:
                    d = a.my_contents(page=p + 1, page_size=20)
            except ApiError as e:
                self.log("%s接口不可用：%s" % (label, e), "warn")
                break
            data = d.get("data") or {}
            lst = data.get("list") or []
            for item in lst:
                f = Feed.from_raw(item, None)
                if not f or f.content_id in seen:
                    continue
                seen.add(f.content_id)
                db.upsert_feed(f, "pending")
                db.upsert_fav(f.content_id, src, f.caption, f.cover,
                              f.author_id, f.author_name, f.kind, f.n_media)
                got += 1
            self.bus.emit(EV_PROGRESS, {"text": "%s 第 %d 页 / %d 条" % (label, p + 1, got),
                                        "pct": None})
            nid = data.get("lastId")
            if not lst or not nid or nid == last_id:
                break
            last_id = nid
        self.log("%s：%d 条" % (label, got), "ok" if got else "warn")
        self.bus.emit(EV_FAV, {"kind": "refresh", "source": src, "n": got})
        self.emit_stats()

    def _cmd_download_fav(self, source: str = "following", layout: str = "按博主分类",
                          only_missing: bool = True, limit: int = 200) -> None:
        rows = db.list_fav(source, limit if limit else 0)
        if not rows:
            self.log("列表为空，先刷新一次", "warn")
            return
        root = config.save_root_resolved()
        fav_base = paths.fav_root(root, source, True)
        tpl = paths.fav_template(layout)
        self.log("下载%s → %s（%s）" % (paths.FAV_DIRS.get(source, source),
                                      fav_base, layout), "ok")
        pool = self._pool_get()
        ids = []
        for r in rows:
            frow = db.get_feed(r["content_id"])
            if not frow:
                ids.append(r["content_id"])
                continue
            ids.append(r["content_id"])
            f = Feed(content_id=frow["content_id"], author_id=frow.get("author_id") or "",
                     author_name=frow.get("author_name") or r.get("author_name") or "",
                     title=frow.get("title") or "", text=frow.get("text") or "",
                     create_at=frow.get("create_at") or 0,
                     images=frow.get("images") or [], videos=frow.get("videos") or [],
                     cover=frow.get("cover") or "")
            if f.n_media <= 0:
                continue
            j = self._new_job(f.content_id, f.author_name or "", f.n_media)
            pool.submit(self._download_feed, f, j, fav_base, tpl)
        db.set_fav_status(source, ids, "queued")
        self.bus.emit(EV_FAV, {"kind": "download", "source": source, "n": len(ids)})

    # ------------------------------------------------------------------ 维护

    def _cmd_repair(self) -> None:
        """检查库里的文件是否还在；丢了的标成 pending。"""
        rows = db.all_files()
        miss = 0
        for r in rows:
            if not os.path.exists(r["path"]):
                db.drop_file(r["path"])
                db.set_feed_status(r["content_id"], "pending")
                miss += 1
        self.log("校验 %d 个文件，%d 个丢失已重新排队" % (len(rows), miss), "ok")
        self.emit_stats()

    def _cmd_open_dir(self, path: str = "") -> None:
        target = Path(str(path or config.save_root_resolved()))
        try:
            target.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        err = None
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
            return
        except Exception as e:
            err = e
        # os.startfile 在部分环境会被拒（WinError 5），退一步用 explorer 拉起
        try:
            subprocess.Popen(["explorer", str(target)])
            return
        except Exception:
            pass
        self.log("打开目录失败：%s（路径：%s）" % (err, target), "warn")

    def _cmd_probe(self) -> None:
        try:
            a = self._api_get()
            msg = a.probe()
            self.log("自检：" + msg, "ok" if "ok" in msg else "err")
        except Exception as e:
            self.log("自检失败：%s" % e, "err")

    def _cmd_refresh_stats(self) -> None:
        self.emit_stats()
