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
from anzhu.owner.lens import safe_snippet
from anzhu.property.events import PropertyRelation, pending_viewing

VERSION = "owner-editor-5"
_PRIORITY = {
    PropertyRelation.HOME: 0,
    PropertyRelation.COMMUNITY: 1,
    PropertyRelation.SAME_LAYOUT: 2,
    PropertyRelation.AREA: 3,
}


def _fallback_brief(ctx: EventContext, owner: dict, daily: dict) -> tuple[EditorialBrief, dict]:
    plan = (daily or {}).get("plan") or {}
    refs = tuple(list(ctx.changed_facts or ctx.facts)[:3])
    visits = len(ctx.affected_visits(owner))
    conflict = bool(pending_viewing(ctx))
    trigger = "conflict" if (visits or conflict) else "decision"
    default_unknown = (ctx.event.get("unknowns") or ["仍需结合后续反馈验证"])[0]
    need = safe_snippet(plan.get("stage")) or "跟进本时段新增观察"
    decision = safe_snippet(plan.get("advise")) or "先核实本轮关键观察再定下一步"
    angle = safe_snippet(ctx.event.get("label")) or "本时段新增观察"
    question = safe_snippet(plan.get("watch")) or "这项新观察会改变下一步安排吗"
    limit = safe_snippet(default_unknown) or "仍需结合后续反馈验证"
    signal = safe_snippet(plan.get("watch") or default_unknown) or "下一时段出现新的可核实反馈"
    brief = EditorialBrief(
        owner_need=need, decision=decision, angle=angle, research_question=question,
        limit=limit, facts=refs, affected_visits=visits, trigger=trigger,
        pending_index=0, next_signal=signal,
    )
    pitch = {
        "event_id": ctx.event["id"], "selected": True, "trigger": trigger, "pending_index": 0,
        "reason": "本轮定时更新保留最相关的一项可核实进展", "owner_need": need, "decision": decision,
        "angle": angle, "research_question": question, "limit": limit, "next_signal": signal,
        "facts": list(refs),
    }
    return brief, pitch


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
    step = max(6, int((daily or {}).get("select_group", 6)))
    for start in range(0, len(candidates), step):
        group = {c.event["id"]: c for c in candidates[start : start + step]}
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
            extra = (
                "\n参考 daily.plan 分清小安能做的准备、需要业主知道的变化和仍需等待的结果。"
                "近期候选只用于查重，没有发布或阅读含义。复盘建议只影响取舍。"
                "每日判断和其他卡的材料均不可充当本事件证据。"
                "不要把测量等同于不满意，不从到访者推断另一组改期原因。"
                "数字变化核对两个时期的原值，缺少原因时保持未知。"
            )
            if daily.get("require_card") and not keep:
                target_n = int(daily.get("min_cards", 2))
                extra += (
                    f"本轮同时包含大环境（信贷过户与板块供需）、中环境（片区功能簇事件、价格带挤压与替代盘成交）、"
                    f"小环境（本栋微气候动线、本房六级曝光漏斗、同院竞品与本房多组买家博弈）三层耦合观察；"
                    f"优先跨大中小三个环境层次与不同栏目保留 {target_n}–{min(len(group), target_n + 2)} 条互补动态，"
                    "避免全部挤在同一尺度或单一栏目；把样本范围与非同一买家的限制写进 limit，不要因此一概选 hold。"
                )
            stage = replace(stage, instruction=stage.instruction + extra)
        min_cards = (
            min(int(daily.get("min_cards", 1)), len(group))
            if (daily and daily.get("require_card") and not keep and start + step >= len(candidates)
                and not needs.get("only_pending"))
            else 0
        )
        available_channels = {c.event["channel"] for c in group.values()}
        min_channels = (
            min(int(daily.get("min_channels", 1)), len(available_channels), min_cards)
            if min_cards >= 3
            else 0
        )
        available_scopes = {c.event["scope"] for c in group.values()}
        min_scales = (
            min(int(daily.get("min_scales", 1)), len(available_scopes), min_cards)
            if min_cards >= 4
            else 0
        )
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
                chosen_ids = [eid for eid, r in rows.items() if r["selected"]]
                chosen_count = len(chosen_ids)
                if min_cards and chosen_count < min_cards and attempt == 0:
                    raise ValueError(
                        f"本轮有 {len(group)} 条大中小环境多栏目观察，请至少保留 {min_cards} 条互补且有决策价值的动态"
                        "（兼顾宏观信贷/板块、中观片区/价格带、微观本房/本院），将样本与非同一买家限制写入 limit"
                    )
                chosen_channels = {group[eid].event["channel"] for eid in chosen_ids}
                if min_channels and len(chosen_channels) < min_channels and attempt == 0:
                    raise ValueError(
                        f"已选动态集中在少数栏目（{sorted(chosen_channels)}），请跨至少 {min_channels} 个不同栏目均衡保留互补主题"
                    )
                chosen_scopes = {group[eid].event["scope"] for eid in chosen_ids}
                if min_scales > 1 and len(chosen_scopes) < min_scales and attempt == 0:
                    raise ValueError(
                        f"已选动态空间尺度单一（仅含{sorted(chosen_scopes)}），请同时覆盖宏观中观「市场」与微观「片区/房源」多层视角"
                    )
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
    target_floor = int((daily or {}).get("min_cards", 1)) if (daily and daily.get("require_card")) else 0
    if target_floor and len(keep) < 1 and candidates and not needs.get("only_pending"):
        ordered = sorted(candidates, key=lambda c: (_PRIORITY.get(c.relation, 9), -c.observed.timestamp()))
        for picked in ordered[:min(target_floor, len(ordered))]:
            eid = picked.event["id"]
            if any(c.event["id"] == eid for c in keep):
                continue
            brief, pitch = _fallback_brief(picked, owner, daily)
            plans[eid] = pitch
            held = [h for h in held if h["event_id"] != eid]
            keep.append(replace(picked, editorial_brief=brief))
    return replace(batch, contexts=keep, excluded=batch.excluded + held), plans
