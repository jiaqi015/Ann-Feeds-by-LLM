"""Read model for the web client. Keep old editorial overrides out of source posts and the writer."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from anzhu.owner.service import preference_view
from anzhu.property.listing import listing_snapshot
from anzhu.owner.model import profile_view
from anzhu.shared.schema import CHANNELS, SCHEMA_VERSION


@lru_cache(maxsize=1)
def _legacy() -> dict:
    return json.loads(Path(__file__).with_name("legacy_cards.json").read_text(encoding="utf-8"))


def _card_view(post: dict) -> dict:
    legacy = _legacy()
    pid = post["id"]
    channel = legacy["channels"].get(pid) or post.get("channel")
    topic = {"小区生活": "life", "交易政策": "money"}.get(channel)
    if not topic:
        topic = next((t for t in ("life", "money") if pid in legacy[t]), None)
    view = {
        "channel": channel,
        "topic": topic,
        "photo": legacy["photos"].get(pid),
        "question": legacy["questions"].get(pid),
        "heading": legacy["titles"].get(post.get("title")),
    }
    if pid in legacy["checklists"]:
        view["checklist"] = True
        revision = legacy["checklists"][pid]
        if revision and post.get("why") == revision["original"]:
            view.update(revision["copy"])
    correction = legacy["clarifications"].get(pid)
    if correction and all(post.get(k) == correction[k] for k in ("analysis", "why")):
        view["clarification"] = correction["copy"]
    return {k: v for k, v in view.items() if v is not None}


def card_views(posts: list[dict]) -> dict:
    return {p["id"]: _card_view(p) for p in posts}


def bootstrap(
    content: dict,
    state: dict,
    *,
    model_available: bool,
    chat_available: bool,
    dsh: bool,
    history: int,
    max_text: int,
) -> dict:
    posts = content.get("posts", [])
    tasks = content.get("tasks", [])
    home, pool = listing_snapshot(content)
    meta = (content.get("production") or {}).get("feed_agent") or {}
    return {
        **{k: content.get(k) for k in ("groups", "houses", "house_of", "shared", "sectors")},
        "schema_version": SCHEMA_VERSION,
        "me": home,
        "as_of": meta.get("as_of"),
        "simulated": meta.get("source_mode") == "simulated",
        "pool_size": pool,
        "channels": list(CHANNELS),
        "display": card_views(posts),
        "posts": posts,
        "tasks": state.get("tasks", tasks),
        "sample_updates": {t["id"]: t["latest"] for t in tasks if t.get("latest")},
        "profile": profile_view(content, state),
        "prefs": content.get("prefs", []),
        **preference_view(content, state),
        "reads": state.get("reads", []),
        "llm_enabled": model_available,
        "chat": {
            "available": chat_available,
            "history": history,
            "max_text": max_text,
            "citations": True,
            "dsh": dsh,
        },
    }
