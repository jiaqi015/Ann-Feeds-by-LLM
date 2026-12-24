"""End-to-end checks for the simulated comparison pool and the DSH handoff."""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from anzhu.feed import daily, market
from anzhu.feed.context import resolve_events
from anzhu.feed.history import digest
from anzhu.feed.production import select_source
from anzhu.shared.values import timestamp
from test_daily import Trial

SEED = Path(__file__).resolve().parents[1] / "examples/feed_agent/daily.json"
START = timestamp("2026-12-23T03:00:00+08:00")


def test_thirty_days_are_scoped_reproducible_and_reconciled():
    seed = daily.read(SEED)
    previous = {"as_of": "2026-12-22T13:00:00+08:00"}
    pool, areas, local = market.layout(seed)
    assert len(areas) == 9 and len(pool) == 60 and "mine" not in pool and "peer" not in pool
    assert pool["peer-1"]["ask"] == 665
    visited, actions, switches = set(), set(), set()
    regimes, weathers, meso_phases = set(), set(), set()
    for i in range(150):
        at = START + timedelta(days=i // 3, hours=(0, 5, 10)[i % 3])
        before = digest(previous)
        state = market.advance(seed, previous, at)
        assert digest(previous) == before
        assert state == market.advance(seed, previous, at)
        assert state["step"] == i + 1 and state["start"] == previous["as_of"]
        assert set(state["scales"]) == {"macro", "meso", "micro"}
        regimes.add(state["macro"]["credit_regime"])
        weathers.add(state["micro"]["weather"])
        meso_phases.update(ev["phase"] for ev in state["meso"]["active_events"])
        stock, moves = state["stock"], state["moves"]
        assert len(state["people"]) == 96 and len(stock) == 60
        assert len({m["group"] for m in moves}) == len(moves)
        assert 40 <= sum(v["open"] for v in stock.values()) <= 60
        visited.update(state["focus"])
        assert [pool[k]["community_id"] == local for k in state["focus"]] == [True, False]
        people = {p["id"]: p for p in state["people"]}
        for m in moves:
            actions.add(m["action"])
            key = m["subject"]
            assert stock[key]["open"] and stock[key]["ask"] <= people[m["group"]]["budget"]
            if m["switched_from"]:
                switches.add(key)
                assert m["switched_from"] != key
            if at.hour == 8:
                assert m["action"] not in ("到访", "复看")
            if m["action"] in ("复看", "书面出价", "撤回出价", "谈妥成交"):
                assert m["previous"] == {
                    "复看": "到访", "书面出价": "复看", "撤回出价": "书面出价", "谈妥成交": "书面出价",
                }[m["action"]]
            if i:
                old = previous["market"]["people"][int(m["group"][1:])]
                assert old["history"].get(key) == m["previous"]
        events, sources = zip(*market.observations(seed, state, "test"))
        batch = resolve_events(dict(seed, as_of=at.isoformat(), events=events, sources=sources))
        assert len(batch.contexts) == 3 and not batch.excluded
        facts = {f["label"]: f["value"] for f in sources[0]["facts"]}
        assert facts["本轮有动作的客户"] == len(moves)
        for kind, n in Counter(m["action"] for m in moves).items():
            if kind == "谈妥成交":
                assert facts["本轮谈妥成交"] == n
            else:
                assert facts["本轮" + kind] == n
        rich_events, rich_sources = zip(*market.observations(seed, state, "rich", count=8))
        rich_batch = resolve_events(dict(seed, as_of=at.isoformat(), events=rich_events, sources=rich_sources))
        assert len(rich_batch.contexts) == 5 and not rich_batch.excluded
        assert {c.event["channel"] for c in rich_batch.contexts} == {"相似房动态", "卖房策略", "营销推广", "交易政策"}
        v3_events, v3_sources = zip(*market.observations(seed, state, "v3", count=9))
        v3_batch = resolve_events(dict(seed, as_of=at.isoformat(), events=v3_events, sources=v3_sources))
        assert len(v3_batch.contexts) == 6 and not v3_batch.excluded
        assert {c.event["scope"] for c in v3_batch.contexts} == {"市场", "房源"}
        previous = dict(as_of=state["as_of"], market=state)
    assert visited == set(pool) and switches
    assert len(regimes) >= 3 and len(weathers) >= 4 and meso_phases == {1, 2, 3}
    assert set(market.STEPS) | {"取消约看", "撤回出价"} <= actions


def test_market_rejects_corrupt_or_unrelated_state():
    seed = daily.read(SEED)
    state = market.advance(seed, {}, START)
    old = dict(as_of=state["as_of"], market=state)
    with pytest.raises(ValueError, match="倒序"):
        market.advance(seed, old, START)
    with pytest.raises(ValueError, match="隔离"):
        market.advance(dict(seed, mode="verified"), old, START + timedelta(hours=5))
    next(s for s in seed["subjects"] if s.get("kind") == "peer")["ask"] += 20
    with pytest.raises(ValueError, match="存档"):
        market.advance(seed, old, START + timedelta(hours=5))


class Panel(Trial):
    def __init__(self, *, fixed=False, publish=False):
        super().__init__(skip=not publish)
        self.fixed = fixed
        self.probes = []
        self.seen = []

    def ask(self, stage, prompt, data, schema):
        self.seen.append(stage)
        if stage == "action-design" and self.fixed:
            return dict(choice="行动", event_id=next(iter(data["events"])), action="发一次确认",
                        subject="原定看房的买家", condition="约看时段不变", target="确认到访", harm="取消预约")
        if stage in ("action-act", "action-wait"):
            return dict(broker="记录回复", buyer="确认到访" if stage == "action-act" else "等待线私有结果",
                        unknown="能否准时", response="明确回复")
        if stage == "rsi-action":
            return dict(scores=dict(可比=4, 可信=4, 判别=4), reason="已核对", outcomes=dict(act="达标", wait="未知"))
        if stage == "rsi-observe":
            raise RuntimeError("测试不执行 GEPA")
        if stage == "simulate":
            self.probes.append(deepcopy(data))
            rows = []
            for s in data["subjects"]:
                home = s["id"] == "mine"
                scope = "房源" if home else "片区" if s["id"] == "community" else "市场"
                prefix = timestamp(data["as_of"]).strftime("d%Y%m%dh%H-")
                rows.append(dict(id=prefix + s["id"], subject_id=s["id"], scope=scope,
                                 occurred_at=data["as_of"], label="观察", topic="带看", type="viewing",
                                 channel="买家带看" if home else "小区生活", source_label="模拟观察",
                                 effective_from="", effective_until="", appointment_entry="", unknowns=["待确认"],
                                 observe=True, positive=False, comparison=None,
                                 facts=[dict(id="at", label="时点", value=data["as_of"], unit=""),
                                        dict(id="detail", label="到访反馈", value="次卧待复尺" if home else "人行可通行", unit="")]))
            return {"events": rows}
        if stage == "environment-review":
            assert "不含本户" in data["sample_scope"]
            return {"issues": []}
        if stage == "daily-plan":
            data = deepcopy(data)
            assert len(data["events"]) >= 5
            key = next(k for k in data["events"] if k.endswith(("-mine", "-action")))
            data["events"] = {key: data["events"][key]}
        if stage == "select":
            cards = []
            must = bool(data.get("correction"))
            for event in data["events"]:
                original = self.skip
                pick = event["event_id"].endswith(
                    ("-mine", "-fallback-mine", "-action", "-local", "-exposure", "-strategy", "-policy", "-macro")
                )
                self.skip = (original and not must) or not pick
                row = super().ask(stage, prompt, dict(data, events=[event]), schema)
                self.skip = original
                cards.extend(row["cards"])
            return dict(cards=cards, overlaps=[])
        return super().ask(stage, prompt, data, schema)


def test_five_inputs_before_publication_and_next_action_without_overwriting_market(tmp_path, monkeypatch):
    seed = daily.read(SEED)
    first = Panel(publish=True)
    second = Panel(fixed=True)
    public = tmp_path / "public"
    public.mkdir()
    checked = []

    def deliver(folder, batch):
        active = second if checked else first
        assert "rsi-world" not in active.seen and "review" in active.seen
        assert len(batch["posts"]) >= 2 and "households" not in str(batch)
        checked.append(batch["slot"])
        return dict(ids=[p["id"] for p in batch["posts"]], slot=batch["slot"])

    monkeypatch.setattr(daily, "deliver", deliver)
    root = tmp_path / "batches"
    result = daily.generate(root, seed, START, lambda _: first, 5, scheduled=True, publish_dir=public)
    assert result["events"] == 5 and result["candidates"] == 2 and result["published"]
    assert result["market"]["listings"] == 60 and len(result["market"]["layers"]) == 5
    assert checked == [result["batch"]]
    assert daily.generate(root, seed, START, Mock(side_effect=AssertionError), 5,
                          scheduled=True, publish_dir=public) == result
    prev = daily.read(root / result["batch"] / "continuity.json")
    receipt = daily.read(root / (".work-" + result["batch"]) / "delivery.json")
    assert prev["market"] == receipt["continuity"]["market"]
    later = daily.generate(root, seed, START + timedelta(hours=5), lambda _: second, 5,
                           scheduled=True, publish_dir=public)
    assert later["market"]["step"] == 2 and later["status"] == "published" and len(checked) == 2
    assert later["candidates"] >= 2 and later["published"]
    assert second.probes[0]["requested_count"] == 1 and first.probes[0]["requested_count"] == 2
    assert [s["id"] for s in second.probes[0]["subjects"]] == ["community"]
    assert "等待线私有结果" not in str(second.probes)
    stored = daily.read(root / later["batch"] / "environment.json")
    new = select_source(stored, new_only=True)
    assert len(new["events"]) == 5
    assert len({e["subject_id"] for e in new["events"]}) == 5
    assert "等待线私有结果" not in str(new)
    assert any(e["id"].endswith("-action") for e in new["events"])


@pytest.mark.parametrize("bad", ["time", "subject", "prefix", "scope"])
def test_invalid_generated_record_is_retried_without_resampling_competitors(bad):
    seed = daily.read(SEED)

    class Retry(Panel):
        def ask(self, stage, *args):
            result = super().ask(stage, *args)
            if stage == "simulate" and len(self.probes) == 1:
                row = result["events"][0]
                row.update({"time": dict(occurred_at="2026-12-21T08:00:00+08:00"),
                            "subject": dict(subject_id="peer"), "prefix": dict(id="other"),
                            "scope": dict(scope="市场")}[bad])
            return result

    model = Retry()
    _, state, _ = daily.exercise(seed, {}, START, model, 5, scheduled=True)
    assert state["market"]["step"] == 1 and len(model.probes) == 2
    assert model.probes[1]["previous_errors"] and model.probes[0]["recent"] == model.probes[1]["recent"]


def test_pseudo_units_bad_comparisons_and_sibling_rejection_do_not_drop_round(tmp_path, monkeypatch):
    from anzhu.feed.editorial import Exclusion
    from anzhu.property.events import display

    assert display({"value": "2026-12-24T18:00:00+08:00", "unit": "时间"}) == "2026-12-24 18:00"
    assert display({"value": "2026-12-23T19:00:00+08:00至2026-12-23T19:30:00+08:00", "unit": "时段"}) == (
        "2026-12-23 19:00至2026-12-23 19:30"
    )
    assert display({"value": "华清嘉园南门车行入口", "unit": "文本"}) == "华清嘉园南门车行入口"
    assert display({"value": "2026-12-24", "unit": ""}) == "2026-12-24"
    assert display({"value": 665, "unit": "万元"}) == "665 万元"

    seed = daily.read(SEED)

    class MessySim(Panel):
        def ask(self, stage, *args):
            res = super().ask(stage, *args)
            if stage == "simulate":
                res["events"][0]["comparison"] = {
                    "caption": "无效对照", "before": "missing-id", "after": "detail",
                    "before_label": "上次", "after_label": "本次",
                }
                res["events"][0]["facts"][0]["unit"] = "时间"
            return res

    model = MessySim(publish=True)
    public = tmp_path / "public"
    public.mkdir()
    monkeypatch.setattr(daily, "deliver", lambda folder, batch: {"ids": [p["id"] for p in batch["posts"]], "slot": batch["slot"]})
    summary = daily.generate(tmp_path / "batches", seed, START, lambda _: model, 5, scheduled=True, publish_dir=public)
    assert summary["published"] and summary["candidates"] >= 2

    fake_run = {
        "input_events": 3,
        "posts": {"good": {"id": "feed-good"}},
        "excluded": [
            Exclusion.REJECTED.record("bad-sibling", "title 越界"),
            Exclusion.NOT_SELECTED.record("skipped", "略过"),
        ],
    }
    daily._quarantine_rejected_siblings(fake_run)
    daily.check_candidate_batch(fake_run, curated=True)
    assert fake_run["excluded"][0]["code"] == "DEFERRED"


def test_panel_fallback_survives_exhausted_simulation_rounds(tmp_path, monkeypatch):
    seed = daily.read(SEED)

    class BrokenSim(Panel):
        def ask(self, stage, *args):
            if stage == "simulate":
                return {"events": []}
            return super().ask(stage, *args)

    public = tmp_path / "public"
    public.mkdir()
    monkeypatch.setattr(daily, "deliver", lambda folder, batch: {"ids": [p["id"] for p in batch["posts"]], "slot": batch["slot"]})
    summary = daily.generate(tmp_path / "batches", seed, START, lambda _: BrokenSim(publish=True), 5,
                             scheduled=True, publish_dir=public)
    assert summary["published"] and summary["candidates"] >= 1
    env = daily.read(tmp_path / "batches" / summary["batch"] / "environment.json")
    assert env["expansion"].get("fallback") is True and len(env["expansion"]["added"]) == 5


def test_legacy_peer_continuity_upgrades_cleanly_to_market_panel(tmp_path, monkeypatch):
    seed = daily.read(SEED)
    legacy_at = "2026-12-24T08:00:00+08:00"
    legacy_prev = {
        "scope": daily.scope(seed),
        "as_of": legacy_at,
        "plan": {
            "stage": "跟进", "basis": [{"event_id": "d20261224h08-mine", "fact": "f1"}],
            "reason": "刚完成带看", "prepare": "核对厨房排烟记录",
            "advise": "先确认买家复看意向", "watch": "买家是否提出复看时段",
        },
        "environment": {
            "events": [
                {
                    "id": "d20261224h08-peer", "subject_id": "peer", "scope": "房源", "type": "offer",
                    "label": "另一套两居出价", "topic": "相似房竞争", "channel": "相似房动态",
                    "occurred_at": legacy_at, "effective_from": "", "effective_until": "",
                    "appointment_entry": "", "positive": False, "observe": True, "unknowns": ["卖方待回"],
                    "comparison": None, "source_ids": ["sim-d20261224h08-peer"],
                },
                {
                    "id": "d20261224h08-mine", "subject_id": "mine", "scope": "房源", "type": "viewing",
                    "label": "本房看房反馈", "topic": "带看反馈", "channel": "买家带看",
                    "occurred_at": legacy_at, "effective_from": "", "effective_until": "",
                    "appointment_entry": "", "positive": False, "observe": True, "unknowns": ["是否复看"],
                    "comparison": None, "source_ids": ["sim-d20261224h08-mine"],
                },
            ],
            "sources": [
                {
                    "id": "sim-d20261224h08-peer", "subject_id": "peer", "observed_at": legacy_at,
                    "mode": "simulated", "label": "模拟记录", "reference": "Codex 虚构素材/d20261224h08-peer",
                    "facts": [{"id": "f1", "label": "书面出价", "value": 658, "unit": "万元"},
                              {"id": "f2", "label": "状态", "value": "待卖方确认", "unit": ""}],
                },
                {
                    "id": "sim-d20261224h08-mine", "subject_id": "mine", "observed_at": legacy_at,
                    "mode": "simulated", "label": "模拟记录", "reference": "Codex 虚构素材/d20261224h08-mine",
                    "facts": [{"id": "f1", "label": "反馈", "value": "关注厨房排烟", "unit": ""},
                              {"id": "f2", "label": "到场人数", "value": 2, "unit": "人"}],
                },
            ],
        },
    }
    batches = tmp_path / "batches"
    (batches / "2026-12-24T08").mkdir(parents=True)
    daily.atomic_json(batches / "2026-12-24T08/continuity.json", legacy_prev)
    public = tmp_path / "public"
    public.mkdir()
    monkeypatch.setattr(daily, "deliver", lambda folder, batch: {"ids": [p["id"] for p in batch["posts"]], "slot": batch["slot"]})
    summary = daily.generate(
        batches, seed, timestamp("2026-12-24T13:00:00+08:00"),
        lambda _: Panel(publish=True), 5, scheduled=True, publish_dir=public,
    )
    assert summary["batch"] == "2026-12-24T13" and summary["published"] and summary["candidates"] >= 2
    assert summary["market"]["step"] == 1 and summary["market"]["listings"] == 60


def test_eight_inputs_v2_covers_all_six_channels_and_migrates_v1_continuity(tmp_path, monkeypatch):
    from anzhu.shared.daily_feed import check_snapshot

    seed = daily.read(SEED)
    v1_at = "2026-12-24T13:00:00+08:00"
    v1_prev = {
        "scope": daily.scope(seed),
        "as_of": v1_at,
        "plan": {
            "stage": "跟进", "basis": [{"event_id": "d20261224h13-local", "fact": "f1"}],
            "reason": "对照房调价", "prepare": "核对本房优势", "advise": "维持报价观察", "watch": "买方复看响应",
        },
        "environment": {"events": [], "sources": []},
        "market": {
            "catalog": "legacy-v1-catalog",
            "step": 1,
            "start": "2026-12-24T08:00:00+08:00",
            "as_of": v1_at,
            "stock": {
                "peer-1": {"ask": 660, "open": True, "featured": 1},
                "metro-1": {"ask": 513, "open": True, "featured": 1},
            },
            "people": [
                {"id": "g00", "want": "近地铁", "area": "bridge", "budget": 660, "target": None, "history": {}},
                {"id": "g01", "want": "安静", "area": "garden", "budget": 580, "target": None, "history": {}},
            ],
            "changes": {},
            "moves": [],
            "focus": ["peer-1", "metro-1"],
        },
    }
    batches = tmp_path / "batches"
    (batches / "2026-12-24T13").mkdir(parents=True)
    daily.atomic_json(batches / "2026-12-24T13/continuity.json", v1_prev)
    public = tmp_path / "public"
    public.mkdir()
    delivered_batches = []

    def deliver_check(folder, batch):
        check_snapshot(batch)
        delivered_batches.append(batch)
        return {"ids": [p["id"] for p in batch["posts"]], "slot": batch["slot"]}

    monkeypatch.setattr(daily, "deliver", deliver_check)
    model = Panel(publish=True)
    summary = daily.generate(
        batches, seed, timestamp("2026-12-25T03:00:00+08:00"),
        lambda _: model, 8, scheduled=True, publish_dir=public,
    )
    assert summary["published"] and summary["events"] == 8 and summary["candidates"] == 5
    assert summary["market"]["version"] == 3 and summary["market"]["step"] == 2
    assert summary["market"]["listings"] == 60 and summary["market"]["households"] == 96
    assert set(summary["market"]["channels"]) == {"买家带看", "相似房动态", "卖房策略", "营销推广", "交易政策", "小区生活"}
    pub_channels = {p["channel"] for p in delivered_batches[0]["posts"]}
    assert len(pub_channels) >= 4
    mine_posts = [p for p in delivered_batches[0]["posts"] if p["meta"]["subject_id"] == "mine"]
    assert len(mine_posts) >= 3
    stored_cont = daily.read(batches / "2026-12-25T03/continuity.json")
    assert stored_cont["market"]["stock"]["peer-1"]["initial_ask"] == 665
    assert stored_cont["market"]["stock"]["peer-1"]["cuts"] >= 1

    # Now advance one more slot with --count 9 (full 3-scale Macro+Meso+Micro mode)
    summary_v3 = daily.generate(
        batches, seed, timestamp("2026-12-25T08:00:00+08:00"),
        lambda _: Panel(publish=True), 9, scheduled=True, publish_dir=public,
    )
    assert summary_v3["published"] and summary_v3["events"] == 9 and summary_v3["candidates"] == 6
    assert summary_v3["market"]["version"] == 3 and summary_v3["market"]["step"] == 3
    assert set(summary_v3["market"]["scales"]) == {"macro", "meso", "micro"}
    v3_posts = delivered_batches[1]["posts"]
    assert len({p["channel"] for p in v3_posts}) >= 4
    assert {p["topic"] for p in v3_posts} == {"市场", "房源"}
