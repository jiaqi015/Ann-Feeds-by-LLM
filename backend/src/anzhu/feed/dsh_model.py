"""Run each simulated editorial step as an isolated headless DSH session."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory


def completed(stdout):
    session = None
    final = None
    usage = {"inputTokens": 0, "outputTokens": 0}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        kind = event["type"]
        if kind in ("tool_call", "tool_result", "error") or final is not None:
            raise RuntimeError("模拟只允许 DSH 模型独立完成")
        if kind == "session":
            if session:
                raise RuntimeError("DSH 回执混入其他会话")
            session = event["sessionId"]
        if kind == "status" and event.get("phase") == "step_end":
            for field in usage:
                usage[field] += int((event.get("usage") or {}).get(field, 0))
        if kind == "final":
            final = event
    if (not final or not session or final.get("sessionId") != session
            or final.get("reason", {}).get("kind") != "completed" or not final.get("text")
            or min(usage.values()) <= 0):
        raise RuntimeError("DSH 缺少完整会话回执")
    return final["text"], dict(engine="dsh", completed=True, usage=usage,
                               session_sha256=hashlib.sha256(session.encode()).hexdigest())


class DshModel:
    def __init__(self, timeout, profile=Path("/etc/f1-daily/profiles/anzhu")):
        self.timeout = timeout
        self.profile = profile
        self.bin = os.environ.get("ANZU_DSH_BIN", "/opt/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js")
        config = (profile / "cordis.patch.yml").read_text()
        model = re.search(r"(?m)^\s*model:\s*([\w.-]+)\s*$", config)
        if not model or not os.getenv("ANZU_LLM_API_KEY") or not Path(self.bin).is_file():
            raise RuntimeError("未配置每日模拟专用 DSH 模型")
        self.model = model[1]
        self.available = True
        self._local = threading.local()
        self.receipt = {}
        self.identity = ["dsh-v1", hashlib.sha256(config.encode()).hexdigest()]
        self._profile_files = [
            (item.relative_to(profile), item.read_bytes())
            for item in sorted(profile.rglob("*"))
            if item.is_file()
        ]

    @property
    def receipt(self):
        return getattr(self._local, "receipt", {})

    @receipt.setter
    def receipt(self, value):
        self._local.receipt = value

    def _materialize_profile(self, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        for rel, raw in self._profile_files:
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)

    def chat(self, messages, **options):
        task = "只处理下方模拟任务。禁止调用工具或读取文件，仅输出最终 JSON。\n"
        task += "\n".join(m["content"] for m in messages)
        command = ["node", self.bin, "--profile", "anzhu", "--json", "--permission-mode",
                   "read-only", "--approval-policy", "never", "-"]
        with TemporaryDirectory(prefix="f1-dsh-") as temp:
            root = Path(temp)
            directory = root / "simulation"
            directory.mkdir()
            self._materialize_profile(root / "profiles/anzhu")
            env = dict(os.environ, DSH_HOME=temp)
            try:
                proc = subprocess.run(command, input=task, cwd=directory, env=env, timeout=self.timeout,
                                      text=True, capture_output=True)
                if proc.returncode:
                    raise RuntimeError(f"DSH 任务失败，退出码 {proc.returncode}")
                answer, self.receipt = completed(proc.stdout)
            except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as exc:
                raise RuntimeError("DSH 任务未正常完成") from exc
            return answer
