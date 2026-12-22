"""F1 simulation delivery precedes the first RSI call and never publishes a trial edit."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anzhu.api import server
from anzhu.feed import daily, delivery
from anzhu.feed.context import fingerprint
from anzhu.shared.daily_feed import SCOPE, merge_daily
from anzhu.shared.values import timestamp
from test_daily import Trial, Branches
from test_editorial_decisions import sample


def setup_site(tmp_path, monkeypatch):
    private, public = tmp_path / "private", tmp_path / "public"
    public.mkdir()
    seed = daily.read(Path(__file__).resolve().parents[1] / "examples/feed_agent/daily.json")
    at = timestamp(seed["as_of"])
    old = [{"id": "history-" + str(i)} for i in range(12)]
    base = {"posts": old, "house_of": {}, "groups": {},
            "me": {"name": "华清嘉园", "layout": "2室1厅", "area": "56.00㎡"},
            "production": {"feed_agent": dict(source_mode="simulated", home_id="mine",
                                             as_of=(at - timedelta(days=1)).isoformat()),
                           "daily": dict(SCOPE, batches={})}}
    site = SimpleNamespace(release=base, daily_dir=public, feed_tail=server._make_tail(old))
    for name, value in dict(CONTENT=base, STATE={}, ENGINE=None, _health_cache={}).items():
        monkeypatch.setattr(server, name, value)

    def build(start, brief, model, count):
        data = deepcopy(start)
        event = sample()["events"][0]
        source = sample()["sources"][0]
        event.update(subject_id="mine", occurred_at=start["as_of"])
        source.update(subject_id="mine", observed_at=start["as_of"])
        data["events"].append(event)
        data["sources"].append(source)
        data["expansion"] = dict(version=1, review="pass", added=[event["id"]])
        data["expansion"]["sha256"] = fingerprint(data)
        return data

    def readback():
        server.refresh_daily(site)
        return server.CONTENT["posts"]

    monkeypatch.setattr(daily, "build", build)
    monkeypatch.setattr(delivery, "public_posts", readback)
    return private, public, seed, at, site


def test_web_entry_then_rsi_and_immutable_original(tmp_path, monkeypatch):
    private, public, seed, at, site = setup_site(tmp_path, monkeypatch)
    stages = []
    initial = site.feed_tail[0]

    class Observe(Trial):
        def ask(self, stage, *args):
            stages.append(stage)
            if stage.startswith("rsi-") or stage == "traffic-panel":
                assert server.CONTENT["posts"][0]["meta"]["check"] == "pass"
                assert (private / ".work-2026-12-21T08" / "delivery.json").exists()
            return super().ask(stage, *args)

    # Make the trial hold the card. The public original and next slot's history must survive.
    model = Observe()
    model.read_score = 2
    result = daily.generate(private, seed, at, lambda _: model, 1, scheduled=True, publish_dir=public)
    assert result["published"] and result["status"] == "published"
    assert stages.index("review") < stages.index("rsi-world") < stages.index("rsi-content")
    assert stages.count("traffic-panel") == 8
    run = daily.read(private / result["batch"] / "run.json")
    assert run["rsi"]["held"] and run["posts"] and run["rsi"]["published_order"] == ["daylight-cover"]
    assert "已发布并回读" in (private / result["batch"] / "index.html").read_text()
    post = server.CONTENT["posts"][0]
    assert post["meta"]["source_mode"] == "simulated" and set(post["chat"]) == {"name"}
    assert server.CONTENT["posts"][1:] == site.release["posts"]
    assert server.ENGINE.content is server.CONTENT and site.feed_tail[0] != initial
    assert server.CONTENT["house_of"][post["id"]] == "mine"
    assert daily.generate(private, seed, at, Mock(side_effect=AssertionError), scheduled=True,
                          publish_dir=public) == result
    assert merge_daily(site.release, public) == server.CONTENT
    assert merge_daily(server.CONTENT, public) == server.CONTENT
    assert len(list(public.iterdir())) == 1


def test_readback_required_before_review_then_recover_without_duplicate(tmp_path, monkeypatch):
    private, public, seed, at, site = setup_site(tmp_path, monkeypatch)
    real = delivery.public_posts
    monkeypatch.setattr(delivery, "public_posts", lambda: [])
    model = Trial()
    review = Mock(wraps=daily.improve)
    monkeypatch.setattr(daily, "improve", review)
    with pytest.raises(RuntimeError, match="公网"):
        daily.generate(private, seed, at, lambda _: model, 1, scheduled=True, publish_dir=public)
    assert not review.called and not list(private.glob("20*"))
    saved = next(public.glob("*.json"))
    before = saved.read_bytes()
    monkeypatch.setattr(delivery, "public_posts", real)
    result = daily.generate(private, seed, at, lambda _: Trial(), 1, scheduled=True, publish_dir=public)
    assert review.called and result["published"] and saved.read_bytes() == before
    packet = daily.read(saved)
    packet["posts"][0]["title"] = "改稿"
    with pytest.raises(RuntimeError, match="禁止覆盖"):
        delivery.deliver(public, packet)
    assert saved.read_bytes() == before
    for change in (dict(source_mode="verified"), dict(owner_bound=True), dict(home_id="other")):
        base = deepcopy(site.release)
        base["production"]["feed_agent"].update(change)
        with pytest.raises(ValueError):
            merge_daily(base, public)
    original = server.CONTENT
    (public / "2026-12-21T13.json").write_text("{}")
    server.refresh_daily(site)
    assert server.CONTENT == original


def test_no_card_never_delivers(tmp_path, monkeypatch):
    private, public, seed, at, _ = setup_site(tmp_path, monkeypatch)
    summary = daily.generate(private, seed, at, lambda _: Trial(skip=True), 1,
                             scheduled=True, publish_dir=public)
    assert summary["status"] == "hold" and not summary["published"] and not list(public.iterdir())


def test_action_comparison_is_post_delivery(monkeypatch, tmp_path):
    private, public, seed, at, site = setup_site(tmp_path, monkeypatch)
    daily.generate(private, seed, at, lambda _: Trial(), 1, scheduled=True, publish_dir=public)

    class Follow(Branches):
        def ask(self, stage, prompt, data, schema):
            if stage.startswith("rsi-"):
                assert len(server.CONTENT["posts"]) == 14
            return super().ask(stage, prompt, data, schema)

    model = Follow()
    model.skip = False
    later = daily.generate(private, seed, at + timedelta(hours=5), lambda _: model, 1,
                           scheduled=True, publish_dir=public)
    assert later["published"] and later["action"] == "等待更好"
    assert later["previous"] == at.isoformat()
    assert "等待线独有消息" not in str(server.CONTENT)
    assert len(merge_daily(site.release, public)["posts"]) == 14
    assert len(site.release["posts"]) == 12
    run = daily.read(private / later["batch"] / "run.json")
    run["posts"][next(iter(run["posts"]))]["title"] = "未审核"
    with pytest.raises(ValueError, match="审核记录不符"):
        delivery.snapshot(run, seed)


def test_aborted_rsi_still_leaves_continuity_for_next_slot(tmp_path, monkeypatch):
    private, public, seed, at, _ = setup_site(tmp_path, monkeypatch)

    class Interrupted(Trial):
        def ask(self, stage, *args):
            if stage == "rsi-world":
                raise RuntimeError("interrupted")
            return super().ask(stage, *args)

    with pytest.raises(RuntimeError, match="interrupted"):
        daily.generate(private, seed, at, lambda _: Interrupted(), 1, scheduled=True, publish_dir=public)
    assert len(server.CONTENT["posts"]) == 13
    assert not (private / "2026-12-21T08").exists()
    model = Branches()
    model.skip = False
    second = daily.generate(private, seed, at + timedelta(hours=5), lambda _: model, 1,
                            scheduled=True, publish_dir=public)
    assert second["previous"] == at.isoformat() and len(server.CONTENT["posts"]) == 14
    assert model.plans[0]["prior_plan_only"]["watch"] == "等待反馈"
    assert len(daily.read(private / second["batch"] / "continuity.json")["recent"]) == 2
