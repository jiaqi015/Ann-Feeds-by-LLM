"""Change the owner without changing the evidence or the seller's task."""

import json
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
from anzhu.feed.assessment import decide_review, inspect_draft
from anzhu.feed.context import resolve_events
from anzhu.feed.presentation import decision_context, numeric_series
from anzhu.feed.production import produce
from anzhu.feed.review import review_item, write_and_review
from anzhu.feed.selection import check_overlaps, select_topics, topic_context
from anzhu.property.events import pending_viewing
from test_editorial_decisions import Editor, sample
from test_feed_agent import INPUT


def contexts(name):
    path = INPUT.parent / "owner-benchmark" / f"{name}.json"
    return {c.event["id"]: c for c in resolve_events(json.loads(path.read_bytes())).contexts}


def test_same_record_different_owner_priorities():
    host, compare = contexts("host"), contexts("compare")
    assert host.keys() == compare.keys()
    for key in host:
        assert host[key].facts == compare[key].facts
    assert topic_context(compare["reading"], False)["channel_preference"] == "明确少看"
    assert "channel_preference" not in topic_context(host["reading"], False)
    for name, expected in ((host, "话术"), (compare, "对比")):
        packet = decision_context(name["cover"])
        assert packet["owner"]["formats"][expected] == "明确多看"
        assert packet["owner"]["pending"] == name["cover"].owner["pending"]
        assert packet["facts"] == name["cover"].facts


def test_selection_signals_cannot_bias_later_stages_or_hide_a_visit():
    data = sample("gate-detour")
    ctx = resolve_events(data).contexts[0]
    channel = ctx.event["channel"]
    data["owners"][0].update(
        recent_titles=["旧稿里的日期不是证据"],
        remember=["偏好一句能直接发的话", "底价不能告诉别人"],
        taste={
            "less": [channel],
            "signals": {channel: 5, "话术": 3},
            "recent_topics": [ctx.event["topic"]],
        },
    )
    model = Editor()
    with patch.object(model, "ask", wraps=model.ask) as calls:
        produce(data, model, personalize=True)
    stages = {call.args[0]: call.args[2] for call in calls.call_args_list}
    owner = stages["select"]["owner"]
    assert owner["recent_titles"] == data["owners"][0]["recent_titles"]
    assert owner["remember"] == ["偏好一句能直接发的话"]
    event = stages["select"]["events"][0]
    assert "owner" not in event and "taste" not in owner
    assert event["channel_preference"] == "明确少看"
    assert event["recent_topic"] and event["appointment_conflict"]
    writer = stages["write"]["events"][0]
    assert writer["owner"]["formats"] == {"话术": "可能喜欢"}
    assert "recent_titles" not in writer["owner"] and "editorial" in writer
    # The chart already shows both values. The calculated difference is still available.
    assert set(stages["followups"]["items"][0]["unused_facts"]) == {
        "south-open", "north-walk", "comparison-change"
    }
    for stage in ("followups", "review"):
        item = stages[stage]["items"][0]
        packet = item["context"]
        assert item["screen_visual"]
        assert not {"editorial", "comparison", "case_methods", "channel_preference"} & packet.keys()
        assert packet["editorial_brief"]["affected_visits"]
        assert packet["facts"] == writer["facts"]
        assert packet["owner"] == writer["owner"]


def test_history_and_inferred_taste_stay_local_to_the_event():
    events = contexts("host")
    cover, fridge = events["cover"], events["fridge"]
    progress = {"previous_revision": 2, "changed_facts": [next(iter(cover.facts))]}
    cover = replace(cover, owner={**cover.owner, "continuation": progress})
    cover.owner["taste"]["recent_topics"] = [cover.event["topic"]]
    packet = topic_context(cover, False)
    assert packet["continuation"] == decision_context(cover)["owner"]["continuation"] == progress
    assert packet["recent_topic"]
    other = topic_context(fridge, False)
    assert "recent_topic" not in other and "continuation" not in other
    assert "continuation" not in decision_context(fridge)["owner"]


