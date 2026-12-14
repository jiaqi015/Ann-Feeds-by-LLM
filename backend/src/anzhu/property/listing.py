"""Listing projection shared by the owner page and the conversation."""

from __future__ import annotations

from anzhu.property.facts import get


def listing_snapshot(content: dict) -> tuple[dict, int | None]:
    """页面和对话共用同一户的挂牌资料，补齐旧快照缺少的累计值。"""
    home = dict(content.get("me") or {})
    # The original snapshot predates the two counters. Never carry them into another home.
    pool = content.get("pool_size")
    meta = (content.get("production") or {}).get("feed_agent") or {}
    if (
        meta.get("source_mode") == "simulated"
        and meta.get("home_id", "mine") == "mine"
        and (home.get("name"), home.get("area"), home.get("layout")) == ("华清嘉园", "56.00㎡", "2室1厅")
    ):
        home.setdefault("totalShows", f"{get('mine_shows_total')} 组")
        if pool is None:
            pool = get("pool_size")
    return home, pool
