"""Evidence-bound editorial choices. No markup, dates, quotes or metrics from model output."""

import re
from dataclasses import asdict, replace
from datetime import date
from hashlib import sha256
from itertools import combinations

from anzhu.recommendation.taste import FORMATS

LENSES = {
    "买家带看": (
        "从试看到报价，眼前的动作能说明买家走到了哪一步？",
        "把顾虑变成可验证的复看问题或跟进原话",
    ),
    "相似房动态": ("买家会把这两套放进同一份清单吗？", "区分挂牌、预约、到访和签约，给出可比条件及例外"),
    "卖房策略": ("一个条件变动会卡住哪一步，业主有何选择？", "找出先后约束或可以交换的条件"),
    "营销推广": ("买家在列表、详情或预约的哪一步缺了信息？", "选一处展示改动和能检验效果的反馈"),
    "小区生活": ("哪些看房人的选择会受影响，限制在哪里？", "给一次带看能说明的细节，不夸大成溢价"),
    "交易政策": ("适用范围和生效时点是否覆盖这次交易？", "点明仍需确认的条件，不承诺资格或金额"),
}
SPECIAL = ("week", "gap", "room", "quote")
SLOT = re.compile(r"((?:周[一二三四五六日]、)*周[一二三四五六日])各?([012]\d:[0-5]\d)至([012]\d:[0-5]\d)")


def schedule(text):
    parts = []
    for match in SLOT.finditer(text):
        days, start, end = match.groups()
        if not start < end < "24:00":
            raise ValueError("排班时段无效")
        parts.extend([day, start, end] for day in days.split("、"))
    if not parts or len(parts) > 4 or SLOT.sub("", text).strip("、， "):
        raise ValueError("排班需明确星期及时间段，例如周三19:00至20:00")
    return parts


def details(kind, facts):
    if kind == "quote":
        if len(facts) != 1 or not re.search("原话|原文|留言|引语|直引|提问", facts[0]["label"]):
            raise ValueError("只引用一条原话，不能将转述写为引语")
        return {}
    if len(facts) != 2:
        raise ValueError("需要恰好两项独立证据")
    if kind == "week":
        return {"sessions": [schedule(f["display"]) for f in facts]}
    if kind == "gap":
        try:
            dates = [date.fromisoformat(f["display"][:10]) for f in facts]
        except ValueError:
            raise ValueError("间隔图须有两个以 ISO 日期开头的事实") from None
        days = (dates[1] - dates[0]).days
        if days <= 0:
            raise ValueError("请按日期先后排列")
        return {"dates": [d.isoformat() for d in dates], "days": days}
    if kind == "room":
        if not all(
            f.get("unit") in ("厘米", "毫米", "米", "cm", "m", "mm")
            and re.search("床|桌|椅|柜|沙发|门|家具", f["label"])
            and type(f["value"]) in (int, float)
            and f["value"] > 0
            for f in facts
        ):
            raise ValueError("空间图只画已知的家具尺寸，不能推测户型")
        return {}
    raise ValueError("未知图形")


def with_calendar_math(ctx):
    """A derived day count has two source dates. Never infer agreed dates or a moving deadline."""
    dates = [
        f
        for f in ctx.facts.values()
        if not f.get("basis")
        and f.get("source_id") != "event"
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["display"])
    ]
    if not 2 <= len(dates) <= 4:
        return ctx
    facts = dict(ctx.facts)
    for a, b in combinations(sorted(dates, key=lambda f: f["display"]), 2):
        try:
            days = details("gap", [a, b])["days"]
        except ValueError:
            continue
        basis = [a["id"], b["id"]]
        key = "gap-" + sha256(("/".join(basis)).encode()).hexdigest()[:16]
        fact = {
            "id": key,
            "label": a["label"] + "与" + b["label"] + "的日期差",
            "value": days,
            "unit": "天",
            "display": f"{days} 天",
            "basis": basis,
            "source_id": "derived",
            "source": "按两日期相减，不代表实际搬家空档",
            "observed_at": ctx.observed.isoformat(),
            "mode": a["mode"],
            "subject": ctx.event["subject_id"],
        }
        if key in facts and facts[key] != fact:
            raise ValueError("日期差使用了保留的事实编号")
        facts[key] = fact
    return replace(ctx, facts=facts)


def preference(taste, dimension):
    """Declared choices override inferred taste. Ranking weights are never editorial evidence."""
    if dimension in taste.get("less", []):
        return "明确少看"
    if dimension in taste.get("more", []):
        return "明确多看"
    weight = taste.get("signals", {}).get(dimension, 0)
    if weight:
        return "可能喜欢" if weight > 0 else "可能不喜欢"
    return None


def decision_context(ctx, *, include_comparison=False):
    """Share the decision and sources, not selection scores, old headlines or unused layouts."""
    packet = ctx.packet()
    if not include_comparison:
        packet.pop("comparison_available")
        packet.pop("comparison")
    if ctx.editorial_brief:
        packet["editorial_brief"] = asdict(ctx.editorial_brief)
    if ctx.owner:
        owner = ctx.owner
        keys = ("work", "pending", "remember", "continuation", "previously_shown")
        packet["owner"] = {k: owner[k] for k in keys if owner.get(k)}
        if ctx.editorial_brief:
            index = packet["editorial_brief"].pop("pending_index")
            packet["owner"].pop("pending", None)
            if index:
                packet["owner"]["current_question"] = owner["pending"][index - 1]
        formats = {form: choice for form in FORMATS if (choice := preference(owner.get("taste", {}), form))}
        if formats:
            packet["owner"]["formats"] = formats
    return packet


def numeric_series(facts):
    groups = {}
    for ref, fact in facts.items():
        value = fact["value"]
        if type(value) in (int, float) and value >= 0 and len(fact["display"]) <= 24:
            groups.setdefault(fact.get("unit", ""), []).append(ref)
    return [refs for refs in groups.values() if len(refs) >= 2]


def writing_context(ctx):
    """Only suggest layouts supported by this event's facts. Never borrow a neighbour's evidence."""
    facts = list(ctx.facts.values())
    options = {}
    for kind in SPECIAL:
        for pair in combinations(facts, 1 if kind == "quote" else 2):
            if kind == "gap" and pair[0]["display"] > pair[1]["display"]:
                pair = pair[::-1]
            try:
                details(kind, pair)
            except ValueError:
                continue
            options[kind] = [f["id"] for f in pair]
            break
    lens = LENSES.get(ctx.event["channel"], ("具体影响哪一步卖房决定？", "用一个有条件的选择回答"))
    return {
        **decision_context(ctx, include_comparison=True),
        "editorial": {
            "consider": lens[0],
            "use": lens[1],
            "possible_graphics": options,
            "numeric_series": numeric_series(ctx.facts),
        },
    }


def check_questions(draft):
    questions = draft["questions"]
    if len(questions) < 2 and not any("label" in q for q in questions):
        return []
    asks = " ".join(q["question"] for q in questions)
    if not re.search(
        "确认|核实|比价|买家|房客|客户|来客|业主|意向|卖|约|带看|复看|回访|看房|成交|出价|议价|报价|挂牌|价格|总价|交易|签|交房|交接|过户|房源|首图|相册|描述|卖点|展示|换房|竞品|贷款|税|付款|报价|谈判|交付|中介|经纪人|咨询|房子|房价|对手|转化|推广|预订|客群|合同|选房|房款",
        asks,
    ):
        return ["追问没有落到卖房选择。至少一问点明买家取舍、挂牌展示、带看跟进或交易条件。"]
    return []
