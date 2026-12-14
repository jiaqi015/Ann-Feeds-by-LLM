"""Resolve incoming events against a dated snapshot before any model call."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from hashlib import sha256
from math import isfinite

from anzhu.feed.editorial import EditorialBrief
from anzhu.feed.values import identifier, timestamp


def indexed(rows: list[dict], label: str) -> dict:
    result = {identifier(row["id"]): row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"{label}包含重复标识")
    return result


def stable_post_id(mode: str, scenario: str, event_id: str) -> str:
    return "feed-" + sha256(f"{mode}:{scenario}:{event_id}".encode()).hexdigest()[:16]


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
class EventContext:
    event: dict
    subject: dict
    home: dict
    facts: dict
    observed: datetime
    as_of: datetime
    starts: datetime | None
    ends: datetime | None
    comparison: dict | None
    owner: dict | None = None
    editorial_brief: EditorialBrief | None = None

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

    @property
    def changed_facts(self):
        return (self.owner or {}).get("continuation", {}).get("changed_facts", [])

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

    def packet(self) -> dict:
        comparison = None
        if self.comparison:
            comparison = {
                "caption": self.comparison["caption"],
                "before": self.comparison["before"]["id"],
                "before_label": self.comparison["before_label"],
                "after": self.comparison["after"]["id"],
                "after_label": self.comparison["after_label"],
            }
        return {
            "event_id": self.event["id"],
            "event_type": self.event["type"],
            "topic": self.event["topic"],
            "channel": self.event["channel"],
            "scope": self.event["scope"],
            "subject": self.subject["label"],
            "home": self.home["label"],
            "now": self.as_of.isoformat(),
            "occurred_at": self.observed.isoformat(),
            "effective_from": self.starts.isoformat() if self.starts else None,
            "effective_until": self.ends.isoformat() if self.ends else None,
            "comparison_available": self.comparison is not None,
            "comparison": comparison,
            "facts": self.facts,
            "owner": self.owner,
            "relation": self.relation.writing_scope,
            "unknowns": self.event.get("unknowns", []),
        }


@dataclass
class EventBatch:
    identifier: str
    mode: str
    as_of: datetime
    owners: list[dict]
    contexts: list[EventContext]
    excluded: list[dict]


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


def owner_lens(owner: dict, as_of: datetime) -> dict:
    """Only send context useful for angle selection, never contact details or price limits."""

    def safe(value):
        if not isinstance(value, str) or re.search(
            r"底价|底线|最低|电话|微信|身份证|住址|@|https?://|\d{6,}", value
        ):
            return ""
        return value.strip()[:100]

    def snippets(key):
        values = owner.get(key, [])
        if not isinstance(values, list):
            raise ValueError("业主关注和记忆需为数组")
        return [s for s in (safe(v) for v in values[:6]) if s]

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
    taste["recent_topics"] = [safe(x) for x in style.get("recent_topics", [])[:6] if safe(x)]
    return {
        **({"taste": taste} if style else {}),
        "work": safe(owner.get("work")),
        "focus": snippets("focus"),
        "remember": snippets("remember"),
        "pending": snippets("pending"),
        "recent_titles": snippets("recent_titles"),
        "upcoming_viewings": sum(timestamp(a["at"]) >= as_of for a in owner.get("appointments", [])),
    }


def resolve_events(data: dict) -> EventBatch:
    as_of = timestamp(data["as_of"])
    mode = data["mode"]
    if mode not in ("simulated", "verified"):
        raise ValueError("mode 必须是 simulated 或 verified")
    subjects = indexed(data["subjects"], "主体")
    sources = indexed(data["sources"], "来源")
    home = subjects[data["home_id"]]
    owners = list(indexed(data["owners"], "业主").values())
    if not owners:
        raise ValueError("需要至少一份业主上下文")
    for owner in owners:
        if not isinstance(owner["focus"], list):
            raise ValueError(f"{owner['id']} 的关注顺序必须是数组")
        for meeting in owner.get("appointments", []):
            timestamp(meeting["at"])
    for row in sources.values():
        timestamp(row["observed_at"])
        if mode == "verified" and (
            str(row.get("id", "")).startswith("sim-")
            or str(row.get("reference", "")).startswith("Codex 虚构素材/")
        ):
            raise ValueError("扩写事件不能混为核实记录")
        if row["mode"] == "verified" and not row.get("reference"):
            raise ValueError(f"{row['id']} 缺少可溯源的原始资料标识")

    latest = {}
    excluded = []

    def skip(event: dict, reason: str) -> None:
        excluded.append({"event_id": event["id"], "revision": event.get("revision", 1), "reason": reason})

    for item in data["events"]:
        eid = identifier(item["id"])
        observed = timestamp(item["occurred_at"])
        revision = item.get("revision", 1)
        if type(revision) is not int or revision < 1:
            raise ValueError(f"{eid} 的 revision 必须是正整数")
        if observed > as_of:
            skip(item, "事件尚未发生")
            continue
        old = latest.get(eid)
        if old and revision == old.get("revision", 1):
            if item != old:
                raise ValueError(f"{eid} 同版本收到冲突的内容")
            skip(item, "重复送达")
            continue
        if old and revision < old.get("revision", 1):
            skip(item, "已有更新版本")
            continue
        if old:
            skip(old, "已有更新版本")
        latest[eid] = item

    lens = owner_lens(owners[0], as_of) if len(owners) == 1 else None
    contexts = []
    for event in latest.values():
        observed = timestamp(event["occurred_at"])
        starts = timestamp(event["effective_from"]) if event.get("effective_from") else None
        ends = timestamp(event["effective_until"]) if event.get("effective_until") else None
        if starts and ends and starts >= ends:
            raise ValueError(f"{event['id']} 的生效时间晚于结束时间")
        if ends and ends <= as_of:
            skip(event, "有效期已结束")
            continue
        subject = subjects[event["subject_id"]]
        if not applicable(subject, home, event["scope"]):
            skip(event, "事件范围与本房源无关")
            continue
        facts = gather(event, sources, mode, as_of)
        if not facts:
            skip(event, "缺少同主体、同数据模式的有效证据")
            continue
        # An announced window is evidence of a plan, never of actual completion.
        for field, date, label in (
            ("effective_from", starts, "计划开始"),
            ("effective_until", ends, "计划截止，实际结束待确认"),
        ):
            if date:
                fid = "event-" + field.replace("_", "-")
                if fid in facts:
                    raise ValueError("有效时间使用保留编号")
                facts[fid] = {
                    "id": fid,
                    "value": date.isoformat(),
                    "display": date.isoformat(),
                    "unit": "",
                    "label": label,
                    "observed_at": event["occurred_at"],
                    "source_id": "event",
                    "source": event["label"] + "的生效时间",
                    "subject": subject["id"],
                    "mode": mode,
                }
        comparison = add_comparison(event, facts, mode, observed)
        contexts.append(
            EventContext(event, subject, home, facts, observed, as_of, starts, ends, comparison, lens)
        )

    contexts.sort(key=lambda c: c.event["id"])
    return EventBatch(identifier(data["id"]), mode, as_of, owners, contexts, excluded)


def fingerprint(snapshot):
    # The same independent event history can be used with different owner profiles.
    fields = {k: snapshot[k] for k in ("id", "mode", "subjects", "events", "sources", "home_id", "as_of")}
    fields["added"] = snapshot["expansion"]["added"]
    return sha256(
        json.dumps(fields, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()
