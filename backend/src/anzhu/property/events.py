"""Resolve property evidence, applicability and appointment conflicts before editorial selection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from math import isfinite

from anzhu.shared.values import identifier, timestamp


_PSEUDO_UNITS = {"时间", "时段", "日期", "文本", "文字", "字符串", "状态", "原话", "无", "null", "none", "-"}
_ISO_STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::00)?(?:\+08:00|Z)(?![0-9])")


def display(fact: dict) -> str:
    value = fact["value"]
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    unit = str(fact.get("unit", "")).strip()
    if isinstance(value, str):
        value = _ISO_STAMP.sub(r"\1 \2", value)
        if unit.lower() in _PSEUDO_UNITS:
            unit = ""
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


# Match only explicit, identical day + clock mentions inside one source event.
_SLOT = re.compile(r"(?:\d{1,2}月\d{1,2}日|下?周[一二三四五六日天]|今天|明天)(?:上午|下午|晚上)?(?:[01]?\d|2[0-3]):[0-5]\d")


def pending_viewing(ctx: PropertyEvent) -> tuple[str, ...]:
    """Evidence to check before replying. Matching times do not identify buyers."""
    if ctx.relation is not PropertyRelation.HOME or ctx.event["channel"] != "买家带看":
        return ()
    booked, requests, pending = {}, {}, []
    for ref, fact in ctx.facts.items():
        text = re.sub(r"\s", "", str(fact["value"])).replace("：", ":")
        if re.search(r"取消|作废|已改期|已撤回|上周|已结束|已(?:经)?(?:答复|回复)", text):
            return ()
        if re.search(r"(?:尚未|还没|未|待)(?:回复|答复)", text):
            pending.append(ref)
        slots = _SLOT.findall(text)
        if len(slots) != 1:
            continue
        if re.search(r"已(?:经)?(?:约好|预约|约定|有预约)", text):
            booked[slots[0]] = ref
        elif re.search(r"提出|提议|想来|回复|申请|希望", text):
            requests[slots[0]] = ref
    for slot, ref in booked.items():
        if pending and slot in requests:
            return tuple(dict.fromkeys([ref, requests[slot], *pending]))
    return ()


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
