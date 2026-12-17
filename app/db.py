# -*- coding: utf-8 -*-
"""SQLite 库：博主、作品、文件、关注动态/我的作品。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

_LOCK = threading.RLock()
_LOCAL = threading.local()
_PATH: str = ""

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS authors (
        user_id TEXT PRIMARY KEY,
        name TEXT DEFAULT '',
        icon TEXT DEFAULT '',
        fans INTEGER DEFAULT 0,
        contents INTEGER DEFAULT 0,
        sign TEXT DEFAULT '',
        v_icon TEXT DEFAULT '',
        source TEXT DEFAULT 'manual',
        rank INTEGER DEFAULT 0,
        monitor INTEGER DEFAULT 0,
        joined_at INTEGER DEFAULT 0,
        followed INTEGER DEFAULT 0,
        last_sync INTEGER DEFAULT 0,
        full_synced INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS feeds (
        content_id TEXT PRIMARY KEY,
        author_id TEXT DEFAULT '',
        author_name TEXT DEFAULT '',
        author_icon TEXT DEFAULT '',
        title TEXT DEFAULT '',
        text TEXT DEFAULT '',
        create_at INTEGER DEFAULT 0,
        fmt_time TEXT DEFAULT '',
        is_top INTEGER DEFAULT 0,
        likes INTEGER DEFAULT 0,
        comments INTEGER DEFAULT 0,
        collects INTEGER DEFAULT 0,
        reads INTEGER DEFAULT 0,
        shares INTEGER DEFAULT 0,
        images TEXT DEFAULT '[]',
        videos TEXT DEFAULT '[]',
        cover TEXT DEFAULT '',
        kind TEXT DEFAULT 'image',
        n_media INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending',
        directory TEXT DEFAULT '',
        added_at INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS files (
        content_id TEXT NOT NULL,
        path TEXT NOT NULL,
        size INTEGER DEFAULT 0,
        kind TEXT DEFAULT 'img',
        at INTEGER DEFAULT 0,
        PRIMARY KEY (content_id, path)
    )""",
    """CREATE TABLE IF NOT EXISTS fav (
        content_id TEXT NOT NULL,
        source TEXT NOT NULL,
        title TEXT DEFAULT '',
        cover TEXT DEFAULT '',
        author_id TEXT DEFAULT '',
        author_name TEXT DEFAULT '',
        kind TEXT DEFAULT 'image',
        n_media INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending',
        added_at INTEGER DEFAULT 0,
        PRIMARY KEY (content_id, source)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_feeds_author ON feeds(author_id)",
    "CREATE INDEX IF NOT EXISTS idx_feeds_status ON feeds(status)",
    "CREATE INDEX IF NOT EXISTS idx_feeds_status_added ON feeds(status, added_at)",
    "CREATE INDEX IF NOT EXISTS idx_files_cid ON files(content_id)",
    "CREATE INDEX IF NOT EXISTS idx_fav_source ON fav(source)",
]


def init(path: Any) -> None:
    global _PATH
    _PATH = str(path)
    Path(_PATH).parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        c = conn()
        for sql in SCHEMA:
            c.execute(sql)
        # 老库迁移：补 full_synced 列（是否完整翻到过最后一页）
        cols = {r[1] for r in c.execute("PRAGMA table_info(authors)").fetchall()}
        if "full_synced" not in cols:
            c.execute("ALTER TABLE authors ADD COLUMN full_synced INTEGER DEFAULT 0")
        # 旧版命名模板只写目录段（"{nickname}"）时所有图写到同一个 path 互相覆盖，
        # files 里同一个 path 挂在多个 content_id 下 → 清掉这些记录，对应作品改回 pending，
        # 让「续传待下载」按新模板重新下载到正确的路径。
        try:
            dup = [r[0] for r in c.execute(
                "SELECT path FROM files GROUP BY path HAVING COUNT(*) > 1").fetchall()]
            if dup:
                cids = set()
                for pth in dup:
                    for r in c.execute("SELECT content_id FROM files WHERE path=?", (pth,)).fetchall():
                        cids.add(r[0])
                    c.execute("DELETE FROM files WHERE path=?", (pth,))
                for cid in cids:
                    # 受牵连的作品整条清空：剩下的行也指向旧覆盖路径下的文件
                    c.execute("DELETE FROM files WHERE content_id=?", (cid,))
                    c.execute("UPDATE feeds SET status='pending' WHERE content_id=?", (cid,))
        except Exception:
            pass
        c.commit()



def conn() -> sqlite3.Connection:
    c = getattr(_LOCAL, "conn", None)
    if c is None or getattr(_LOCAL, "path", "") != _PATH:
        c = sqlite3.connect(_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        # 排序/分组用内存临时表：有的环境下 TEMP 目录不可用，SQLite 建临时文件会报
        # "unable to open database file"（打包版曾出现，读待下载列表必崩）。
        try:
            c.execute("PRAGMA temp_store=MEMORY")
        except Exception:
            pass
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        _LOCAL.conn = c
        _LOCAL.path = _PATH
    return c


def close() -> None:
    c = getattr(_LOCAL, "conn", None)
    if c is not None:
        try:
            c.close()
        except Exception:
            pass
        _LOCAL.conn = None


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------------ authors

def upsert_author(a: Any, touch_join: bool = True) -> None:
    row = a.to_row() if hasattr(a, "to_row") else dict(a)
    uid = str(row.get("user_id") or "")
    if not uid:
        return
    with _LOCK:
        c = conn()
        old = c.execute("SELECT joined_at, monitor, followed, source FROM authors WHERE user_id=?",
                        (uid,)).fetchone()
        joined = int(old["joined_at"]) if old and old["joined_at"] else _now()
        monitor = int(old["monitor"]) if old else int(row.get("monitor") or 0)
        followed = int(row.get("followed") or (old["followed"] if old else 0) or 0)
        c.execute("""INSERT INTO authors
            (user_id, name, icon, fans, contents, sign, v_icon, source, rank,
             monitor, joined_at, followed, last_sync)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                name=excluded.name,
                icon=CASE WHEN excluded.icon<>'' THEN excluded.icon ELSE authors.icon END,
                fans=CASE WHEN excluded.fans>0 THEN excluded.fans ELSE authors.fans END,
                contents=CASE WHEN excluded.contents>0 THEN excluded.contents ELSE authors.contents END,
                sign=CASE WHEN excluded.sign<>'' THEN excluded.sign ELSE authors.sign END,
                v_icon=CASE WHEN excluded.v_icon<>'' THEN excluded.v_icon ELSE authors.v_icon END,
                source=CASE WHEN excluded.source<>'' THEN excluded.source ELSE authors.source END,
                rank=CASE WHEN excluded.rank>0 THEN excluded.rank ELSE authors.rank END,
                followed=excluded.followed""",
            (uid, row.get("name") or "", row.get("icon") or "",
             int(row.get("fans") or 0), int(row.get("contents") or 0),
             row.get("sign") or "", row.get("v_icon") or "",
             row.get("source") or "manual", int(row.get("rank") or 0),
             monitor, joined, followed, _now()))
        if not touch_join and old:
            c.execute("UPDATE authors SET joined_at=? WHERE user_id=?", (old["joined_at"], uid))
        c.commit()


def list_authors(sort: str = "关注先后") -> List[Dict[str, Any]]:
    order = "followed DESC, rank ASC, joined_at ASC"
    if sort == "昵称":
        order = "name COLLATE NOCASE ASC"
    elif sort == "粉丝数":
        order = "fans DESC"
    elif sort == "作品数":
        order = "contents DESC"
    elif sort == "加入时间":
        order = "joined_at DESC"
    with _LOCK:
        rows = conn().execute("SELECT * FROM authors ORDER BY " + order).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        n, files, size = feed_stats(r["user_id"])
        d["feeds_n"] = n
        d["files_n"] = files
        d["bytes"] = size
        out.append(d)
    return out


def feed_stats(user_id: str) -> Tuple[int, int, int]:
    with _LOCK:
        c = conn()
        n = c.execute("SELECT COUNT(*) FROM feeds WHERE author_id=?", (str(user_id),)).fetchone()[0]
        r = c.execute("""SELECT COUNT(*) AS n, COALESCE(SUM(f.size),0) AS b
                         FROM files f JOIN feeds w ON w.content_id=f.content_id
                         WHERE w.author_id=?""", (str(user_id),)).fetchone()
    return int(n or 0), int(r["n"] or 0), int(r["b"] or 0)


def get_author(user_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        r = conn().execute("SELECT * FROM authors WHERE user_id=?", (str(user_id),)).fetchone()
    return dict(r) if r else None


def delete_author(user_id: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("DELETE FROM authors WHERE user_id=?", (str(user_id),))
        c.commit()


def set_monitor(user_id: str, on: bool) -> None:
    with _LOCK:
        c = conn()
        c.execute("UPDATE authors SET monitor=? WHERE user_id=?", (1 if on else 0, str(user_id)))
        c.commit()


def touch_sync(user_id: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("UPDATE authors SET last_sync=? WHERE user_id=?", (_now(), str(user_id)))
        c.commit()


def set_full_synced(user_id: str, on: bool = True) -> None:
    """标记博主是否做过一次完整扫描（翻到过最后一页）。"""
    with _LOCK:
        c = conn()
        c.execute("UPDATE authors SET full_synced=? WHERE user_id=?",
                  (1 if on else 0, str(user_id)))
        c.commit()


def prune_following(keep_uids: Iterable[str]) -> int:
    keep = {str(u) for u in keep_uids}
    with _LOCK:
        c = conn()
        rows = c.execute("SELECT user_id FROM authors WHERE source='follow'").fetchall()
        gone = [r["user_id"] for r in rows if r["user_id"] not in keep]
        for uid in gone:
            c.execute("DELETE FROM authors WHERE user_id=? AND source='follow'", (uid,))
        c.commit()
    return len(gone)


def stats() -> Dict[str, int]:
    with _LOCK:
        c = conn()
        a = c.execute("SELECT COUNT(*) FROM authors").fetchone()[0]
        f = c.execute("SELECT COUNT(*) FROM feeds").fetchone()[0]
        fl = c.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        b = c.execute("SELECT COALESCE(SUM(size),0) FROM files").fetchone()[0]
        fw = c.execute("SELECT COUNT(*) FROM fav WHERE source='following'").fetchone()[0]
        mn = c.execute("SELECT COUNT(*) FROM fav WHERE source='mine'").fetchone()[0]
        pd = c.execute("SELECT COUNT(*) FROM feeds WHERE status='pending'").fetchone()[0]
    return {"authors": int(a), "feeds": int(f), "files": int(fl), "bytes": int(b or 0),
            "following": int(fw), "mine": int(mn), "pending": int(pd)}



# -------------------------------------------------------------------- feeds

FEED_COLS = ("content_id", "author_id", "author_name", "author_icon", "title", "text",
             "create_at", "fmt_time", "is_top", "likes", "comments", "collects",
             "reads", "shares", "images", "videos", "cover", "kind", "n_media")


def upsert_feed(f: Any, status: str = "pending", directory: str = "") -> bool:
    row = f.to_row() if hasattr(f, "to_row") else dict(f)
    cid = str(row.get("content_id") or "")
    if not cid:
        return False
    images = json.dumps(row.get("images") or [], ensure_ascii=False)
    videos = json.dumps(row.get("videos") or [], ensure_ascii=False)
    vals = [cid, str(row.get("author_id") or ""), row.get("author_name") or "",
            row.get("author_icon") or "", row.get("title") or "", row.get("text") or "",
            int(row.get("create_at") or 0), row.get("fmt_time") or "",
            int(row.get("is_top") or 0), int(row.get("like") or 0),
            int(row.get("comment") or 0), int(row.get("collect") or 0),
            int(row.get("read") or 0), int(row.get("share") or 0),
            images, videos, row.get("cover") or "", row.get("kind") or "image",
            int(row.get("n_media") or 0)]
    with _LOCK:
        c = conn()
        exists = c.execute("SELECT status FROM feeds WHERE content_id=?", (cid,)).fetchone()
        c.execute("""INSERT INTO feeds
            (content_id, author_id, author_name, author_icon, title, text, create_at,
             fmt_time, is_top, likes, comments, collects, reads, shares, images,
             videos, cover, kind, n_media, status, directory, added_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(content_id) DO UPDATE SET
                author_id=excluded.author_id, author_name=excluded.author_name,
                author_icon=excluded.author_icon, title=excluded.title,
                text=excluded.text, create_at=excluded.create_at,
                fmt_time=excluded.fmt_time, is_top=excluded.is_top,
                likes=excluded.likes, comments=excluded.comments,
                collects=excluded.collects, reads=excluded.reads,
                shares=excluded.shares, images=excluded.images,
                videos=excluded.videos, cover=excluded.cover,
                kind=excluded.kind, n_media=excluded.n_media,
                directory=CASE WHEN excluded.directory<>'' THEN excluded.directory
                               ELSE feeds.directory END""",
            vals + [status, directory, _now()])
        c.commit()
    return exists is None


def has_feed(content_id: str) -> bool:
    with _LOCK:
        return conn().execute("SELECT 1 FROM feeds WHERE content_id=?",
                              (str(content_id),)).fetchone() is not None


def existing_ids(user_id: str) -> set:
    with _LOCK:
        rows = conn().execute("SELECT content_id FROM feeds WHERE author_id=?",
                              (str(user_id),)).fetchall()
    return {r["content_id"] for r in rows}


def set_feed_status(content_id: str, status: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("UPDATE feeds SET status=? WHERE content_id=?", (status, str(content_id)))
        c.commit()


def set_feed_dirs(content_id: str, directory: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("UPDATE feeds SET directory=? WHERE content_id=?", (directory, str(content_id)))
        c.commit()


def _row_to_feed(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    for k in ("images", "videos"):
        try:
            d[k] = json.loads(d.get(k) or "[]")
        except Exception:
            d[k] = []
    return d


def list_feeds(user_id: str, limit: int = 0, offset: int = 0) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM feeds WHERE author_id=? ORDER BY is_top DESC, create_at DESC"
    args: List[Any] = [str(user_id)]
    if limit:
        sql += " LIMIT ? OFFSET ?"
        args += [int(limit), int(offset)]
    with _LOCK:
        rows = conn().execute(sql, args).fetchall()
    return [_row_to_feed(r) for r in rows]


def count_feeds(user_id: str) -> int:
    with _LOCK:
        return int(conn().execute("SELECT COUNT(*) FROM feeds WHERE author_id=?",
                                  (str(user_id),)).fetchone()[0])


def recent_feeds(limit: int = 200) -> List[Dict[str, Any]]:
    with _LOCK:
        rows = conn().execute(
            "SELECT * FROM feeds ORDER BY added_at DESC, create_at DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [_row_to_feed(r) for r in rows]


def pending_feeds(limit: int = 0) -> List[Dict[str, Any]]:
    """待下载/部分完成的作品；limit<=0 表示不限条数。"""
    with _LOCK:
        # 排序放到 Python 里做：不依赖 SQLite 临时表，避免 TEMP 不可用时的报错
        sql = "SELECT * FROM feeds WHERE status IN ('pending','partial')"
        rows = conn().execute(sql).fetchall()
        rows.sort(key=lambda r: r["added_at"] or 0)
        if limit and int(limit) > 0:
            rows = rows[:int(limit)]
    return [_row_to_feed(r) for r in rows]


def get_feed(content_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        r = conn().execute("SELECT * FROM feeds WHERE content_id=?", (str(content_id),)).fetchone()
    return _row_to_feed(r) if r else None


def feed_file_counts(content_id: str) -> Tuple[int, int]:
    with _LOCK:
        r = conn().execute("SELECT COUNT(*) AS n, COALESCE(SUM(size),0) AS b "
                           "FROM files WHERE content_id=?", (str(content_id),)).fetchone()
    return int(r["n"] or 0), int(r["b"] or 0)



# -------------------------------------------------------------------- files

def record_file(content_id: str, path: str, size: int = 0, kind: str = "img") -> None:
    with _LOCK:
        c = conn()
        c.execute("""INSERT INTO files (content_id, path, size, kind, at)
                     VALUES (?,?,?,?,?)
                     ON CONFLICT(content_id, path) DO UPDATE SET
                        size=excluded.size, kind=excluded.kind, at=excluded.at""",
                  (str(content_id), str(path), int(size or 0), kind, _now()))
        c.commit()


def file_exists(path: str) -> bool:
    with _LOCK:
        return conn().execute("SELECT 1 FROM files WHERE path=?", (str(path),)).fetchone() is not None


def files_of(content_id: str) -> List[Dict[str, Any]]:
    with _LOCK:
        rows = conn().execute("SELECT * FROM files WHERE content_id=? ORDER BY path",
                              (str(content_id),)).fetchall()
    return [dict(r) for r in rows]


def all_files(limit: int = 0) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM files ORDER BY at DESC"
    if limit:
        sql += " LIMIT %d" % int(limit)
    with _LOCK:
        rows = conn().execute(sql).fetchall()
    return [dict(r) for r in rows]


def drop_file(path: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("DELETE FROM files WHERE path=?", (str(path),))
        c.commit()


# ---------------------------------------------------------------------- fav

def upsert_fav(content_id: Any, source: str, title: str = "", cover: str = "",
               author_id: Any = "", author_name: str = "", kind: str = "image",
               n_media: int = 0, status: str = "pending") -> bool:
    cid = str(content_id or "")
    if not cid:
        return False
    with _LOCK:
        c = conn()
        old = c.execute("SELECT status FROM fav WHERE content_id=? AND source=?",
                        (cid, source)).fetchone()
        c.execute("""INSERT INTO fav (content_id, source, title, cover, author_id,
                     author_name, kind, n_media, status, added_at)
                     VALUES (?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(content_id, source) DO UPDATE SET
                        title=excluded.title, cover=excluded.cover,
                        author_id=excluded.author_id,
                        author_name=CASE WHEN excluded.author_name<>'' THEN excluded.author_name
                                         ELSE fav.author_name END,
                        kind=excluded.kind, n_media=excluded.n_media""",
                  (cid, source, title or "", cover or "", str(author_id or ""),
                   author_name or "", kind or "image", int(n_media or 0), status, _now()))
        c.commit()
    return old is None


def list_fav(source: str, limit: int = 0) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM fav WHERE source=? ORDER BY added_at DESC, content_id DESC"
    if limit:
        sql += " LIMIT %d" % int(limit)
    with _LOCK:
        rows = conn().execute(sql, (source,)).fetchall()
    return [dict(r) for r in rows]


def fav_counts() -> Dict[str, int]:
    with _LOCK:
        c = conn()
        fw = c.execute("SELECT COUNT(*) FROM fav WHERE source='following'").fetchone()[0]
        mn = c.execute("SELECT COUNT(*) FROM fav WHERE source='mine'").fetchone()[0]
    return {"following": int(fw), "mine": int(mn)}


def set_fav_status(source: str, ids: Iterable[str], status: str) -> None:
    ids = [str(i) for i in ids]
    if not ids:
        return
    with _LOCK:
        c = conn()
        for i in range(0, len(ids), 400):
            part = ids[i:i + 400]
            q = ",".join("?" * len(part))
            c.execute("UPDATE fav SET status=? WHERE source=? AND content_id IN (%s)" % q,
                      [status, source] + part)
        c.commit()


def del_fav(source: str, content_id: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("DELETE FROM fav WHERE source=? AND content_id=?", (source, str(content_id)))
        c.commit()


def clear_fav(source: str) -> None:
    with _LOCK:
        c = conn()
        c.execute("DELETE FROM fav WHERE source=?", (source,))
        c.commit()


def fav_of(content_id: str) -> List[Dict[str, Any]]:
    with _LOCK:
        rows = conn().execute("SELECT * FROM fav WHERE content_id=?",
                              (str(content_id),)).fetchall()
    return [dict(r) for r in rows]
