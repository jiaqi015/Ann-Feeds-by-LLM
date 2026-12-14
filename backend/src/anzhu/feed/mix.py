"""Blend a ranked Agent snapshot into an existing F1 content file."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.shared.schema import (
    LEGACY_CODEX_REVIEW,
    SCHEMA_VERSION,
    passed_evidence_review,
    validate_post,
)
from anzhu.feed.cards import restore_reviewed_card
from anzhu.feed.context import resolve_events, stable_post_id
from anzhu.feed.history import digest
from anzhu.recommendation.ranking import RANK_VERSION, owner_posts, rank
from anzhu.shared.values import timestamp


def catalog_posts(content: dict) -> dict[str, dict]:
    if content.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("动态库的 schema_version 与 F1 不一致")
    posts = {}
    for post in content["posts"]:
        errors = validate_post(post)
        if errors:
            raise ValueError(f"动态 {post.get('id')} 未通过 F1 协议校验：{errors}")
        if post["id"] in posts:
            raise ValueError(f"动态编号重复：{post['id']}")
        posts[post["id"]] = post
    return posts


def blend(base: dict, candidate: dict) -> dict:
    existing = catalog_posts(base)
    additions = catalog_posts(candidate)
    batch = candidate.get("production") or {}
    source_mode = batch.get("source_mode")
    if source_mode not in ("simulated", "verified") or not batch.get("rank_version"):
        raise ValueError("需要动态 Agent 输出的业主快照")

    if source_mode == "simulated" and (base.get("production") or {}).get("source_mode") == "verified":
        raise ValueError("演练批次不能写入核实资料库")
    existing_scope = base.get("production") or {}
    previous = existing_scope.get("feed_agent") or existing_scope
    if (batch.get("owner_bound") or previous.get("owner_bound")) and any(
        previous.get(k) and previous[k] != batch.get(k) for k in ("owner_id", "home_id", "source_mode")
    ):
        raise ValueError("个性化稿与原动态库的业主、房源或资料模式不符，请使用独立候选库")
    new, updated = [], []
    for pid, post in additions.items():
        meta = post["meta"]
        if (
            not passed_evidence_review(post)
            or meta.get("source_mode") != source_mode
            or not post.get("evidence")
        ):
            raise ValueError(f"动态 {pid} 缺少同模式的 Agent 审核记录或证据")
        if pid not in existing:
            new.append(post)
            continue
        previous = existing[pid].get("meta", {})
        if (
            not passed_evidence_review(existing[pid])
            or previous.get("event_id") != meta["event_id"]
            or previous.get("source_mode") != source_mode
        ):
            raise ValueError(f"新卡与存量动态的编号冲突：{pid}")
        if meta["revision"] > previous["revision"]:
            existing[pid] = post
            updated.append(post)

    if not new and not updated:
        return base

    # 新鲜批次可从首条开始，后续两条存量间插一条新卡。
    ordered = list(existing.values())
    mixed = []
    for index, card in enumerate(new):
        start = index * 2
        pair = ordered[start : start + 2]
        mixed.extend([card, *pair] if batch.get("lead_with_new") else [*pair, card])
    mixed.extend(ordered[len(new) * 2 :])

    houses = {house["key"] for house in base.get("houses") or []}
    house_of = dict(base.get("house_of") or {})
    for card in new + updated:
        subject = card["meta"].get("subject_id")
        if subject in houses:
            house_of[card["id"]] = subject
        else:
            house_of.pop(card["id"], None)

    production = {
        **(base.get("production") or {}),
        "published": len(mixed),
        "feed_agent": {
            **batch,
            "inserted_ids": [p["id"] for p in new],
            "updated_ids": [p["id"] for p in updated],
        },
    }
    return {**base, "posts": mixed, "house_of": house_of, "production": production}


def project(
    base: dict, run: dict, owner_id: str, as_of: str | None = None, owner_state: dict | None = None
) -> dict:
    """Rebuild one owner's view from an approved batch without rewriting its cards."""
    source = run["source_records"]
    if (
        digest(source) != run["input_sha256"]
        or source["id"] != run["scenario"]
        or source["mode"] != run["mode"]
        or timestamp(source["as_of"]) != timestamp(run["as_of"])
    ):
        raise ValueError("回放来源与归档批次不一致")
    when = as_of or run["as_of"]
    if timestamp(when) < timestamp(run["as_of"]):
        raise ValueError("读取时间早于本批成稿时间")
    owners = {o["id"]: o for o in source["owners"]}
    if owner_id not in owners or (owner_state is not None and owner_state.get("id") != owner_id):
        raise ValueError("回放需要本批对应的业主状态")
    owner = owner_state if owner_state is not None else owners[owner_id]
    if (
        len(owners) == 1
        and owner != owners[owner_id]
        and any((post.get("meta") or {}).get("format_version") for post in run["posts"].values())
    ):
        raise ValueError("个性化卡片对应的业主资料有变，请重新成卡")
    batch = resolve_events({**source, "as_of": when, "owners": [owner]})

    # Check the saved wire format against the reviewed copy before it enters F1.

    original = resolve_events(source)
    eligible_at_write = {c.event["id"]: c for c in original.contexts}
    for eid, post in run["posts"].items():
        if post.get("meta", {}).get("prov") == LEGACY_CODEX_REVIEW and not post["meta"].get(
            "format_version"
        ):
            continue
        restore_reviewed_card(original, eligible_at_write.get(eid), run["drafts"].get(eid), post)

    existing = catalog_posts(base)
    approved = catalog_posts({"schema_version": SCHEMA_VERSION, "posts": list(run["posts"].values())})
    posts = {}
    for eid, archived in run["posts"].items():
        card_id = archived["id"]
        meta = archived["meta"]
        expected_id = stable_post_id(batch.mode, batch.identifier, eid)
        if (
            card_id != expected_id
            or meta.get("event_id") != eid
            or meta.get("source_mode") != batch.mode
            or not passed_evidence_review(archived)
            or not archived.get("evidence")
        ):
            raise ValueError(f"卡片与审核批次不符：{eid}")
        current = existing.get(card_id)
        if current:
            prior = current["meta"]
            if not passed_evidence_review(current) or any(
                prior.get(k) != meta.get(k) for k in ("event_id", "source_mode")
            ):
                raise ValueError(f"存量卡的来源不同：{eid}")
            if prior["revision"] > meta["revision"]:
                raise ValueError(f"存量卡有更高版本，请使用最新成稿批次：{eid}")
        # --run 选定的是一版已审核的正文与追问。同一事件修订可以有多版编辑稿。
        posts[eid] = archived
        if (
            current
            and "illustration" in current
            and "illustration" not in archived
            and archived.get("chart") is None
            and current["meta"]["revision"] == meta["revision"]
            and all(current.get(k) == archived.get(k) for k in ("title", "lead", "analysis", "why"))
        ):
            posts[eid] = {**archived, "illustration": current["illustration"]}

    eligible = [
        c
        for c in batch.contexts
        if c.event["id"] in posts
        and c.event.get("revision", 1) == posts[c.event["id"]]["meta"]["revision"]
    ]
    ranking = rank(eligible, posts, owner)
    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "posts": owner_posts(posts, ranking),
        "production": {
            "scenario": batch.identifier,
            "source_mode": batch.mode,
            "owner_id": owner_id,
            "home_id": source["home_id"],
            "owner_bound": len(owners) == 1,
            "lead_with_new": source.get("lead_with_new") is True,
            "rank_version": RANK_VERSION,
            "as_of": batch.as_of.isoformat(),
        },
    }
    # 只替换这批已审核卡的展示位置，其他批次和历史卡按原顺序留在信息流。
    retained = {
        **base,
        "posts": [card for pid, card in existing.items() if pid not in approved],
        "house_of": {pid: key for pid, key in base.get("house_of", {}).items() if pid not in approved},
    }
    view = blend(retained, snapshot)
    if not ranking:
        view = {
            **view,
            "production": {
                **view.get("production", {}),
                "published": len(view["posts"]),
                "feed_agent": {**snapshot["production"], "inserted_ids": [], "updated_ids": []},
            },
        }
    return view


