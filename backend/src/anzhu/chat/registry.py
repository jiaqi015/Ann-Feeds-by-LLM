"""引用注册表：把 [F:事实id] / [P:卡片id] 解析成可展示的来源。"""
from __future__ import annotations

from typing import Any

from anzhu.property.facts import FACTS


class Registry:
    def __init__(self, posts: list[dict[str, Any]], extra: dict[str, dict[str, Any]] | None = None):
        self.facts = FACTS
        self.posts = {p["id"]: p for p in posts}
        self.extra = extra or {}

    def resolve(self, cid: str) -> dict[str, Any] | None:
        if not cid:
            return None
        if cid in self.extra:
            return self.extra[cid]
        kind, _, raw = cid.partition(":")
        raw = raw.strip()
        if kind == "F" and raw in self.facts:
            f = self.facts[raw]
            return {"id": cid, "type": "fact", "key": raw, "label": _fact_label(raw, f),
                    "source": f.get("source"), "as_of": f.get("as_of"),
                    "confidence": f.get("confidence"), "value": f.get("value")}
        if kind == "P" and raw in self.posts:
            p = self.posts[raw]
            return {"id": cid, "type": "post", "key": raw, "label": p.get("title", "")[:24],
                    "source": "动态", "as_of": p.get("time"), "confidence": "high",
                    "group": p.get("group"), "kind": p.get("kind")}
        return None

    def known(self, cid: str) -> bool:
        return self.resolve(cid) is not None


_LABELS = {
    "mine_list_price": "我家挂牌价（万元）", "mine_unit_price": "我家单价（万元/㎡）", "mine_area": "我家面积",
    "mine_listed_days": "我家挂牌天数", "mine_views_total": "我家累计浏览",
    "mine_views_7d": "我家近7天浏览", "mine_shows_total": "我家累计带看",
    "mine_shows_7d": "我家近7天带看", "mine_fields_missing": "我家缺失字段",
    "pool_size": "关注池规模", "pool_30d": "关注池30天结构",
    "h9813_shows_7d": "98.13㎡近7天带看", "h9813_shows_prev": "98.13㎡上周带看",
    "h9813_views_total": "98.13㎡累计浏览", "h9813_list_price": "98.13㎡挂牌价",
    "h9813_area": "98.13㎡面积", "h9813_layout": "98.13㎡户型",
    "h9946_area": "99.46㎡面积", "h9946_list_price": "99.46㎡挂牌价",
    "h9946_unit_price": "99.46㎡单价", "h9946_views": "99.46㎡浏览", "h9946_shows": "99.46㎡带看",
    "h6944_area": "东恒面积", "h6944_deal_days": "东恒成交周期", "h6944_shows_total": "东恒累计带看",
    "h6944_list_range": "东恒挂牌区间", "h6944_price_changes": "东恒调价次数",
    "h9292_area": "青年汇面积", "h9292_list_price": "青年汇挂牌价",
    "h76_area": "新挂76㎡面积", "h76_list_price": "新挂76㎡挂牌价", "h76_unit_price": "新挂76㎡单价",
    "cust_active": "近30天活跃客户数", "cust_overlap_9813": "与98.13㎡重合客户",
    "cust_overlap_9946": "与99.46㎡重合客户", "cust_stage": "客户阶段人数",
    "cust_source": "客户来源", "cust_persona": "客户需求人数", "cust_churn": "六周各期活跃人数",
    "market_price_band": "片区总价带", "market_listing_age": "挂牌时长分布",
    "market_week": "片区本周", "market_base_rate": "同类基准率", "rent_price": "56㎡月租",
    "board_school": "学区政策", "board_transit": "地铁步行", "board_property": "物业投票",
    "decision_prices": "三档价格", "decision_hold_cost": "月持有成本",
    "decision_checklist": "交易前必查", "decision_offer_target": "报价演练",
}

_VALUE_LABELS = {
    "cust_stage": {"visited3": "看过至少3次", "visited12": "看过1至2次", "online": "仅线上浏览"},
    "cust_persona": {"school": "学区需求", "small_family": "小家庭", "other": "其他"},
}


def _fact_label(key: str, f: dict[str, Any]) -> str:
    return _LABELS.get(key) or f"{f.get('subject', '')}·{f.get('field', '')}"


def fact_line(key: str) -> str:
    f = FACTS[key]
    v = f["value"]
    if isinstance(v, dict):
        labels = _VALUE_LABELS.get(key, {})
        v = "、".join(f"{labels.get(field, field)}={value}" for field, value in v.items())
    elif isinstance(v, list):
        v = "、".join(str(x) for x in v)
    return f"[F:{key}] {_LABELS.get(key, key)}：{v}（来源：{f['source']}，{f['as_of']}，置信度{f['confidence']}）"
