"""模型 Harness：把「调用一个真实模型」抽成可配置的网关。

支持方舟 Agent Plan（OpenAI 兼容）：配置 ANZU_LLM_API_KEY / BASE_URL / MODEL。
未配置时返回 available=False，调用方走确定性兜底，保证 demo 不因缺密钥而崩。
"""
from __future__ import annotations

import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

DEFAULT_BASE = "https://ark.cn-beijing.volces.com/api/plan/v3"
DEFAULT_MODEL = "deepseek-v4-1-flash-261017"


_cancelled = ContextVar("model_cancelled", default=None)


class ClientDisconnected(BrokenPipeError):
    pass


@contextmanager
def cancel_when(disconnected):
    token = _cancelled.set(disconnected)
    try:
        yield
    finally:
        _cancelled.reset(token)


def _check_client():
    disconnected = _cancelled.get()
    if disconnected and disconnected():
        raise ClientDisconnected()


class Harness:
    def __init__(self, base_url: str = "", api_key: str = "", model: str = "", timeout: int = 45):
        self.base_url = (base_url or os.environ.get("ANZU_LLM_BASE_URL") or DEFAULT_BASE).rstrip("/")
        self.api_key = api_key or os.environ.get("ANZU_LLM_API_KEY") or ""
        self.model = model or os.environ.get("ANZU_LLM_MODEL") or DEFAULT_MODEL
        self.timeout = timeout
        self._local = threading.local()
        self._cooldown: tuple[float, str] = (0.0, "")

    @property
    def last_error(self) -> str:
        return getattr(self._local, "error", "")

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    @property
    def last_stats(self) -> dict:
        return getattr(self._local, "stats", {})

    def _ready(self, thinking: bool | None) -> bool:
        self._local.error = ""
        self._local.stats = {"thinking_requested": bool(thinking), "reasoning_tokens": 0, "reasoning_observed": False}
        if not self.available:
            return False
        until, note = self._cooldown
        if time.monotonic() < until:
            self._local.error = note
            return False
        return True

    def _request(self, messages, temperature, max_tokens, thinking, *, stream=False):
        _check_client()
        payload = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if thinking is not None or os.environ.get("ANZU_LLM_THINKING", "off") == "off":
            payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
        if thinking and self.model.startswith("deepseek-v4-1"):
            payload["reasoning_effort"] = "low"
            self._local.stats["reasoning_effort"] = payload["reasoning_effort"]
        if stream:
            payload.update(stream=True, stream_options={"include_usage": True})
        return urllib.request.Request(
            self.base_url + "/chat/completions", data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"})

    def _http_error(self, exc: urllib.error.HTTPError) -> bool:
        with exc:
            body = exc.read(400).decode("utf-8", "ignore")
        self._local.error = f"HTTP {exc.code}: {body}"
        if exc.code not in (401, 403, 429):
            return False
        delay = exc.headers.get("Retry-After", "")
        delay = min(int(delay), 300) if delay.isdigit() else 60
        self._cooldown = (time.monotonic() + max(5, delay), self.last_error)
        return True

    def _record_usage(self, packet: dict, message: dict) -> None:
        details = (packet.get("usage") or {}).get("completion_tokens_details") or {}
        if details.get("reasoning_tokens"):
            self._local.stats["reasoning_tokens"] = details["reasoning_tokens"]
        if message.get("reasoning_content"):
            self._local.stats["reasoning_observed"] = True

    def chat(self, messages: list[dict], temperature: float = 0.6, max_tokens: int = 900,
             *, thinking: bool | None = None) -> str | None:
        if not self._ready(thinking):
            return None
        budget = max_tokens
        last = None
        for attempt in range(3):
            req = self._request(messages, temperature, budget, thinking)
            finish = ""
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                choice = (data.get("choices") or [{}])[0]
                finish = choice.get("finish_reason") or ""
                message = choice.get("message") or {}
                self._record_usage(data, message)
                content = message.get("content") or ""
                if content.strip():
                    self._local.error = ""
                    return content
                last = content
            except urllib.error.HTTPError as exc:
                if self._http_error(exc):
                    return None
                last = None
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError,
                    ConnectionError, OSError, http.client.HTTPException) as exc:
                self._local.error = f"{type(exc).__name__}: {exc}"[:200]
                last = None
            # 推理型模型可能把 token 全花在 reasoning 上：加大预算重试
            if finish == "length":
                budget = min(budget * 2, 4096)
            time.sleep(0.4 * (attempt + 1))
        return last

    def stream_chat(self, messages: list[dict], temperature: float = 0.6, max_tokens: int = 900,
                    *, thinking: bool | None = None, timeout: float | None = None,
                    first_text_timeout: float = 24) -> Iterator[str]:
        if not self._ready(thinking):
            return
        req = self._request(messages, temperature, max_tokens, thinking, stream=True)
        finish = ""
        received_text = False
        started = time.monotonic()
        first_text_deadline = started + first_text_timeout
        deadline = started + timeout if timeout is not None else None
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                for line in resp:
                    _check_client()
                    if deadline is not None and time.monotonic() >= deadline:
                        self._local.error = "stream_deadline"
                        return
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        finish = finish or "stop"
                        break
                    packet = json.loads(data)
                    if packet.get("error"):
                        self._local.error = "provider_stream_error"
                        return
                    choice = (packet.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    self._record_usage(packet, delta)
                    finish = choice.get("finish_reason") or finish
                    if delta.get("content"):
                        received_text = True
                        yield delta["content"]
                    elif thinking and not received_text and time.monotonic() >= first_text_deadline:
                        self._local.error = "no_text_deadline"
                        return
        except ClientDisconnected:
            raise
        except urllib.error.HTTPError as exc:
            self._http_error(exc)
            return
        except (OSError, http.client.HTTPException, ValueError) as exc:
            self._local.error = type(exc).__name__
            return
        if not finish or finish in ("length", "content_filter"):
            self._local.error = finish or "stream_incomplete"
