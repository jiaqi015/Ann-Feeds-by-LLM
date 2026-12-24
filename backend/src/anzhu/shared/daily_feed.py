"""Read-only daily additions to the explicitly opted-in F1 simulated listing."""
from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

from anzhu.shared.schema import is_simulated_post, passed_evidence_review, published_post, validate_post
from anzhu.shared.values import timestamp


SCOPE = {"scenario": "f1-daily", "source_mode": "simulated", "home_id": "mine", "owner_id": "daily-owner"}
SLOT = re.compile(r"\d{4}-\d{2}-\d{2}T(?:03|08|13|15|20)")
FIELDS = {"schema_version", "id", "group", "time", "kind", "channel", "tier", "tone", "topic", "observe",
          "title", "lead", "analysis", "chart", "why", "q", "actions", "evidence", "chat", "meta", "recommendation"}


def check_snapshot(batch):
    if set(batch) != {"scope", "slot", "as_of", "posts"} or batch["scope"] != SCOPE:
        raise ValueError("仅接收小安单户模拟增量")
    slot = batch["slot"]
    if not SLOT.fullmatch(slot) or batch["as_of"] != slot + ":00:00+08:00" or not 1 <= len(batch["posts"]) <= 12:
        raise ValueError("增量批次时段或数量错误")
    at = timestamp(batch["as_of"])
    seen = set()
    for p in batch["posts"]:
        if (set(p) - FIELDS or validate_post(p) or not is_simulated_post(p) or not passed_evidence_review(p)
                or not p.get("evidence") or published_post(p) != p or p["id"] in seen
                or not re.fullmatch(r"feed-[a-f0-9]{16}", p["id"])
                or timestamp(p["meta"]["event_time"]) > at):
            raise ValueError("模拟动态未通过发布校验")
        seen.add(p["id"])


def merge_daily(base, folder: Path):
    """Build a new view, never mutate the release snapshot or merge a private owner into another feed."""
    paths = sorted(p for p in folder.iterdir() if p.suffix == ".json" and SLOT.fullmatch(p.stem))
    if not paths:
        return base
    production = base["production"]
    target = production["feed_agent"]
    daily = production["daily"]
    home = base["me"]
    if (any(daily.get(k) != v for k, v in SCOPE.items()) or target.get("owner_bound")
            or production.get("owner_bound") or production.get("source_mode", "simulated") != "simulated"
            or target.get("source_mode") != "simulated" or target.get("home_id") != SCOPE["home_id"]
            or (home["name"], home["layout"], home["area"]) != ("华清嘉园", "2室1厅", "56.00㎡")):
        raise ValueError("站点未绑定该模拟房源")
    existing = {p["id"]: p for p in base["posts"]}
    batches = dict(daily["batches"])
    at = timestamp(target["as_of"])
    additions = []
    houses = dict(base.get("house_of", {}))
    for path in paths:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError("无效增量文件")
        batch = json.loads(path.read_bytes())
        check_snapshot(batch)
        if batch["slot"] != path.stem:
            raise ValueError("批次名与内容不符")
        ids = [p["id"] for p in batch["posts"]]
        if path.stem in batches:
            if batches[path.stem] != ids or any(existing[p["id"]] != p for p in batch["posts"]):
                raise ValueError("已发布批次不可改写")
            continue
        if timestamp(batch["as_of"]) <= at or any(pid in existing for pid in ids):
            raise ValueError("拒绝倒序或覆盖存量动态")
        at = timestamp(batch["as_of"])
        batches[path.stem] = ids
        for card in batch["posts"]:
            existing[card["id"]] = card
            if card["meta"]["subject_id"] == SCOPE["home_id"]:
                houses[card["id"]] = SCOPE["home_id"]
        additions.append(batch["posts"])
    if not additions:
        return base
    posts = [p for group in reversed(additions) for p in group] + base["posts"]
    daily_ids = {pid for values in batches.values() for pid in values}
    for i, p in enumerate(posts):
        if p["id"] in daily_ids:
            date = timestamp(p["meta"]["event_time"]).astimezone(at.tzinfo).date()
            days = (at.date() - date).days
            group = "today" if days == 0 else "yesterday" if days == 1 else "week" if days < 7 else "earlier"
            posts[i] = dict(p, group=group)
    groups = dict(base["groups"], today=at.strftime("今天 · %m 月 %d 日"),
                  yesterday=(at - timedelta(days=1)).strftime("昨天 · %m 月 %d 日"))
    return dict(base, posts=posts, house_of=houses, groups=groups, production=dict(
        production, published=len(posts), feed_agent=dict(target, as_of=at.isoformat()),
        daily=dict(daily, batches=batches)))
