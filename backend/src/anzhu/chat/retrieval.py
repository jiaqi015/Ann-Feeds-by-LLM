"""轻量检索：按问题挑相关卡片与事实，供上下文组装与引用。"""
from __future__ import annotations

import re
from typing import Any, NamedTuple

from anzhu.property.facts import FACTS

_NUM = re.compile(r"\d+(?:\.\d+)?")
_WORD = re.compile(r"[A-Za-z]{2,}")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def tokenize(text: str) -> set[str]:
    if not text:
        return set()
    t = text.lower()
    toks: set[str] = set(_NUM.findall(t)) | set(_WORD.findall(t))
    cjk = _CJK.findall(t)
    # 中文用字 bigram，够用且便宜
    for i in range(len(cjk) - 1):
        toks.add(cjk[i] + cjk[i + 1])
    for ch in cjk:
        toks.add(ch)
    return toks


def score_post(post: dict[str, Any], q: set[str]) -> float:
    hay = " ".join(str(post.get(k) or "") for k in ("title", "lead", "analysis", "kind"))
    house = post.get("house") or {}
    hay += " " + str(house.get("name") or "") + " " + str(house.get("meta") or "")
    t = tokenize(hay)
    if not q or not t:
        return 0.0
    inter = len(q & t)
    return inter / (len(q) ** 0.5 + 1.0)


def retrieve_posts(question: str, posts: list[dict[str, Any]], current_id: str = "", k: int = 4) -> list[dict[str, Any]]:
    q = tokenize(question)
    scored = []
    for p in posts:
        s = score_post(p, q)
        if p.get("id") == current_id:
            s += 10.0
        if p.get("tier") == "hero":
            s += 0.15
        scored.append((s, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    out = [p for s, p in scored if s > 0][:k]
    if current_id and all(p.get("id") != current_id for p in out):
        cur = next((p for p in posts if p.get("id") == current_id), None)
        if cur:
            out.insert(0, cur)
    return out


_FACT_HINTS = {
    "降价": ["mine_list_price", "mine_unit_price", "decision_prices", "market_base_rate", "h9946_list_price", "h76_unit_price"],
    "价格": ["mine_list_price", "mine_unit_price", "decision_prices", "market_base_rate", "h76_unit_price"],
    "带看": ["mine_shows_total", "mine_shows_7d", "h9813_shows_7d", "h9813_shows_prev", "pool_30d", "market_week"],
    "浏览": ["mine_views_total", "mine_views_7d", "h9813_views_total", "h9946_views"],
    "客户": ["cust_active", "cust_stage", "cust_source", "cust_persona", "cust_churn", "cust_overlap_9813", "cust_overlap_9946"],
    "流量": ["mine_views_7d", "mine_shows_7d"],
    "曝光": ["mine_views_7d", "mine_fields_missing", "h9813_views_total", "pool_30d"],
    "字段": ["mine_fields_missing"],
    "电梯": ["mine_fields_missing"],
    "学区": ["board_school"],
    "地铁": ["board_transit", "board_property"],
    "物业": ["board_property"],
    "租": ["rent_price", "decision_hold_cost"],
    "报价": ["decision_offer_target", "decision_prices"],
    "合同": ["decision_checklist"],
    "查": ["decision_checklist"],
    "基准": ["market_base_rate", "market_listing_age"],
    "挂牌": ["mine_listed_days", "market_listing_age"],
    "成本": ["decision_hold_cost", "rent_price"],
    "竞品": ["h9813_list_price", "h9946_list_price", "h9292_list_price", "h76_list_price"],
}

class DecisionMode(NamedTuple):
    fact_ids: tuple[str, ...]
    post_ids: tuple[str, ...]
    direction: str
    opening_direction: str
    opening_fact_ids: tuple[str, ...] = ()


_DECISION_CONTEXT = {
    "挂牌推理": DecisionMode(
        ("mine_listed_days", "mine_views_7d", "mine_shows_7d", "mine_shows_total", "mine_fields_missing"),
        ("cover-photo-diag", "cover-three-steps"),
        "围绕列表曝光、详情点击、约看和已有买家报价记录诊断。"
        "根据该时段的实际浏览和带看判断，不用单一指标推断成因。给最可能的两处各自的验证动作，按同一时段的可比房源数据复核。"
        "旧首图体检要以当前展示回查。只把已核实的房屋条件写进挂牌描述，待补字段先核实。"
        "这轮交付挂牌环节的核实顺序。围绕要查什么、怎么查、反馈出来后查哪一环展开。",
        "首段先要同一周的列表曝光和详情点击，说明两项数据能区分的两类问题。",
    ),
    "客群分析": DecisionMode(
        ("cust_active", "cust_stage", "cust_persona", "cust_churn", "cust_overlap_9813", "cust_overlap_9946"),
        (),
        "需求、看房阶段和每套竞品的重合人数分别统计，"
        "当前没有逐人的交叉记录。各组人数不能相加，安排前请维护人用反馈去重。"
        "复看代表看房行为，询过税费或准备报价都要从实际反馈确认。近30天总量和六周各期趋势各自解读。"
        "给维护人两条能核对的问题，把影响跟进顺序的数字放在相应的理由里。",
        "按看房次数选出最值得先听反馈的一组，只给业主一个优先级判断。具体反馈留待逐一核对。",
        ("cust_active", "cust_stage"),
    ),
    "同类房竞争分析": DecisionMode(
        ("mine_unit_price", "mine_list_price", "mine_shows_7d", "market_listing_age"),
        ("neighbor-high-deal", "neighbor-deal-upstairs", "unitprice"),
        "逐一说清房源的可比条件。挂牌、成交和片区分布分开用，区分两笔同户型成交。"
        "指出哪种新反馈会改变对自家竞争力的判断。",
        "首段点出最有判别力的一项可比条件。",
    ),
    "签约路径推演": DecisionMode(
        ("mine_shows_7d", "mine_shows_total", "decision_checklist"),
        ("pre-spring-window", "plan-vs-actual", "transfer-specialist"),
        "从业主确认的签约目标往前倒排。区分已有买家反馈和仍要安排的步骤，"
        "说清哪个节点影响全局，以及没按时完成时先换什么做法。",
        "首段点出最可能影响签约日期、眼下能确定的一项安排。",
    ),
}


def decision_context(
    question: str, posts: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]], DecisionMode | None]:
    case = next((case for name, case in _DECISION_CONTEXT.items() if name in question), None)
    if not case:
        return [], [], None
    by_id = {post["id"]: post for post in posts}
    return [key for key in case.fact_ids if key in FACTS], [by_id[pid] for pid in case.post_ids if pid in by_id], case