def test_fixed_comparison_metadata_is_scoped_to_the_displayed_chart():
    ctx = contexts("visit")["gate-detour"]
    fixed = review_item(ctx, {"comparison": True})
    assert fixed["fixed_comparison"]["value_facts"] == ["north-min", "south-min"]
    assert fixed["screen_visual"]["caption"] == ctx.event["comparison"]["caption"]
    assert "fixed_comparison" not in review_item(ctx, {"comparison": False})
    assert "fixed_comparison" not in decision_context(ctx)


def test_numeric_graphics_need_two_nonnegative_numbers_in_the_same_unit():
    facts = {
        key: {"value": value, "unit": unit, "display": str(value)}
        for key, value, unit in (
            ("zero", 0, "组"), ("next", 3, "组"), ("negative", -1, "组"),
            ("flag", True, "组"), ("description", "看过6套", "组"), ("other", 4, "次"),
        )
    }
    assert numeric_series(facts) == [["zero", "next"]]
    assert not numeric_series(contexts("host")["fridge"].facts)


def test_selection_carries_choices_but_not_other_events_evidence():
    batch = resolve_events(sample())
    ctx = batch.contexts[0]
    contexts = [replace(ctx, event={**ctx.event, "id": f"e{i}"}) for i in range(7)]

    contexts[-1] = replace(contexts[-1], observed=ctx.observed + timedelta(minutes=1))
    basis = next(iter(ctx.facts))

    def select(stage, prompt, data, schema):
        cards = []
        for event in data["events"]:
            editor = Editor(skip=event["event_id"] == "e2")
            cards.extend(editor.ask(stage, prompt, {"events": [event]}, schema)["cards"])
        overlaps = [{"keep": "e3", "basis": basis, "skip": "e2"}] if len(cards) > 1 else []
        return {"overlaps": overlaps, "cards": cards}

    model = Mock()
    model.ask.side_effect = select
    selected, plans = select_topics(replace(batch, contexts=contexts), model)
    assert plans["e2"]["covered_by"] == "e3"
    assert plans["e2"]["coverage_basis"] == basis
    assert len(selected.contexts) == 6
    first, last = (call.args[2] for call in model.ask.call_args_list)
    assert first["events"][0]["event_id"] == "e6"
    assert first["already_selected"] == []
    assert last["already_selected"] == [{"angle": "本周变化", "decision": "是否要调整安排"}] * 5


def test_seller_perspective_and_followup_addition():
    data = sample()
    ctx = resolve_events(data).contexts[0]
    draft = produce(data, Editor(), personalize=True)["drafts"]["daylight-cover"]

    def decisions():
        issues, _ = inspect_draft(draft, ctx)
        return {row["field"] for row in issues if row["code"] == "decision"}

    draft["analysis"]["text"] = "回复前，需要先向业主确认可以交房的时间。"
    answer = draft["questions"][0]["answer"]
    answer["text"] = "您好，我先帮您和业主确认一下。"
    assert {"analysis", "q1"} <= decisions()
    draft["analysis"]["text"] = "面谈前可以先问问业主。"
    assert "analysis" in decisions()
    draft["analysis"]["text"] = "买家说“我先和业主确认一下”，你可以先算好最早交房日。"
    answer["text"] = "你不需要先向业主确认，可以和经纪人核对。"
    assert not decisions()
    draft["questions"][0]["label"] = "怎么回应业主"
    assert "q1" in decisions()
    draft["questions"][0]["label"] = "怎么回应买家"
    answer["text"] = draft["analysis"]["text"].rstrip("。")
    assert "q1" in decisions()
    answer["text"] = "可以请经纪人核对你们各自的交房时间。"
    draft["questions"] = [draft["questions"][0]] * 2
    assert "questions" in decisions()


