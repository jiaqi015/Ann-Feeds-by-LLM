"""Select a question for one owner. Layout and delivery are later decisions."""

from __future__ import annotations

import re
from dataclasses import replace

from anzhu.feed.context import EventBatch, EventContext
from anzhu.feed.contracts import TextModel, keyed_cards
from anzhu.feed.editorial import EditorialBrief, Exclusion
from anzhu.feed.presentation import preference
from anzhu.feed.prompts import selection_stage
from anzhu.feed.prompts.selection import CASES

VERSION = "owner-editor-3"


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
    if owner.get("continuation"):
        packet["continuation"] = owner["continuation"]
    if choice := preference(taste, packet["channel"]):
        packet["channel_preference"] = choice
    if packet["topic"] in taste.get("recent_topics", []):
        packet["recent_topic"] = True
    return {**packet, "case_methods": case_for(ctx), "appointment_conflict": conflict}


def select_topics(batch: EventBatch, model: TextModel) -> tuple[EventBatch, dict]:
    if len(batch.owners) != 1:
        raise ValueError("个性化选题需要单独的业主上下文")
    owner = batch.owners[0]
    keep, held, plans = [], [], {}
    if not batch.contexts:
        return batch, plans
    lens = batch.contexts[0].owner or {}
    keys = ("work", "pending", "remember", "focus", "recent_titles")
    needs = {k: lens[k] for k in keys if lens.get(k)}
    for start in range(0, len(batch.contexts), 6):
        group = {c.event["id"]: c for c in batch.contexts[start : start + 6]}
        visits = {eid: len(c.affected_visits(owner)) for eid, c in group.items()}
        packets = [topic_context(ctx, bool(visits[eid])) for eid, ctx in group.items()]
        prior = [p["angle"] for p in plans.values() if p["selected"]][-8:]
        payload = {"version": VERSION, "owner": needs, "already_selected": prior, "events": packets}
        stage = selection_stage(any("continuation" in event for event in packets))
        for attempt in range(2):
            try:
                rows = keyed_cards(stage.run(model, payload), group)
                briefs = {
                    eid: EditorialBrief.from_selection(rows[eid], ctx.facts, ctx.changed_facts, visits[eid])
                    for eid, ctx in group.items()
                }
                break
            except (ValueError, TypeError, KeyError) as exc:
                if attempt:
                    raise
                payload["correction"] = str(exc)
        for eid, ctx in group.items():
            pitch = dict(rows[eid])
            plans[eid] = pitch
            if briefs[eid] is None:
                held.append(Exclusion.NOT_SELECTED.record(eid, pitch["reason"]))
                continue
            keep.append(replace(ctx, editorial_brief=briefs[eid]))
    return replace(batch, contexts=keep, excluded=batch.excluded + held), plans
