"""Produce a ranked owner batch from a source snapshot using an injected model."""

from __future__ import annotations

from anzhu.shared.schema import passed_evidence_review, validate_post
from anzhu.feed.cards import formatted_field
from anzhu.feed.context import resolve_events, stable_post_id
from anzhu.feed.contracts import TextModel
from anzhu.feed.editorial import deliberately_skipped
from anzhu.feed.history import digest, filter_delivered_events
from anzhu.recommendation.ranking import RANK_VERSION, rank
from anzhu.feed.review import review_edits, write_and_review
from anzhu.feed.selection import select_topics
from anzhu.feed.validation import FIELDS


class NoUpdate(Exception):
    """A valid editorial outcome. No replacement bundle may be written."""

    def __init__(self, report):
        self.report = report
        self.excluded = report["excluded"]
        super().__init__(f"本次没有值得更新的动态，保留原版。{self.excluded}")


def produce(
    source: dict,
    model: TextModel,
    previous: dict | None = None,
    *,
    edits: dict | None = None,
    personalize: bool = False,
    daily: dict | None = None,
    capture_batch=None,
    selector=select_topics,
    group_size: int = 8,
) -> dict:
    batch = resolve_events(source)
    if len(batch.owners) == 1 and (personalize or source.get("editorial_history")):
        batch = filter_delivered_events(batch, source.get("editorial_history", []))
    fingerprint = digest(source)
    if previous is not None and edits is not None:
        raise ValueError("复用旧文和提交整批编辑稿只能选一个")
    selections = {}
    revision_log = {}
    if personalize and edits is None and previous is None:
        batch, selections = selector(batch, model, daily=daily)
    articles = None
    if previous is not None:
        if (
            previous.get("input_sha256") != fingerprint
            or previous.get("mode") != batch.mode
            or previous.get("scenario") != batch.identifier
        ):
            raise ValueError("复用正文需要同一批原始资料及业主上下文")
        articles = {}
        for ctx in batch.contexts:
            eid = ctx.event["id"]
            prior = previous["posts"].get(eid)
            draft = previous["drafts"].get(eid)
            meta = (prior or {}).get("meta", {})
            if (
                not prior
                or not draft
                or validate_post(prior)
                or not passed_evidence_review(prior)
                or meta.get("source_mode") != batch.mode
                or prior["id"] != stable_post_id(batch.mode, batch.identifier, eid)
                or meta.get("revision") != ctx.event.get("revision", 1)
                or any(prior[k] != formatted_field(draft, k) for k in FIELDS)
            ):
                raise ValueError(f"缺少可复用的已审正文：{eid}")
            articles[eid] = draft
    if edits is not None:
        if edits.get("input_sha256") != fingerprint:
            raise ValueError("编辑稿与原始资料不匹配")
        posts, drafts, review_exclusions = review_edits(batch, model, edits)
    else:
        posts, drafts, review_exclusions = write_and_review(
            batch, model, articles, history=revision_log, group_size=group_size
        )
    excluded = batch.excluded + list(review_exclusions.values())
    report = {
        "scenario": batch.identifier,
        "mode": batch.mode,
        "as_of": batch.as_of.isoformat(),
        "input_events": len(source["events"]),
        "rank_version": RANK_VERSION,
        "source_records": source,
        "input_sha256": fingerprint,
        "posts": posts,
        "drafts": drafts,
        "excluded": excluded,
        "contexts": {c.event["id"]: c.packet() for c in batch.contexts},
        "feeds": {
            owner["id"]: {"owner": owner, "ranking": rank(batch.contexts, posts, owner)}
            for owner in batch.owners
        },
        "revision_log": revision_log,
        "model_runs": model.receipts,
        "editorial_plans": selections,
    }
    if not posts:
        if (
            excluded
            and len(excluded) == len(source["events"])
            and all(map(deliberately_skipped, excluded))
        ):
            raise NoUpdate(report)
        raise ValueError(f"本批没有通过审核的动态。{excluded}")
    if capture_batch is not None:
        capture_batch(batch)
    return report


def select_source(data, owner_id=None, new_only=False, event_id=None):
    if owner_id:
        owners = [o for o in data["owners"] if o["id"] == owner_id]
        if len(owners) != 1:
            raise ValueError("业主不在当前资料中或编号冲突")
        data = {**data, "owners": owners}
    if new_only:
        expansion = data.get("expansion", {})
        if (
            expansion.get("version") != 1
            or expansion.get("review") != "pass"
            or data.get("mode") != "simulated"
        ):
            raise ValueError("只新增模式须使用已审核的扩写包，独立外部资料请直接指定 --input")
        from anzhu.feed.context import fingerprint

        if expansion.get("sha256") != fingerprint(data):
            raise ValueError("环境包在审核后被修改，请重新生成或单独提供有来源的原始资料")
        added = expansion.get("added", [])
        events = [e for e in data["events"] if e["id"] in added]
        if (
            not events
            or len(set(added)) != len(added)
            or len(events) != len(added)
            or {e["id"] for e in events} != set(added)
        ):
            raise ValueError("需要完整的新增事件清单")
    if event_id or new_only:
        if not new_only:
            events = data["events"]
        if event_id:
            events = [e for e in events if e["id"] == event_id]
            if not events:
                raise ValueError("事件编号不存在或不在本次新增清单")
        refs = {sid for e in events for sid in e["source_ids"]}
        data = {**data, "events": events, "sources": [s for s in data["sources"] if s["id"] in refs]}
    return data
