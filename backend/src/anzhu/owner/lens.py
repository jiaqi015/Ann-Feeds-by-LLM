"""Select only the non-sensitive owner details needed for editorial decisions."""

from __future__ import annotations

import re
from datetime import datetime

from anzhu.shared.values import timestamp


def safe_snippet(value):
    if not isinstance(value, str) or re.search(
        r"底价|底线|最低|电话|微信|身份证|住址|@|https?://|\d{6,}|1[3-9]\d[ -]?\d{4}[ -]?\d{4}", value
    ):
        return ""
    return value.strip()[:100]


def owner_lens(owner: dict, as_of: datetime) -> dict:
    """Only send context useful for angle selection, never contact details or price limits."""

    def snippets(key):
        values = owner.get(key, [])
        if not isinstance(values, list):
            raise ValueError("业主关注和记忆需为数组")
        return [s for s in (safe_snippet(v) for v in values[:6]) if s]

    style = owner.get("taste") or {}
    dimensions = (
        "卖房策略",
        "买家带看",
        "营销推广",
        "相似房动态",
        "交易政策",
        "小区生活",
        "图解",
        "现场图",
        "短讯",
        "话术",
        "对比",
        "原话",
    )
    taste = {k: [x for x in style.get(k, []) if x in dimensions] for k in ("more", "less")}
    taste["signals"] = {
        k: v
        for k, v in style.get("signals", {}).items()
        if k in dimensions and type(v) == int and -24 <= v <= 14
    }
    taste["recent_topics"] = [s for x in style.get("recent_topics", [])[:6] if (s := safe_snippet(x))]
    work = safe_snippet(owner.get("work"))
    pending = snippets("pending")
    only_pending = owner.get("only_pending", work.startswith(("只等", "只想等")))
    return {
        **({"taste": taste} if style else {}),
        "work": work,
        "known": snippets("known"),
        "focus": snippets("focus"),
        "remember": snippets("remember"),
        "pending": pending,
        "only_pending": bool(pending) and only_pending is True,
        "recent_titles": snippets("recent_titles"),
        "upcoming_viewings": sum(timestamp(a["at"]) >= as_of for a in owner.get("appointments", [])),
    }
