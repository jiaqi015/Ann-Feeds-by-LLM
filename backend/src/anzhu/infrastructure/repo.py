"""内容仓库 + 用户状态：API 只读内容，状态（任务/画像/偏好）可写。"""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import tempfile
import threading
from copy import deepcopy
from typing import Any, Callable

from anzhu.shared.schema import published_content

DATA_DIR = os.environ.get("ANZU_DATA", os.path.join(os.path.dirname(__file__), "..", "..", "..", "data"))
_lock = threading.RLock()


def _path(name: str) -> str:
    return os.path.join(DATA_DIR, name)


@contextmanager
def _interprocess_lock():
    key = hashlib.sha256(os.path.abspath(DATA_DIR).encode("utf-8")).hexdigest()[:16]
    lock_path = os.path.join(tempfile.gettempdir(), f"anzhu-state-{key}.lock")
    with open(lock_path, "a", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def load_content() -> dict[str, Any]:
    with open(_path("content.json"), encoding="utf-8") as f:
        return published_content(json.load(f))


def _write_state_unlocked(state: dict[str, Any]) -> None:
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


def save_state(state: dict[str, Any]) -> None:
    with _lock, _interprocess_lock():
        _write_state_unlocked(state)


def snapshot(state: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        return deepcopy(state)


def update(state: dict[str, Any], edit: Callable[[dict[str, Any]], Any]) -> Any:
    with _lock:
        probe = deepcopy(state)
        result = edit(probe)
        if probe == state:
            return deepcopy(result)
        with _interprocess_lock():
            disk = load_state() if os.path.exists(_path("state.json")) else {}
            base = deepcopy(disk) if disk and disk != state else deepcopy(state)
            if base != state:
                result = edit(base)
                pending = base
            else:
                pending = probe
            _write_state_unlocked(pending)
            state.clear()
            state.update(pending)
        return deepcopy(result)


class DamagedState(ValueError):
    pass


def load_state() -> dict[str, Any]:
    try:
        with open(_path("state.json"), encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise DamagedState("state.json must contain an object")
        for key, kind in (("profile", list), ("tasks", list), ("reads", list),
                          ("floor", dict), ("prefs", dict)):
            if key in state and not isinstance(state[key], kind):
                raise DamagedState(f"Invalid state field {key}")
        return state
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DamagedState("Invalid state.json") from exc
    except FileNotFoundError:
        return {}


class StateStore:
    """Commit only fields assigned to this use case within one site transaction."""

    def __init__(self, state, *fields):
        self._state = state
        self._fields = frozenset(fields)

    def read(self):
        with _lock:
            return deepcopy({k: self._state[k] for k in self._fields if k in self._state})

    def update(self, edit):
        def apply(draft):
            local = {k: draft[k] for k in self._fields if k in draft}
            result = edit(local)
            if local.keys() - self._fields:
                raise ValueError("Unexpected state field")
            draft.update(local)
            return result

        return update(self._state, apply)
