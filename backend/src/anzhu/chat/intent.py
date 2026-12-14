"""意图识别：决定回答结构、上下文侧重与追问模板。"""
from __future__ import annotations

import re
from typing import Any

TOOL_KEYWORDS = ("用知识库", "查知识库", "查资料", "查一下资料", "查一下文件", "查原文",
                 "官方原文", "官网核实", "资料里", "资料中")

RULES: list[tuple[str, tuple[str, ...], str]] = [
    ("business", ("开放日", "决策倍数", "曝光倍数", "带看倍数", "周报", "项目数据", "业务指标", "活动数据"), "业务数据"),
    ("summary", ("总结", "今天", "概览", "动态", "都发生"), "今日总结"),
    ("pricing", ("降价", "调价", "降了", "降到", "价格", "多少钱", "贵", "底线", "挂牌价"), "定价与调价"),
    ("action", ("下一步", "做什么", "怎么办", "怎么", "如何", "吸引", "提升", "改善"), "下一步动作"),
    ("diagnosis", ("问题", "为什么", "怎么回事", "卡在", "原因", "到底"), "问题诊断"),
    ("customer", ("客户", "买家", "人流", "流量", "看房", "带看", "约看"), "客户与带看"),
    ("competitor", ("竞品", "对手", "那套", "98", "99.46", "对比", "比一比", "我家比", "谁在"), "竞品对比"),
    ("negotiation", ("报价", "出价", "还价", "谈", "签约", "合同", "定金"), "谈判与签约"),
    ("process", ("流程", "过户", "税费", "贷款", "户口", "学位", "多久", "时间"), "交易流程"),
    ("asset", ("租", "持有", "成本", "不卖", "晚卖"), "持有与反事实"),
]

def needs_tools(question: str) -> bool:
    q = question or ""
    return any(k in q for k in TOOL_KEYWORDS) or bool(re.search(r"(查|核实|核对).{0,12}(知识库|房源资料|口径文件)", q))


def classify(question: str, post: dict[str, Any] | None = None) -> dict[str, Any]:
    q = (question or "").lower()
    best, best_hits = "action", 0
    for name, kws, _label in RULES:
        hits = sum(1 for k in kws if k in q)
        if hits > best_hits:
            best, best_hits = name, hits
    if best_hits == 0 and post is not None:
        kind = (post.get("kind") or "").lower()
        if "客户" in kind:
            best = "customer"
        elif "价格" in kind or "成交" in kind:
            best = "competitor"
        elif "决策" in kind:
            best = "action"
    label = next((l for n, _k, l in RULES if n == best), "下一步动作")
    return {"intent": best, "label": label, "hits": best_hits}
