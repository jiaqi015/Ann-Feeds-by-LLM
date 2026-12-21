"""A change can warrant a card for one owner and no notification for another."""

import json
from dataclasses import replace
from unittest.mock import Mock, patch

import pytest
from anzhu.shared.schema import (
    LEGACY_CODEX_REVIEW,
    SCHEMA_VERSION,
    passed_evidence_review,
)
from anzhu.feed.__main__ import main
from anzhu.feed.assessment import inspect_draft, visible_evidence
from anzhu.feed.context import resolve_events
from anzhu.feed.editorial import EditorialBrief, Exclusion, check_candidate_batch
from anzhu.feed.mix import project
from anzhu.feed.photos import choose
from anzhu.feed.production import NoUpdate, produce, select_source
from anzhu.feed.prompts.editorial import VIEWING_NOTICE
from test_feed_agent import INPUT, ModelDouble


def sample(event="daylight-cover", owner="showings"):
    source = select_source(json.loads(INPUT.read_bytes()), owner, event_id=event)
    source["events"] = source["events"][:1]
    return source


class Editor(ModelDouble):
    def __init__(self, *, skip=False, defer=False, broken=False):
        super().__init__()
        self.skip, self.defer, self.broken = skip, defer, broken
        self.instructions = {}

    def ask(self, stage, prompt, data, schema):
        self.instructions[stage] = prompt
        if stage == "select":
            self.rounds.append(stage)
            event = data["events"][0]
            assert "comparison" not in event and "possible_graphics" not in event
            return {
                "overlaps": [],
                "cards": [
                    dict(
                        event_id=event["event_id"],
                        selected=not self.skip,
                        trigger="hold" if self.skip else "decision",
                        pending_index=0,
                        next_signal="预约安排发生变化",
                        reason="业主当前安排",
                        owner_need="预约前准备",
                        decision="是否要调整安排",
                        angle="本周变化",
                        limit="没有后续结果",
                        research_question="变化会影响预约吗？",
                        facts=[] if self.skip else [next(iter(event["facts"]))],
                    )
                ]
            }
        if stage == "write":
            packet = data["events"][0]
            assert "case_methods" not in packet
            assert packet["editorial_brief"]["research_question"] == "变化会影响预约吗？"
        output = super().ask(stage, prompt, data, schema)
        card = output["cards"][0]
        if stage == "write" and card["event_id"] == "gate-detour":
            card["lead"]["facts"] += ["event-effective-from", "event-effective-until"]
        if stage == "write" and self.broken:
            card["title"]["facts"] = ["not-in-this-event"]
        if stage == "review":
            card["defer_reason"] = "没有新的交易取舍" if self.defer else ""
        return output


def test_no_update_never_writes_an_empty_replacement(tmp_path):
    source, out = tmp_path / "input.json", tmp_path / "new"
    source.write_text(json.dumps(sample()))
    cmd = ["--input", str(source), "--out", str(out)]
    model = Editor(skip=True)
    with patch("anzhu.feed.__main__.CodexModel", return_value=model):
        assert main(cmd) == 0
        assert main(cmd + ["--event", "daylight-cover"]) == 1
    assert model.rounds == ["select", "select"]
    assert not out.exists()


def test_deferral_does_not_spend_repairs_or_hide_invalid_claims():
    model = Editor(defer=True)
    with pytest.raises(NoUpdate) as result:
        produce(sample(), model, personalize=True)
    assert result.value.excluded[0]["code"] == "DEFERRED"
    assert model.rounds == ["select", "write", "followups", "review"]
    with pytest.raises(ValueError, match="暂缓"):
        produce(sample(), Editor(defer=True, broken=True), personalize=True)
    with pytest.raises(ValueError, match="有效证据"):
        produce(sample("unsourced-rumor"), Editor(skip=True), personalize=True)


