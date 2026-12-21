"""Select a question for one owner. Layout and delivery are later decisions."""

from __future__ import annotations

import re
from dataclasses import replace

from anzhu.feed.context import EventBatch, EventContext
from anzhu.feed.contracts import TextModel, keyed_cards, schema_error
from anzhu.feed.editorial import EditorialBrief, Exclusion
from anzhu.feed.presentation import preference
from anzhu.feed.prompts import selection_stage
from anzhu.feed.prompts.selection import CASES
from anzhu.property.events import pending_viewing

VERSION = "owner-editor-5"


def case_for(ctx: EventContext) -> list[dict]:
    words = " ".join([ctx.event["topic"], ctx.event["label"]] + [x["label"] for x in ctx.facts.values()])
    scored = [(len(set(re.findall(row[1], words))), -i, row) for i, row in enumerate(CASES)]
    hits = [row for score, _, row in sorted(scored, reverse=True) if score]
    return [
        {"method": method, "example_id": example, "lesson": lesson} for method, _, example, lesson in hits[:2]
    ]


def topic_context(ctx: EventContext, conflict: bool) -> dict:
    """One event's preferences and progress. Shared owner goals are sent once per group."""
    packet = ctx.packet()
    packet.pop("comparison_available")
    packet.pop("comparison")
    owner = packet.pop("owner") or {}
    taste = owner.get("taste", {})
    for key in ("continuation", "previously_shown", "previous_watch"):
        if owner.get(key):
            packet[key] = owner[key]
    if choice := preference(taste, packet["channel"]):
        packet["channel_preference"] = choice
    if packet["topic"] in taste.get("recent_topics", []):
        packet["recent_topic"] = True
    return {**packet, "case_methods": case_for(ctx), "appointment_conflict": conflict}


def check_overlaps(rows, overlaps):
    """Only a retained decision can explain skipping another one in this group."""
    replacements = {}
    for pair in overlaps:
        keep, skip = pair["keep"], pair["skip"]
        if keep not in rows or skip not in rows or skip in replacements:
            raise ValueError("overlaps 只能用本组编号，每个被略过的事件只能归到一个保留项")
        if not rows[keep]["selected"] or rows[skip]["selected"]:
            raise ValueError("overlaps 与选题不符，keep 必须选中且 skip 必须略过")
        if pair["basis"] not in rows[keep]["facts"]:
            raise ValueError("overlaps 的 basis 必须是保留项自己引用的决定性事实编号")
        replacements[skip] = pair
    return replacements


def select_topics(batch: EventBatch, model: TextModel, *, daily=None) -> tuple[EventBatch, dict]:
    if len(batch.owners) != 1:
        raise ValueError("个性化选题需要单独的业主上下文")
    owner = batch.owners[0]
    keep, held, plans = [], [], {}
    if not batch.contexts:
        return batch, plans
    lens = batch.contexts[0].owner or {}
    keys = ("work", "pending", "only_pending", "known", "remember", "focus", "recent_titles")
    needs = {k: lens[k] for k in keys if lens.get(k)}
    # See newer developments before older requests, regardless of event id.
    candidates = sorted(batch.contexts, key=lambda ctx: ctx.observed, reverse=True)
    for start in range(0, len(candidates), 6):
        group = {c.event["id"]: c for c in candidates[start : start + 6]}
        visits = {eid: len(c.affected_visits(owner)) for eid, c in group.items()}
        packets = [topic_context(ctx, bool(visits[eid])) for eid, ctx in group.items()]
        requests = {eid: pending_viewing(c) for eid, c in group.items()}
        for packet in packets:
            if refs := requests[packet["event_id"]]:
                packet["pending_viewing"] = list(refs)
        # Compare decisions across groups. An earlier idea is neither a fact nor a sent notice.
        prior = [
            {"angle": p["angle"], "decision": p["decision"]}
            for p in plans.values() if p["selected"]
        ][-8:]
        payload = {"version": VERSION, "owner": needs, "already_selected": prior, "events": packets}
        stage = selection_stage(any("continuation" in event for event in packets))
        if daily:
            payload["daily"] = daily
            stage = replace(stage, instruction=stage.instruction +
                            "\n参考 daily.plan 分清小安能做的准备、需要业主知道的变化和仍需等待的结果。"
                            "近期候选只用于查重，没有发布或阅读含义。复盘建议只影响取舍。"
                            "每日判断和其他卡的材料均不可充当本事件证据。"
                            "不要把测量等同于不满意，不从到访者推断另一组改期原因。"
                            "数字变化核对两个时期的原值，缺少原因时保持未知。")
        for attempt in range(2):
            try:
                response = stage.run(model, payload)
                if error := schema_error(response, stage.output):
                    raise ValueError(error)
                rows = keyed_cards(response, group)
                for packet in packets:
                    refs = packet.get("pending_viewing")
                    eid = packet["event_id"]
                    if refs and (not rows[eid]["selected"] or not set(refs) <= set(rows[eid]["facts"])):
                        raise ValueError(f"{eid} 有同一时段待核对，必须选中并引用 {refs}，不能当成重复确认")
                    if needs.get("only_pending") and not (refs or visits[eid]):
                        if rows[eid]["trigger"] not in ("answer", "hold"):
                            raise ValueError(f"{eid} 业主只等指定结果，未直接回答就选 hold，不能另提建议")
                replacements = check_overlaps(rows, response["overlaps"])
                briefs = {
                    eid: EditorialBrief.from_selection(
                        rows[eid], ctx.facts, ctx.changed_facts, visits[eid],
                        pending=needs.get("pending", ()), conflict=bool(requests[eid]),
                    )
                    for eid, ctx in group.items()
                }
                break
            except (ValueError, TypeError, KeyError) as exc:
                if attempt:
                    raise
                payload["correction"] = str(exc)
        for eid, ctx in group.items():
            pitch = dict(rows[eid])
            if eid in replacements:
                pitch["covered_by"] = replacements[eid]["keep"]
                pitch["coverage_basis"] = replacements[eid]["basis"]
            plans[eid] = pitch
            if briefs[eid] is None:
                held.append(Exclusion.NOT_SELECTED.record(eid, pitch["reason"]))
                continue
            keep.append(replace(ctx, editorial_brief=briefs[eid]))
    return replace(batch, contexts=keep, excluded=batch.excluded + held), plans
