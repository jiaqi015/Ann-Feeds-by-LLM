"""Change the owner without changing the evidence or the seller's task."""

import json
from dataclasses import replace
from unittest.mock import patch

from anzhu.feed.context import resolve_events
from anzhu.feed.presentation import decision_context, numeric_series
from anzhu.feed.production import produce
from anzhu.feed.review import review_item
from anzhu.feed.selection import topic_context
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