def test_same_notice_is_mandatory_only_when_a_viewing_is_affected():
    gate = sample("gate-detour")
    with pytest.raises(ValueError, match="不能略过"):
        produce(gate, Editor(skip=True), personalize=True)
    with pytest.raises(ValueError, match="暂缓"):
        produce(gate, Editor(defer=True), personalize=True)
    with pytest.raises(NoUpdate):
        produce(sample("gate-detour", "prelisting"), Editor(skip=True), personalize=True)
    model = Editor()
    run = produce(gate, model, personalize=True)
    assert all(VIEWING_NOTICE in model.instructions[k] for k in ("write", "followups", "review"))
    assert "event-effective-until" in run["revision_log"]["gate-detour"][0]["evidence_use"]
    ctx = resolve_events(gate).contexts[0]
    appointments = [{"entry": "north", "at": x.isoformat()} for x in (ctx.starts, ctx.ends)]
    assert ctx.affected_visits({"appointments": appointments}) == [ctx.starts]


def test_meeting_message_cannot_use_full_route_time_as_arrival_time():
    gate = sample("gate-detour")
    run = produce(gate, Editor(), personalize=True)
    draft = run["drafts"]["gate-detour"]
    ctx = resolve_events(gate).contexts[0]
    brief = EditorialBrief.from_selection(run["editorial_plans"]["gate-detour"], ctx.facts, [], 1)
    ctx = replace(ctx, editorial_brief=brief)
    first = draft["questions"][0]["answer"]
    for ref in ("north-min", "south-min", "comparison-change"):
        first["facts"] = [ref]
        assert any(issue["field"] == "q1" for issue in inspect_draft(draft, ctx)[0])
    first["facts"] = ["gate-hours", "south-open"]
    assert not inspect_draft(draft, ctx)[0]


def test_changed_fact_must_reach_the_reader_before_the_tap():
    source = sample()
    ctx = resolve_events(source).contexts[0]
    draft = produce(source, ModelDouble())["drafts"]["daylight-cover"]
    first, second = list(ctx.facts)[:2]
    pitch = dict(
        selected=True,
        reason="新进展",
        decision="补拍时间",
        owner_need="确认时间",
        angle="时间变动",
        research_question="何时可拍",
        limit="拍摄效果未知",
        facts=[first],
    )
    with pytest.raises(ValueError, match="新增或改变"):
        EditorialBrief.from_selection(pitch, ctx.facts, [second], 0)
    pitch["facts"].append(second)
    ctx = replace(
        ctx,
        owner={**ctx.owner, "continuation": {"changed_facts": [second]}},
        editorial_brief=EditorialBrief.from_selection(pitch, ctx.facts, [second], 0),
    )
    draft["why"]["facts"] = draft["questions"][0]["answer"]["facts"] = [second]
    assert any(issue["code"] == "evidence" for issue in inspect_draft(draft, ctx)[0])
    draft["lead"]["facts"] = [second]
    assert not inspect_draft(draft, ctx)[0]
    gate = resolve_events(sample("gate-detour")).contexts[0]
    assert {"north-min", "south-min"} <= visible_evidence({"comparison-change": ["visual"]}, gate)


def test_approved_chart_cannot_be_removed_by_a_photo_or_mixed_archive(tmp_path):
    run = produce(sample("gate-detour"), ModelDouble())
    card = run["posts"]["gate-detour"]
    assert card["chart"] and card["meta"]["prov"] == "evidence-review"
    choose(run, tmp_path / "unused", Mock())
    base = {"schema_version": SCHEMA_VERSION, "posts": []}
    assert project(base, run, "showings")["posts"][0]["chart"] == card["chart"]
    card["chart"] = None
    card["illustration"] = {"file": "wrong.jpg"}
    with pytest.raises(ValueError, match="教学图不能替换"):
        project(base, run, "showings")


def test_legacy_review_and_new_review_have_one_acceptance_rule():
    for prov in (LEGACY_CODEX_REVIEW, "evidence-review"):
        assert passed_evidence_review({"meta": {"prov": prov, "check": "pass"}})
        assert not passed_evidence_review({"meta": {"prov": prov, "check": "failed"}})
    assert not passed_evidence_review({"meta": {"prov": "unreviewed", "check": "pass"}})


def test_strict_batch_is_not_weakened_by_curate_or_display_text():
    run = {"input_events": 2, "posts": {"a": {}}, "excluded": [Exclusion.DEFERRED.record("b")]}
    check_candidate_batch(run, curated=True)
    with pytest.raises(ValueError):
        check_candidate_batch(run, curated=True, new_only=True)
    run["excluded"][0]["code"] = "REJECTED"
    with pytest.raises(ValueError):
        check_candidate_batch(run, curated=True)
