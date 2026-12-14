"""Bounded, owner-scoped editorial memory. No chat text, contact data, or raw owner identity."""

from __future__ import annotations

import json
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256

from anzhu.shared.schema import CHANNELS
from anzhu.shared.values import identifier, timestamp

FORMATS = ("图解", "现场图", "短讯", "话术", "对比", "原话")
ACTIONS = ("more", "less", "clear", "helpful", "skip", "followup", "read", "published")
# Views are not evidence of enjoyment. Cap the influence of incidental taps.
WEIGHTS = {"helpful": 4, "skip": -2, "followup": 1, "read": 0, "published": 0}


def scope(mode, home, owner):
    if mode not in ("verified", "simulated"):
        raise ValueError("未知资料模式")
    return sha256(json.dumps([mode, identifier(home), identifier(owner)]).encode()).hexdigest()


def record(memory, key, action, at, channel, card="", form="", topic="", revision=None):
    """Idempotent per card and action. Explicit corrections replace earlier ones."""
    if action not in ACTIONS or channel not in CHANNELS or (form and form not in FORMATS):
        raise ValueError("未知反馈、栏目或内容形式")
    if action in WEIGHTS and not card:
        raise ValueError("需要卡片标识")
    if not isinstance(topic, str) or len(topic) > 36:
        raise ValueError("主题格式无效")
    entry = {
        "at": timestamp(at).isoformat(),
        "channel": channel,
        "form": form,
        "action": action,
        "card": identifier(card) if card else "",
        "topic": topic,
    }
    if revision is not None:
        if type(revision) != int or revision < 1 or not card:
            raise ValueError("反馈需要有效的卡片版本")
        entry["revision"] = revision
    profile = memory.setdefault(key, {"explicit": {}, "events": []})
    if action not in WEIGHTS:
        dest = profile["explicit"]
        k = form or channel
        if k not in dest or timestamp(at) >= timestamp(dest[k]["at"]):
            dest[k] = entry
        return
    rows = profile["events"]
    same = lambda x: (
        x["card"] == card and (x["action"] == action or {action, x["action"]} == {"helpful", "skip"})
    )
    if any(same(x) and timestamp(x["at"]) >= timestamp(at) for x in rows):
        return
    rows[:] = sorted([x for x in rows if not same(x)] + [entry], key=lambda x: timestamp(x["at"]))[-180:]


def taste(memory, key, as_of):
    profile = memory.get(key, {})
    now = timestamp(as_of)
    score = defaultdict(float)
    cards = set()
    recent = []
    latest = {r["id"]: r for r in profile.get("delivered", []) if timestamp(r["at"]) <= now}
    for row in reversed(profile.get("events", [])):
        current = latest.get(row["card"])
        if (
            current
            and row["action"] != "published"
            and (
                row.get("revision") != current["revision"]
                or timestamp(row["at"]) < timestamp(current["at"])
            )
        ):
            continue
        age = now - timestamp(row["at"])
        if not timedelta() <= age < timedelta(days=45):
            continue
        if (
            row["action"] in ("published", "read", "followup")
            and row["topic"]
            and row["topic"] not in recent
        ):
            recent.append(row["topic"])
        if row["card"] in cards or row["action"] in ("read", "published"):
            continue
        cards.add(row["card"])
        delta = WEIGHTS[row["action"]] * (0.5 ** (age.days / 14))
        for dim in (row["channel"], row["form"]):
            if dim:
                score[dim] += delta
    result = {"signals": {}, "more": [], "less": [], "recent_topics": recent[:6]}
    for k, v in score.items():
        if abs(v) >= 1.5:
            result["signals"][k] = max(-6, min(6, round(v)))
    for k, row in profile.get("explicit", {}).items():
        if timestamp(row["at"]) <= now and row["action"] in ("more", "less"):
            result[row["action"]].append(k)
            result["signals"][k] = 14 if row["action"] == "more" else -24
    return result


def enrich(data, memory):
    result = deepcopy(data)
    result.pop("editorial_history", None)
    for owner in result["owners"]:
        key = scope(result["mode"], result["home_id"], owner["id"])
        owner["taste"] = taste(memory, key, result["as_of"])
        if len(result["owners"]) == 1:
            seen = [
                r
                for r in memory.get(key, {}).get("delivered", [])
                if timestamp(r["at"]) <= timestamp(result["as_of"])
            ]
            if seen:
                result["editorial_history"] = seen
                owner["recent_titles"] = list(
                    dict.fromkeys([r["title"] for r in seen[-6:][::-1]] + owner.get("recent_titles", []))
                )[:12]
    return result


def import_feedback(data, stored, feedback):
    """Join a persisted site snapshot or an explicit feedback export to its original owner."""
    if len(data["owners"]) != 1:
        raise ValueError("偏好导入必须先选择一位业主")
    key = scope(data["mode"], data["home_id"], data["owners"][0]["id"])
    mem = deepcopy(stored)
    if "editorial_memory" in feedback:
        blob = feedback["editorial_memory"].get(key)
        if not blob:
            raise ValueError("没有与业主、房源、资料模式同时匹配的记录")
        events = list(blob["explicit"].values()) + blob["events"]
    else:
        if scope(feedback["mode"], feedback["home_id"], feedback["owner_id"]) != key:
            raise ValueError("反馈与业主或房源不匹配")
        events = feedback["events"]
    versions = {r["id"]: r for r in mem.get(key, {}).get("delivered", [])}
    for e in events:
        current = versions.get(e.get("card"))
        if e["action"] == "published":
            continue  # Only ledger.commit can confirm publication
        if current and (
            e.get("revision") != current["revision"] or timestamp(e["at"]) < timestamp(current["at"])
        ):
            continue
        if timestamp(e["at"]) > timestamp(data["as_of"]):
            raise ValueError("请使用不早于反馈时间的环境快照")
        record(mem, key, **e)
    return mem


def site_signal(state, content, action, *, post=None, preferences=None, at):
    """F1 has one shared demonstration profile. Never attach visitors to a real owner."""
    meta = (content.get("production") or {}).get("feed_agent", {})
    if meta.get("source_mode") != "simulated" or not meta.get("home_id") or not meta.get("owner_id"):
        return
    key = scope("simulated", meta["home_id"], meta["owner_id"])
    memory = state.setdefault("editorial_memory", {})
    if (
        post
        and post.get("channel") in CHANNELS
        and post.get("meta", {}).get("source_mode") == "simulated"
    ):
        visual = (post.get("chart") or {}).get("type")
        form = (
            "现场图"
            if post.get("illustration")
            else "原话"
            if visual == "quote"
            else "图解"
            if visual
            else "短讯"
        )
        record(
            memory,
            key,
            action,
            at,
            post["channel"],
            post["id"],
            form,
            revision=post["meta"].get("revision"),
        )
    if preferences:
        for pref, ch in [("lessLife", "小区生活"), ("lessMoney", "交易政策"), ("foldBrief", "短讯")]:
            if type(preferences.get(pref)) is bool:
                record(
                    memory,
                    key,
                    "less" if preferences[pref] else "clear",
                    at,
                    "卖房策略" if pref == "foldBrief" else ch,
                    form="短讯" if pref == "foldBrief" else "",
                )
