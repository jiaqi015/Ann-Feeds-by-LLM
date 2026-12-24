"""Write, ask, independently review and revise only flagged fields."""

from __future__ import annotations

import sys
from collections import deque

from anzhu.feed.assessment import ReviewDecision, decide_review, evidence_use, inspect_draft, visible_evidence
from anzhu.feed.cards import assemble, screen_visual
from anzhu.feed.checkpoints import save_history
from anzhu.feed.context import EventBatch, EventContext
from anzhu.feed.contracts import TextModel, keyed_cards, matches
from anzhu.feed.editorial import Exclusion
from anzhu.feed.presentation import (
    decision_context,
    with_calendar_math,
    writing_context,
)
from anzhu.feed.prompts import (
    EDIT_CHECK,
    FOLLOWUPS,
    WRITE,
    audit_stage,
    for_appointments,
    repair,
)
from anzhu.feed.revisions import (
    bind_window, clean_inline_references, fields_for, patch, revision_budget, visual_fields,
)
from anzhu.feed.validation import body_limit
from anzhu.property.events import PropertyRelation


def revise(model, stage, packets, drafts, issues, history, *, contexts=()):
    tasks = {}
    by_id = {c.event["id"]: c for c in contexts}
    for eid, blockers in issues.items():
        fields = fields_for(blockers, drafts[eid])
        tasks[eid] = {
            "context": packets[eid],
            "draft": drafts[eid],
            "repair_only": fields,
            "issues": blockers,
            "previous": [r["issues"] for r in history[eid][:-1]],
        }
        limit = body_limit(drafts[eid], by_id[eid]) if eid in by_id else 140
        tasks[eid].update(revision_budget(drafts[eid], fields, limit))
    request = repair(stage, {eid: task["repair_only"] for eid, task in tasks.items()})
    changes = for_appointments(request, by_id.values()).run(model, {"tasks": tasks})
    if not matches(changes, request.output):
        raise ValueError("返修字段缺失或超出审稿范围")
    return {eid: patch(drafts[eid], edits) for eid, edits in changes.items()}


def edit_followups(contexts: dict[str, EventContext], articles: dict, model) -> dict:
    items = []
    for eid, context in contexts.items():
        article = articles[eid]
        visible = visible_evidence(evidence_use(article, context), context)
        used = visible.union((context.owner or {}).get("previously_shown", []))
        items.append(
            {
                "context": decision_context(context),
                "unused_facts": [key for key in context.facts if key not in used],
                "card": {k: article[k]["text"] for k in ("title", "lead", "analysis")},
                "screen_visual": screen_visual(article, context),
            }
        )
    return keyed_cards(for_appointments(FOLLOWUPS, contexts.values()).run(model, {"items": items}), contexts)


def review_item(ctx: EventContext, draft: dict) -> dict:
    item = {
        "context": decision_context(ctx),
        "draft": draft,
        "screen_visual": screen_visual(draft, ctx),
    }
    if draft.get("comparison") and ctx.comparison:
        item["fixed_comparison"] = {
            "value_facts": [ctx.comparison[side]["id"] for side in ("before", "after")],
            "caption_source": "事件预设图题与标签，核实含义。若误导则换图或去图，不能补写图题引用字段。",
        }
    return item


def home_summary(draft):
    return {
        "lead": draft["lead"]["text"],
        "analysis": draft["analysis"]["text"],
        "answers": [q["answer"]["text"] for q in draft["questions"]],
    }


