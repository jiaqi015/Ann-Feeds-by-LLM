"""Project approved drafts to F1 posts, including visual and evidence representations."""

from __future__ import annotations

import re
from html import escape

from anzhu.shared.schema import (
    EVIDENCE_REVIEW,
    LEGACY_CODEX_REVIEW,
    SCHEMA_VERSION,
    passed_evidence_review,
    validate_post,
)
from anzhu.feed.assessment import evidence_use
from anzhu.feed.charts import bars, progress, steps, timeline, vs
from anzhu.feed.context import EventBatch, EventContext, stable_post_id
from anzhu.feed.presentation import SPECIAL, details, with_calendar_math
from anzhu.feed.validation import check_draft, check_graphic


def graphic_chart(spec: dict, facts: dict) -> dict:
    title = escape(spec["caption"])
    rows = [(escape(item["label"]), facts[item["fact"]]) for item in spec["items"]]
    if spec["type"] in SPECIAL:
        extra = details(spec["type"], [fact for _, fact in rows])
        return {
            "type": spec["type"],
            "caption": title,
            **extra,
            "items": [{"label": label, "display": escape(fact["display"])} for label, fact in rows],
        }
    if spec["type"] == "bars":
        return bars(title, [(label, fact["value"], escape(fact["display"])) for label, fact in rows])
    render = timeline if spec["type"] == "timeline" else steps
    return render(title, [(label, escape(fact["display"])) for label, fact in rows])


def screen_visual(draft, context):
    """Show the question editor and reviewer what the reader actually sees, including computed labels."""
    if check_graphic(draft, context.facts):
        return None
    if draft.get("graphic"):
        return graphic_chart(draft["graphic"], context.facts)
    if draft.get("comparison") and context.comparison:
        pair = context.comparison
        return {
            "caption": pair["caption"],
            "values": [[pair[k + "_label"], pair[k]["display"]] for k in ("before", "after")],
        }
    return draft.get("status_items") or None


def formatted_field(draft: dict, name: str) -> str:
    text = draft[name]["text"].strip()
    focus = draft.get("lead_focus") if name == "lead" else None
    if focus and text.count(focus) == 1:
        before, after = text.split(focus)
        return escape(before) + "<b>" + escape(focus) + "</b>" + escape(after)
    return escape(text)


def assemble(batch: EventBatch, context: EventContext, draft: dict) -> dict:
    context = with_calendar_math(context)
    event = context.event
    eid = event["id"]
    post_id = stable_post_id(batch.mode, batch.identifier, eid)

    def content(name: str) -> str:
        return formatted_field(draft, name)

    actions = [
        {
            "label": escape(row.get("label", row["question"]).strip()),
            "qid": f"post:{post_id}:{intent}",
            **({"ask": row["question"].strip()} if "label" in row else {}),
        }
        for row, intent in zip(draft["questions"], ("detail", "compare"))
    ]
    days = (batch.as_of.date() - context.observed.astimezone(batch.as_of.tzinfo).date()).days
    group = "today" if days == 0 else "yesterday" if days == 1 else "week" if days < 7 else "earlier"
    chart = None
    if draft["comparison"]:
        data = context.comparison

        def side(key: str) -> tuple[str, str, str]:
            fact = data[key]
            day = re.match(r"(\d{4}-\d{2}-\d{2})T", fact["label"])
            return escape(data[key + "_label"]), escape(fact["display"]), day[1] if day else ""

        chart = vs(escape(data["caption"]), side("before"), side("after"))

    rows = draft.get("status_items", [])
    if rows:
        chart = progress(
            "已确认和待确认的事项",
            [(escape(row["label"]), row["done"], escape(row["value"])) for row in rows],
        )
    if draft.get("graphic"):
        chart = graphic_chart(draft["graphic"], context.facts)
    citations = set(evidence_use(draft, context))
    for fid in tuple(citations):
        citations.update(context.facts[fid].get("basis", []))
    evidence = {}
    for fid in sorted(citations):
        fact = context.facts[fid]
        cid = f"F:{post_id}-{fid}"
        evidence[cid] = {
            "id": cid,
            "type": "fact",
            "key": cid[2:],
            "label": fact["label"],
            "value": fact["display"],
            "source": fact["source"],
            "as_of": fact["observed_at"],
            "confidence": "虚构演练" if batch.mode == "simulated" else "来源已登记",
        }

    def refs(claim: dict) -> list[str]:
        return [f"F:{post_id}-{fid}" for fid in claim["facts"]]

    kind = event["label"] if batch.mode == "verified" else "虚构演练 · " + event["label"]
    post = {
        "schema_version": SCHEMA_VERSION,
        "id": post_id,
        "group": group,
        "time": context.observed.astimezone(batch.as_of.tzinfo).strftime("%H:%M"),
        "kind": escape(kind),
        "channel": event["channel"],
        "tier": "hero" if chart else "brief",
        "tone": "good" if event.get("positive") else "neutral",
        "topic": event["scope"],
        "observe": bool(event.get("observe")),
        "title": content("title"),
        "lead": content("lead"),
        "analysis": content("analysis"),
        "chart": chart,
        "why": content("why"),
        "q": actions,
        "actions": actions,
        "evidence": evidence,
        "chat": {
            "name": escape(context.subject["label"]),
            "lead": escape(draft["lead"]["text"].strip()),
            "points": [escape(row["answer"]["text"].strip()) for row in draft["questions"]],
            "next": content("analysis"),
            "lead_cites": refs(draft["lead"]),
            "followups": [
                {
                    "question": row["question"].strip(),
                    "answer": row["answer"]["text"],
                    "cites": refs(row["answer"]),
                    **({"label": row["label"].strip()} if "label" in row else {}),
                }
                for row in draft["questions"]
            ],
        },
        "meta": {
            "format_version": "decision-feed-v1",
            "event_id": eid,
            "subject_id": context.subject["id"],
            "revision": event.get("revision", 1),
            "source_mode": batch.mode,
            "event_time": context.observed.isoformat(),
            "facts": [cid[2:] for cid in evidence],
            "check": "pass",
            "prov": EVIDENCE_REVIEW,
        },
    }
    errors = validate_post(post)
    if errors:
        raise ValueError(f"{eid} 的 F1 卡片校验失败：{errors}")
    return post


def restore_reviewed_card(batch, ctx, draft, archived):
    """Rebuild the reviewed wire representation for both preview and delivery readback."""
    if (
        not ctx
        or not draft
        or not passed_evidence_review(archived)
        or check_draft(draft, ctx, publishing=True)
    ):
        raise ValueError("归档证据或成稿未通过复核")
    restored = assemble(batch, ctx, draft)
    legacy = archived["meta"]["prov"] == LEGACY_CODEX_REVIEW
    if legacy:
        restored["meta"]["prov"] = LEGACY_CODEX_REVIEW
    if archived.get("illustration"):
        if restored.get("chart") and not legacy:
            raise ValueError("教学图不能替换已审事实图表")
        restored["chart"] = None
        restored["illustration"] = archived["illustration"]
    if restored != archived:
        raise ValueError(f"{ctx.event['id']} 成稿与审核记录不符")
    return restored
