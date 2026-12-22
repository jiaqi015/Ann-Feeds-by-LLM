"""Evidence and field invariants, shared by generation, replay and release checks."""

from __future__ import annotations

import re
from decimal import Decimal

from anzhu.feed.context import EventContext
from anzhu.feed.presentation import SPECIAL, details, with_calendar_math
from anzhu.feed.revisions import finding

FIELDS = {"title": (8, 46), "lead": (1, 105), "analysis": (1, 150), "why": (1, 65)}
NUMBERS = re.compile(r"\d+(?:\.\d+)?")
STRICT_QUANTITY = re.compile(
    r"(?<![.\d])(\d+(?:\.\d+)?)\s*(万平方米|平方米|平米|㎡|厘米|毫米|千米|公里|米|万元|万|元|%|组)"
)
PENDING_MARKERS = ("尚未确认", "还没确认", "未确认", "未回复", "没回话", "暂未回复", "待确认", "预计")
CONFIRMED_MARKERS = ("买家已确认", "已确认到场", "已恢复通行", "已提前恢复", "已完工", "已签约")
OVERCLAIM_RE = re.compile(
    r"(?:买家已确认|已确认到场|必定到场|一定会到|肯定会到|已恢复通行|已经恢复通行|已恢复正常通行|已敲定签约)"
)
NEGATION_PREFIX = re.compile(r"(?:不|未|没|别|勿|非|莫|并非|未必|难说|不能|不代表|不等于|不算)[^，。！？；]{0,6}$")


def _canonical_quantity(raw_num: str, raw_unit: str) -> tuple[Decimal, str]:
    val = Decimal(raw_num)
    if raw_unit in ("万平方米",):
        return (val * Decimal(10000)).normalize(), "area_sqm"
    if raw_unit in ("平方米", "平米", "㎡"):
        return val.normalize(), "area_sqm"
    if raw_unit == "厘米":
        return (val / Decimal(100)).normalize(), "length_m"
    if raw_unit == "毫米":
        return (val / Decimal(1000)).normalize(), "length_m"
    if raw_unit in ("千米", "公里"):
        return (val * Decimal(1000)).normalize(), "length_m"
    if raw_unit == "米":
        return val.normalize(), "length_m"
    if raw_unit in ("万元", "万"):
        return val.normalize(), "money_wan"
    if raw_unit == "元":
        return (val / Decimal(10000)).normalize(), "money_wan"
    if raw_unit == "%":
        return val.normalize(), "percent"
    return val.normalize(), "group"


def _extract_strict_quantities(text: str) -> dict[tuple[Decimal, str], str]:
    found: dict[tuple[Decimal, str], str] = {}
    for num, unit in STRICT_QUANTITY.findall(text or ""):
        found.setdefault(_canonical_quantity(num, unit), f"{num}{unit}")
    return found


def _fact_quantities(fact: dict) -> set[tuple[Decimal, str]]:
    chunks = [f"{fact.get('label', '')} {fact.get('display', '')}"]
    val, unit = fact.get("value"), fact.get("unit", "")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if unit:
            chunks.append(f"{val}{unit}")
        for hint in ("万平方米", "平方米", "平米", "㎡", "厘米", "毫米", "千米", "公里", "米", "万元", "万", "元", "%", "组"):
            if hint in str(fact.get("label", "")):
                chunks.append(f"{val}{hint}")
                break
    allowed: set[tuple[Decimal, str]] = set()
    for chunk in chunks:
        allowed.update(_extract_strict_quantities(chunk).keys())
    return allowed


def _modality_issue(text: str, cited_facts: list[dict]) -> str | None:
    joined = " ".join(f"{f.get('label', '')} {f.get('display', '')}" for f in cited_facts)
    if not any(m in joined for m in PENDING_MARKERS) or any(m in joined for m in CONFIRMED_MARKERS):
        return None
    for match in OVERCLAIM_RE.finditer(text):
        prefix = text[max(0, match.start() - 10) : match.start()]
        if not NEGATION_PREFIX.search(prefix):
            return "证据仍处待确认或预计状态，不能写成已确认结果"
    return None


def numbers(text: str) -> set[Decimal]:
    return {Decimal(part) for part in NUMBERS.findall(text)}


def plain(text: str, minimum: int, maximum: int) -> str | None:
    if not isinstance(text, str) or not minimum <= len(text.strip()) <= maximum:
        return f"正文长度须为 {minimum}–{maximum} 字"
    if re.search(r"[<>\r\n]|https?://", text):
        return "只允许单段纯文本"
    return None


