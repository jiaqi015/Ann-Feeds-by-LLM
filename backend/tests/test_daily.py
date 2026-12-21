"""Daily production must not confuse simulated feedback, approval and delivery."""
from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock

import pytest

from anzhu.feed import daily, rsi
from anzhu.feed.context import fingerprint, resolve_events
from anzhu.shared.values import timestamp
from test_editorial_decisions import Editor, sample


class Trial(Editor):
    model = "fixture"

    def __init__(self, *, skip=False):
        super().__init__(skip=skip)
        self.values = [4, 4, 4, 4, 5, 3, 3, 3, 3]
        self.earlier = []
        self.read_score = 3
        self.plans = []
        self.selected = []

    def ask(self, stage, prompt, data, schema):
        if stage == "daily-plan":
            self.plans.append(data)
            k = next(iter(data["events"]))
            return dict(stage="展示", basis=[dict(event_id=k, fact=next(iter(data["events"][k])))],
                        reason="补照片", prepare="梳理已有素材", advise="先看首图", watch="等待反馈")
        if stage == "rsi-content":
            return {"cards": [dict(event_id=item["event_id"], scores=dict(zip(rsi.WEIGHTS, self.values)),
                                   reason="具体条件", quote=item["title"]) for item in data["items"]]}
        if stage == "rsi-reading":
            return {"cards": [dict(event_id=item["event_id"], first=3, final=self.read_score,
                                   reason="有变化", earlier=self.earlier) for item in data["items"]]}
        if stage == "select":
            self.selected.append(data)
        return super().ask(stage, prompt, data, schema)


def setup(monkeypatch):
    source = sample()
    now = timestamp(source["as_of"]).astimezone(daily.BEIJING)
    source["expansion"] = {"version": 1, "review": "pass", "added": ["daylight-cover"]}
    source["expansion"]["sha256"] = fingerprint(source)
    monkeypatch.setattr(daily, "build", lambda *a: deepcopy(source))
    return source, now


def test_replay_and_cross_day_hold(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    model = Trial()
    first = daily.generate(tmp_path, source, now, lambda _: model, 1)
    assert first["candidates"] == 1 and not first["published"]
    assert daily.generate(tmp_path, source, now, Mock(side_effect=AssertionError), 1) == first
    other = deepcopy(source)
    other["owners"][0]["id"] = "other"
    with pytest.raises(ValueError):
        daily.generate(tmp_path, other, now + timedelta(days=1), lambda _: model, 1)
    second = daily.generate(tmp_path, source, now + timedelta(days=1), lambda _: model, 1)
    assert second["status"] == "hold" and second["previous"] is not None
    assert model.plans[-1]["prior_plan_only"]["watch"] == "等待反馈"
    assert len(model.selected) == 1
    assert (tmp_path / second["day"] / "index.html").is_file()


def test_no_card_still_records_watch(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    result = daily.generate(tmp_path, source, now, lambda _: Trial(skip=True), 1)
    folder = tmp_path / result["day"]
    assert daily.read(folder / "continuity.json")["plan"]["watch"] == "等待反馈"
    assert result["status"] == "hold" and result["scored"] == 0
    assert not list(folder.glob("*/content.json"))


def test_scores_and_invalid_evidence(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    model = Trial()
    model.earlier = ["not-read"]
    with pytest.raises(ValueError, match="前序|刷到"):
        daily.generate(tmp_path, source, now, lambda _: model, 1)
    assert not (tmp_path / now.date().isoformat()).exists()
    model.earlier = []
    model.values[4] = 4
    result = daily.generate(tmp_path, source, now, lambda _: model, 1)
    rating = daily.read(tmp_path / result["day"] / "run.json")["rsi"]["after"]["daylight-cover"]
    assert rating["content"] == 3.44 and rating["flags"] == ["真实"]
    assert result["status"] == "hold"


def test_reading_gate_teaches_next_selection(monkeypatch):
    source, now = setup(monkeypatch)
    model = Trial()
    model.read_score = 2
    run, previous, _ = daily.exercise(source, {}, now, model, 1)
    assert not run["posts"] and not previous["recent"]
    assert previous["lessons"] == ["顺序阅读"]
    model.read_score = 4
    run, _, _ = daily.exercise(source, previous, now + timedelta(days=1), model, 1)
    assert run["posts"]
    assert model.selected[-1]["daily"]["review_tips"] == [rsi.GUIDANCE["顺序阅读"]]
    assert "daily" not in resolve_events(run["source_records"]).contexts[0].facts


def test_refuse_real_records_or_foreign_facts(monkeypatch):
    source, now = setup(monkeypatch)
    with pytest.raises(ValueError):
        daily.exercise(dict(source, mode="verified"), {}, now, Mock(), 1)
    model = Trial()
    data = model.ask("daily-plan", "", {"events": {"foreign": {"missing": 1}}}, {})
    with pytest.raises(ValueError, match="未知事实"):
        daily.plan_day(source, None, Mock(ask=Mock(return_value=data)))


def test_repair_requires_new_review_and_new_scores(monkeypatch):
    source, now = setup(monkeypatch)

    class Repair(Trial):
        def ask(self, stage, prompt, data, schema):
            if stage == "repair":
                eid, task = next(iter(data["tasks"].items()))
                assert task["repair_only"] == ["analysis"]
                return {eid: {"analysis": dict(task["draft"]["analysis"], text="先核对照片中的客厅全景。")}}
            if stage == "review" and "checks" not in data["items"][0]:
                self.values[5] = 4
                return {"cards": [{"event_id": "daylight-cover", "issues": []}]}
            return super().ask(stage, prompt, data, schema)
    model = Repair()
    model.values[5] = 2
    run, _, _ = daily.exercise(source, {}, now, model, 1)
    k = "daylight-cover"
    assert run["rsi"]["before"][k]["flags"] == ["决策价值"]
    assert not run["rsi"]["after"][k]["flags"]
    assert run["posts"][k]["analysis"] == "先核对照片中的客厅全景。"


def test_counts_are_not_unfinished_tasks(monkeypatch):
    from anzhu.feed.assessment import inspect_draft

    source, now = setup(monkeypatch)
    run, _, _ = daily.exercise(source, {}, now, Trial(), 1)
    ctx = resolve_events(source).contexts[0]
    draft = run["drafts"]["daylight-cover"]
    key = next(iter(ctx.facts))
    ctx.facts[key].update(value=2, display="2 组", unit="组", label="其中改期组数")
    draft["status_items"] = [{"fact": key, "label": "改期", "value": "2组", "done": False}]
    issues, _ = inspect_draft(draft, ctx)
    assert any(i["code"] == "status" and i["field"] == "visual" for i in issues)
