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
        if stage in ("rsi-world", "rsi-plan", "rsi-topics", "rsi-feedback"):
            result = {"scores": dict.fromkeys(schema["properties"]["scores"]["properties"], 4),
                      "reason": "符合当前模拟约束"}
            if stage == "rsi-topics":
                result["decisions"] = dict.fromkeys(data["constraints"]["events"], "均可")
            return result
        if stage == "daily-outlook":
            return {"question": "首图会影响预约吗？", "signal": "有买家问照片", "counterexample": "预约与图片无关"}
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


def test_dsh_requires_complete_model_only_session():
    import json
    from anzhu.feed.dsh_model import completed

    start = dict(type="session", sessionId="simulation")
    usage = dict(type="status", phase="step_end", usage=dict(inputTokens=4, outputTokens=3))
    done = dict(type="final", sessionId="simulation", text="{}", reason={"kind": "completed"})

    def read(*events):
        return completed("\n".join(map(json.dumps, events)))

    assert read(start, usage, done)[1]["usage"]["outputTokens"] == 3
    for events in ((start, done), (start, usage), (start, usage, dict(done, sessionId="unrelated")),
                   (start, usage, dict(done, reason={"kind": "cancelled"})),
                   (start, dict(type="tool_call"), usage, done)):
        with pytest.raises(RuntimeError):
            read(*events)


def test_same_evidence_competition_and_next_day(monkeypatch):
    source, now = setup(monkeypatch)

    class Experiment(Trial):
        def ask(self, stage, prompt, data, schema):
            value = super().ask(stage, prompt, data, schema)
            if stage == "daily-plan" and data.get("review_tip"):
                value["watch"] = "等待买家指出首图遗漏了哪个房间"
            if stage == "rsi-plan":
                value["scores"]["等待"] = 3 if data["sample"]["watch"] == "等待反馈" else 5
            return value

    model = Experiment()
    run, state, _ = daily.exercise(source, {}, now, model, 1)
    trial = run["rsi"]["stages"]["判断"]
    assert trial["accepted"] and state["strategy"]["methods"]["判断"] == "等待"
    assert len(model.plans) == 2 and model.plans[0]["events"] == model.plans[1]["events"]
    again, _, _ = daily.exercise(source, state, now + timedelta(days=1), model, 1)
    assert model.plans[2]["review_tip"] == trial["method"]
    assert model.plans[2]["hypothesis_only"] == state["hypothesis"]
    assert model.plans[2]["prior_plan_only"]["watch"] == trial["candidate"]["watch"]
    assert again["rsi"]["strategy_in"] == state["strategy"]["methods"]
    assert "反馈" in again["rsi"]["stages"] and not again["posts"]


def test_worse_evidence_rolls_back_and_skipped_topic_is_recovered(monkeypatch):
    source, now = setup(monkeypatch)

    class Experiment(Trial):
        def ask(self, stage, prompt, data, schema):
            if stage == "select":
                self.skip = not data["daily"]["selection_tip"]
            value = super().ask(stage, prompt, data, schema)
            if stage == "daily-plan" and data.get("review_tip"):
                value["advise"] = "替代建议"
            if stage == "rsi-plan":
                if data["sample"]["advise"] == "替代建议":
                    value["scores"].update(建议=5, 依据=2)
                else:
                    value["scores"]["建议"] = 3
            if stage == "rsi-topics":
                value["decisions"]["daylight-cover"] = "应选"
            return value

    model = Experiment()
    run, state, _ = daily.exercise(source, {}, now, model, 1)
    assert not run["rsi"]["stages"]["判断"]["accepted"]
    assert state["plan"]["advise"] == "先看首图" and "判断" not in state["strategy"]["methods"]
    assert len(model.selected) == 2 and "daylight-cover" in run["posts"]
    assert state["strategy"]["methods"]["选题"] == "漏选"


