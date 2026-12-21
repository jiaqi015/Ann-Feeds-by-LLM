"""Remember delivered changes, never a private draft. Recheck every binding before recording."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from anzhu.shared.schema import published_post
from anzhu.feed.context import resolve_events
from anzhu.feed.assessment import evidence_use, visible_evidence
from anzhu.feed.history import appointment_keys, digest, event_scope, fact_key, signature
from anzhu.feed.presentation import with_calendar_math
from anzhu.owner.lens import safe_snippet
from anzhu.recommendation.memory import transaction
from anzhu.recommendation.taste import record, scope
from anzhu.shared.values import timestamp


def commit(memory, run, served, owner, at):
    """Only public readback can confirm a live delivery."""
    verify_live(served)
    return record_snapshot(memory, run, served, owner, at)


def record_snapshot(memory, run, served, owner, at):
    """Validate the complete review, then compare the delivered fields, including questions."""
    from anzhu.feed.cards import restore_reviewed_card
    from anzhu.feed.mix import catalog_posts

    src = run["source_records"]
    if digest(src) != run["input_sha256"] or len(src["owners"]) != 1 or src["owners"][0]["id"] != owner:
        raise ValueError("输入或业主与本次生产不符")
    batch = resolve_events(src)
    if timestamp(at) < batch.as_of:
        raise ValueError("发布早于本次环境快照")
    key = scope(batch.mode, src["home_id"], owner)
    current = served.get("production", {})
    identity = current.get("feed_agent") or current
    if any(
        identity.get(k) != v
        for k, v in (("owner_id", owner), ("source_mode", batch.mode), ("home_id", src["home_id"]))
    ):
        raise ValueError("回读的业主、房源或资料模式与本次生产不符")
    online = catalog_posts(served)
    by_id = {c.event["id"]: c for c in batch.contexts}
    pending = []
    for eid, post in run["posts"].items():
        ctx = by_id[eid]
        draft = run["drafts"][eid]
        expected = restore_reviewed_card(batch, ctx, draft, post)
        actual = {k: v for k, v in online.get(post["id"], {}).items() if k != "recommendation"}
        if actual != expected and actual != published_post(expected):
            raise ValueError(f"{eid} 发布回读不一致，保留旧记录")
        # Separate cited on-card evidence from the full input used for revision checks.
        prepared = with_calendar_math(ctx)
        visible = visible_evidence(evidence_use(draft, prepared), prepared)
        keys = {k: fact_key(f) for k, f in ctx.facts.items() if not f.get("basis")}
        plan = run.get("editorial_plans", {}).get(eid, {})
        watch = safe_snippet(plan.get("next_signal")) if plan.get("selected") else ""
        pending.append(
            {
                "at": at,
                "id": post["id"],
                "revision": post["meta"]["revision"],
                "title": post["title"],
                "topic": ctx.event["topic"],
                "channel": post["channel"],
                "signature": signature(ctx),
                "event_scope": event_scope(ctx),
                "fact_keys": list(keys.values()),
                "shown_keys": [key for k, key in keys.items() if k in visible],
                **({"next_signal": watch} if watch else {}),
                "appointment_keys": appointment_keys(ctx, batch.owners[0]),
                "wire": digest(expected),
            }
        )
    if not pending:
        raise ValueError("空稿不能记成已发布")
    with transaction(memory) as store:
        profile = store.setdefault(key, {"events": [], "explicit": {}})
        history = profile.setdefault("delivered", [])
        latest = {r["id"]: r for r in history}
        added = 0
        for row in pending:
            prior = latest.get(row["id"])
            if prior:
                if row["wire"] == prior["wire"]:
                    prior.setdefault("fact_keys", row["fact_keys"])
                    prior.setdefault("appointment_keys", row["appointment_keys"])
                    continue
                if row["revision"] <= prior["revision"] or timestamp(at) < timestamp(prior["at"]):
                    raise ValueError("旧版本或同版本不同内容，不能覆盖发布历史")
            history.append(row)
            record(store, key, "published", at, row["channel"], row["id"], topic=row["topic"])
            added += 1
        history[:] = sorted(history, key=lambda r: timestamp(r["at"]))[-300:]
    return added


def verify_live(served):
    """Check only the immutable public feed. Never save bootstrap user state."""
    from urllib.request import Request, urlopen

    request = Request(
        "https://keopenday.com/f1/api/bootstrap", headers={"DNT": "1", "Cache-Control": "no-cache"}
    )
    with urlopen(request, timeout=60) as response:
        live = json.load(response)
    if digest(live["posts"]) != digest([published_post(post) for post in served["posts"]]):
        raise ValueError("公网动态与回读版本不一致，未登记")


def main():
    p = argparse.ArgumentParser(description="核对实际发布的内容后提交发布历史")
    for name in ("run", "served", "memory"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--owner", required=True)
    p.add_argument("--at", required=True, help="带时区的发布时刻")
    p.add_argument("--verify-live", action="store_true", help="保留兼容参数，登记前始终核对公网全部动态")
    args = p.parse_args()
    served = json.loads(args.served.read_bytes())
    count = commit(
        args.memory,
        json.loads(args.run.read_bytes()),
        served,
        args.owner,
        args.at,
    )
    print(f"核对完毕，新增 {count} 条发布记录")


if __name__ == "__main__":
    main()
