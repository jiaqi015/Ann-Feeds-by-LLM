"""Transactional persistence for scoped owner feedback. Keep file locks out of model calls."""

from __future__ import annotations

import fcntl
import json
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.recommendation.taste import enrich, import_feedback


@contextmanager
def transaction(store):
    if store:
        store.parent.mkdir(parents=True, exist_ok=True)
    guard = store.with_name(store.name + ".lock").open("a") if store else nullcontext()
    with guard as lock:
        if lock is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        memory = json.loads(store.read_bytes()) if store and store.exists() else {}
        before = deepcopy(memory)
        yield memory
        if store and before != memory:
            with TemporaryDirectory(dir=store.parent) as folder:
                pending = Path(folder) / "taste.json"
                pending.write_text(json.dumps(memory, ensure_ascii=False), encoding="utf-8")
                pending.chmod(0o600)
                pending.replace(store)


def apply_memory(data, store, files):
    """One transaction per owner update. No lock held during model calls."""
    if len(data["owners"]) != 1:
        raise ValueError("使用偏好库请用 --owner 选择一位业主")
    with transaction(store) as memory:
        for path in files:
            memory.update(import_feedback(data, memory, json.loads(path.read_bytes())))
        return enrich(data, memory)
