"""事实源：一切数字的唯一出处。带来源、时间、置信度。"""
from __future__ import annotations

from typing import Any

FACTS: dict[str, dict[str, Any]] = {
    # 我家
    "mine_list_price": {"subject": "house:mine", "field": "list_price_wan", "value": 549, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "mine_unit_price": {"subject": "house:mine", "field": "unit_price_wan_m2", "value": 9.8, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "mine_area": {"subject": "house:mine", "field": "area_m2", "value": 56.0, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "mine_listed_days": {"subject": "house:mine", "field": "listed_days", "value": 195, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "mine_views_total": {"subject": "house:mine", "field": "views_total", "value": 81, "source": "热度快照", "as_of": "2026-12-10T09:00", "confidence": "high"},
    "mine_views_7d": {"subject": "house:mine", "field": "views_7d", "value": 2, "source": "热度快照", "as_of": "2026-12-10T09:00", "confidence": "high"},
    "mine_shows_total": {"subject": "house:mine", "field": "shows_total", "value": 3, "source": "热度快照", "as_of": "2026-12-10T09:00", "confidence": "high"},
    "mine_shows_7d": {"subject": "house:mine", "field": "shows_7d", "value": 0, "source": "热度快照", "as_of": "2026-12-10T09:00", "confidence": "high"},
    "mine_fields_missing": {"subject": "house:mine", "field": "fields_missing", "value": ["建成年代", "电梯", "套内面积"], "source": "信息体检", "as_of": "2026-12-09", "confidence": "high"},
    # 关注池
    "pool_size": {"subject": "pool", "field": "size", "value": 100, "source": "关注关系", "as_of": "2026-12-10", "confidence": "high"},
    "pool_30d": {"subject": "pool", "field": "stats_30d", "value": {"price_change": 23, "with_shows": 46, "off_market": 31, "deals": 12}, "source": "周报口径", "as_of": "2026-12-07", "confidence": "medium"},
    # 海淀幸福里 98.13
    "h9813_shows_7d": {"subject": "house:h9813", "field": "shows_7d", "value": 8, "source": "带看明细", "as_of": "2026-12-10", "confidence": "high"},
    "h9813_shows_prev": {"subject": "house:h9813", "field": "shows_7d_prev", "value": 5, "source": "带看明细", "as_of": "2026-12-10", "confidence": "high"},
    "h9813_views_total": {"subject": "house:h9813", "field": "views_total", "value": 241, "source": "热度快照", "as_of": "2026-12-10", "confidence": "high"},
    "h9813_list_price": {"subject": "house:h9813", "field": "list_price_wan", "value": 680, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h9813_area": {"subject": "house:h9813", "field": "area_m2", "value": 98.13, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h9813_layout": {"subject": "house:h9813", "field": "layout", "value": "3室2厅", "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    # 海淀幸福里 99.46
    "h9946_area": {"subject": "house:h9946", "field": "area_m2", "value": 99.46, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h9946_list_price": {"subject": "house:h9946", "field": "list_price_wan", "value": 628, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h9946_unit_price": {"subject": "house:h9946", "field": "unit_price_wan_m2", "value": 6.3, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h9946_views": {"subject": "house:h9946", "field": "views_total", "value": 785, "source": "热度快照", "as_of": "2026-12-10", "confidence": "high"},
    "h9946_shows": {"subject": "house:h9946", "field": "shows_total", "value": 2, "source": "带看明细", "as_of": "2026-12-10", "confidence": "high"},
    # 东恒 69.44
    "h6944_area": {"subject": "house:h6944", "field": "area_m2", "value": 69.44, "source": "成交复盘", "as_of": "2026-08-30", "confidence": "high"},
    "h6944_deal_days": {"subject": "house:h6944", "field": "deal_days", "value": 144, "source": "成交复盘", "as_of": "2026-08-30", "confidence": "high"},
    "h6944_shows_total": {"subject": "house:h6944", "field": "shows_total", "value": 167, "source": "成交复盘", "as_of": "2026-08-30", "confidence": "high"},
    "h6944_list_range": {"subject": "house:h6944", "field": "list_range_wan", "value": "335~380", "source": "成交复盘", "as_of": "2026-08-30", "confidence": "high"},
    "h6944_price_changes": {"subject": "house:h6944", "field": "price_changes", "value": 4, "source": "成交复盘", "as_of": "2026-08-30", "confidence": "high"},
    # 青年汇 / 新上
    "h9292_area": {"subject": "house:h9292", "field": "area_m2", "value": 92.92, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h9292_list_price": {"subject": "house:h9292", "field": "list_price_wan", "value": 588, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h76_area": {"subject": "house:h76", "field": "area_m2", "value": 76.0, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h76_list_price": {"subject": "house:h76", "field": "list_price_wan", "value": 599, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    "h76_unit_price": {"subject": "house:h76", "field": "unit_price_wan_m2", "value": 7.9, "source": "房源事实", "as_of": "2026-12-10", "confidence": "high"},
    # 客户（聚合，不含个人信息）
    "cust_active": {"subject": "customer", "field": "active_30d", "value": 7, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_overlap_9813": {"subject": "customer", "field": "overlap_9813", "value": 4, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_overlap_9946": {"subject": "customer", "field": "overlap_9946", "value": 2, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_stage": {"subject": "customer", "field": "stage", "value": {"visited3": 2, "visited12": 3, "online": 2}, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_source": {"subject": "customer", "field": "source", "value": {"activity": 3, "agent": 2, "organic": 2}, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_persona": {"subject": "customer", "field": "persona", "value": {"school": 3, "small_family": 2, "other": 2}, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_churn": {"subject": "customer", "field": "active_trend_6w", "value": [7, 7, 6, 5, 4, 4], "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    # 市场 / 观察
    "market_price_band": {"subject": "market", "field": "price_band_wan", "value": {"min": 248, "max": 1300}, "source": "周报口径", "as_of": "2026-12-05", "confidence": "medium"},
    "market_listing_age": {"subject": "market", "field": "listing_age_dist", "value": {"lt30": 18, "30_90": 37, "gt90": 45}, "source": "周报口径", "as_of": "2026-12-05", "confidence": "medium"},
    "market_week": {"subject": "market", "field": "week_stats", "value": {"price_change": 5, "off": 2, "deals": 1, "shows": 18}, "source": "周报口径", "as_of": "2026-12-07", "confidence": "medium"},
    "market_base_rate": {"subject": "market", "field": "similar_8_stats", "value": {"days": 112, "price_changes": 1.8, "deal_to_list": 0.96}, "source": "同类基准率", "as_of": "2026-12-09", "confidence": "medium"},
    "rent_price": {"subject": "market", "field": "rent_56_m2", "value": 5200, "source": "租金快照", "as_of": "2026-12-09", "confidence": "medium"},
    # 板块（示例口径）
    "board_school": {"subject": "board:school", "field": "policy", "value": {"status": "单校划片未变", "year": 2026}, "source": "平台学区数据（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "board_transit": {"subject": "board:transit", "field": "metro_walk_min", "value": {"before": 12, "after": 7}, "source": "平台交通数据（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "board_property": {"subject": "board:property", "field": "vote", "value": {"status": "下月第一周投票", "candidates": 3}, "source": "小区公告（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    # 决策框架
    "decision_prices": {"subject": "decision", "field": "price_rulers", "value": {"ideal": 570, "target": 549, "floor": 520}, "source": "业主可编辑（示例）", "as_of": "2026-12-10", "confidence": "low"},
    "decision_hold_cost": {"subject": "decision", "field": "monthly_hold_cost_wan", "value": 1.7, "source": "示例测算", "as_of": "2026-12-10", "confidence": "medium"},
    "decision_checklist": {"subject": "decision", "field": "pre_deal_checklist", "value": ["学位占用", "抵押查封", "共有权人/配偶同意", "租约与租客优先购买权", "违建", "欠费与维修基金"], "source": "交易前必查清单", "as_of": "2026-12-10", "confidence": "high"},
    "decision_offer_target": {"subject": "decision", "field": "offer_scenario", "value": {"offer": 540, "target": 549, "floor": 520}, "source": "报价演练", "as_of": "2026-12-10", "confidence": "low"},

    # 我家细节事实（体验报告后补：把卡片里散落的数字收进事实库，统一口径）
    "mine_efficiency_pct": {"subject": "house:mine", "field": "efficiency_pct", "value": 76, "source": "房源事实（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "mine_desc_words": {"subject": "house:mine", "field": "description_words", "value": 96, "source": "信息体检", "as_of": "2026-12-10", "confidence": "high"},
    "mine_living_db": {"subject": "house:mine", "field": "living_room_db", "value": 42, "source": "实测（示例）", "as_of": "2026-12-09", "confidence": "medium"},
    "mine_sun_minutes": {"subject": "house:mine", "field": "afternoon_sun_minutes", "value": 100, "source": "实测（示例）", "as_of": "2026-12-09", "confidence": "medium"},
    "mine_metro_min": {"subject": "house:mine", "field": "metro_walk_min", "value": 7, "source": "平台交通数据（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "mine_commute_min": {"subject": "house:mine", "field": "commute_min", "value": 52, "source": "平台交通数据（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "mine_property_fee": {"subject": "house:mine", "field": "property_fee_month", "value": 157, "source": "物业公示（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "mine_maintenance_fund": {"subject": "house:mine", "field": "maintenance_fund_balance", "value": 12000, "source": "物业公示（示例）", "as_of": "2026-12-10", "confidence": "medium"},
    "mine_elevator_share": {"subject": "house:mine", "field": "elevator_share", "value": 6800, "source": "小区方案（示例）", "as_of": "2026-12-10", "confidence": "low"},
    "mine_cleaning_quote": {"subject": "house:mine", "field": "deep_cleaning_quote", "value": 500, "source": "服务报价（示例）", "as_of": "2026-12-10", "confidence": "low"},
    "mine_parking_rent": {"subject": "house:mine", "field": "parking_rent_month", "value": 300, "source": "小区行情（示例）", "as_of": "2026-12-10", "confidence": "low"},
    "mine_living_temp": {"subject": "house:mine", "field": "living_room_temp", "value": 17.2, "source": "实测（示例）", "as_of": "2026-12-09", "confidence": "medium"},
    "mine_click_rate": {"subject": "house:mine", "field": "click_rate", "value": 0.008, "source": "热度快照", "as_of": "2026-12-10", "confidence": "high"},
    "mine_show_rate": {"subject": "house:mine", "field": "view_to_show_rate", "value": 0.037, "source": "热度快照", "as_of": "2026-12-10", "confidence": "high"},
    "mine_days_percentile": {"subject": "house:mine", "field": "days_to_sell_percentile", "value": 87, "source": "片区成交（示例）", "as_of": "2026-12-09", "confidence": "medium"},
    "block_sell_avg_days": {"subject": "market", "field": "block_avg_sell_days", "value": 77, "source": "片区成交（示例）", "as_of": "2026-12-09", "confidence": "medium"},
    "mortgage_rate_now": {"subject": "market", "field": "mortgage_rate_pct", "value": 3.0, "source": "公开利率（示例）", "as_of": "2026-12-09", "confidence": "medium"},
    "mortgage_payment_before": {"subject": "market", "field": "monthly_payment_before", "value": 15521, "source": "按 350 万/30 年测算（示例）", "as_of": "2026-12-09", "confidence": "low"},
    "mortgage_payment_after": {"subject": "market", "field": "monthly_payment_after", "value": 14755, "source": "按 350 万/30 年测算（示例）", "as_of": "2026-12-09", "confidence": "low"},
    # 客户口径：不同时间窗口分开记，避免 7 / 20 / 48 混用
    "cust_90d": {"subject": "customer", "field": "distinct_90d", "value": 48, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_60d": {"subject": "customer", "field": "distinct_60d", "value": 20, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_budget_median": {"subject": "customer", "field": "budget_median_wan", "value": 530, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
    "cust_decision_days": {"subject": "customer", "field": "avg_decision_days", "value": 23, "source": "客户聚合", "as_of": "2026-12-10", "confidence": "medium"},
}


def get(fid: str) -> Any:
    if fid not in FACTS:
        raise KeyError(f"unknown fact: {fid}")
    return FACTS[fid]["value"]


def ref(fid: str) -> dict[str, Any]:
    return {"id": fid, **FACTS[fid]}
