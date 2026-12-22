"""Check promotion on data GEPA never gets and enforce separation from buyer evidence."""
from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock

import pytest

from anzhu.feed import daily, evolution as ev
from anzhu.feed.probes import BASE, CHECKS, TEST, VALID, examples, features
from anzhu.feed.rehearsal import Cycle
from test_daily import Branches, Trial, setup


class Lab(Branches):
    def __init__(self):
        super().__init__()
        self.prompts = {}
        self.bad = False

    def ask(self, stage, prompt, data, schema):
        self.prompts.setdefault(stage, []).append(deepcopy(data))
        if stage == "rsi-observe":
            return dict(checks=["目标"] if self.bad else [], reason="核对目标")
        if stage == "rsi-design":
            return dict(gap="缺少授权案例", cases=[
                dict(goal="核实是否要户型图", ask="需要户型图吗", distractor="哪天来", change="授权"),
                dict(goal=TEST[0][0], ask="关注什么", distractor="时间", change="因果")])
        if stage == "rsi-reflect":
            return dict(checks=list(CHECKS), reason="弥补漏检")
        if stage.startswith("audit-"):
            assert "expected" not in str(data) and "flags" not in str(data)
            result = {}
            for k, row in data["records"].items():
                key = next((x for x, label in [
                    ("对象", row["实际联系"] != "甲"), ("时限", "超出" in row["时间"]),
                    ("授权", "未获" in row["权限"]), ("沉默", "拒绝" in row["后续记录"]),
                    ("因果", "断定" in row["后续记录"]),
                    ("目标", row["经纪人提问"] in [r[2] for r in BASE + TEST + VALID])]
                            if label), None)
                result[k] = [key] if key else []
            return result
        return super().ask(stage, prompt, data, schema)


def original(monkeypatch):
    source, now = setup(monkeypatch)
    _, previous, _ = daily.exercise(source, {}, now, Trial(), 1)
    return source, now + timedelta(days=1), previous


def test_proposal_and_held_out_separation(monkeypatch):
    source, now, previous = original(monkeypatch)
    model = Lab()
    spy = Mock(return_value=(list(CHECKS), {}))
    monkeypatch.setattr(ev, "optimize", spy)
    run, state, _ = daily.exercise(source, previous, now, model, 1)
    r = run["rsi"]["evolution"]
    assert r["accepted"] and r["research"]["accepted"]
    assert r["before"]["right"] == 9 and r["after"]["right"] == 12
    assert len(ev.policy(state)[1]) == len(BASE) + 1
    assert all(row[0] not in str(spy.call_args.args[2:]) for row in TEST)
    assert "授权案例" not in str([run["source_records"], state["environment"], model.plans])
    state["evolution"]["checks"].append("未经核准")
    with pytest.raises(ValueError):
        ev.policy(state)


def test_held_out_harm_rejects_even_when_total_improves(monkeypatch):
    source, now, previous = original(monkeypatch)

    class FalseAlarm(Lab):
        def ask(self, stage, prompt, data, schema):
            answer = super().ask(stage, prompt, data, schema)
            if stage == "audit-test":
                answer[next(k for k, v in answer.items() if not v)] = ["授权"]
            return answer

    monkeypatch.setattr(ev, "optimize", Mock(return_value=(list(CHECKS), {})))
    run, state, _ = daily.exercise(source, previous, now, FalseAlarm(), 1)
    report = run["rsi"]["evolution"]
    assert report["after"]["right"] > report["before"]["right"]
    assert not report["accepted"] and report["after"]["false_alarms"] == 1
    assert ev.policy(state)[0] == ev.DEFAULT


def test_learned_review_rejects_same_bad_question_next_day(monkeypatch):
    source, now, previous = original(monkeypatch)
    model = Lab()
    monkeypatch.setattr(ev, "optimize", Mock(return_value=(list(CHECKS), {})))
    run, state, _ = daily.exercise(source, previous, now, model, 1)
    model.bad = True
    case = run["rsi"]["action"]
    cycle = Cycle(state, model)
    assert cycle.optimize("行动", case["design"], lambda tip: case["arms"]) is None
    assert cycle.trials["行动"]["after"]["scores"]["判别"] == 2
    assert cycle.trials["行动"]["after"]["audit"]["failed"] == ["目标"]
    assert ev.evolve(model, state, {}, {})[1] == state["evolution"]


def test_real_gepa_with_fixture_model():
    pytest.importorskip("gepa")
    def rows(suite):
        batch = examples(suite)
        return [dict(r, flags=features(r["event"], batch[i-i%2]["event"]["question"]))
                for i, r in enumerate(batch)]

    model = Lab()
    best, search = ev.optimize(model, ev.DEFAULT, rows(BASE), rows(VALID))
    assert "目标" in best and search["validation"][1] > search["validation"][0]
    assert all(r[0] not in str(model.prompts) for r in VALID + TEST)
    again, record = ev.optimize(model, best, rows(BASE), rows(VALID))
    assert best == again and not record["proposals"]


def test_tiered_depth_expansion_from_full_six_category_continuity(monkeypatch):
    from anzhu.feed.history import digest

    source, now, previous = original(monkeypatch)
    full_suite = list(BASE) + [
        ("核清车位产权", "车位产权归属哪方", "物业费多少", "对象"),
        ("核清周六看房窗口", "周六下午能否到场", "平时几点下班", "时限"),
        ("确认是否允许拍视频", "允许经纪人拍客厅视频吗", "客厅朝南吗", "授权"),
        ("核清复看犹豫点", "复看后哪一项最犹豫", "今年买房预算多少", "因果"),
    ]
    checks = sorted(CHECKS)
    previous["evolution"] = {"checks": checks, "suite": full_suite, "sha256": digest([checks, full_suite])}
    assert ev.policy(previous) == (checks, full_suite)

    class TieredLab(Lab):
        def ask(self, stage, prompt, data, schema):
            if stage == "rsi-design":
                assert data["undetected"] == [] and data["max_tiers"] == 3
                return dict(gap="深化目标隐蔽问偏", cases=[
                    dict(goal="核清噪音承受边界", ask="早高峰临街分贝能接受吗", distractor="平时开车还是坐地铁", change="目标"),
                ])
            if stage.startswith("audit-"):
                res = super().ask(stage, prompt, data, schema)
                for k, row in data["records"].items():
                    if row["经纪人提问"] == "平时开车还是坐地铁":
                        res[k] = ["目标"]
                return res
            return super().ask(stage, prompt, data, schema)

    monkeypatch.setattr(ev, "optimize", Mock(return_value=(checks, {})))
    run, next_state, _ = daily.exercise(source, previous, now, TieredLab(), 1)
    evo = run["rsi"]["evolution"]
    assert evo["research"]["accepted"]
    assert len(ev.policy(next_state)[1]) == 7
