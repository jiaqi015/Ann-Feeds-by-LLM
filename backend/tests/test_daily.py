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
        if stage == "traffic-panel":
            return dict.fromkeys(data["虚拟业主"], "读完")
        if stage == "action-design":
            return dict(dict.fromkeys(schema["properties"], ""), choice="等待")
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


class Branches(Trial):
    def __init__(self):
        super().__init__(skip=True)
        self.requests = {}
        self.results = {"act": "反效果", "wait": "达标"}
        self.key = "daylight-cover"

    def ask(self, stage, prompt, data, schema):
        self.requests.setdefault(stage, []).append(deepcopy(data))
        if stage == "rsi-observe":
            raise RuntimeError("此用例没有额外模型")
        if stage == "action-design":
            return dict(choice="行动", event_id=self.key, action="业主确认首图选择",
                        subject="询问首图的买家", condition="两张实拍可用",
                        target="买家回复看清了", harm="买家明确不想再看图片")
        if stage in ("action-act", "action-wait"):
            return dict(broker="跟进记录", unknown="是否预约", response="明确回复",
                        buyer="不想再看图片" if stage == "action-act" else "等待线独有消息")
        if stage == "rsi-action":
            return {"scores": dict(可比=4, 可信=4, 判别=4), "reason": "符合场景", "outcomes": self.results}
        return super().ask(stage, prompt, data, schema)