def owner_record_keys(question: str) -> list[str]:
    """只为本户档案核验缩小查找范围。跨房、指定资料和项目进度保留原问题。"""
    if not re.search(r"我家|我这套|本户|我这房", question):
        return []
    if not re.search(r"核[实验对]|确认|档案|记录|记载|写进|写到|能写", question):
        return []
    if re.search(
        r"别家|那套|同栋|同户型|同小区|竞品|同行|对比|片区|加装|立项|改造|维修|进度|政策|合同|"
        r"原文|文件|周报|公告|[.]md|[.]json|明细|时段|第几次|带看时间|买家反馈|逐次|"
        r"其他房|邻居|隔壁|别的房|对照|相比|同比|环比|上周|上月|上个月|近三十天|近30天", question
    ):
        return []
    keys = []
    if any(name in question for name in FACTS["mine_fields_missing"]["value"]):
        keys.append("mine_fields_missing")
    if re.search(r"挂牌(?!价)|挂了|带看|浏览", question):
        keys.extend(("mine_listed_days", "mine_views_7d", "mine_shows_7d", "mine_shows_total"))
        if "浏览" in question:
            keys.append("mine_views_total")
    if re.search(r"挂牌价|价格|单价", question):
        keys.extend(("mine_list_price", "mine_unit_price"))
    return keys


def retrieve_facts(question: str, extra: list[str] | None = None, k: int = 14,
                   *, include_baseline: bool = True) -> list[str]:
    q = question or ""
    picked: list[str] = []
    for kw, ids in _FACT_HINTS.items():
        if kw in q:
            picked.extend(ids)
    if extra:
        picked.extend(extra)
    if include_baseline:
        picked.extend(["mine_list_price", "mine_unit_price", "mine_listed_days", "mine_views_7d",
                       "mine_shows_7d", "decision_prices", "decision_hold_cost", "market_base_rate"])
    seen, out = set(), []
    for i in picked:
        if i in FACTS and i not in seen:
            seen.add(i)
            out.append(i)
    return out[:k]
