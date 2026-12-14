"""Resolve incoming events against a dated snapshot before any model call."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from anzhu.feed.editorial import EditorialBrief
from anzhu.owner.lens import owner_lens
from anzhu.property.events import PropertyEvent, add_comparison, applicable, gather
from anzhu.shared.values import identifier, timestamp


def indexed(rows: list[dict], label: str) -> dict:
    result = {identifier(row["id"]): row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"{label}包含重复标识")
    return result


def stable_post_id(mode: str, scenario: str, event_id: str) -> str:
    return "feed-" + sha256(f"{mode}:{scenario}:{event_id}".encode()).hexdigest()[:16]


@dataclass
class EventContext(PropertyEvent):
    owner: dict | None = None
    editorial_brief: EditorialBrief | None = None

    @property
    def changed_facts(self):
        return (self.owner or {}).get("continuation", {}).get("changed_facts", [])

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