def check_claim(claim: dict, facts: dict, bounds: tuple[int, int]) -> str | None:
    text = claim["text"]
    issue = plain(text, *bounds)
    if issue:
        return issue
    refs = claim["facts"]
    if not refs or set(refs) - facts.keys():
        return "引文缺失或不在这条事件的证据包内"
    allowed = set()
    allowed_quantities: set[tuple[Decimal, str]] = set()
    cited = [facts[ref] for ref in refs]
    for fact in cited:
        allowed.update(numbers(fact["label"] + " " + fact["display"]))
        allowed_quantities.update(_fact_quantities(fact))
    claimed_quantities = _extract_strict_quantities(text)
    converted_ok = {
        Decimal(re.match(r"\d+(?:\.\d+)?", raw)[0])
        for key, raw in claimed_quantities.items()
        if key in allowed_quantities
    }
    extras = numbers(text) - allowed - converted_ok
    if extras:
        return "该段引用中找不到这些数字：" + "、".join(str(v) for v in sorted(extras))
    if allowed_quantities:
        mismatched = [
            raw for key, raw in claimed_quantities.items()
            if key not in allowed_quantities and any(num == key[0] for num, _ in allowed_quantities)
        ]
        if mismatched:
            return "该段引用中的数字单位与证据不符：" + "、".join(mismatched)
    else:
        # Cited facts carry no dimensional unit (e.g. only dates/times), yet prose attached money/area/group units.
        unbacked = [
            raw for (_, dim), raw in claimed_quantities.items()
            if dim in ("money_wan", "area_sqm", "percent")
        ]
        if unbacked:
            return "该段引用中的数字单位与证据不符：" + "、".join(unbacked)
    return _modality_issue(text, cited)


def check_graphic(draft: dict, facts: dict) -> str | None:
    spec = draft.get("graphic")
    if spec is None:
        return None
    if draft.get("comparison") or draft.get("status_items"):
        return "一张卡只用一种图"
    if not isinstance(spec, dict) or spec.get("type") not in ("bars", "steps", "timeline", *SPECIAL):
        return "未知图形"
    rows = spec.get("items")
    if not isinstance(rows, list) or not (1 if spec["type"] == "quote" else 2) <= len(rows) <= 4:
        return "图形需要 2–4 项"
    refs, labels, units = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict) or plain(row.get("label"), 1, 12):
            return "无效图签"
        label, ref = row["label"].strip(), row.get("fact")
        if not isinstance(ref, str) or ref not in facts or ref in refs or label in labels:
            return "图形需要独立的图签和本卡事实"
        fact = facts[ref]
        if check_claim({"text": label, "facts": [ref]}, facts, (1, 12)):
            return "图签含有证据外的数字"
        if spec["type"] in ("bars", "steps"):
            if type(fact["value"]) not in (int, float) or fact["value"] < 0:
                return "数值图只接受非负数字"
            units.add(fact.get("unit", ""))
        if plain(fact["display"], 1, 80 if spec["type"] in SPECIAL else 24):
            return "图中文字过长或包含标记"
        refs.add(ref)
        labels.add(label)
    if spec["type"] in SPECIAL:
        try:
            details(spec["type"], [facts[row["fact"]] for row in rows])
        except ValueError as exc:
            return str(exc)
    if len(units) > 1:
        return "图形各项的单位不一致"
    caption_refs = spec.get("caption_facts", [])
    if not isinstance(caption_refs, list) or not all(
        isinstance(k, str) and k in facts for k in caption_refs
    ):
        return "图题引用缺失或越界"
    return check_claim({"text": spec.get("caption"), "facts": list(refs) + caption_refs}, facts, (1, 25))


def body_limit(draft, context):
    # Room for a condition and its consequence when the prose carries the whole comparison.
    if draft.get("comparison") or draft.get("graphic") or draft.get("status_items"):
        return 140
    refs = set(draft["lead"]["facts"] + draft["analysis"]["facts"])
    originals = {
        ref
        for ref in refs
        if ref in context.facts
        and not context.facts[ref].get("basis")
        and context.facts[ref].get("source_id") != "event"
    }
    return 160 if len(originals) >= 4 else 140


