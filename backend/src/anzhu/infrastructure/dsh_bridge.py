"""DSH 桥：把需要工具能力的任务交给 DeepSeek Harness（开源，MIT）跑。

定位：自研对话引擎负责「结论/引用/数字校验/限流」；DSH 负责需要工具的事——
读本地知识库、检索文件、做计算与表格。DSH 不可用时自动回退到自研引擎。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from typing import Any

DEFAULT_BIN = "/opt/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js"
DEFAULT_HOME = "/var/lib/f1-site/dsh"
DEFAULT_WORKDIR = "/var/lib/f1-site/kb"


class DshBridge:
    def __init__(self, bin_path: str = "", home: str = "", profile: str = "",
                 workdir: str = "", timeout: int = 40):
        self.bin = bin_path or os.environ.get("ANZU_DSH_BIN") or DEFAULT_BIN
        self.home = home or os.environ.get("ANZU_DSH_HOME") or DEFAULT_HOME
        self.profile = profile or os.environ.get("ANZU_DSH_PROFILE") or "anzhu"
        self.workdir = workdir or os.environ.get("ANZU_DSH_WORKDIR") or DEFAULT_WORKDIR
        self.timeout = timeout
        self._quota_retry_at = 0.0

    # ---------- 可用性 ----------
    def available(self) -> bool:
        if os.environ.get("ANZU_DSH_ENABLED", "1") != "1":
            return False
        if not (os.path.exists(self.bin) or shutil.which("dsh")):
            return False
        return os.path.isdir(self.workdir) and bool(os.environ.get("ANZU_LLM_API_KEY"))

    def _cmd(self) -> list[str]:
        if os.path.exists(self.bin):
            return ["node", self.bin]
        return [shutil.which("dsh") or "dsh"]

    # ---------- 调用 ----------
    def ask(self, task: str, context: str = "") -> dict[str, Any]:
        """跑一次 headless 任务，返回 {ok, text, tools, usage, latency_ms, error}。"""
        t0 = time.time()
        if not self.available():
            return {"ok": False, "text": "", "latency_ms": 0, "error": "dsh_unavailable"}
        if time.monotonic() < self._quota_retry_at:
            return {"ok": False, "text": "", "latency_ms": 0, "error": "dsh_rate_limited"}
        prompt = task if not context else (context + "\n\n" + task)
        env = dict(os.environ)
        env["DSH_HOME"] = self.home
        env.setdefault("DSH_PERMISSION_MODE", "read-only")
        cmd = self._cmd() + ["--profile", self.profile, "headless", "--json",
                             "--permission-mode", "read-only", "--approval-policy", "never", prompt]
        try:
            proc = subprocess.run(cmd, cwd=self.workdir,
                                  env=env, capture_output=True, text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            stdout = (exc.stdout or b"").decode("utf-8", "replace")
            _, names, usage, _ = self._parse_events(stdout)
            return {"ok": False, "text": "", "tools": names, "usage": usage,
                    "latency_ms": int((time.time() - t0) * 1000), "error": "timeout"}
        except Exception as exc:  # 任何异常都不能打断对话
            return {"ok": False, "text": "", "latency_ms": int((time.time() - t0) * 1000),
                    "error": f"{type(exc).__name__}: {exc}"[:200]}
        out, tools, usage, err = self._parse_events(proc.stdout or "")
        if proc.returncode != 0 or not out:
            tail = err or " | ".join((proc.stderr or "").strip().splitlines()[-2:])[:240]
            if re.search(r"AccountQuotaExceeded|\b429\b", tail):
                self._quota_retry_at = time.monotonic() + 60
            return {"ok": False, "text": "", "tools": tools, "usage": usage,
                    "latency_ms": int((time.time() - t0) * 1000),
                    "error": f"rc={proc.returncode} {tail}".strip()}
        return {"ok": True, "text": out, "tools": tools, "usage": usage,
                "latency_ms": int((time.time() - t0) * 1000), "error": ""}

    @staticmethod
    def _parse_events(stdout: str) -> tuple[str, list[str], dict[str, Any], str]:
        """解析 --json 的 NDJSON：取 final.text、工具调用名、token 用量、错误。"""
        text, tools, usage, err = "", [], {}, ""
        calls: dict[str, str] = {}
        for line in (stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "status" and ev.get("phase") == "step_end":
                u = ev.get("usage") or {}
                for k in ("inputTokens", "outputTokens", "totalTokens"):
                    if u.get(k):
                        usage[k] = usage.get(k, 0) + int(u[k])
            elif t == "tool_call":
                name = ev.get("tool") or ev.get("toolName") or ev.get("tool_name")
                if ev.get("callId") and isinstance(name, str):
                    calls[ev["callId"]] = name[:32]
            elif t == "tool_result" and ev.get("status") == "completed":
                name = calls.get(ev.get("callId"))
                if isinstance(name, str) and name and name not in tools:
                    tools.append(name)
            elif t == "final":
                text = str(ev.get("text") or "").strip()
                reason = ev.get("reason") or {}
                e = reason.get("error") or {}
                if e.get("message"):
                    err = f"{e.get('code') or 'error'}: {e['message']}"[:240]
        text = re.sub(r"\[文件:data/facts\.json#([\w.-]+)\]", r"[F:\1]", text)
        text = re.sub(r"\[文件:data/posts\.json#([\w.-]+)\]", r"[P:\1]", text)
        return text, tools, usage, err

    def probe(self, task: str = "") -> dict[str, Any]:
        """跑一次任务，用于排查部署问题。"""
        return self.ask(task or "只回答两个字：收到")

    def status(self) -> dict[str, Any]:
        return {"enabled": os.environ.get("ANZU_DSH_ENABLED", "1") == "1",
                "bin": self.bin, "home": self.home, "profile": self.profile,
                "workdir": self.workdir, "available": self.available()}