def test_review_sees_recent_advice_only_in_this_owner_run():
    batch = resolve_events(sample())
    batch, _ = select_topics(batch, Editor())
    ctx = batch.contexts[0]
    events = [replace(ctx, event={**ctx.event, "id": f"e{i}"}) for i in range(9)]
    model = Editor()
    with patch.object(model, "ask", wraps=model.ask) as calls:
        write_and_review(replace(batch, contexts=events), model)
        write_and_review(batch, model)
    first, last, fresh = [call.args[2] for call in calls.call_args_list if call.args[0] == "review"]
    assert not any("reviewed_home_cards" in p for p in (first, fresh))
    assert len(last["reviewed_home_cards"]) == 8
    assert set(last["reviewed_home_cards"][0]) == {"lead", "analysis", "answers"}
    assert last["items"][0]["context"]["facts"] == ctx.facts
    assert all("reviewed_home_cards" not in call.args[2] for call in calls.call_args_list
               if call.args[0] != "review")


def test_overlap_cannot_silence_both_or_reference_another_group():
    rows = {"a": {"selected": True, "facts": ["a1"]}, "b": {"selected": False}, "c": {"selected": False}}
    match = {"keep": "a", "basis": "a1", "skip": "b"}
    for invalid in [
        [{"keep": "b", "skip": "c"}],
        [{"keep": "missing", "skip": "b"}],
        [{"keep": "a", "skip": "a"}],
        [match, match],
        [{**match, "basis": "b1"}],
    ]:
        with pytest.raises(ValueError, match="overlaps"):
            check_overlaps(rows, invalid)


def test_unanswered_viewing_needs_matching_slot_and_local_evidence():
    batch = resolve_events(sample())
    home = batch.contexts[0]
    facts = {
        "booked": {"label": "预约", "value": "本周六下午 14:30 已经约好一组带看"},
        "request": {"label": "申请", "value": "买家回复，周六下午14：30过去"},
        "pending": {"label": "进展", "value": "尚未答复这位买家"},
    }
    ctx = replace(home, event={**home.event, "channel": "买家带看"}, facts=facts)
    assert pending_viewing(ctx) == ("booked", "request", "pending")
    for request in ("周六下午14:00想来", "下周六下午14:30想来", "周六下午14:30已取消"):
        assert not pending_viewing(replace(ctx, facts={**facts, "request": {"value": request}}))
    assert not pending_viewing(replace(ctx, facts={k: facts[k] for k in ("booked", "request")}))
    assert not pending_viewing(replace(ctx, subject={**ctx.subject, "id": "neighbor"}))

    # A decision to skip the event must be corrected, even when the model reports no overlaps.
    model = Editor(skip=True)
    candidate = replace(batch, contexts=[ctx])
    with pytest.raises(ValueError, match="必须选中"):
        select_topics(candidate, model)
    assert model.rounds == ["select", "select"]

    def confirmed(stage, prompt, data, schema):
        output = Editor().ask(stage, prompt, data, schema)
        output["cards"][0].update(trigger="conflict", facts=list(facts))
        return output

    selected, _ = select_topics(candidate, Mock(ask=confirmed))
    picked = selected.contexts[0]
    with pytest.raises(ValueError, match="暂缓"):
        decide_review(picked, [], "刚发过提醒", locked=False, final=False)
    draft = produce(sample(), Editor(), personalize=True)["drafts"]["daylight-cover"]
    refs = {k: {**v, "display": v["value"]} for k, v in facts.items()}
    picked = replace(picked, facts=refs)
    for name in ("title", "lead", "analysis", "why"):
        draft[name]["facts"] = ["booked", "request"]
    draft["questions"][0]["answer"]["facts"] = ["pending"]
    assert any("补引pending" in f["problem"] for f in inspect_draft(draft, picked)[0])
    draft["lead"]["facts"].append("pending")
    assert not any("补引" in f["problem"] for f in inspect_draft(draft, picked)[0])