def check_draft(draft: dict, context: EventContext, *, publishing: bool = False, findings=None) -> list[str]:
    context = with_calendar_math(context)
    graphic_issue = check_graphic(draft, context.facts)
    errors = []

    def add(field, code, msg):
        errors.append(msg)
        if findings is not None:
            findings.append(finding(field, code, msg))

    if graphic_issue:
        add("visual", "visual", graphic_issue)
    for name, bounds in FIELDS.items():
        issue = check_claim(draft[name], context.facts, bounds)
        if issue:
            add(name, "evidence", f"{name} {issue}")
    title, lead, analysis = (draft[k]["text"].strip() for k in ("title", "lead", "analysis"))
    if publishing:
        limit = body_limit(draft, context)
        for label, size, maximum in (
            ("标题", len(title), 32),
            ("摘要", len(lead), 100),
            ("摘要与解读合计", len(lead) + len(analysis), limit),
        ):
            if size > maximum:
                add(
                    {"标题": "title", "摘要": "lead"}.get(label, "analysis"),
                    "readability",
                    f"{label}最多{maximum}字，当前{size}字。只精简超出部分，保留关键取舍和状态。",
                )
    if any(
        a.strip("。！？") in b
        for a, b in ((title, lead), (title, analysis), (analysis, lead), (lead, analysis))
        if len(a) >= 6
    ):
        add(
            "lead" if title.strip("。！？") in lead else "analysis",
            "repeat",
            "标题、摘要和解读要各有增量",
        )
    if context.owner and title in context.owner["recent_titles"]:
        add("title", "repeat", "和近期标题重复，需要新的切口")
    if not graphic_issue:
        refs = []
        if draft["comparison"] and context.comparison:
            refs = [context.comparison[k]["id"] for k in ("before", "after")]
        elif draft.get("graphic"):
            refs = [r["fact"] for r in draft["graphic"]["items"] if r.get("fact") in context.facts]
        if refs:
            values = [context.facts[k]["value"] for k in refs]
            prose = " ".join((title, lead, analysis))
            if all(
                (Decimal(str(v)) in numbers(prose) if isinstance(v, (float, int)) else v in prose)
                for v in values
            ):
                add("visual", "visual", "正文已复述整张图，留图写含义或撤下图")
    focus = draft.get("lead_focus", "")
    if focus and (plain(focus, 1, 18) or draft["lead"]["text"].count(focus) != 1):
        add("lead", "readability", "摘要强调须为唯一的短原文")
    rows = draft.get("status_items", [])
    if rows:
        if draft["comparison"] or not 2 <= len(rows) <= 4 or len({r["fact"] for r in rows}) != len(rows):
            add("visual", "visual", "状态图需要两到四项独立事实，与数值图择一")
        for row in rows:
            text = row["label"] + " " + row["value"]
            if (
                plain(row["label"], 1, 18)
                or plain(row["value"], 1, 24)
                or type(row["done"]) is not bool
                or check_claim({"text": text, "facts": [row["fact"]]}, context.facts, (1, 43))
            ):
                add("visual", "visual", "状态行的标签、说明或来源无效")
    questions = draft["questions"]
    if not 1 <= len(questions) <= 2 or len({q["question"].strip() for q in questions}) != len(questions):
        add("questions", "promise", "要有 1–2 条不同的追问")
    if len(questions) == 1 and "single_reason" in draft and not draft["single_reason"].strip():
        add("questions", "promise", "单入口需要说明舍弃的另一个备选及理由")
    labels = [q.get("label", q["question"]).strip() for q in questions]
    if len(set(labels)) != len(labels):
        add("questions", "promise", "同一张卡的按钮文案重复")
    if (
        len(questions) == 2
        and questions[0]["answer"]["text"].strip() == questions[1]["answer"]["text"].strip()
    ):
        add("questions", "promise", "两次追问不能给出相同答复")
    for index, q in enumerate(questions, 1):
        target = f"q{index}" if len(questions) <= 2 else "questions"
        if "label" in q:
            label = q["label"].strip()
            if plain(label, 3, 12) or re.search(r"[。？！?!，,；;：:]$", label):
                add(target, "readability", "label 须为 3–12 字短语，末尾不加标点")
        issue = plain(q["question"], 3, 64 if "label" in q else 24)
        if issue:
            add(target, "readability", f"question {issue}")
        reply = q["answer"]
        unsupported = numbers(q["question"] + " " + q.get("label", "")) - numbers(
            " ".join(
                context.facts[ref]["label"] + " " + context.facts[ref]["display"]
                for ref in reply["facts"]
                if ref in context.facts
            )
        )
        if unsupported:
            add(target, "evidence", "追问含有对应回答证据之外的数字")
        issue = check_claim(reply, context.facts, (1, 145))
        if issue:
            add(target, "evidence", f"answer {issue}")
    if draft["comparison"] and not context.comparison:
        add("visual", "visual", "缺少同口径数据，不能生成对照图")
    return errors
