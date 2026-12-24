"""Turn a fictional brief into source material for the same feed pipeline."""

from __future__ import annotations

from copy import deepcopy

from anzhu.shared.schema import CHANNELS
from anzhu.feed.context import resolve_events
from anzhu.feed.prompts import SIMULATE
from anzhu.shared.values import identifier, timestamp


_PSEUDO_UNITS = {"时间", "时段", "日期", "文本", "文字", "字符串", "状态", "原话", "无", "null", "none", "-"}


def _clean_facts(raw_facts: list[dict]) -> list[dict]:
    cleaned = []
    for item in raw_facts:
        fact = dict(item)
        unit = str(fact.get("unit", "")).strip()
        if isinstance(fact.get("value"), str) and unit.lower() in _PSEUDO_UNITS:
            fact["unit"] = ""
        cleaned.append(fact)
    return cleaned


def _valid_comparison(spec: dict | None, facts: list[dict]) -> dict | None:
    if not isinstance(spec, dict):
        return None
    by_id = {f["id"]: f for f in facts if isinstance(f, dict) and "id" in f}
    before = by_id.get(spec.get("before"))
    after = by_id.get(spec.get("after"))
    if (
        not before
        or not after
        or before["id"] == after["id"]
        or type(before.get("value")) not in (int, float)
        or type(after.get("value")) not in (int, float)
        or before.get("unit", "") != after.get("unit", "")
        or after["value"] == before["value"]
    ):
        return None
    return spec


def expand(data: dict, brief: str, model, count: int | None = None, *, feedback=(), targets=None) -> dict:
    if data["mode"] != "simulated":
        raise ValueError("模拟事件只能加入虚构演练输入")
    if count is not None and not 1 <= count <= 10:
        raise ValueError("指定的虚构事件数量须在 1–10 条内")
    existing = {event["id"] for event in data["events"]}
    subjects = {item["id"] for item in data["subjects"]}
    result = deepcopy(data)
    current = resolve_events(data)
    recent = sorted(current.contexts, key=lambda c: c.observed, reverse=True)[:16]
    after = SIMULATE.run(
        model,
        {
            "brief": brief,
            "as_of": data["as_of"],
            "subjects": [s for s in data["subjects"] if not targets or s["id"] in targets],
            "channels": CHANNELS,
            "home_id": data["home_id"],
            "previous_errors": list(feedback),
            "recent": [
                {
                    "subject_id": c.subject["id"],
                    "at": c.observed.isoformat(),
                    "topic": c.event["topic"],
                    "facts": [[f["label"], f["display"]] for f in list(c.facts.values())[:6]],
                }
                for c in recent
            ],
            "existing_ids": sorted(existing),
            "requested_count": count,
            "focus_labels": sorted({topic for owner in data["owners"] for topic in owner["focus"]}),
        },
    )["events"]
    if count is not None and len(after) != count:
        raise ValueError(f"要求生成 {count} 条虚构事件，实际返回 {len(after)} 条")
    if count is None and not 1 <= len(after) <= 4:
        raise ValueError("一次虚构生产应产出 1–4 个事件")
    if targets and sorted(row["subject_id"] for row in after) != sorted(targets):
        raise ValueError("只补指定主体，每个恰好一条：" + "、".join(targets))
    for row in after:
        event_id = identifier(row["id"])
        if (
            len(event_id) > 60
            or event_id in existing
            or row["subject_id"] not in subjects
            or row["channel"] not in CHANNELS
        ):
            raise ValueError(f"虚构事件重复或引用了未知主体/栏目：{event_id}")
        if timestamp(row["occurred_at"]) > timestamp(data["as_of"]) or not row["facts"]:
            raise ValueError(f"虚构事件缺少已观察到的素材：{event_id}")
        existing.add(event_id)
        sid = f"sim-{event_id}"
        facts = _clean_facts(row["facts"])
        event = {k: v for k, v in row.items() if k not in ("source_label", "facts")}
        event["comparison"] = _valid_comparison(event.get("comparison"), facts)
        event["source_ids"] = [sid]
        result["events"].append(event)
        result["sources"].append(
            {
                "id": sid,
                "subject_id": row["subject_id"],
                "label": row["source_label"],
                "observed_at": row["occurred_at"],
                "facts": facts,
                "mode": "simulated",
                "reference": f"Codex 虚构素材/{event_id}",
            }
        )
    return result
