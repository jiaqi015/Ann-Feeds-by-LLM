"""Shared, atomic model checkpoints and read-only deterministic replay."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.feed.contracts import matches


def atomic_json(path: Path, value, *, indent=None):
    with TemporaryDirectory(dir=path.parent) as folder:
        pending = Path(folder) / path.name
        pending.write_text(json.dumps(value, ensure_ascii=False, indent=indent), encoding="utf-8")
        pending.chmod(0o600)
        pending.replace(path)


def save_history(model, history):
    work = getattr(model, "work", None)
    if isinstance(work, Path):
        atomic_json(work / "revision-log.json", history, indent=2)


def codex_request(folder, stage, model, prompt, data, schema, image=None):
    effort = "medium" if stage == "repair" else "low"
    request = json.dumps(data, ensure_ascii=False, sort_keys=True)
    inputs = [stage, model, effort, prompt, schema, request]
    if image is not None:
        inputs.append(sha256(image.read_bytes()).hexdigest())
    key = sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()
    return request, effort, folder / f"{stage}-{key}.json" if folder else None


def restore(path, schema, receipts, **expected):
    if not path or not path.is_file():
        return None
    try:
        saved = json.loads(path.read_bytes())
        receipt, answer = saved["receipt"], saved["answer"]
        if all(receipt[k] == v for k, v in expected.items()) and matches(answer, schema):
            receipts.append({**receipt, "replayed": True})
            return answer
    except (KeyError, TypeError, ValueError):
        pass
    return None


class ReplayModel:
    """A cache miss fails the comparison. No model credentials, subprocesses or writes."""

    def __init__(self, model: str, directory: Path):
        self.model = model
        self.directory = directory
        self.receipts: list[dict] = []

    def ask(self, stage, prompt, data, schema, *, image=None):
        _, _, path = codex_request(self.directory, stage, self.model, prompt, data, schema, image)
        answer = restore(path, schema, self.receipts, model=self.model, stage=stage)
        if answer is None:
            raise ValueError(f"{stage} 缺少匹配的有效回执，离线回放中止")
        return answer
