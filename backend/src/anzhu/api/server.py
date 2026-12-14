"""内容服务 HTTP API + 静态前端托管（前后端分离）。无第三方依赖。

对话链路统一走 anzhu.chat.Engine：意图 → 检索 → 上下文 → 模型 → 引用/数字校验 → 渲染。
"""

from __future__ import annotations

import argparse
import base64
import hmac
import gzip
import hashlib
import html
import json
import os
import re
import threading
import time
import urllib.parse
from collections import defaultdict, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from anzhu import repo, tasks
from anzhu.api.bootstrap import bootstrap
from anzhu.application.owner import OwnerService, preference_view
from anzhu.chat.context import HISTORY_LIMIT
from anzhu.chat.engine import Engine, ack_for
from anzhu.chat.intent import classify
from anzhu.chat.turns import TurnStore
from anzhu.domain.owner import InvalidOwnerInput
from anzhu.domain.schema import SCHEMA_VERSION
from anzhu.feed.taste import site_signal
from anzhu.harness import Harness

CONTENT: dict[str, Any] = {}
STATE: dict[str, Any] = {}
STATE_DAMAGED = False
STATIC_DIR = ""
HARNESS = Harness()
ENGINE: Engine | None = None
TURNS = TurnStore()
WATCH_WAKE = threading.Event()

MAX_BODY = 32 * 1024
MAX_TEXT = 500
RATE_LIMIT = 30  # 每分钟每 IP 的对话请求数
TRUSTED_PROXY_HOPS = int(os.environ.get("ANZU_TRUSTED_PROXY_HOPS", "0") or 0)  # >0 才采信 X-Forwarded-For
PUBLIC_ORIGIN = os.environ.get("ANZU_PUBLIC_ORIGIN", "").rstrip("/")
WRITE_TOKEN = os.environ.get("ANZU_WRITE_TOKEN", "")  # 非空则写接口必须带 X-Anzu-Token
_hits: dict[str, deque] = defaultdict(deque)

# ---- 健康检查：探活不能等远端 ----
# openhouse 状态要拉 3 个远端文件（每个 6s 超时），冷启动时首次 /api/health 会因此
# 阻塞十几秒，被 nginx 判成超时返回 502。所以把「慢探测」挪到后台线程预热 + 定时刷新，
# 接口本身只读缓存；缓存还没就绪时退回只含进程内信息的快速视图，绝不阻塞。
HEALTH_TTL = 30
_health_cache: dict[str, Any] = {}
_health_ts = 0.0


def _health_fast() -> dict[str, Any]:
    """只读进程内状态，无任何网络 IO，保证探活恒定低延迟。"""
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "posts": len(CONTENT.get("posts", [])),
        "llm": HARNESS.available,
        "engine": bool(ENGINE),
        "model": HARNESS.model,
        "watch_rules": [tasks.WEEKLY],
    }


def _health_full() -> dict[str, Any]:
    """包含远端探测的完整视图，只允许在后台线程里调用。"""
    out = _health_fast()
    out["openhouse"] = bool(ENGINE and ENGINE.oh.status().get("available"))
    out["dsh"] = bool(ENGINE and ENGINE.dsh.available())
    return out


def _warm_health() -> None:
    """后台线程：启动即预热一次，之后每 HEALTH_TTL 秒刷新。"""
    global _health_cache, _health_ts
    while True:
        try:
            _health_cache = _health_full()
            _health_ts = time.time()
        except Exception:  # noqa: BLE001  探测失败不能拖垮进程
            pass
        time.sleep(HEALTH_TTL)


def _watch_tasks() -> None:
    while True:
        WATCH_WAKE.wait(30)
        WATCH_WAKE.clear()
        rows = repo.snapshot(STATE).get("tasks", [])
        if not ENGINE or not tasks.watches(rows):
            continue
        try:
            source = ENGINE.oh.sources().get("O:weekly") or {}
            repo.update(STATE, lambda draft: tasks.observe_weekly(draft.get("tasks", []), source))
        except (ValueError, TypeError, OSError) as exc:
            print("task monitor:", type(exc).__name__, flush=True)


def _owner_service() -> OwnerService:
    return OwnerService(CONTENT, lambda edit: repo.update(STATE, edit), tasks.now_iso)