def verify_inputs(run, current, memory=None):
    """Only replay the reviewed event set with its current owner, facts and preferences."""
    from anzhu.recommendation.memory import apply_memory

    prior = run["source_records"]
    if len(prior["owners"]) != 1:
        raise ValueError("核对最新环境需要一位业主的独立成稿")
    owner_id = prior["owners"][0]["id"]
    ids = {e["id"] for e in prior["events"]}
    events = [e for e in current["events"] if e["id"] in ids]
    sources = {sid for e in events for sid in e["source_ids"]}
    snapshot = {
        **current,
        "owners": [o for o in current["owners"] if o["id"] == owner_id],
        "events": events,
        "sources": [s for s in current["sources"] if s["id"] in sources],
    }
    if memory is not None:
        snapshot = apply_memory(snapshot, memory, [])
    # Compare only the references used in this run. Other unrelated sources may arrive meanwhile.
    keys = (
        "id",
        "as_of",
        "mode",
        "home_id",
        "subjects",
        "events",
        "owners",
        "editorial_history",
        "lead_with_new",
    )
    if any(digest(prior.get(k)) != digest(snapshot.get(k)) for k in keys) or (
        digest([s for s in prior["sources"] if s["id"] in sources]) != digest(snapshot["sources"])
    ):
        raise ValueError("成稿后业主目标、已发记录或环境发生变化，请基于最新资料重新选题")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="将 Agent 新卡混入当前 F1 动态，保留存量内容和次序")
    parser.add_argument("--base", type=Path, required=True, help="存量 content.json")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--bundle", type=Path, help="增量导入已生成的业主快照")
    inputs.add_argument("--run", type=Path, help="从已审核的 run.json 刷新本批新卡的位置和有效期")
    parser.add_argument("--owner", help="与 --run 配合使用的业主状态 ID")
    parser.add_argument("--owner-state", type=Path, help="这位业主更新后的完整状态 JSON")
    parser.add_argument("--as-of", help="带时区的读取时间，默认取本批成稿时间")
    parser.add_argument("--out", type=Path, required=True, help="新的混排 content.json 路径")
    parser.add_argument("--current-input", type=Path, help="混排前再核对原始事件和业主资料")
    parser.add_argument("--memory", type=Path, help="复核成稿时所用的同一份偏好和发布记录")
    args = parser.parse_args(argv)
    if args.memory and not args.current_input:
        parser.error("--memory 需要同时提供 --current-input")
    if args.current_input and not args.run:
        parser.error("--current-input 需要 --run")
    try:
        if args.out.exists():
            raise FileExistsError(f"输出文件已存在：{args.out}")
        base = json.loads(args.base.read_bytes())
        if args.run:
            if not args.owner:
                raise ValueError("--run 需要指定 --owner")
            latest = json.loads(args.owner_state.read_bytes()) if args.owner_state else None
            run = json.loads(args.run.read_bytes())
            if args.current_input:
                verify_inputs(run, json.loads(args.current_input.read_bytes()), args.memory)
            mixed = project(base, run, args.owner, args.as_of, latest)
        else:
            if args.owner or args.owner_state or args.as_of:
                raise ValueError("更新业主状态或时间需要指定 --run")
            mixed = blend(base, json.loads(args.bundle.read_bytes()))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.out.parent, prefix=".anzhu-feed-") as folder:
            staged = Path(folder) / "content.json"
            staged.write_text(
                json.dumps(mixed, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
            os.link(staged, args.out)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"混排中止 · {exc}\n")
    print(f"动态 {len(base['posts'])} → {len(mixed['posts'])} 条 · {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
