"""Check the evidence actually shown to an owner, independently of model judgement."""

import re
from enum import Enum

from anzhu.feed.presentation import check_questions, with_calendar_math
from anzhu.feed.revisions import finding, heading_width
from anzhu.feed.validation import FIELDS, check_draft
from anzhu.property.events import PropertyRelation, pending_viewing


def evidence_use(draft, ctx):
    """Map one source to every assertion relying on it, without giving any field extra evidence."""
    used = {}

    def note(key, refs):
        for ref in refs:
            fields = used.setdefault(ref, [])
            if key not in fields:
                fields.append(key)

    for key in FIELDS:
        note(key, draft[key]["facts"])
    for index, q in enumerate(draft.get("questions", []), 1):
        note(f"q{index}", q["answer"]["facts"])
    if draft.get("comparison") and ctx.comparison:
        note("visual", [ctx.comparison[k]["id"] for k in ("before", "after")])
    spec = draft.get("graphic") or {}
    note("visual", spec.get("caption_facts", []))
    note("visual", [r["fact"] for r in spec.get("items", []) + draft.get("status_items", [])])
    return used


def visible_evidence(used, ctx):
    """Internal rationale and unopened answers cannot establish relevance on the card."""
    visible = {
        ref
        for ref, fields in used.items()
        if {"title", "lead", "analysis", "visual"}.intersection(fields)
    }
    return visible | {base for ref in visible for base in ctx.facts.get(ref, {}).get("basis", [])}


_ASK_SELLER = re.compile(
    r"(?:^|[，。；！？]|建议你|我该|我要|我先|前|怎么|如何|你)(?:可以|需要)?(?:先|再)?(?:帮您|帮你)?"
    r"(?:(?:问问?|告诉|回应|回复)业主|找业主确认|[跟向和]业主(?:确认|核实|商量))"
)


def decision_issues(draft, ctx):
    """Check advice addressed to the seller and answers that repeat a visible passage."""
    if ctx.relation is PropertyRelation.HOME:
        fields = {"analysis": [draft["analysis"]["text"]]}
        for i, q in enumerate(draft["questions"], 1):
            fields[f"q{i}"] = [q.get("label", ""), q["question"], q["answer"]["text"]]
        for field, parts in fields.items():
            if any(_ASK_SELLER.search(re.sub(r"“[^”]*”|「[^」]*」", "", text)) for text in parts):
                yield finding(field, "decision", "读者就是卖家，分清他要做的选择和需要向谁核实的条件。")

    def prose(text):
        return re.sub(r"\s", "", text).rstrip("。！？")

    def sentences(text):
        return {prose(s) for s in re.split(r"[。！？]", text) if prose(s)}

    def phrases(text):
        words = re.sub(r"\W", "", text)
        return set(zip(words, words[1:], words[2:]))

    seen = set()
    wording = set()
    for key in ("lead", "analysis"):
        lines = sentences(draft[key]["text"])
        if key == "analysis" and any(len(line) >= 16 and line in other for line in seen for other in lines):
            yield finding("analysis", "repeat", "解读重复了摘要中的整句，保留取舍与限制，删去重复的数据。")
        seen.update(lines)
        wording.update(phrases(draft[key]["text"]))
    for i, question in enumerate(draft["questions"], 1):
        answer = question["answer"]["text"]
        parts = sentences(answer)
        chunks = phrases(answer)
        # Long answers can rearrange whole clauses and still give little new information.
        copied = len(chunks) >= 42 and len(chunks & wording) * 3 >= len(chunks) * 2
        if copied or (len(prose(answer)) >= 12 and parts and parts <= seen):
            if i == 1:
                yield finding("q1", "decision", "首答照搬卡面，补充一个会改变做法的条件或可直接发送的话。")
            else:
                yield finding("questions", "decision", "第二答重复已有内容，没有独立问题时只保留首问并填 single_reason。")
        seen.update(parts)
        wording.update(chunks)


def inspect_draft(draft, ctx, *, locked=False):
    ctx = with_calendar_math(ctx)
    issues = []
    check_draft(draft, ctx, publishing=True, findings=issues)
    for row in draft.get("status_items") or []:
        fact = ctx.facts.get(row.get("fact"), {})
        if fact.get("unit") in ("组", "人", "人次", "组次", "次", "套", "户") and isinstance(
            fact.get("value"), (int, float)
        ):
            issues.append(finding("visual", "status", "组数、人数等统计量不能用办理进度表示。正文已说清时用 null。"))
            break
    issues.extend(finding("questions", "decision", msg) for msg in check_questions(draft))
    issues.extend(decision_issues(draft, ctx))
    if not locked and heading_width(draft["title"]["text"]) > 19.5:
        issues.append(
            finding("title", "readability", "标题超过一行，保留主体和变化，把范围数字放到摘要。")
        )
    used = evidence_use(draft, ctx)
    if ctx.editorial_brief:
        required = ctx.editorial_brief.required_evidence(ctx.changed_facts)
        visible = visible_evidence(used, ctx)
        missing = set(pending_viewing(ctx)) - visible
        if missing:
            issues.append(
                finding(
                    "lead", "evidence",
                    "卡面须交代已约、同一时段的新请求和待答复状态，补引" + "、".join(sorted(missing)),
                )
            )
        change = ctx.facts["comparison-change"] if ctx.comparison else {}
        if ctx.editorial_brief.affected_visits and draft["questions"] and change.get("unit") == "分钟":
            travel_refs = {"comparison-change", *change["basis"]}
            if travel_refs.intersection(draft["questions"][0]["answer"]["facts"]):
                issues.append(
                    finding(
                        "q1", "scope", "改约消息只确认原时间和新集合点。全程用时不能用于推算到集合点的时间。"
                    )
                )
        if (
            ctx.editorial_brief.affected_visits
            and not {"event-effective-from", "event-effective-until"} <= visible
        ):
            issues.append(
                finding("lead", "scope", "说明影响带看的计划时段，引用起止两项，到期需核实通行情况。")
            )
        if required.isdisjoint(visible):
            refs = "、".join(sorted(required))
            issues.append(
                finding(
                    "lead",
                    "evidence",
                    f"摘要须说清并引用选题依据中的至少一项（{refs}），不能只写在内部理由或追问里。",
                )
            )
    return issues, used


class ReviewDecision(Enum):
    APPROVE = "通过"
    DEFER = "暂缓"
    REVISE = "定向返修"
    REJECT = "退稿"


def decide_review(ctx, issues, defer_reason, *, locked, final):
    """A deferral is never a shortcut around a broken draft or a required viewing reminder."""
    if defer_reason:
        brief = ctx.editorial_brief
        if issues or locked or not brief or brief.affected_visits or pending_viewing(ctx):
            raise ValueError(f"{ctx.event['id']} 暂缓不能代替问题修订、锁稿复核或带看提醒")
        return ReviewDecision.DEFER
    if not issues:
        return ReviewDecision.APPROVE
    if final or (locked and any(row["field"] in FIELDS for row in issues)):
        return ReviewDecision.REJECT
    return ReviewDecision.REVISE
