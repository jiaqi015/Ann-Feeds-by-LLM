"""上下文组装：按预算拼装事实 / 相关动态 / 当前卡片 / 历史 / 业主状态。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from anzhu.followup import tasks
from anzhu.chat.claims import extract_quantities
from anzhu.chat.registry import fact_line
from anzhu.property.listing import listing_snapshot
from anzhu.owner.model import beijing_date, preferences, profile_view

BUDGET = {"facts": 1800, "posts": 1600, "current": 900, "history": 900, "owner": 1300}
HISTORY_LIMIT = 12
OWNER_GUIDE = "07_业主与房源上下文.md"
SCENARIO_GUIDE = "08_业主与房源情景库.md"
KB = Path(__file__).resolve().parents[3] / "data" / "kb"


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


@lru_cache(maxsize=2)
def _knowledge(name: str) -> str:
    try:
        return (KB / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def owner_guidance() -> str:
    blocks = []
    for file, section in ((OWNER_GUIDE, "runtime-context"), (SCENARIO_GUIDE, "runtime-scenarios")):
        _, marker, text = _knowledge(file).partition(f"<!-- {section}:start -->")
        body, end, _ = text.partition(f"<!-- {section}:end -->")
        if marker and end:
            blocks.append(_clip(body, 650))
    return "\n".join(blocks)


def _scenarios(question: str) -> list[tuple[str, str]]:
    words = re.sub(r"[^\w]", "", question.lower())
    common = {"我家", "小安", "怎么", "我们", "这个", "什么", "能不", "不能", "现在"}
    pairs = {words[i : i + 2] for i in range(len(words) - 1)} - common
    ranked = []
    for ident, title, detail in re.findall(
        r"^- \*\*(S\d{2}) ([^*\n]+)\*\*\s*(.+)$", _knowledge(SCENARIO_GUIDE), re.M
    ):
        score = sum(3 if pair in title else 1 if pair in detail else 0 for pair in pairs)
        if score >= 3:
            ranked.append((score, ident, title + "：" + _clip(detail, 145)))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [(ident, detail) for _, ident, detail in ranked[:2]]


def owner_snapshot(content: dict, current: dict) -> dict[str, Any]:
    home, _ = listing_snapshot(content)
    return {
        "home": home,
        "profile": profile_view(content, current),
        "floor": current.get("floor", content.get("floor", {})),
        "tasks": current.get("tasks", content.get("tasks", [])),
        "preferences": preferences(content, current),
    }


def owner_sources(owner: dict) -> dict[str, dict[str, Any]]:
    home = owner.get("home") or {}
    profile = owner.get("profile") or []
    floor = owner.get("floor") or {}
    active = [t for t in owner.get("tasks") or [] if t.get("status") != "已结束"]
    parts = [str(home[k]) for k in ("name", "layout", "area", "price", "listed", "views") if home.get(k)]
    # 旧版卡片把近 7 天的浏览和带看并列，第二列省略了时间范围。
    shows = str(home.get("shows") or "")
    if shows:
        if re.match(r"近\s*7\s*天", str(home.get("views"))) and re.fullmatch(r"\d+\s*(?:组\s*)?带看", shows):
            shows = "近7天 " + shows
        parts.append(shows)
    if home.get("totalShows") is not None:
        parts.append(f"累计带看 {home['totalShows']}")
    home_value = " · ".join(parts)
    profiles = "；".join(
        f"{r.get('label')}：{_clip(str(r.get('text') or ''), 130)}（{r.get('src') or '来源待确认'}）"
        for r in profile[:6]
        if r.get("text")
    )
    task_list = "；".join(
        f"{_clip(str(t['title']), 60)}（{tasks.label(t)}）" for t in active[:6] if t.get("title")
    )
    records = {
        "home": ("我家房源", "示例房源资料", home_value, ""),
        "profile": ("业主画像", "已保存画像", profiles, ""),
        "floor": (
            "确认的底线价",
            "已保存设置",
            f"{floor['price']} 万" if floor.get("price") else "尚未确认",
            beijing_date(floor.get("confirmed_at")),
        ),
        "tasks": ("跟进任务", "任务清单", task_list, ""),
    }
    return {
        f"M:{key}": {
            "id": f"M:{key}",
            "type": "owner",
            "key": key,
            "label": label,
            "source": source,
            "value": value,
            "as_of": as_of,
        }
        for key, (label, source, value, as_of) in records.items()
        if value
    }


def post_block(p: dict[str, Any], full: bool = False) -> str:
    house = p.get("house") or {}
    parts = [
        f"[P:{p['id']}] {p.get('kind', '')}｜{p.get('title', '')}",
        "摘要：" + _clip(p.get("lead", ""), 140 if not full else 400),
    ]
    if house:
        parts.append(
            "房源："
            + " ".join(str(house.get(k) or "") for k in ("name", "meta", "price", "unit", "status"))
        )
    return "\n".join(parts)


def card_history(history: list[dict], post_id: str) -> list[dict]:
    """只接续当前演练卡的问答，避免混入其他房源的经历。"""
    result = []
    current = False
    for turn in history:
        if turn.get("role") == "user":
            current = turn.get("post_id") == post_id
        if current:
            result.append(turn)
    return result


def selected_followup(post: dict[str, Any] | None, question: str) -> dict[str, Any] | None:
    asked = question.strip().rstrip("？?")
    rows = (post or {}).get("q") or []
    return next(
        (row for row in rows if row.get("ask") and asked in (row["ask"].strip().rstrip("？?"), row.get("label"))),
        None,
    )


def market_cause(question: str, post: dict | None) -> bool:
    """A question about the area's aggregate does not require the seller's private records."""
    if not post or re.search(r"我|咱|这套|本户|挂牌|报价|底线|如何定价|怎么办|怎么做|代写|写一|发给", question):
        return False
    summary = post.get("title", "") + post.get("lead", "")
    return bool(
        "成交" in summary and "均价" in summary
        and re.search(r"片区|区域|全市|市场|小区", summary)
        and re.search(r"为什么|为啥|怎么没|原因|怎么回事|怎么解释", question)
        and re.search(r"价|量|涨|跌|成交|持平", question)
    )


def build(
    question: str,
    intent: dict[str, Any],
    facts: list[str],
    posts: list[dict[str, Any]],
    current: dict[str, Any] | None,
    history: list[dict[str, Any]],
    owner: dict[str, Any] | None = None,
    guidance: bool = True,
    *,
    omit_owner_sources: set[str] | None = None,
) -> dict[str, Any]:
    card_sources = (current or {}).get("evidence") or {}
    card_lines = [
        f"[{cid}] {row['label']}：{row['value']}（{row['source']}，{row['confidence']}）"
        for cid, row in card_sources.items()
    ]
    facts_txt = "\n".join(card_lines + [fact_line(f) for f in facts])
    posts_txt = "\n\n".join(post_block(p) for p in posts)
    cur_txt = post_block(current, full=True) if current else ""
    hist_txt = "\n".join(
        ("业主：" if h.get("role") == "user" else "小安：") + _clip(h.get("text", ""), 220)
        for h in history[-HISTORY_LIMIT:]
    )
    saved = owner_sources(owner) if owner else {}
    for source_id in omit_owner_sources or ():
        saved.pop(source_id, None)
    bits = [f"[{sid}] {row['label']}（{row['source']}）：{row['value']}" for sid, row in saved.items()]
    prefs = owner.get("preferences", {}) if owner else {}
    labels = {"lessLife": "少看社区与居住", "lessMoney": "少看交易与财务", "foldBrief": "只看重点"}
    enabled = [label for key, label in labels.items() if prefs.get(key)]
    if enabled:
        bits.append("当前动态偏好：" + "、".join(enabled))
    owner_txt = "\n".join(bits)

    blocks = {
        "facts": facts_txt[: BUDGET["facts"]],
        "posts": posts_txt[: BUDGET["posts"]],
        "current": cur_txt[: BUDGET["current"]],
        "history": hist_txt[: BUDGET["history"]],
        "owner": owner_txt[: BUDGET["owner"]],
    }
    parts = ["【事实（可引用，引用时写 [F:id]）】\n" + blocks["facts"]]
    if blocks["current"]:
        parts.append("【当前这条动态（可引用 [P:id]）】\n" + blocks["current"])
    if blocks["posts"]:
        parts.append("【其他相关动态（可引用 [P:id]）】\n" + blocks["posts"])
    if blocks["owner"]:
        parts.append("【业主状态（可引用 [M:id]）】\n" + blocks["owner"])
    if blocks["history"]:
        parts.append("【之前几轮对话】\n" + blocks["history"])
    text = "\n\n".join(parts)
    # 数字来源必须可区分：只有「事实块」和「业主自填」才算有依据；
    # 卡片正文是演示文案，不能因为进了提示词就自动变成可信数字。
    num_re = re.compile(r"\d+(?:\.\d+)?")
    fact_numbers = set(num_re.findall(facts_txt))
    owner_numbers = set(num_re.findall(owner_txt))
    card_numbers = set(num_re.findall(posts_txt + "\n" + cur_txt))
    fact_quantities = extract_quantities(facts_txt, expand_iso=True, expand_conversions=True)
    owner_quantities = extract_quantities(owner_txt, expand_iso=True, expand_conversions=True)
    numbers = set(num_re.findall(text))
    guide = owner_guidance() if guidance else ""
    blocks["guide"] = guide
    if guide:
        text += "\n\n【业主和房源资料的使用口径】\n" + guide
    scenarios = _scenarios(question) if guidance else []
    if guidance and not scenarios:
        prior = next((turn["text"] for turn in reversed(history) if turn.get("role") == "user"), "")
        scenarios = _scenarios(prior)
    blocks["scenarios"] = "\n".join(detail for _, detail in scenarios)
    if scenarios:
        text += "\n\n【提问与检查顺序参考】\n" + blocks["scenarios"]
    return {
        "text": text,
        "blocks": blocks,
        "numbers": numbers,
        "fact_numbers": fact_numbers,
        "owner_numbers": owner_numbers,
        "card_numbers": card_numbers,
        "fact_quantities": fact_quantities,
        "owner_quantities": owner_quantities,
        "used": {
            "facts": len(facts) + len(card_sources),
            "posts": len(posts),
            "history": len(history[-HISTORY_LIMIT:]),
            "owner_sources": list(saved),
            "owner_guide": bool(guide),
            "scenario_refs": [ident for ident, _ in scenarios],
        },
    }
