"""Pure revision policy. No model, persistence or rendering dependencies."""

import re
from copy import deepcopy
from unicodedata import east_asian_width


def visual_fields(choice):
    if isinstance(choice, dict) and "status_items" in choice:
        return {"comparison": False, "status_items": choice["status_items"], "graphic": None}
    return {
        "comparison": choice == "comparison",
        "status_items": [],
        "graphic": choice if isinstance(choice, dict) else None,
    }


def heading_width(text):
    # A conservative budget for the PC preview's 366px line at 18px, including mixed digits.
    return sum(1 if east_asian_width(c) in "WFA" else 0.35 if c.isspace() else 0.65 for c in text.strip())


def finding(field, code, problem):
    return dict(field=field, code=code, problem=problem)


def fields_for(issues, draft):
    targets = {item["field"] for item in issues}
    if "questions" in targets or any(f"q{i}" in targets and len(draft["questions"]) < i for i in (1, 2)):
        targets -= {"q1", "q2"}
        targets.add("questions")
    return sorted(targets)


def revision_budget(draft, fields, limit):
    """Reserve space for immutable copy and give an overlong field a shorter writing target."""
    budget = {}
    if "analysis" in fields or "lead" in fields:
        locked = sum(len(draft[k]["text"].strip()) for k in ("lead", "analysis") if k not in fields)
        budget["正文剩余字数"] = max(0, limit - locked)
        body = [k for k in ("lead", "analysis") if k in fields]
        if len(body) == 1:
            key = body[0]
            size = len(draft[key]["text"].strip())
            cap = min(100 if key == "lead" else 150, max(0, limit - locked))
            if size > cap:
                target = min(45 if key == "lead" else 55, max(1, cap * 3 // 4))
                budget["精简要求"] = (
                    f"{key} 现在 {size} 字，上限 {cap} 字，至少删 {size - cap} 字。"
                    f"重写成约 {target} 字的一句话。只留关键条件和取舍。"
                    "不要保留问答里的整句对话，也不要重复锁定段落。不得原样提交。"
                )
    return budget


def patch(draft, changes):
    result = deepcopy(draft)
    for field, value in changes.items():
        if field == "visual":
            result.update(visual_fields(value))
        elif field == "questions":
            result.update(value)
        elif field in ("q1", "q2"):
            result["questions"][int(field[1]) - 1] = value
        else:
            result[field] = value
    if (
        "lead" in changes
        and result.get("lead_focus")
        and (len(result["lead_focus"]) > 18 or result["lead"]["text"].count(result["lead_focus"]) != 1)
    ):
        result["lead_focus"] = ""
    return result


def clean_inline_references(draft, ctx, *, locked):
    """Keep structured citations. Remove only parenthesized IDs cited by this generated field."""
    claims = [q["answer"] for q in draft["questions"]]
    if not locked:
        claims.extend(draft[k] for k in ("title", "lead", "analysis"))
    for claim in claims:
        ids = set(claim["facts"]) & ctx.facts.keys()

        def clean(match):
            refs = re.split(r"\s*[、，,]\s*", match[1].strip())
            if not all(ref in ids and re.fullmatch(r"[a-z]+[0-9]+", ref) for ref in refs):
                return match[0]
            if any(match[0] in ctx.facts[ref]["display"] for ref in refs):
                return match[0]
            return ""

        claim["text"] = re.sub(r"[（(]([^（）()]+)[）)]", clean, claim["text"])


def bind_window(draft, ctx):
    """Bind both endpoints only for explicit, matching same-day clock ranges in generated copy."""
    start, end = ctx.starts, ctx.ends
    if not start or not end or start.date() != end.date() or start.utcoffset() != end.utcoffset():
        return draft
    if start.second or end.second or start.microsecond or end.microsecond:
        return draft
    refs = ("event-effective-from", "event-effective-until")
    if not all(k in ctx.facts for k in refs):
        return draft

    def clock(at):
        unit = f"[:：]{at.minute:02d}"
        if not at.minute:
            unit = "(?:" + unit + "|点|时)"
        return rf"(?<![0-9])0?{at.hour}{unit}(?![0-9分])"

    span = re.compile(clock(start) + r"\s*(?:至|到|[-–—~～])\s*" + clock(end))
    result = deepcopy(draft)
    claims = [result[k] for k in ("title", "lead", "analysis", "why")]
    claims.extend(q["answer"] for q in result["questions"])
    for claim in claims:
        if set(refs).intersection(claim["facts"]) and span.search(claim["text"]):
            claim["facts"].extend(k for k in refs if k not in claim["facts"])
    return result
