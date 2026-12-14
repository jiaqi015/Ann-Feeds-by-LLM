"""Codex CLI adapter. Only handles I/O, structured output, checkpoints and receipts."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.feed.checkpoints import atomic_json, codex_request, restore
from anzhu.feed.contracts import matches


class CodexModel:
    def __init__(self, model: str, timeout: int, work: Path | None = None):
        self.binary = shutil.which("codex")
        if not self.binary:
            raise RuntimeError("找不到已安装的 Codex CLI")
        self.model = model
        self.timeout = timeout
        self.receipts: list[dict] = []
        self.work = work
        if self.work:
            self.work.mkdir(parents=True, exist_ok=True)

    def ask(
        self, stage: str, prompt: str, data: dict, schema: dict, *, image: Path | None = None
    ) -> dict:

        request, effort, checkpoint = codex_request(
            self.work, stage, self.model, prompt, data, schema, image
        )
        cached = restore(checkpoint, schema, self.receipts, stage=stage, model=self.model)
        if cached is not None:
            return cached
        started = time.monotonic()
        print(f"Codex {self.model} · {stage}", file=sys.stderr, flush=True)
        with TemporaryDirectory(prefix="anzhu-feed-model-") as folder:
            work = Path(folder)
            spec = work / "schema.json"
            reply = work / "reply.json"
            spec.write_text(json.dumps(schema), encoding="utf-8")
            args = [
                self.binary,
                "-a",
                "never",
                "exec",
                "--ignore-user-config",
                "--ephemeral",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--disable",
                "shell_tool",
                "--model",
                self.model,
                "-c",
                f'model_reasoning_effort="{effort}"',
                "--json",
            ]
            if image is not None:
                args.extend(["--image", str(image.resolve())])
            if stage == "illustrate":
                args.extend(["--enable", "image_generation"])
            args.extend(["--output-schema", str(spec), "--output-last-message", str(reply), "-"])
            retryable = stage in ("write", "followups", "review", "select", "repair", "rewrite")
            for attempt in range(2):
                try:
                    result = subprocess.run(
                        args,
                        cwd=work,
                        input=prompt + "\n\n资料 JSON\n" + request,
                        text=True,
                        encoding="utf-8",
                        capture_output=True,
                        timeout=self.timeout,
                        check=False,
                    )
                    break
                except subprocess.TimeoutExpired as exc:
                    if attempt or not retryable:
                        raise RuntimeError(
                            f"Codex {stage} 超时（{self.timeout} 秒），可从已完成阶段继续"
                        ) from exc
                    reply.unlink(missing_ok=True)
                    print(f"Codex {stage} 超时，仅重试本阶段一次", file=sys.stderr, flush=True)
            if result.returncode or not reply.exists() or not reply.stat().st_size:
                details = (result.stdout[-6000:] + result.stderr[-6000:]).lower()
                reason = next(
                    (
                        label
                        for needle, label in (
                            ("usage limit", "模型调用额度已用完"),
                            ("429", "模型请求达到频率限制"),
                            ("failed to refresh", "登录状态不可用"),
                            ("401", "登录状态不可用"),
                            ("disconnect", "模型连接中断"),
                            ("failed to connect", "模型连接失败"),
                        )
                        if needle in details
                    ),
                    "未返回结构化结果",
                )
                raise RuntimeError(f"Codex {stage} {reason}（exit={result.returncode}）")
            answer = json.loads(reply.read_text(encoding="utf-8"))
            if not matches(answer, schema):
                raise ValueError(f"Codex {stage} 返回结构未通过校验，未写入缓存")
        receipt = {"stage": stage, "model": self.model, "seconds": round(time.monotonic() - started, 2)}
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "turn.completed":
                receipt["usage"] = event.get("usage", {})
        self.receipts.append(receipt)
        if checkpoint:
            atomic_json(checkpoint, {"answer": answer, "receipt": receipt})
        return answer