def test_only_the_matching_question_reaches_the_editor_and_known_is_not_evidence():
    data = sample()
    data["owners"][0].update(
        pending=["底价是多少", "何时补拍", "怎么展示客厅"], known=["已经看过首图", "联系 138 0000 0000"],
        only_pending=True,
    )
    model = Editor()
    original = model.ask

    def ask(stage, prompt, packet, schema):
        result = original(stage, prompt, packet, schema)
        if stage == "select":
            assert packet["owner"]["known"] == ["已经看过首图"]
            assert packet["owner"]["pending"] == ["何时补拍", "怎么展示客厅"]
            assert packet["owner"]["only_pending"]
            result["cards"][0].update(trigger="answer", pending_index=2)
        else:
            context = packet["events"][0] if stage == "write" else packet["items"][0]["context"]
            assert context["owner"]["current_question"] == "怎么展示客厅"
            assert "何时补拍" not in str(context) and "已经看过首图" not in str(context)
            assert context["editorial_brief"]["next_signal"] == "预约安排发生变化"
            assert set(context["facts"]) == {"cover-living", "cover-slot", "cover-plan"}
        return result

    model.ask = ask
    run = produce(data, model, personalize=True)
    assert "怎么展示客厅" not in str(run["posts"])
    assert "预约安排发生变化" not in str(run["posts"])


@pytest.mark.parametrize("change", [
    {"trigger": "answer", "pending_index": 0},
    {"trigger": "answer", "pending_index": 2},
    {"trigger": "conflict"},
    {"trigger": "hold"},
    {"next_signal": " "},
    {"next_signal": "底价多少"},
    {"facts": ["known"]},
])
def test_invalid_selection_cannot_cross_the_owner_or_fact_boundary(change):
    source = sample()
    source["owners"][0].update(pending=["需要改首图吗"], known=["已经看过首图"])

    def reply(*args):
        output = Editor().ask(*args)
        output["cards"][0].update(change)
        return output

    model = Mock()
    model.ask.side_effect = reply
    with pytest.raises(ValueError):
        select_topics(resolve_events(source), model)
    assert model.ask.call_count == 2


def test_waiting_for_a_specific_answer_prevents_unrelated_advice_but_not_conflicts():
    for event in ("daylight-cover", "gate-detour"):
        source = sample(event)
        source["owners"][0].update(work="只等买家回复", pending=["确认到访了吗"])
        if event == "daylight-cover":
            with pytest.raises(ValueError, match="只等指定结果"):
                select_topics(resolve_events(source), Editor())
        else:
            assert select_topics(resolve_events(source), Editor())[0].contexts


def test_cut_and_paste_of_several_card_sentences_is_not_a_new_answer():
    source = sample()
    ctx = resolve_events(source).contexts[0]
    draft = produce(source, Editor(), personalize=True)["drafts"]["daylight-cover"]
    lead = "现在的首图只看得到沙发。"
    analysis = "换到门口试拍一张横图，把客厅、餐厅和窗户放进同一个画面，再看能否说清现在的摆法。"
    draft["lead"]["text"] = lead
    draft["analysis"]["text"] = analysis
    answer = draft["questions"][0]["answer"]
    for text in (analysis + lead, "先试试。" + lead + analysis):
        answer["text"] = text
        assert any(f["field"] == "q1" and f["code"] == "decision" for f in inspect_draft(draft, ctx)[0])
    answer["text"] = "站在过道拍完后，把照片缩小到列表图大小，再请没来过的人指出餐桌的位置。"
    assert not any(f["code"] == "decision" for f in inspect_draft(draft, ctx)[0])
    draft["lead"]["text"] = "只看这批。门店四套房合计从十八组次降到十四组次。"
    draft["analysis"]["text"] = "门店四套房合计从十八组次降到十四组次，先核实各套记录。"
    assert any(f["field"] == "analysis" and f["code"] == "repeat" for f in inspect_draft(draft, ctx)[0])
