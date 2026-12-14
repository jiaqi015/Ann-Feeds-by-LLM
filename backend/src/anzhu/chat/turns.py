"""两段回答的任务台账。

对应 12/10 会议里拆出的机制：意图识别时先 new 一个任务，把任务 summary 先吐给用户
（第一句，稳住用户、说明在做什么），再把任务的系统提示交给后面，产出完整回答。
"""
from __future__ import annotations

import time
import threading
import uuid
from typing import Any

TTL = 600


class TurnStore:
    def __init__(self) -> None:
        self._turns: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def create(self, question: str, intent: dict[str, Any], post_id: str = "",
               history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        tid = "t" + uuid.uuid4().hex[:12]
        turn = {
            "id": tid,
            "question": question,
            "intent": intent,
            "post_id": post_id,
            "history": history or [],
            "created_at": time.time(),
        }
        with self._lock:
            self._turns[tid] = turn
            self._gc()
        return turn

    def get(self, tid: str) -> dict[str, Any] | None:
        with self._lock:
            turn = self._turns.get(tid)
            if turn and time.time() - turn["created_at"] > TTL:
                self._turns.pop(tid, None)
                return None
            return turn

    def _gc(self) -> None:
        now = time.time()
        for k in [k for k, v in self._turns.items() if now - v["created_at"] > TTL]:
            self._turns.pop(k, None)