def _boot() -> dict[str, Any]:
    return bootstrap(
        CONTENT,
        repo.snapshot(STATE),
        model_available=HARNESS.available,
        chat_available=bool(ENGINE),
        dsh=bool(ENGINE and ENGINE.dsh.available()),
        history=HISTORY_LIMIT,
        max_text=MAX_TEXT,
    )


# Content is immutable for a release. Only the shell carries current user state.
FIRST_PAGE = 10
SEED_TAG = b'<script type="application/json" id="feed-seed">null</script>'


def _encode_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _learn(pid: str, out: dict, dnt: str | None) -> None:
    # Only a completed, evidence-backed card follow-up contributes a weak signal.
    if dnt == "1" or not out.get("meta", {}).get("evidence_followup"):
        return
    post = next((p for p in CONTENT["posts"] if p["id"] == pid), None)
    if not post:
        return
    try:
        repo.update(
            STATE,
            lambda draft: site_signal(
                draft, CONTENT, "followup", post=post, at=datetime.now(timezone.utc).isoformat()
            ),
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("feedback save failed:", type(exc).__name__, flush=True)


def _make_tail(posts: list[dict]) -> tuple[str, bytes, bytes]:
    raw = _encode_json(posts[FIRST_PAGE:])
    return hashlib.sha256(raw).hexdigest()[:24], raw, gzip.compress(raw, compresslevel=6, mtime=0)


def _seed_document(html: bytes, revision: str) -> bytes:
    boot = _boot()
    posts = boot["posts"]
    boot["posts"] = posts[:FIRST_PAGE]
    if len(posts) > FIRST_PAGE:
        boot["tail"] = {"revision": revision, "count": len(posts) - FIRST_PAGE}
    # JSON lives in raw-text HTML, so even a literal closing script must stay data.
    seed = _encode_json(boot).replace(b"<", b"\\u003c")
    return html.replace(SEED_TAG, SEED_TAG.replace(b">null<", b">" + seed + b"<"), 1)


def _accepts_gzip(value: str) -> bool:
    for item in value.lower().split(","):
        coding, _, params = item.strip().partition(";")
        if coding.strip() == "gzip":
            try:
                return not params or float(params.strip().removeprefix("q=")) > 0
            except ValueError:
                return False
    return False


def _filter_posts(query: dict[str, list[str]]) -> list[dict[str, Any]]:
    posts = CONTENT.get("posts", [])
    house = (query.get("house") or [""])[0]
    tier = (query.get("tier") or [""])[0]
    topic = (query.get("topic") or [""])[0]
    if house:
        posts = [p for p in posts if CONTENT.get("house_of", {}).get(p["id"]) == house]
    if tier:
        posts = [p for p in posts if p.get("tier") == tier]
    if topic:
        posts = [p for p in posts if p.get("topic") == topic]
    return posts


def _plain_reply(steps: list[str]) -> str:
    """给旧客户端的纯文本回退字段。"""
    text = re.sub(r"<[^>]+>", " ", " ".join(steps))
    return re.sub(r"\s+", " ", text).strip()


def _sanitize_history(raw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for h in raw[-HISTORY_LIMIT:]:
        if not isinstance(h, dict):
            continue
        role = "user" if h.get("role") == "user" else "assistant"
        text = str(h.get("text") or "").strip()[:MAX_TEXT]
        if text:
            turn: dict[str, Any] = {"role": role, "text": text}
            post_id = h.get("post_id")
            if role == "user" and isinstance(post_id, str) and re.fullmatch(r"[\w-]{1,64}", post_id):
                turn["post_id"] = post_id
            ids = h.get("source_ids")
            if role == "assistant" and isinstance(ids, list):
                turn["source_ids"] = [
                    cid
                    for cid in ids[:5]
                    if isinstance(cid, str) and re.fullmatch(r"[FPMO]:[\w.-]{1,64}", cid)
                ]
            out.append(turn)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "anzhu-content/2.0"

    # ---------- helpers ----------
    def _json(self, code: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _resource(self, data: bytes, mime: str, cache: str, compressed: bytes | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if mime.startswith("text/html"):
            self.send_header("Content-Security-Policy", self._page_policy)
        if compressed is not None:
            self.send_header("Vary", "Accept-Encoding")
            if _accepts_gzip(self.headers.get("Accept-Encoding", "")):
                data = compressed
                self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if n <= 0:
            return {}
        if n > MAX_BODY:
            return {}
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            return body if isinstance(body, dict) else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def _client_key(self) -> str:
        """限流键：默认只信 socket 地址。

        此前优先取 X-Forwarded-For 的最左段，而该头由客户端自带，轮换即可完全绕过
        限流（实测 100 次全放行）。只有在明确配置了可信代理层数时才采信 XFF。
        """
        peer = self.client_address[0] or "?"
        hops = TRUSTED_PROXY_HOPS
        if hops <= 0:
            return peer
        chain = [x.strip() for x in (self.headers.get("X-Forwarded-For") or "").split(",") if x.strip()]
        # 取“可信代理链条之后”的那一跳；链不够长就以 peer 为准
        return chain[-hops] if len(chain) >= hops else peer

    def _rate_ok(self) -> bool:
        key = self._client_key()
        now = time.time()
        q = _hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_LIMIT:
            return False
        q.append(now)
        # 顺带清理长期不活跃的键，避免 _hits 无限增长
        if len(_hits) > 4096 and len(_hits) % 512 == 0:
            for k in [k for k, dq in _hits.items() if not dq]:
                _hits.pop(k, None)
        return True

    def log_message(self, fmt, *args):  # 打点简化
        print("api:", fmt % args, flush=True)

    # ---------- routing ----------
    def do_GET(self):  # noqa: N802
        try:
            self._get()
        except Exception as exc:  # 不让异常变成 502
            print("api error:", type(exc).__name__, exc, flush=True)
            try:
                self._json(500, {"error": "internal", "detail": f"{type(exc).__name__}"})
            except Exception:
                pass

    # ---------- 写接口防护 ----------
    def _write_guard(self) -> bool:
        """Only explicit same-origin writes or authenticated non-browser clients."""
        if STATE_DAMAGED:
            self._json(503, {"error": "state_unavailable"})
            return False
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        tokens = self.headers.get_all("X-Anzu-Token", [])
        if len(hosts) != 1 or not hosts[0] or len(origins) > 1:
            self._json(403, {"error": "cross_origin"})
            return False
        expected = PUBLIC_ORIGIN or f"http://{hosts[0]}"
        if origins:
            if origins[0] != expected or urllib.parse.urlsplit(expected).netloc != hosts[0]:
                self._json(403, {"error": "cross_origin"})
                return False
        elif not WRITE_TOKEN:
            self._json(403, {"error": "cross_origin"})
            return False
        if WRITE_TOKEN and (
            len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode(), WRITE_TOKEN.encode())
        ):
            self._json(401, {"error": "token_required"})
            return False
        return True

    def do_POST(self):  # noqa: N802
        try:
            self._post()
        except Exception as exc:
            print("api error:", type(exc).__name__, exc, flush=True)
            try:
                self._json(500, {"error": "internal", "detail": f"{type(exc).__name__}"})
            except Exception:
                pass

    def _get(self):
        parsed = urllib.parse.urlparse(self.path)
        path, query = parsed.path, urllib.parse.parse_qs(parsed.query)
        if path == "/api/health":
            if STATE_DAMAGED:
                return self._json(503, {"ok": False, "error": "state_unavailable"})
            # 有缓存就返回缓存（含 openhouse/dsh）；还没预热完就退回快速视图。
            # 两种情况都不做网络 IO，探活延迟稳定在毫秒级。
            if _health_cache and time.time() - _health_ts < HEALTH_TTL * 3:
                return self._json(200, _health_cache)
            return self._json(200, _health_fast())
        if path == "/api/bootstrap":
            raw = _encode_json(_boot())
            return self._resource(
                raw,
                "application/json; charset=utf-8",
                "private, no-store",
                gzip.compress(raw, compresslevel=4, mtime=0),
            )
        if path == "/api/feed-tail":
            revision, raw, compressed = self.server.feed_tail
            if query.get("v") != [revision]:
                return self._json(409, {"error": "feed_changed"})
            return self._resource(
                raw, "application/json; charset=utf-8", "private, max-age=86400, immutable", compressed
            )
        if path == "/api/posts":
            return self._json(200, {"schema_version": SCHEMA_VERSION, "posts": _filter_posts(query)})
        if path == "/api/summary":
            if not self._rate_ok():
                return self._json(429, {"error": "rate_limited"})
            if not ENGINE:
                return self._json(503, {"error": "engine_off"})
            out = ENGINE.summary()
            if (query.get("format") or [""])[0] != "conversation":
                markup = re.sub(r"<button\b[^>]*>.*?</button>", "", "".join(out["steps"]), flags=re.S)
                lines = [html.unescape(_plain_reply([line])) for line in re.split(r"</p>", markup) if line.strip()]
                return self._json(
                    200,
                    {
                        "headline": lines[0] if lines else "",
                        "bullets": lines[1:],
                        "next": "",
                        "source": out.get("source"),
                        "model": out.get("model"),
                        "count": out["count"],
                        "sources": out["sources"],
                    },
                )
            return self._json(200, out)
        m = re.match(r"^/api/posts/([A-Za-z0-9_-]+)$", path)
        if m:
            pid = m.group(1)
            post = next((p for p in CONTENT.get("posts", []) if p["id"] == pid), None)
            return self._json(200 if post else 404, post or {"error": "not_found"})
        m = re.match(r"^/api/posts/([A-Za-z0-9_-]+)/conversation$", path)
        if m:
            if not self._rate_ok():
                return self._json(429, {"error": "rate_limited"})
            pid = m.group(1)
            intent = (query.get("intent") or ["detail"])[0]
            post = next((p for p in CONTENT.get("posts", []) if p["id"] == pid), None)
            if not post:
                return self._json(404, {"error": "not_found"})
            question = (
                "和我家比"
                if intent == "compare"
                else "这条动态在说什么？和我家有什么关系？下一步看什么？"
            )
            if not ENGINE:
                return self._json(503, {"error": "engine_off"})
            out = ENGINE.reply(question, post_id=pid)
            out.setdefault("user", question)
            out["reply"] = _plain_reply(out.get("steps", []))
            return self._json(200, out)
        if path == "/api/context/openhouse":
            return self._json(200, ENGINE.oh.status() if ENGINE else {"available": False})
        if path == "/api/dsh/status":
            return self._json(200, ENGINE.dsh.status() if ENGINE else {"available": False})
        if path == "/api/dsh/probe":
            if os.environ.get("ANZU_DSH_DEBUG") != "1":
                return self._json(403, {"error": "debug_disabled"})
            q = (query.get("q") or [""])[0][:300]
            return self._json(
                200, ENGINE.dsh.probe(q) if ENGINE else {"ok": False, "error": "engine_off"}
            )
        if path == "/api/reads":
            return self._json(200, {"reads": repo.snapshot(STATE).get("reads", [])})
        if path == "/api/prefs":
            state = repo.snapshot(STATE)
            return self._json(
                200,
                {
                    "prefs": state.get("prefs", CONTENT.get("prefs", [])),
                    **preference_view(CONTENT, state),
                },
            )
        if path == "/api/tasks":
            return self._json(200, repo.snapshot(STATE).get("tasks", CONTENT.get("tasks", [])))
        if path == "/api/profile":
            return self._json(200, repo.snapshot(STATE).get("profile", CONTENT.get("profile", [])))
        return self._static(path, query)

    def _post(self):
        path = urllib.parse.urlparse(self.path).path
        if not self._write_guard():
            return
        body = self._read_json()
        if path == "/api/turn":
            if not self._rate_ok():
                return self._json(429, {"error": "rate_limited"})
            text = str(body.get("text") or "").strip()[:MAX_TEXT]
            if not text:
                return self._json(400, {"error": "empty_text"})
            pid = str(body.get("post_id") or "")[:64]
            history = _sanitize_history(body.get("history"))
            post = next((p for p in CONTENT.get("posts", []) if p["id"] == pid), None) if pid else None
            intent = classify(text, post)
            turn = TURNS.create(text, intent, pid, history)
            return self._json(
                200,
                {
                    "turn_id": turn["id"],
                    "ack": ENGINE.acknowledge(text, post, history, intent)
                    if ENGINE
                    else ack_for(intent, text),
                    "task": {"id": turn["id"], "label": intent["label"], "intent": intent["intent"]},
                    "intent": intent["label"],
                },
            )
        m = re.match(r"^/api/turn/([A-Za-z0-9]+)/answer$", path)
        if m:
            if not self._rate_ok():
                return self._json(429, {"error": "rate_limited"})
            turn = TURNS.get(m.group(1))
            if not turn or not ENGINE:
                return self._json(404, {"error": "turn_not_found"})
            engine = str(body.get("engine") or "")[:8]
            out = ENGINE.reply(
                turn["question"], history=turn["history"], post_id=turn["post_id"], engine=engine
            )
            _learn(turn["post_id"], out, self.headers.get("DNT"))
            out.setdefault("meta", {})["task"] = {
                "id": turn["id"],
                "intent": turn["intent"]["intent"],
                "label": turn["intent"]["label"],
            }
            out["reply"] = _plain_reply(out.get("steps", []))
            return self._json(200, out)
        if path in ("/api/reads", "/api/prefs"):
            service = _owner_service()
            command = service.record_reads if path == "/api/reads" else service.change_preferences
            try:
                return self._json(200, command(body))
            except InvalidOwnerInput as error:
                return self._json(400, {"error": str(error)})
        if path == "/api/tasks":
            task = repo.update(STATE, lambda draft: tasks.create(draft, CONTENT.get("tasks", []), body))
            if task is None:
                return self._json(400, {"error": "missing_task_title"})
            if task.get("watch"):
                WATCH_WAKE.set()
            return self._json(200, task)
        if path in ("/api/conversation", "/api/conversation/stream"):
            if not self._rate_ok():
                return self._json(429, {"error": "rate_limited", "reply": "问得太快了，歇一分钟再问我。"})
            text = str(body.get("text") or "").strip()[:MAX_TEXT]
            pid = str(body.get("post_id") or "")[:64]
            history = _sanitize_history(body.get("history"))
            if not text:
                return self._json(400, {"error": "empty_text"})
            if not ENGINE:
                return self._json(200, {"reply": "对话引擎没起来，先看动态吧。", "source": "fallback"})
            engine = str(body.get("engine") or "")[:8]
            if path.endswith("/stream"):
                return self._stream_conversation(text, history, pid, engine)
            out = ENGINE.reply(text, history=history, post_id=pid, engine=engine)
            _learn(pid, out, self.headers.get("DNT"))
            out["reply"] = _plain_reply(out.get("steps", []))
            return self._json(200, out)
        return self._json(404, {"error": "not_found"})

    def _stream_conversation(self, text: str, history: list[dict[str, Any]], pid: str, engine: str):
        started = time.monotonic()
        post = next((p for p in CONTENT.get("posts", []) if p["id"] == pid), None) if pid else None
        turn = TURNS.create(text, classify(text, post), pid, history)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        first_text_ms = None
        detail_started = False

        def send(event: dict):
            self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()

        def send_text(chunk: str, part: str = "detail"):
            nonlocal first_text_ms, detail_started
            if not chunk:
                return
            if first_text_ms is None and chunk.strip():
                first_text_ms = round((time.monotonic() - started) * 1000)
            if part == "detail" and not detail_started:
                detail_started = True
                if turn.get("opening"):
                    chunk = "\n\n" + chunk.lstrip()
            send({"type": "delta", "part": part, "text": chunk})

        def send_opening(opening: str):
            turn["opening"] = opening
            send_text(opening, "opening")

        try:
            send({"type": "start", "turn_id": turn["id"]})
            out = ENGINE.reply(
                text,
                history=history,
                post_id=pid,
                engine=engine,
                on_text=send_text,
                on_opening=send_opening,
                on_activity=lambda phase: send({"type": "activity", "phase": phase}),
            )
            out["reply"] = _plain_reply(out.get("steps", []))
            if (
                first_text_ms is None
                and out.get("source") in ("agent_tool", "openhouse", "dsh")
                and out["reply"]
            ):
                lead, *rest = re.split(r"(?<=[。！？])\s*", out["reply"], maxsplit=1)
                send_opening(lead)
                if rest:
                    send_text(rest[0])
            out.setdefault("meta", {})["first_text_ms"] = first_text_ms
            send({"type": "answer", "data": out})
            _learn(pid, out, self.headers.get("DNT"))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print("conversation stream error:", type(exc).__name__, flush=True)
            try:
                send({"type": "error", "error": "incomplete_answer"})
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_PATCH(self):  # noqa: N802
        if not self._write_guard():
            return
        try:
            self._patch()
        except (OSError, ValueError, TypeError) as exc:
            print("api patch:", type(exc).__name__, flush=True)
            self._json(500, {"error": "internal"})

    def _patch(self):
        path = urllib.parse.urlparse(self.path).path
        body = self._read_json()
        m = re.match(r"^/api/tasks/([A-Za-z0-9_-]+)$", path)
        if m:
            ident = m.group(1)
            task = repo.update(
                STATE, lambda draft: tasks.patch(draft, CONTENT.get("tasks", []), ident, body)
            )
            if task and task.get("watch"):
                WATCH_WAKE.set()
            return self._json(200, task) if task else self._json(404, {"error": "not_found"})
        m = re.match(r"^/api/profile/(\d+)$", path)
        if m:
            try:
                row = _owner_service().update_profile(int(m.group(1)), body)
            except InvalidOwnerInput as error:
                return self._json(400, {"error": str(error)})
            return self._json(200, row) if row else self._json(404, {"error": "not_found"})
        return self._json(404, {"error": "not_found"})

    # ---------- static ----------
    def _static(self, path: str, query: dict):
        if path.startswith("/api/"):
            return self._json(404, {"error": "not_found"})
        rel = path.lstrip("/") or "index.html"
        if rel.startswith("f1/"):
            rel = rel[len("f1/") :] or "index.html"
        # 路径穿越防护：解析后必须仍在静态目录内。此前直接拼接，`/../backend/data/*`
        # 可读到数据文件；线上靠 nginx 规范化路径挡住，但应用层不能依赖代理。
        root = Path(STATIC_DIR).resolve()
        candidate = (root / rel).resolve()
        if root != candidate and root not in candidate.parents:
            return self._json(403, {"error": "forbidden"})
        if not candidate.exists() or candidate.is_dir():
            candidate = root / "index.html"
        try:
            data = candidate.read_bytes()
        except OSError:
            return self._json(404, {"error": "not_found"})
        ctype = {
            "html": "text/html; charset=utf-8",
            "js": "text/javascript; charset=utf-8",
            "css": "text/css; charset=utf-8",
            "json": "application/json; charset=utf-8",
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "webp": "image/webp",
            "svg": "image/svg+xml",
        }.get(candidate.suffix.lstrip("."), "application/octet-stream")
        if ctype.startswith("text/html"):
            # Hash the trusted inline module and import map before inserting feed data.
            scripts = re.findall(rb'<script type="(?:module|importmap)">(.*?)</script>', data, re.S)
            hashes = " ".join(
                "'sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() + "'"
                for script in scripts
            )
            self._page_policy = (
                f"default-src 'self'; script-src 'self' {hashes}; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'"
            )
        if candidate == root / "index.html" and SEED_TAG in data:
            data = _seed_document(data, self.server.feed_tail[0])
            cache = "private, no-store"
        elif query.get("v") == [hashlib.sha256(data).hexdigest()[:10]]:
            cache = "public, max-age=31536000, immutable"
        elif candidate.suffix in {".webp", ".png", ".jpg", ".jpeg"}:
            cache = "public, max-age=3600"
        else:
            cache = "no-cache"
        zipped = gzip.compress(data, compresslevel=5, mtime=0) if ctype.startswith("text/") else None
        self._resource(data, ctype, cache, zipped)


def load_site_state():
    try:
        return repo.load_state(), False
    except repo.DamagedState:
        print("state.json is damaged. Writes paused until restored and restarted.", flush=True)
        return {}, True


def main(argv=None):
    global CONTENT, STATE, STATIC_DIR, ENGINE, STATE_DAMAGED
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "18941")))
    ap.add_argument("--static", default="frontend")
    ap.add_argument("--data", default=repo.DATA_DIR)
    args = ap.parse_args(argv)
    repo.DATA_DIR = args.data
    CONTENT = repo.load_content()
    STATE, STATE_DAMAGED = load_site_state()
    STATIC_DIR = args.static
    ENGINE = Engine(HARNESS, CONTENT, STATE, log_path=os.path.join(args.data, "chat_log.jsonl"))
    print(
        f"loaded {len(CONTENT.get('posts', []))} posts, static={STATIC_DIR}, llm={HARNESS.available}",
        flush=True,
    )
    # 后台预热健康检查缓存，避免首次 /api/health 因为远端探测而被网关判超时
    threading.Thread(target=_warm_health, name="health-warm", daemon=True).start()
    if not STATE_DAMAGED:
        WATCH_WAKE.set()
        threading.Thread(target=_watch_tasks, name="weekly-watch", daemon=True).start()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"listening http://{args.host}:{args.port}", flush=True)
    srv.feed_tail = _make_tail(CONTENT.get("posts", []))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