def test_title_gain_does_not_buy_a_worse_answer(monkeypatch):
    source, now = setup(monkeypatch)

    class Experiment(Trial):
        def ask(self, stage, prompt, data, schema):
            if stage == "repair":
                eid, task = next(iter(data["tasks"].items()))
                assert task["repair_only"] == ["title"]
                return {eid: {"title": dict(task["draft"]["title"], text="客厅全景要放在首图吗")}}
            if stage == "review" and "checks" not in data["items"][0]:
                self.values[2], self.values[7] = 5, 2
                return {"cards": [{"event_id": "daylight-cover", "issues": []}]}
            return super().ask(stage, prompt, data, schema)

    model = Experiment()
    model.values[2] = 2
    run, _, _ = daily.exercise(source, {}, now, model, 1)
    k = "daylight-cover"
    assert run["rsi"]["trials"][k]["rating"]["content"] > run["rsi"]["before"][k]["content"]
    assert run["drafts"][k] == run["rsi"]["originals"][k]
    assert run["rsi"]["after"][k] == run["rsi"]["before"][k]


def test_final_sequence_is_rescored_and_conflict_protected(monkeypatch):
    from dataclasses import replace

    source, now = setup(monkeypatch)
    run, _, _ = daily.exercise(source, {}, now, Trial(), 1)
    batch = resolve_events(source)
    ctx = batch.contexts[0]
    owner = batch.owners[0]
    k = ctx.event["id"]
    ids = ["urgent", "low", k]
    batch.contexts = [replace(ctx, event=dict(ctx.event, id=i)) for i in ids]
    for i in ids[:2]:
        for field in ("drafts", "posts", "editorial_plans"):
            run[field][i] = deepcopy(run[field][k])
        run["rsi"]["after"][i] = deepcopy(run["rsi"]["after"][k])
    run["feeds"][owner["id"]]["ranking"] = [dict(event_id=i, position=j) for j, i in enumerate(ids, 1)]
    run["rsi"]["after"]["low"]["flags"] = ["真实"]
    monkeypatch.setattr(rsi, "pending_viewing", lambda c: c.event["id"] == "urgent")
    model = Trial()
    model.read_score = 4
    rsi.finish(batch, model, run, run["rsi"], [])
    assert run["rsi"]["final_order"] == ["urgent", k]
    assert run["rsi"]["after"][k]["reading"]["final"] == 4
    assert len(run["rsi"]["order_trials"]) == 1


def test_verified_sources_cannot_enter_simulation(monkeypatch):
    source, now = setup(monkeypatch)
    source["sources"][0]["mode"] = "verified"
    model = Mock()
    with pytest.raises(ValueError, match="核实资料"):
        daily.exercise(source, {}, now, model, 1)
    model.ask.assert_not_called()


def test_score_retries_bad_quote_without_rewriting(monkeypatch):
    source, now = setup(monkeypatch)

    class Misquote(Trial):
        def ask(self, stage, prompt, data, schema):
            result = super().ask(stage, prompt, data, schema)
            if stage == "rsi-content" and "invalid_quotes" not in data:
                result["cards"][0]["quote"] = "卡片里不存在的说法"
            return result

    model = Misquote()
    run, _, _ = daily.exercise(source, {}, now, model, 1)
    assert model.rounds.count("write") == 1
    assert run["rsi"]["after"]["daylight-cover"]["quote"] == run["drafts"]["daylight-cover"]["title"]["text"]


@pytest.mark.parametrize("worse", [False, True])
def test_action_needs_a_new_contextual_review(monkeypatch, worse):
    source, now = setup(monkeypatch)

    class Focus(Trial):
        def ask(self, stage, prompt, data, schema):
            value = super().ask(stage, prompt, data, schema)
            if stage == "daily-plan" and data["review_tip"]:
                value.update(prepare="整理一张首图供选择", stage="其他阶段")
            if stage == "rsi-plan":
                sample = data["sample"]
                if sample["stage"] == "其他阶段":
                    value["scores"].update(状态=3, 准备=5)
                elif sample["prepare"] == "整理一张首图供选择":
                    value["scores"].update(准备=4, 依据=2 if worse else 4)
                else:
                    value["scores"]["准备"] = 2
            return value

    if worse:
        with pytest.raises(ValueError, match="复评仍有明显缺口"):
            daily.exercise(source, {}, now, Focus(), 1)
    else:
        run, state, _ = daily.exercise(source, {}, now, Focus(), 1)
        row = run["rsi"]["stages"]["判断"]
        assert row["accepted"] and row["partial"]["rating"] == row["after"]
        assert state["plan"] == dict(row["baseline"], prepare="整理一张首图供选择")
