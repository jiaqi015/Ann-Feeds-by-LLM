"""Post 协议：内容服务与前端之间的唯一契约。"""

from __future__ import annotations

import re
from typing import Any

SCHEMA_VERSION = "1.0"
CHANNELS = ("相似房动态", "营销推广", "卖房策略", "买家带看", "小区生活", "交易政策")
CHART_TYPES = {
    "bars",
    "progress",
    "spark",
    "steps",
    "timeline",
    "donut",
    "vs",
    "band",
    "funnel",
    "gap",
    "week",
    "room",
    "quote",
}
GROUPS = {"today", "yesterday", "week", "earlier"}
TIERS = {"hero", "brief"}
ACTION_TYPES = {"conversation", "track", "sector", "shared"}


# The public card records its review method. Provider and model belong to private run receipts.
EVIDENCE_REVIEW = "evidence-review"
LEGACY_CODEX_REVIEW = "codex+evidence-review"


def passed_evidence_review(post: dict) -> bool:
    meta = post.get("meta") or {}
    return meta.get("check") == "pass" and meta.get("prov") in (EVIDENCE_REVIEW, LEGACY_CODEX_REVIEW)


class SchemaError(ValueError):
    """Post 不符合协议。"""


def is_simulated_post(post: dict[str, Any]) -> bool:
    return (post.get("meta") or {}).get("source_mode") == "simulated"


def published_post(post: dict) -> dict:
    """审核样稿只留在编辑端。对话仅依赖卡片、问题与证据。"""
    result = {key: value for key, value in post.items() if key not in ("compare", "original_detail")}
    result["chat"] = {"name": post["chat"]["name"]}
    return result


def published_content(content: dict) -> dict:
    result = {**content, "posts": [published_post(post) for post in content["posts"]]}
    if "shared" in content:
        result["shared"] = {key: {"user": item["user"]} for key, item in content["shared"].items()}
    return result


def validate_post(p: dict[str, Any]) -> list[str]:
    """返回错误列表；空列表表示通过。工程侧最后一道闸。"""
    errs: list[str] = []
    for k in ("id", "group", "time", "kind", "tier", "title", "lead", "why", "actions", "chat"):
        if k not in p or p[k] in (None, "", []):
            errs.append(f"missing:{k}")
    if p.get("group") not in GROUPS:
        errs.append("bad:group")
    if p.get("tier") not in TIERS:
        errs.append("bad:tier")
    ch = p.get("chart")
    if ch is not None:
        if not isinstance(ch, dict) or ch.get("type") not in CHART_TYPES:
            errs.append("bad:chart")
    if "illustration" in p:
        photo = p["illustration"]
        if not (
            isinstance(photo, dict)
            and isinstance(photo.get("file"), str)
            and re.fullmatch(r"ai-[a-f0-9]{64}\.jpg", photo["file"])
            and all(isinstance(photo.get(key), str) and photo[key].strip() for key in ("alt", "caption"))
        ):
            errs.append("bad:illustration")
        elif "labels" in photo:
            labels = photo["labels"]
            if not (
                isinstance(labels, list)
                and len(labels) == 2
                and all(isinstance(text, str) and 1 <= len(text.strip()) <= 22 for text in labels)
            ):
                errs.append("bad:illustration_labels")
    for a in p.get("actions") or []:
        if a.get("type") not in ACTION_TYPES and not (a.get("qid") or a.get("act")):
            errs.append(f"bad:action:{a.get('type')}")
    if len(p.get("actions") or []) > 2:
        errs.append("too_many_actions")
    meta = p.get("meta") or {}
    # check 三态，必须如实标注来源，不能默认算通过：
    #   pass      = 走过 Check Agent，且有事实引用
    #   editorial = 人工撰写，未经 Check Agent
    #   legacy    = demo 导入的存量卡
    check = meta.get("check")
    if check not in ("pass", "editorial", "legacy"):
        errs.append("check:not_pass")
    if check == "pass" and not meta.get("facts"):
        errs.append("missing:facts")
    return errs
