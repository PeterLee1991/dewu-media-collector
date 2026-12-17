# -*- coding: utf-8 -*-
"""线程安全的事件队列：工作线程 emit，界面线程 drain。"""
from __future__ import annotations

import queue
import time
from typing import Any, List, Tuple


class EventBus:
    def __init__(self, maxsize: int = 40000):
        self._q: "queue.Queue[Tuple[str, Any]]" = queue.Queue(maxsize)
        self._dropped = 0

    def emit(self, kind: str, payload: Any = None) -> None:
        try:
            self._q.put_nowait((kind, payload))
        except queue.Full:
            self._dropped += 1

    def drain(self, limit: int = 400) -> List[Tuple[str, Any]]:
        out: List[Tuple[str, Any]] = []
        for _ in range(limit):
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                break
        return out

    def dropped(self) -> int:
        return self._dropped
