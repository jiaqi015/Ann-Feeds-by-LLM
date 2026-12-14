"""Resolve property evidence, applicability and appointment conflicts before editorial selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from math import isfinite

from anzhu.shared.values import identifier, timestamp


def display(fact: dict) -> str:
    value = fact["value"]
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    unit = fact.get("unit", "")
    return f"{value} {unit}".strip()


def statistics_window(fact: dict, as_of: datetime) -> str:
    value = fact["value"]
    if (
        fact["label"] not in ("统计窗口", "统计区间")
        or not isinstance(value, str)
        or value.count("至") != 1
    ):
        return ""
    try:
        start, end = [timestamp(part.strip()) for part in value.split("至")]
    except ValueError:
        return ""
    elapsed = end - start
    if elapsed.days <= 0 or elapsed != timedelta(days=elapsed.days) or end > as_of:
        return ""
    qualifier = "近" if end == as_of else "连续"
    return f"（{qualifier} {elapsed.days} 天）"


class PropertyRelation(Enum):
    HOME = "我家"
    SAME_LAYOUT = "同小区同室厅数"
    COMMUNITY = "同小区"
    AREA = "本片区市场"

    @property
    def writing_scope(self):
        # Shared layout is useful for ranking. It does not establish comparable sale conditions.
        if self is PropertyRelation.HOME:
            return "我家"
        return "同片区" if self is PropertyRelation.AREA else "同小区"


@dataclass
class PropertyEvent:
    event: dict
    subject: dict
    home: dict
    facts: dict
    observed: datetime
    as_of: datetime
    starts: datetime | None
    ends: datetime | None
    comparison: dict | None

    @property
    def relation(self) -> PropertyRelation:
        if self.subject["id"] == self.home["id"]:
            return PropertyRelation.HOME
        community = self.home.get("community_id")
        if not community or self.subject.get("community_id") != community:
            return PropertyRelation.AREA
        if self.home.get("layout") and self.subject.get("layout") == self.home["layout"]:
            return PropertyRelation.SAME_LAYOUT
        return PropertyRelation.COMMUNITY

    def affected_visits(self, owner: dict) -> list[datetime]:
        """Only upcoming appointments at this entrance, start inclusive and end exclusive."""
        entry = self.event.get("appointment_entry")
        if not entry or not self.starts or not self.ends:
            return []
        visits = (timestamp(m["at"]) for m in owner.get("appointments", []) if m.get("entry") == entry)
        return sorted(
            at.astimezone(self.as_of.tzinfo)
            for at in visits
            if max(self.as_of, self.starts) <= at < self.ends
        )

def applicable(subject: dict, home: dict, scope: str) -> bool:
    same_community = (
        bool(home.get("community_id")) and subject.get("community_id") == home["community_id"]
    )
    same_market = bool(home.get("market_id")) and subject.get("market_id") == home["market_id"]
    if scope == "房源":
        return subject["id"] == home["id"] or same_community
    if scope == "片区":
        community = subject.get("community_id")
        if community:
            return same_community
        return same_market
    if scope == "市场":
        return same_market
    raise ValueError(f"未知范围：{scope}")


def gather(event: dict, sources: dict, mode: str, as_of: datetime) -> dict:
    facts = {}
    for sid in dict.fromkeys(event["source_ids"]):
        item = sources.get(sid)
        if (
            not item
            or item["mode"] != mode
            or item["subject_id"] != event["subject_id"]
            or timestamp(item["observed_at"]) > as_of
        ):
            continue
        for raw in item["facts"]:
            fid = identifier(raw["id"])
            if fid in facts:
                raise ValueError(f"{event['id']} 中的事实编号重复：{fid}")
            value = raw["value"]
            if type(value) not in (str, int, float) or (type(value) is float and not isfinite(value)):
                raise ValueError(f"{fid} 的值必须是文字或有限数字")
            shown = display(raw)
            if not shown:
                raise ValueError(f"{fid} 缺少事实值")
            facts[fid] = {
                **raw,
                "display": shown + statistics_window(raw, as_of),
                "subject": item["subject_id"],
                "source_id": sid,
                "source": item["label"],
                "source_ref": item.get("reference", ""),
                "observed_at": item["observed_at"],
                "mode": mode,
            }
    return facts


def add_comparison(event: dict, facts: dict, mode: str, observed: datetime) -> dict | None:
    spec = event.get("comparison")
    if spec is None:
        return None
    before, after = facts.get(spec["before"]), facts.get(spec["after"])
    if not before or not after:
        return None
    if (
        before["id"] == after["id"]
        or type(before["value"]) not in (int, float)
        or type(after["value"]) not in (int, float)
        or before.get("unit") != after.get("unit")
    ):
        raise ValueError(f"{event['id']} 的对比必须引用同口径数字")
    delta = after["value"] - before["value"]
    if type(delta) is float:
        delta = round(delta, 8)
    fact = {
        "id": "comparison-change",
        "label": "后项减前项",
        "value": delta,
        "unit": after.get("unit", ""),
        "subject": event["subject_id"],
        "source_id": "derived",
        "source": "按对照值计算",
        "observed_at": observed.isoformat(),
        "mode": mode,
        "basis": [before["id"], after["id"]],
    }
    if fact["id"] in facts:
        raise ValueError(f"{event['id']} 使用了保留的事实编号")
    facts[fact["id"]] = {**fact, "display": display(fact)}
    return {
        "caption": spec["caption"],
        "before": before,
        "after": after,
        "before_label": spec["before_label"],
        "after_label": spec["after_label"],
    }
