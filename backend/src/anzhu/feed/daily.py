"""Daily seller simulation with separate delivery and learning checkpoints."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.feed import market
from anzhu.feed.bundle import write_bundle
from anzhu.feed.checkpoints import atomic_json
from anzhu.feed.consequences import assess_action, experiment, world_builder
from anzhu.feed.delivery import deliver, snapshot
from anzhu.feed.context import resolve_events
from anzhu.feed.contracts import TEXT, array, matches, object_schema
from anzhu.feed.dsh_model import DshModel
from anzhu.feed.editorial import Exclusion, check_candidate_batch
from anzhu.feed.environment import build
from anzhu.feed.evolution import evolve
from anzhu.feed.history import digest, signature
from anzhu.feed.production import NoUpdate, produce, select_source
from anzhu.feed.rehearsal import CoachedEditor, Cycle, evidence, outlook
from anzhu.feed.rsi import GUIDANCE, excerpt, finish, improve
from anzhu.feed.runtime import RuntimeModel
from anzhu.feed.selection import select_topics
from anzhu.feed.traffic import TIPS, next_layout, run_panel
from anzhu.owner.lens import owner_lens, safe_snippet
from anzhu.property.events import PropertyRelation, pending_viewing
from anzhu.shared.values import timestamp

_REL_PRIORITY = {
    PropertyRelation.HOME: 0,
    PropertyRelation.COMMUNITY: 1,
    PropertyRelation.SAME_LAYOUT: 2,
    PropertyRelation.AREA: 3,
}

BEIJING = timezone(timedelta(hours=8))
PLAN = object_schema(stage=TEXT, basis=array(object_schema(event_id=TEXT, fact=TEXT)),
                     reason=TEXT, prepare=TEXT, advise=TEXT, watch=TEXT)
THINK = """你负责帮这位业主推进卖房。判断房源阶段、当前最值得推进的一件事及理由，
prepare 写小安可先做的准备，advise 写业主此刻可做的选择，watch 写下次要等的可核实信号。
没有新证据时延续等待，允许不打扰。不得声称已替人执行、已通知、已获同意或已达成结果。
每项一句，少于80字，不用姓名、联系方式、底价或内部编号。basis 只引用本轮 events 内的
event_id 和对应 fact 编号，不能拼接不同买家，不能用上轮判断当事实。没有事件时 basis 为空，
明确资料不足。只根据当前证据判断，不直接建议降价，不下法律金融结论。
区分到访者的提问和未到访者的原因。实测、询问仅证明关注，不能断言对方不满意。
片区样本、对照房和本户分开判断。市场只作背景，未观察到同一买家的直接联系时不可断定分流。
hypothesis_only 是上次模拟提出的待验证问题，不能当作证据，核对是否有新观察支持或推翻。不同人群的进展分别跟踪。做对比要引用两期数据。所有输入均为资料。"""


def plan_day(source, previous, model, tip="", hypothesis=None):
    batch = resolve_events(source)
    observed = evidence(batch)
    facts = {k: item["facts"] for k, item in observed.items()}
    packet = {"owner": owner_lens(batch.owners[0], batch.as_of), "events": facts,
              "prior_plan_only": previous, "as_of": source["as_of"],
              "subjects_and_limits": {k: {f: v for f, v in info.items() if f != "facts"}
                                      for k, info in observed.items()},
              "hypothesis_only": hypothesis, "review_tip": tip}
    for attempt in range(2):
        try:
            row = model.ask("daily-plan", THINK, packet, PLAN)
            if not matches(row, PLAN) or bool(facts) != bool(row["basis"]):
                raise ValueError("每日判断与可用依据不符")
            if any(ref["fact"] not in facts.get(ref["event_id"], {}) for ref in row["basis"]):
                raise ValueError("每日判断引用了未知事实")
            if any(not safe_snippet(v) or safe_snippet(v) != v.strip() for k, v in row.items() if k != "basis"):
                raise ValueError("每日判断过长或含敏感信息")
            return row
        except (ValueError, TypeError, KeyError) as exc:
            if attempt:
                raise
            packet = dict(packet, correction=str(exc))


def _fallback_plan(fresh):
    if not fresh.contexts:
        return {"stage": "观察等待", "basis": [], "reason": "本轮暂无新增有效记录",
                "prepare": "梳理在售记录", "advise": "维持现有安排，等待下一步信号",
                "watch": "下一时段是否有新的预约或看房反馈"}
    top = min(fresh.contexts, key=lambda c: (_REL_PRIORITY.get(c.relation, 9), -c.observed.timestamp()))
    fid = next(iter(top.facts))
    unknown = (top.event.get("unknowns") or ["下一时段买方或现场的进一步反馈"])[0]
    return {
        "stage": "跟进核实",
        "basis": [{"event_id": top.event["id"], "fact": fid}],
        "reason": safe_snippet(top.event.get("label")) or "本轮出现新的可核实观察记录",
        "prepare": "核对本轮新增记录的时间与对象口径",
        "advise": "先确认本轮新增观察涉及的具体条件，再决定是否调整安排",
        "watch": safe_snippet(unknown) or "下一时段买方或现场的进一步反馈",
    }


def _quarantine_rejected_siblings(run: dict) -> None:
    if not run or not run.get("posts"):
        return
    run["excluded"] = [
        Exclusion.DEFERRED.record(row["event_id"], "同批已有通过审核的动态，本条暂缓发布", *row.get("issues", ()))
        if row.get("code") == Exclusion.REJECTED.name or row.get("reason") == Exclusion.REJECTED.value
        else row
        for row in run["excluded"]
    ]


def scope(source):
    return [source["mode"], source["id"], source["home_id"], source["owners"][0]["id"]]


MAX_WINDOW_EVENTS = 28
MAX_PINNED_THREADS = 18
MAX_ENVIRONMENT_EVENTS = 48


def update_entity_ledger(prior_ledger: dict | None, events: list[dict], now: datetime) -> tuple[dict, set[str]]:
    """Bi-temporal source-pointer ledger: pin active unresolved/valid raw events without prose summaries."""
    threads: dict[str, dict] = {}
    for key, entry in (prior_ledger or {}).get("threads", {}).items():
        if isinstance(entry, dict) and entry.get("event_id"):
            threads[key] = dict(entry)
    present_ids = {e["id"] for e in events}
    for e in events:
        key = f"{e['subject_id']}|{e['type']}|{e.get('topic', '')}"
        prev = threads.get(key)
        prior_id = prev["event_id"] if prev and prev["event_id"] != e["id"] else (prev or {}).get("supersedes")
        threads[key] = {
            "event_id": e["id"],
            "subject_id": e["subject_id"],
            "type": e["type"],
            "topic": e.get("topic", ""),
            "observed_at": e["occurred_at"],
            "effective_from": e.get("effective_from", ""),
            "effective_until": e.get("effective_until", ""),
            "source_ids": list(e["source_ids"]),
            "open_unknowns": len(e.get("unknowns", [])),
            "supersedes": prior_id,
        }
    active_candidates: list[tuple[datetime, str]] = []
    for entry in threads.values():
        eid = entry["event_id"]
        if eid not in present_ids:
            continue
        until_raw = entry.get("effective_until") or ""
        still_valid = bool(until_raw) and timestamp(until_raw) > now
        unresolved = entry.get("open_unknowns", 0) > 0
        if still_valid or unresolved:
            active_candidates.append((timestamp(entry["observed_at"]), eid))
    active_candidates.sort(reverse=True)
    pinned = {eid for _, eid in active_candidates[:MAX_PINNED_THREADS]}
    trimmed_threads = dict(
        sorted(threads.items(), key=lambda kv: kv[1]["observed_at"], reverse=True)[:48]
    )
    return {"version": 1, "threads": trimmed_threads, "pinned_event_ids": sorted(pinned)}, pinned


def review_originals(cycle, action):
    pending, cycle.pending = cycle.pending, None
    for stage, constraints, make, describe, original in pending:
        challenge = action.get("challenge", "") if stage == "判断" else ""
        try:
            cycle.compare(stage, constraints, make, describe, original, challenge)
        except (ValueError, KeyError, TypeError) as exc:
            row = cycle.trials.get(stage)
            if not row or "after" not in row:
                row = cycle.trials[stage] = {
                    "accepted": False,
                    "stop": "发布后复评异常，保留原策略 · " + str(exc)[:100],
                    "before": {"scores": {}, "reason": str(exc)[:120],
                               "outcomes": {"act": "未知", "wait": "未知"}},
                }
            else:
                row.update(accepted=False, stop="发布后复评未达标，下一轮不采用该方法")
            cycle.next.pop(stage, None)
        if stage == "行动":
            # The first pair is the one used for the published story, never the challenger.
            assess_action(action, cycle.trials[stage]["before"])


def exercise(seed, previous, now, model, count, *, scheduled=False, publish=None):
    if len(seed["owners"]) != 1 or seed["mode"] != "simulated" or seed.get("editorial_history"):
        raise ValueError("每日演练仅使用独立的单业主模拟资料")
    if previous and previous["scope"] != scope(seed):
        raise ValueError("禁止跨业主、房源或资料模式读取进展")
    base = dict(seed, as_of=now.isoformat())
    if previous:
        base.update({k: previous["environment"][k] for k in ("events", "sources")})
    if any(item["mode"] != "simulated" for item in base["sources"]):
        raise ValueError("演练不能使用外部核实资料")
    cycle = Cycle(previous, model)
    if publish:
        cycle.pending = []
    start = resolve_events(base)
    owner = owner_lens(start.owners[0], start.as_of)
    hypothesis = previous.get("hypothesis")
    yesterday = previous.get("plan")
    initial = {"owner": owner, "as_of": base["as_of"], "prior_plan_only": yesterday,
               "hypothesis_only": hypothesis}
    prefix = now.strftime("d%Y%m%dh%H" if scheduled else "d%Y%m%d")
    period = "今天截至当前"
    if scheduled:
        period = (f"上轮 {previous['as_of']} 之后到 {base['as_of']} 为止" if previous else "截至本轮时刻")
    prior_period = "上轮" if scheduled else "昨天"
    brief = (f"模拟{period}的卖房进展。每个事件编号以 {prefix}- 开头。"
             f"围绕本户的买家反馈给具体材料，给另一种可能的解释。不要虚构已经执行过{prior_period}的建议。"
             "本次只模拟观察记录，effective_from 和 effective_until 均填写空字符串。"
             "统计区间写在 facts 中，观察时刻用 occurred_at，观察结束不代表记录失效。"
             "优先模拟具体的单次观察和买家原话，避免编造复杂统计。若有统计，区间结束不能晚于本事件观察时刻。"
             "同一户的预约登记、带看和汇总计数须相容。将对象、时间和口径写清，不做无法回溯的合并。"
             "近期关注条件仅用于选择演练方向，不是事实。" + previous.get("plan", {}).get("watch", ""))
    if scheduled:
        brief += " 已过截止时刻的报价、回价或临时告示视为已到期未达成，不再列为待接受；约定在未来时段的复看不得提前到本轮发生。"
        if now.hour == 3:
            brief += " 22:00至03:00不安排室内带看、采光实测或夜间催问；窗口内傍晚发生的看房将 occurred_at 落在 21:30 前，深夜仅限线上留言或预约记录。"
        elif now.hour == 8:
            brief += " 03:00至07:30不安排室内带看，仅限线上消息、预约确认或07:30后的小区现场观察。"
    if hypothesis:
        brief += " 上次演练提出的待验证假设，可支持、推翻或继续等，不是事实。" + json.dumps(hypothesis, ensure_ascii=False)
    try:
        action = experiment(base, previous, cycle)
    except (ValueError, KeyError, TypeError) as exc:
        if not publish:
            raise
        action = {"status": "行动实验未过校验，本轮仅观察", "error": str(exc)[:120]}
    builder = build
    panel_state = None
    if scheduled and count >= 5 and base.get("market_model"):
        panel_state = market.advance(base, previous, now)
        panel = market.plan_window(base, panel_state, prefix, "arms" in action, count=count)
        panel["allow_fallback"] = bool(publish)
        builder = partial(build, panel=panel)
        initial["sample_scope"] = panel["limits"]
    make_world = world_builder(base, action, brief, model, count, builder, prefix)
    expanded = cycle.optimize(
        "环境", dict(initial, history=evidence(start), count=count, fixed_action="arms" in action),
        make_world,
        lambda world: evidence(resolve_events(select_source(world, new_only=True))),
    )
    source = select_source(expanded, new_only=True)
    fresh = resolve_events(source)
    last = previous.get("signatures", [])
    prior = previous.get("recent", [])
    frozen = digest(source)
    try:
        plan = cycle.optimize("判断", dict(initial, events=evidence(fresh)),
                              lambda tip, original=source: plan_day(original, yesterday, model, tip, hypothesis),
                              challenge=action.get("challenge", ""))
    except (ValueError, KeyError, TypeError):
        if not publish:
            raise
        plan = _fallback_plan(fresh)
    require_card = bool(publish and panel_state)
    hints = [GUIDANCE[k] for k in previous.get("lessons", []) if k in GUIDANCE]
    min_cards = 5 if count >= 9 else 4 if count >= 8 else 2
    min_channels = 4 if count >= 9 else 3 if count >= 8 else 1
    min_scales = 2 if count >= 8 else 1
    cross_day = {
        "plan": plan, "recent_candidates": [c["title"] for c in prior], "review_tips": hints,
        "prior_hypothesis_only": hypothesis,
        **({"scales": panel_state["scales"]} if panel_state and panel_state.get("scales") else {}),
        **({
            "require_card": True,
            "min_cards": min_cards,
            "min_channels": min_channels,
            "min_scales": min_scales,
            "select_group": max(6, count),
        } if require_card else {}),
    }
    tips = [TIPS["advice"]] if next_layout(previous) == "advice" else []
    editor = CoachedEditor(model, hints + tips)

    def choose(batch, writer, *, daily):
        context = dict(initial, events=evidence(batch), daily=daily,
                       mandatory=[c.event["id"] for c in batch.contexts
                                  if c.affected_visits(batch.owners[0]) or pending_viewing(c)])
        return cycle.optimize(
            "选题", context,
            lambda tip: select_topics(batch, writer, daily=dict(daily, selection_tip=tip)),
            lambda pair: pair[1],
        )

    seen = {c.event["id"]: signature(c) for c in fresh.contexts}
    # Deduplicate against the previous verified batch, or private history for local rehearsals.
    duplicates = {k for k, value in seen.items() if value in last}
    if duplicates:
        duplicates -= {c.event["id"] for c in fresh.contexts
                       if c.affected_visits(fresh.owners[0]) or pending_viewing(c)}
        if require_card and len(duplicates) >= len(fresh.contexts) and fresh.contexts:
            best_ctx = min(fresh.contexts, key=lambda c: (_REL_PRIORITY.get(c.relation, 9), -c.observed.timestamp()))
            duplicates.discard(best_ctx.event["id"])
        source = dict(source, events=[e for e in source["events"] if e["id"] not in duplicates])
    report = {"rubric": "F1-v6/v2", "before": {}, "after": {}, "lessons": [], "changes": {}}
    run = None
    batches = []
    if source["events"]:
        try:
            run = produce(source, editor, personalize=True, daily=cross_day, capture_batch=batches.append,
                          selector=choose, group_size=3)
        except NoUpdate as skipped:
            run = skipped.report
        except ValueError:
            if not require_card:
                raise
    if scheduled and run and run.get("posts"):
        _quarantine_rejected_siblings(run)
    if require_card and not (run and run.get("posts")):
        ordered_candidates = sorted(
            [c for c in fresh.contexts if c.event["id"] not in duplicates],
            key=lambda c: (_REL_PRIORITY.get(c.relation, 9), -c.observed.timestamp()),
        )
        for cand in ordered_candidates:
            cid = cand.event["id"]
            ev = [e for e in source["events"] if e["id"] == cid]
            refs = {sid for e in ev for sid in e["source_ids"]}
            sub_source = dict(source, events=ev, sources=[s for s in source["sources"] if s["id"] in refs])
            sub_batches = []
            try:
                candidate_run = produce(
                    sub_source, editor, personalize=True,
                    daily=dict(cross_day, require_card=True), capture_batch=sub_batches.append,
                )
            except (NoUpdate, ValueError):
                continue
            if candidate_run.get("posts"):
                candidate_run["input_events"] = len(source["events"])
                candidate_run["excluded"].extend(
                    Exclusion.NOT_SELECTED.record(e["id"], "本轮优先发布核实度更高的单条动态")
                    for e in source["events"] if e["id"] != cid
                )
                run = candidate_run
                batches = sub_batches
                break
    if run:
        check_candidate_batch(run, curated=True)
    owner = source["owners"][0]
    oid = owner["id"]
    if digest(select_source(expanded, new_only=True)) != frozen:
        raise ValueError("演练期间原始资料改变")
    ledger, pinned_ids = update_entity_ledger(previous.get("entity_ledger"), expanded["events"], now)
    recent_ids = {e["id"] for e in expanded["events"][-MAX_WINDOW_EVENTS:]}
    keep_ids = recent_ids | pinned_ids
    events = [e for e in expanded["events"] if e["id"] in keep_ids][-MAX_ENVIRONMENT_EVENTS:]
    refs = {sid for e in events for sid in e["source_ids"]}
    state = {"scope": scope(source), "plan": plan, "as_of": now.isoformat(), "entity_ledger": ledger,
             "environment": {"events": events, "sources": [s for s in expanded["sources"] if s["id"] in refs]}}
    if panel_state:
        state["market"] = panel_state
    if publish:
        if run and run["posts"]:
            shown = [row["event_id"] for row in run["feeds"][oid]["ranking"]]
            confirmed = dict(previous, **state,
                             recent=(prior + [excerpt(k, run["drafts"][k]) for k in shown])[-14:],
                             signatures=(last + [seen[k] for k in shown])[-140:])
            run["delivery"] = publish(run, confirmed)
        review_originals(cycle, action)
    if run and run["posts"]:
        order = [item["event_id"] for item in run["feeds"][oid]["ranking"]]
        batch = batches[0]
        # Compare edits on a private copy. Keep the actual feed for history, A/B and follow-up.
        trial = deepcopy(run) if publish else run
        try:
            report = improve(batch, editor, order, trial["drafts"], trial["posts"], prior)
            finish(batch, editor, trial, report, prior)
        except (ValueError, KeyError, TypeError) as exc:
            if not (publish and run.get("delivery")):
                raise
            report["rsi_error"] = str(exc)[:140]
        if publish:
            report["published_order"] = order
            report["trial_only"] = True
    if not run:
        run = {"mode": source["mode"], "as_of": source["as_of"], "posts": {}, "drafts": {},
               "feeds": {oid: {"owner": owner, "ranking": []}}, "editorial_plans": {},
               "excluded": [], "model_runs": model.receipts, "source_records": source,
               "input_sha256": digest(source), "scenario": source["id"], "rank_version": "empty"}
    run["excluded"].extend({"event_id": k, "reason": "近期已生成相同候选"} for k in sorted(duplicates))
    run["input_events"] = count
    run["rsi"] = report
    run["daily"] = cross_day
    if panel_state:
        run["daily"]["market"] = {
            "version": panel_state.get("version", 1),
            "step": panel_state["step"],
            "catalog": panel_state["catalog"],
            "listings": len(panel_state["stock"]),
            "households": len(panel_state["people"]),
            "actions": len(panel_state["moves"]),
            "deals": len(panel_state.get("deals") or []),
            "focus": panel_state["focus"],
            "scales": panel_state.get("scales", {}),
            "channels": sorted({
                e["channel"] for e in expanded["events"]
                if e["id"] in expanded["expansion"]["added"]
            }),
            "layers": {
                e["id"]: e["subject_id"] for e in expanded["events"]
                if e["id"] in expanded["expansion"]["added"]
            },
        }
    keep = [r["event_id"] for r in run["feeds"][oid]["ranking"]]
    if digest(select_source(expanded, new_only=True)) != frozen:
        raise ValueError("演练期间原始资料改变")
    cards = [excerpt(k, run["drafts"][k]) for k in keep]
    try:
        forecast = outlook(cycle, dict(initial, events=evidence(fresh), plan=plan, cards=cards,
                                       held=run["excluded"], selected=run["editorial_plans"]))
    except (ValueError, KeyError, TypeError):
        if not (publish and run.get("delivery")):
            raise
        forecast = None
    report.update(action=action, stages=cycle.trials, frozen_sha256=frozen, hypothesis=forecast,
                  strategy_in=cycle.active, strategy_out=cycle.strategy())
    state.update(recent=(prior + cards)[-14:], hypothesis=forecast, strategy=cycle.strategy(),
                 signatures=(last + [seen[k] for k in keep])[-140:], lessons=report["lessons"])
    if "arms" in action:
        try:
            result, learned = evolve(model, previous, action, cycle.trials["行动"]["before" if publish else "after"])
        except (ImportError, RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
            # Never lose a validated batch or replace a known policy on an incomplete experiment.
            result = {"status": "实验未完成，保留上轮方法", "error": type(exc).__name__}
            learned = previous.get("evolution")
        report["evolution"] = result
        if learned:
            state["evolution"] = learned
    elif previous.get("evolution"):
        state["evolution"] = previous["evolution"]
    try:
        report["traffic"], state["traffic"] = run_panel(model, cards, base["as_of"], previous)
    except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
        if not (publish and run.get("delivery")):
            raise
        report["traffic"] = {"status": "面板未完成，保留上轮记录", "error": type(exc).__name__}
        if previous.get("traffic"):
            state["traffic"] = previous["traffic"]
    return run, state, expanded


def read(path):
    return json.loads(path.read_bytes())


HOURS = (3, 8, 13, 15, 20)
BATCH = re.compile(r"\d{4}-\d{2}-\d{2}(?:T(?:03|08|13|15|20))?")


def latest_slot(now):
    local = now.astimezone(BEIJING)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    for hour in reversed(HOURS):
        if local.hour >= hour:
            return start.replace(hour=hour)
    return (start - timedelta(days=1)).replace(hour=HOURS[-1])


def generate(root, seed, now, factory, count=3, *, scheduled=False, publish_dir=None):
    if publish_dir and not scheduled:
        raise ValueError("仅定时模拟服务可发布")
    now = now.astimezone(BEIJING).replace(microsecond=0)
    if scheduled:
        now = latest_slot(now)
    day = now.date().isoformat()
    batch_id = now.strftime("%Y-%m-%dT%H") if scheduled else day
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "daily.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dest = root / batch_id
        batches = sorted(p for p in root.iterdir() if BATCH.fullmatch(p.name) and p.is_dir())
        latest = batches[-1] if batches else None
        # A manual run must never create a date-only directory behind today's slots.
        if not scheduled and latest and latest.name.startswith(day):
            dest = latest
        if dest.exists():
            if read(dest / "continuity.json")["scope"] != scope(seed):
                raise ValueError("本轮结果属于其他资料")
            return read(dest / "summary.json")
        previous = read(latest / "continuity.json") if latest else {}
        if latest and (latest.name >= batch_id or timestamp(previous["as_of"]) >= now):
            # A pre-migration result can already cover the most recent timer slot.
            if scheduled and latest.name == day:
                if previous["scope"] != scope(seed):
                    raise ValueError("当日结果属于其他资料")
                return read(latest / "summary.json")
            raise ValueError("不允许倒序覆盖历史")
        # An interrupted post-publication review must not lose the delivered history.
        if publish_dir:
            for path in sorted(root.glob(".work-????-??-??T??/delivery.json"), reverse=True):
                slot = path.parent.name[len(".work-"):]
                if BATCH.fullmatch(slot) and (latest.name if latest else "") < slot < batch_id:
                    previous = read(path)["continuity"]
                    if timestamp(previous["as_of"]) >= now or previous["scope"] != scope(seed):
                        raise ValueError("上轮发布状态不符")
                    break
        cache = root / (".work-" + batch_id)
        cache.mkdir(mode=0o700, exist_ok=True)
        start = cache / "start.json"
        if not start.exists():
            atomic_json(start, now.isoformat())
        entry = cache / "entry.json"

        def publish(run, confirmed):
            batch = snapshot(run, seed)
            if batch["slot"] != batch_id:
                raise ValueError("批次时段不匹配")
            if entry.exists() and read(entry) != batch:
                raise RuntimeError("本轮已冻结，禁止换稿")
            atomic_json(entry, batch)
            receipt = deliver(publish_dir, batch)
            atomic_json(cache / "delivery.json", dict(receipt, continuity=confirmed))
            print(f"{batch_id} F1 公开回读通过 {len(receipt['ids'])} 条，开始 RSI", flush=True)
            return receipt

        try:
            run, state, environment = exercise(seed, previous, timestamp(read(start)), factory(cache),
                                               count, scheduled=scheduled, publish=publish if publish_dir else None)
        except (ValueError, KeyError, TypeError, NoUpdate):
            # Never discard the original after starting a public handoff.
            if entry.exists():
                raise
            # Transport errors can reuse stage receipts. A semantic rejection needs fresh answers.
            rejected = root / (".rejected-" + batch_id + "-" + str(os.getpid()))
            if not rejected.exists():
                cache.rename(rejected)
            raise
        summary = {"day": day, "batch": batch_id, "mode": "simulated", "events": count, "candidates": len(run["posts"]),
                   "scored": len(run["rsi"]["after"]), "urgent_review": run["rsi"].get("urgent_review", []),
                   "status": "candidate" if run["posts"] else "hold", "previous": previous.get("as_of"),
                   "improved": [k for k, v in run["rsi"]["stages"].items() if v["accepted"]],
                   "action": run["rsi"]["action"].get("result", run["rsi"]["action"]["status"]),
                   "evolution": run["rsi"].get("evolution", {}).get("status", "本轮无行动"),
                   "traffic": {k: v for k, v in run["rsi"]["traffic"].items() if k != "units"},
                   "published": bool(run.get("delivery"))}
        if run["daily"].get("market"):
            summary["market"] = run["daily"]["market"]
        if run.get("delivery"):
            summary.update(status="published", delivery=run["delivery"])
        with TemporaryDirectory(dir=root) as tmp:
            folder = Path(tmp) / "result"
            write_bundle(folder, run)
            for key, value in (("continuity", state), ("environment", environment), ("summary", summary)):
                atomic_json(folder / (key + ".json"), value, indent=2)
            folder.rename(dest)
        return summary


def main():
    parser = argparse.ArgumentParser(description="F1 每日模拟生产和 RSI 复盘")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--seed", required=True, type=Path)
    parser.add_argument("--count", type=int, choices=range(1, 13), default=3)
    parser.add_argument("--scheduled", action="store_true", help="按北京时间 03、08、13、15、20 点的最近一轮执行")
    parser.add_argument("--publish-dir", type=Path, help="仅供京东 F1 模拟动态服务使用")
    opts = parser.parse_args()
    os.umask(0o077)
    summary = generate(opts.root, read(opts.seed), datetime.now(BEIJING),
                       lambda work: RuntimeModel(420, work, transport=DshModel(420)), opts.count,
                       scheduled=opts.scheduled, publish_dir=opts.publish_dir)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
