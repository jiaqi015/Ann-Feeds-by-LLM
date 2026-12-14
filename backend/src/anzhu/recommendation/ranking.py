"""Order the same qualified posts using each owner's current selling work."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from anzhu.property.events import PropertyEvent, PropertyRelation
from anzhu.shared.values import timestamp

RANK_VERSION = "owner-context-v3"
RELEVANCE = {
    PropertyRelation.HOME: 22,
    PropertyRelation.SAME_LAYOUT: 16,
    PropertyRelation.COMMUNITY: 12,
    PropertyRelation.AREA: 5,
}
FOCUS_POINTS = (32, 22, 13)


@dataclass(frozen=True)
class OwnerRelevance:
    factors: list[dict]
    appointment_conflict: bool
    visit_alert: str


def assess_relevance(context: PropertyEvent, owner: dict) -> OwnerRelevance:
    event = context.event
    reasons = []

    def add(signal: str, points: int, detail: str) -> None:
        reasons.append({"signal": signal, "points": points, "detail": detail})

    add("与我家的关系", RELEVANCE[context.relation], context.relation.value)

    focus = owner["focus"][: len(FOCUS_POINTS)]
    if event["topic"] in focus:
        place = focus.index(event["topic"])
        add("当前关注", FOCUS_POINTS[place], f"这位业主目前关注{event['topic']}")

    taste = owner.get("taste") or {}
    weight = taste.get("signals", {}).get(event["channel"], 0)
    if type(weight) == int and weight:
        add("内容偏好", max(-24, min(14, weight)), "按近期内容偏好调整")
    if event["topic"] in taste.get("recent_topics", []) and event["topic"] not in focus:
        add("近期重复", -4, "相近话题近期已有动态")

    age = context.as_of - context.observed
    if age <= timedelta(days=1):
        add("新鲜度", 10, "过去一天内有新变化")
    elif age <= timedelta(days=3):
        add("新鲜度", 5, "过去三天内有新变化")

    visit_alert = ""
    affected_times = context.affected_visits(owner)
    if event.get("appointment_entry") and context.starts and context.ends:
        if affected_times:
            times = "、".join(at.strftime("%H:%M") for at in affected_times)
            visit_alert = f"你有 {len(affected_times)} 组带看约在 {times}，约定的集合点正好在这段时间受影响。"
            add("直接影响已约带看", 70, visit_alert)
        else:
            add("带看时段", 0, "没有预约同时落在受影响的集合点和时段内")
    return OwnerRelevance(reasons, bool(affected_times), visit_alert)


def rank(contexts: list[PropertyEvent], posts: dict, owner: dict) -> list[dict]:
    rows = []
    for context in contexts:
        post = posts.get(context.event["id"])
        if post is None:
            continue
        relevance = assess_relevance(context, owner)
        signals = relevance.factors
        topic = context.event["topic"]
        priority_reason = relevance.visit_alert
        if not relevance.appointment_conflict and topic in owner["focus"][:2]:
            if context.relation is PropertyRelation.HOME:
                priority_reason = f"你最近关注{topic}，这是你家刚有的变化。"
            elif context.relation is PropertyRelation.SAME_LAYOUT:
                priority_reason = (
                    f"你最近关注{topic}，这套房和你家在同一个小区，也都是{context.home['layout']}。"
                )
        rows.append(
            {
                "post_id": post["id"],
                "event_id": context.event["id"],
                "score": sum(signal["points"] for signal in signals),
                "factors": signals,
                "occurred_at": context.observed.isoformat(),
                "channel": post["channel"],
                "price_cut": context.event["type"] == "price_reduction",
                "appointment_conflict": relevance.appointment_conflict,
                "priority_reason": priority_reason,
            }
        )
    rows.sort(key=lambda r: (-r["score"], -timestamp(r["occurred_at"]).timestamp(), r["event_id"]))
    # Even a strongly disliked channel must not bury an appointment conflict.
    rows.sort(key=lambda r: not r["appointment_conflict"])
    ranked = []
    for _ in range(len(rows)):
        first = rows[0]
        choice = 0
        if ranked and not first["appointment_conflict"]:
            in_head = len(ranked) < 10
            pressure = in_head and first["price_cut"] and any(r["price_cut"] for r in ranked)
            repeated = first["channel"] == ranked[-1]["channel"]
            for index, candidate in enumerate(rows[1:], 1):
                if pressure and not candidate["price_cut"]:
                    choice = index
                    break
                if (
                    repeated
                    and not pressure
                    and first["score"] - candidate["score"] <= 6
                    and candidate["channel"] != first["channel"]
                ):
                    choice = index
                    break
        row = rows.pop(choice)
        if choice:
            row["placement"] = "在前段分散降价提醒" if pressure else "分散连续的同类消息"
        ranked.append({**row, "position": len(ranked) + 1})
    return ranked


def owner_posts(posts: dict, ranking: list[dict]) -> list[dict]:
    result = []
    for row in ranking:
        post = posts[row["event_id"]]
        if "priority_reason" in row:
            post = {
                **post,
                "recommendation": {
                    "key": bool(row["priority_reason"]),
                    "reason": row["priority_reason"],
                    "position": row["position"],
                    "score": row["score"],
                },
            }
        result.append(post)
    return result