def review_batch(
    contexts: dict[str, EventContext], mode: str, model, articles: dict | None = None, *, history=None, reviewed=None
) -> tuple[dict, dict]:
    """One combined inspection per round. Accepted cards and non-targeted fields stay immutable."""
    if history is None:
        history = {}
    contexts = {eid: with_calendar_math(c) for eid, c in contexts.items()}
    packets = {eid: writing_context(c) for eid, c in contexts.items()}
    for eid in contexts:
        history[eid] = []
    if articles is None:
        drafts = keyed_cards(
            for_appointments(WRITE, contexts.values()).run(
                model, {"mode": mode, "events": list(packets.values())}
            ),
            contexts,
        )
        for row in drafts.values():
            row.update(visual_fields(row.pop("visual")))
    else:
        drafts = {eid: dict(articles[eid]) for eid in contexts}
    buttons = edit_followups(contexts, drafts, model)
    for eid, draft in drafts.items():
        draft.update(buttons[eid])
        clean_inline_references(draft, contexts[eid], locked=articles is not None)
        if articles is None:
            drafts[eid] = bind_window(draft, contexts[eid])
    accepted, excluded = {}, {}
    pending = list(contexts)
    seen = {eid: [] for eid in contexts}
    # Short review-only continuity across groups and retries. Never append these to citable facts.
    if reviewed is None:
        reviewed = deque(maxlen=8)
    audit = audit_stage(locked=articles is not None)
    for step in ("write", "rewrite", "repair"):
        items = []
        for eid in pending:
            ctx, draft = contexts[eid], drafts[eid]
            seen[eid].append(draft)
            local, used = inspect_draft(draft, ctx, locked=articles is not None)
            items.append(
                {
                    **review_item(ctx, draft),
                    "checks": local,
                    "evidence_use": used,
                    "previous": history[eid][-1]["issues"] if history[eid] else [],
                }
            )
        request = {"mode": mode, "items": items}
        if reviewed and any(
            contexts[k].relation in (PropertyRelation.HOME, PropertyRelation.COMMUNITY) for k in pending
        ):
            request["reviewed_home_cards"] = list(reviewed)
        rows = keyed_cards(
            for_appointments(audit, (contexts[k] for k in pending)).run(model, request),
            pending,
        )
        todo = {}
        for eid, item in zip(pending, items):
            issues = list(item["checks"])
            for issue in rows[eid]["issues"]:
                if issue not in issues:
                    issues.append(issue)
            fields = fields_for(issues, drafts[eid])
            deferred = rows[eid].get("defer_reason", "").strip()
            decision = decide_review(
                contexts[eid], issues, deferred, locked=articles is not None, final=step == "repair"
            )
            record = {
                "stage": step,
                "fields": fields,
                "issues": issues,
                "local_count": len(item["checks"]),
                "decision": decision.name,
            }
            history[eid].append(record)
            if decision is ReviewDecision.DEFER:
                record["defer_reason"] = deferred
                excluded[eid] = Exclusion.DEFERRED.record(eid, deferred)
            elif decision is ReviewDecision.APPROVE:
                accepted[eid] = drafts[eid]
                if contexts[eid].editorial_brief and contexts[eid].relation in (
                    PropertyRelation.HOME, PropertyRelation.COMMUNITY
                ):
                    reviewed.append(home_summary(drafts[eid]))
                record["evidence_use"] = item["evidence_use"]
            elif decision is ReviewDecision.REJECT:
                excluded[eid] = Exclusion.REJECTED.record(
                    eid, *(f"{r['field']} {r['problem']}" for r in issues)
                )
            else:
                todo[eid] = issues
        save_history(model, history)
        if not todo:
            break
        next_stage = "rewrite" if step == "write" else "repair"
        print(
            "待修订 " + repr({eid: fields_for(v, drafts[eid]) for eid, v in todo.items()}),
            file=sys.stderr,
            flush=True,
        )
        changed = revise(
            model, next_stage, packets, drafts, todo, history, contexts=(contexts[k] for k in todo)
        )
        pending = []
        for eid, row in changed.items():
            clean_inline_references(row, contexts[eid], locked=articles is not None)
            if articles is None:
                row = bind_window(row, contexts[eid])
            if row in seen[eid]:
                excluded[eid] = Exclusion.REJECTED.record(
                    eid, "返修未改变问题稿或退回已否决的版本", *(i["problem"] for i in todo[eid])
                )
                history[eid][-1]["stopped"] = "cycle"
            else:
                drafts[eid] = row
                pending.append(eid)
        if not pending:
            break
    save_history(model, history)
    return accepted, excluded


def review_edits(batch: EventBatch, model, edits: dict) -> tuple[dict, dict, dict]:
    """An edited edition must pass full review unchanged. Never silently replace an edit."""
    contexts = {c.event["id"]: with_calendar_math(c) for c in batch.contexts}
    drafts = keyed_cards(edits, contexts)
    errors = {
        eid: issues
        for eid, ctx in contexts.items()
        if (issues := inspect_draft(drafts[eid], ctx, locked=True)[0])
    }
    if errors:
        raise ValueError(f"编辑稿校验未通过：{errors}")
    for start in range(0, len(contexts), 5):
        ids = sorted(contexts)[start : start + 5]
        data = {
            "mode": batch.mode,
            "items": [review_item(contexts[eid], drafts[eid]) for eid in ids],
        }
        result = keyed_cards(EDIT_CHECK.run(model, data), ids)
        errors.update({eid: row["issues"] for eid, row in result.items() if row["issues"]})
    if errors:
        raise ValueError(f"编辑稿待修改：{errors}")
    posts = {eid: assemble(batch, ctx, drafts[eid]) for eid, ctx in contexts.items()}
    return posts, drafts, {}


def write_and_review(
    batch: EventBatch, model: TextModel, articles: dict | None = None, *, history=None, group_size: int = 8
) -> tuple[dict, dict, dict]:
    posts, drafts, excluded = {}, {}, {}
    recent = deque(maxlen=8)
    step = max(1, int(group_size))
    for offset in range(0, len(batch.contexts), step):
        contexts = {c.event["id"]: c for c in batch.contexts[offset : offset + step]}
        approved, withheld = review_batch(contexts, batch.mode, model, articles, history=history, reviewed=recent)
        drafts.update(approved)
        excluded.update(withheld)
        posts.update({eid: assemble(batch, contexts[eid], draft) for eid, draft in approved.items()})
    return posts, drafts, excluded
