"""内容仓库 + 用户状态：API 只读内容，状态（任务/画像/偏好）可写。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from copy import deepcopy
from typing import Any, Callable

from anzhu.domain.schema import published_content

DATA_DIR = os.environ.get("ANZU_DATA", os.path.join(os.path.dirname(__file__), "..", "..", "data"))
_lock = threading.RLock()


def _path(name: str) -> str:
    return os.path.join(DATA_DIR, name)


def load_content() -> dict[str, Any]:
    with open(_path("content.json"), encoding="utf-8") as f:
        return published_content(json.load(f))


def save_state(state: dict[str, Any]) -> None:
    with _lock:
        fd, pending = tempfile.mkstemp(dir=DATA_DIR, prefix=".state-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(pending, _path("state.json"))
        finally:
            if os.path.exists(pending):
                os.unlink(pending)


def snapshot(state: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        return deepcopy(state)


def update(state: dict[str, Any], edit: Callable[[dict[str, Any]], Any]) -> Any:
    with _lock:
        pending = deepcopy(state)
        result = edit(pending)
        if pending != state:
            save_state(pending)
            state.clear()
            state.update(pending)
        return result


def load_state() -> dict[str, Any]:
    try:
        with open(_path("state.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