def test_wait_can_win_without_overwriting_the_action(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    first = daily.generate(tmp_path, source, now, lambda _: Trial(), 1)
    model = Branches()
    second = daily.generate(tmp_path, source, now + timedelta(days=1), lambda _: model, 1)
    root = tmp_path / second["day"]
    run, state, world = (daily.read(root / name) for name in ("run.json", "continuity.json", "environment.json"))
    case = run["rsi"]["action"]
    assert first["action"] == "没有上轮依据" and second["action"] == "等待更好"
    assert case["design"]["main"] == "act" and "等待线独有消息" in (root / "index.html").read_text()
    act, wait = (model.requests[name][0] for name in ("action-act", "action-wait"))
    assert act.pop("choice") != wait.pop("choice") and act == wait
    assert "不想再看图片" in str(model.plans[0]["events"])
    assert "等待线独有消息" not in str([world, state, run["source_records"], model.plans, model.selected])
    assert case["challenge"] not in str(model.plans[0]) and case["challenge"] in model.plans[1]["review_tip"]
    assert len(world["expansion"]["added"]) == 1 and fingerprint(world) == world["expansion"]["sha256"]
    assert daily.generate(tmp_path, source, now + timedelta(days=1), Mock(side_effect=AssertionError), 1) == second


def test_silence_overrides_model_verdict(monkeypatch):
    source, now = setup(monkeypatch)
    _, previous, _ = daily.exercise(source, {}, now, Trial(), 1)

    class Silence(Branches):
        def ask(self, stage, prompt, data, schema):
            row = super().ask(stage, prompt, data, schema)
            if stage == "action-act":
                row.update(buyer="暂未回复", response="没有明确回复")
            return row

    run, _, _ = daily.exercise(source, previous, now + timedelta(days=1), Silence(), 1)
    case = run["rsi"]["action"]
    assert case["outcomes"]["act"] == "未知" and case["result"] == "信号不足"


def test_action_rejects_foreign_events_and_bad_reactions(monkeypatch):
    source, now = setup(monkeypatch)
    _, previous, _ = daily.exercise(source, {}, now, Trial(), 1)
    model = Branches()
    model.key = "another-buyer"
    with pytest.raises(ValueError, match="行动实验的依据"):
        daily.exercise(source, previous, now + timedelta(days=1), model, 1)
    assert "action-act" not in model.requests

    class Inconsistent(Branches):
        def ask(self, stage, prompt, data, schema):
            row = super().ask(stage, prompt, data, schema)
            if stage == "rsi-action":
                row["scores"]["可比"] = 2
                row["reason"] = "把其他组带看写入了模拟"
            return row

    broken = Inconsistent()
    with pytest.raises(ValueError, match="行动复评"):
        daily.exercise(source, previous, now + timedelta(days=1), broken, 1)
    assert len(broken.requests["action-act"]) == 2 and not broken.plans
    assert "其他组带看" not in str(broken.requests["action-wait"])


@pytest.mark.parametrize("labels,expected", [
    (("达标", "未知"), "信号不足"), (("未知", "未知"), "信号不足"),
    (("达标", "达标"), "未见差异"), (("达标", "未达标"), "行动更好"),
])
def test_comparison_uses_both_arms(labels, expected):
    from anzhu.feed.consequences import compare

    assert compare(dict(zip(("act", "wait"), labels))) == expected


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


def test_three_slots_continue_with_distinct_actions(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    start = (now + timedelta(days=1)).replace(hour=3, minute=0, second=0, microsecond=0)
    day = start.date().isoformat()
    previous = None
    calls = []
    last_event = "daylight-cover"
    for hour, model in [(3, Trial()), (8, Branches()), (13, Branches()), (15, Branches()), (20, Branches())]:
        at = start.replace(hour=hour)
        if isinstance(model, Branches):
            model.key = last_event
        batch = f"{day}T{hour:02}"
        result = daily.generate(tmp_path, source, at.astimezone(daily.timezone.utc),
                                lambda cache: calls.append(cache.name) or model, 1, scheduled=True)
        assert result["batch"] == batch and result["previous"] == previous
        state = daily.read(tmp_path / batch / "continuity.json")
        assert state["as_of"] == at.isoformat()
        assert not result["published"]
        previous = state["as_of"]
        last_event = state["plan"]["basis"][0]["event_id"]
        assert daily.generate(tmp_path, source, at + timedelta(minutes=10),
                              Mock(side_effect=AssertionError), 1, scheduled=True) == result
    assert calls == [f".work-{day}T{h}" for h in ("03", "08", "13", "15", "20")]
    ids = {e["id"] for e in state["environment"]["events"]}
    assert {start.strftime("d%Y%m%d") + f"h{h}-action" for h in ("08", "13", "15", "20")} <= ids
    assert daily.generate(tmp_path, source, at, Mock(side_effect=AssertionError)) == result
    assert not (tmp_path / day).exists()
    # Just before the following day's first slot, catch-up still belongs to 20:00.
    early = start + timedelta(days=1, seconds=-1)
    assert daily.generate(tmp_path, source, early, Mock(side_effect=AssertionError), scheduled=True) == result


def test_timer_adopts_legacy_result_and_catches_up_once(monkeypatch, tmp_path):
    source, now = setup(monkeypatch)
    late = now.replace(hour=18, minute=5, second=0, microsecond=0) + timedelta(days=1)
    old = daily.generate(tmp_path, source, late, lambda _: Trial(), 1)
    assert daily.generate(tmp_path, source, late, Mock(side_effect=AssertionError), scheduled=True) == old
    later = late + timedelta(days=1)
    caught = daily.generate(tmp_path, source, later, lambda _: Trial(), 1, scheduled=True)
    assert caught["previous"] == late.isoformat()
    assert caught["batch"] == later.strftime("%Y-%m-%dT15")
    assert len(list(tmp_path.glob("????-??-??T??"))) == 1
    with pytest.raises(ValueError, match="倒序"):
        daily.generate(tmp_path, source, later.replace(hour=8), Mock(side_effect=AssertionError), scheduled=True)


def test_bitemporal_entity_ledger_pins_active_events_beyond_window():
    now = daily.datetime(2026, 12, 22, 13, 0, tzinfo=daily.BEIJING)
    events = [
        {
            "id": "e-open-gate",
            "subject_id": "community",
            "type": "gate_notice",
            "topic": "通行变更",
            "occurred_at": (now - timedelta(days=5)).isoformat(),
            "effective_from": (now - timedelta(days=5)).isoformat(),
            "effective_until": (now + timedelta(days=2)).isoformat(),
            "unknowns": [],
            "source_ids": ["s-open-gate"],
        },
        {
            "id": "e-unresolved-buyer",
            "subject_id": "mine",
            "type": "viewing_feedback",
            "topic": "带看反馈",
            "occurred_at": (now - timedelta(days=4)).isoformat(),
            "effective_from": "",
            "effective_until": "",
            "unknowns": ["买家尚未回复是否复看"],
            "source_ids": ["s-unresolved-buyer"],
        },
    ]
    for idx in range(20):
        events.append({
            "id": f"e-closed-{idx:02}",
            "subject_id": "peer",
            "type": f"comp-{idx:02}",
            "topic": "同小区挂牌",
            "occurred_at": (now - timedelta(hours=20 - idx)).isoformat(),
            "effective_from": "",
            "effective_until": "",
            "unknowns": [],
            "source_ids": [f"s-closed-{idx:02}"],
        })
    ledger, pinned = daily.update_entity_ledger(None, events, now)
    assert {"e-open-gate", "e-unresolved-buyer"} <= pinned
    assert ledger["version"] == 1


def test_dsh_thread_local_receipt_and_profile_cache(monkeypatch, tmp_path):
    import json
    import threading
    from anzhu.feed.dsh_model import DshModel

    profile = tmp_path / "profile"
    (profile / "sub").mkdir(parents=True)
    (profile / "cordis.patch.yml").write_text("model: deepseek-chat\n", encoding="utf-8")
    (profile / "sub" / "extra.json").write_text("{}", encoding="utf-8")
    fake_bin = tmp_path / "dsh.js"
    fake_bin.write_text("// stub", encoding="utf-8")
    monkeypatch.setenv("ANZU_DSH_BIN", str(fake_bin))
    monkeypatch.setenv("ANZU_LLM_API_KEY", "test-key")

    dsh = DshModel(5, profile=profile)

    def fake_run(cmd, *, input, cwd, env, timeout, text, capture_output):
        home = daily.Path(env["DSH_HOME"])
        assert (home / "profiles/anzhu/cordis.patch.yml").is_file()
        assert (home / "profiles/anzhu/sub/extra.json").is_file()
        sid = f"sess-{threading.get_ident()}-{input[-4:]}"
        lines = [
            json.dumps({"type": "session", "sessionId": sid}),
            json.dumps({"type": "status", "phase": "step_end", "usage": {"inputTokens": 5, "outputTokens": 7}}),
            json.dumps({"type": "final", "sessionId": sid, "text": '{"ok":true}', "reason": {"kind": "completed"}}),
        ]
        return Mock(returncode=0, stdout="\n".join(lines))

    monkeypatch.setattr("anzhu.feed.dsh_model.subprocess.run", fake_run)
    seen = []

    def worker(tag):
        out = dsh.chat([{"role": "user", "content": f"task-{tag:04d}"}])
        seen.append((out, dsh.receipt["session_sha256"]))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(seen) == 4 and len({sha for _, sha in seen}) == 4
