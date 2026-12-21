"""Contracts at the boundaries most likely to drift during an F1 change."""

import ast
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from anzhu.api.bootstrap import bootstrap, card_views
from anzhu.owner.service import OwnerService
from anzhu.owner.model import InvalidOwnerInput
from anzhu.feed import prompts
from anzhu.feed.checkpoints import ReplayModel, atomic_json, codex_request
from anzhu.feed.editorial import check_candidate_batch
from anzhu.feed.prompts.__main__ import main, stages

ROOT = Path(__file__).resolve().parents[2]
ANZHU = ROOT / "backend/src/anzhu"


def test_rules_do_not_import_transports_or_writers():
    pure = {
        "feed": ("context", "charts", "history", "assessment", "editorial", "validation",
                 "presentation", "revisions", "cards", "contracts"),
        "shared": ("schema", "values"),
        "recommendation": ("ranking", "taste"),
        "property": ("facts", "events", "listing"),
        "followup": ("tasks",),
        "owner": ("model", "lens"),
    }
    allowed = {f"anzhu.{package}.{name}" for package, names in pure.items() for name in names}
    for module in allowed:
        file = ANZHU.joinpath(*module.split(".")[1:]).with_suffix(".py")
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.ImportFrom):
                assert not node.level, file
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [n.name for n in node.names]
            else:
                continue
            for name in names:
                if name.startswith("anzhu"):
                    assert name in allowed, (file, name)
                assert name.split(".")[0] not in {"http", "subprocess", "fcntl", "requests", "socket"}, (
                    file,
                    name,
                )


def test_catalog_runs_the_prompts_it_displays(capsys):
    fake = Mock()
    for key, stage in stages(["q2"]).items():
        stage.run(fake, {"one": "item"})
        fake.ask.assert_called_with(stage.name, stage.instruction, {"one": "item"}, stage.output)
        main([key, "--schema"] + (["--fields", "q2"] if key in {"rewrite", "repair"} else []))
        assert json.loads(capsys.readouterr().out) == stage.output
    assert prompts.selection_stage(True).instruction != prompts.SELECT.instruction
    assert prompts.audit_stage(True).instruction != prompts.AUDIT.instruction
    repair = prompts.repair("repair", {"one": ["q1"], "two": ["analysis", "visual"]})
    assert repair.output["properties"]["one"]["required"] == ["q1"]
    assert repair.output["properties"]["two"]["required"] == ["analysis", "visual"]
    assert not repair.output["properties"]["one"]["additionalProperties"]


def test_replay_never_falls_through_or_writes(tmp_path):
    model = ReplayModel("test", tmp_path)
    stage = prompts.WRITE
    with pytest.raises(ValueError, match="离线回放"):
        stage.run(model, {})
    assert not list(tmp_path.iterdir())
    _, _, key = codex_request(tmp_path, stage.name, "test", stage.instruction, {}, stage.output)
    atomic_json(key, {"receipt": {"stage": "write", "model": "test"}, "answer": {"cards": []}})
    prior = key.read_bytes()
    assert stage.run(model, {}) == {"cards": []}
    assert model.receipts[0]["replayed"]
    with pytest.raises(ValueError, match="离线回放"):
        stage.run(model, {"owner": "other"})
    assert key.read_bytes() == prior and list(tmp_path.iterdir()) == [key]


def test_delivery_can_skip_a_held_topic_but_not_a_failed_review():
    run = {"input_events": 2, "posts": {"a": {}}, "excluded": [{"reason": "本次不推荐"}]}
    check_candidate_batch(run, curated=True)
    with pytest.raises(ValueError):
        check_candidate_batch(run, new_only=True)
    with pytest.raises(ValueError):
        check_candidate_batch(run, event="b", curated=True)
    run["excluded"][0]["reason"] = "成卡审核未通过"
    with pytest.raises(ValueError):
        check_candidate_batch(run, curated=True)


def test_owner_writes_validate_first_and_preserve_content():
    content = {"prefs": [{"key": "lessLife", "def": False}], "profile": [{"text": "原文"}]}
    original = deepcopy(content)
    state = {}
    service = OwnerService(content, lambda edit: edit(state), lambda: "2026-12-13T01:00:00+00:00", Mock())
    with pytest.raises(InvalidOwnerInput, match="invalid_floor"):
        service.change_preferences({"floor": {"price": False}, "prefs": {"lessLife": True}})
    assert service.update_profile(10, {"confirm": True}) is None
    assert state == {}
    service.update_profile(0, {"text": " 新目标 "})
    service.update_profile(0, {"confirm": True})
    result = service.change_preferences(
        {"prefs": {"lessLife": True, "surprise": True}, "floor": {"price": 480}}
    )
    assert result["preferences"] == {"lessLife": True}
    service.record_signal.assert_called_once()
    assert service.record_reads({"ids": ["a", "a", "b"]}) == {"reads": ["a", "b"]}
    assert state["profile"][0]["text"] == "新目标"
    assert content == original
    state["tasks"] = [{"id": "persisted"}]
    boot = bootstrap(
        content, state, model_available=False, chat_available=True, dsh=False, history=8, max_text=500
    )
    assert boot["tasks"] == state["tasks"] and boot["profile"] == state["profile"]
    assert boot["floor"]["price"] == 480
    assert "totalShows" not in boot["me"] and boot["pool_size"] is None


def test_legacy_copy_does_not_overwrite_a_revised_analysis_or_why():
    data = json.loads((ROOT / "backend/data/content.json").read_bytes())
    for pid in ("deal-rebound", "elder-care", "home-service"):
        post = next(p for p in data["posts"] if p["id"] == pid)
        original = deepcopy(post)
        correction = card_views([post])[pid]["clarification"]
        assert correction["analysis"] and not correction["why"]
        assert post == original
        for field in ("why", "analysis"):
            assert "clarification" not in card_views([{**post, field: "新稿"}])[pid]


def test_release_is_self_contained_and_excludes_editor_data(tmp_path):
    target = tmp_path / "candidate"
    # Build from the current development snapshot without relying on the previous release.
    content = ROOT / "backend/data/content.json"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "deploy/build_release.py"),
            "--content",
            str(content),
            "--output",
            str(target),
        ],
        cwd=tmp_path,
        check=True,
    )
    original = json.loads(content.read_bytes())
    delivered = json.loads((target / "backend/data/content.json").read_bytes())
    assert [p["id"] for p in delivered["posts"]] == [p["id"] for p in original["posts"]]
    for post, source in zip(delivered["posts"], original["posts"]):
        assert post["chat"] == {"name": source["chat"]["name"]}
        assert "compare" not in post and "original_detail" not in post
        assert post["q"] == source["q"] and post.get("evidence") == source.get("evidence")
    assert all(set(item) == {"user"} for item in delivered.get("shared", {}).values())
    assert (target / "frontend/index.html").read_bytes() == (ROOT / "frontend/index.html").read_bytes()
    for name in (
        "backend/tests",
        "backend/tools",
        "backend/fixtures",
        "backend/data/chat_log.jsonl",
        "backend/data/config_import.json",
        "backend/data/runs",
        "backend/src/anzhu/feed/prompts",
        "backend/src/anzhu/feed/context.py",
        "backend/src/anzhu/feed/editorial.py",
        "backend/legacy",
        "frontend/build_frontend.py",
        "frontend/index.template.html",
    ):
        assert not (target / name).exists()
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            """
import sys
sys.path.insert(0,"backend/src")
from anzhu.api import server
from anzhu.infrastructure import repo
repo.DATA_DIR = "backend/data"
content = repo.load_content()
assert content["posts"] and server.bootstrap(content,{},model_available=False,chat_available=False,
    dsh=False,history=1,max_text=500)["display"]
assert "anzhu.feed" not in sys.modules
from pathlib import Path
assert not (Path("backend/src/anzhu/feed")).exists()
""",
        ],
        cwd=target,
        check=True,
    )


def test_active_code_never_imports_retired_generators():
    for file in ANZHU.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                modules = (
                    [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else [x.name for x in node.names]
                )
                assert all(name.split(".")[0] != "legacy" for name in modules), file


@pytest.mark.parametrize("stamp,day", [
    ("2026-12-31T15:59:59+00:00", "2026-12-31"),
    ("2026-12-31T16:00:00Z", "2027-01-01"),
    ("2027-01-01T00:05:00+08:00", "2027-01-01"),
])
def test_owner_dates_use_beijing_time_without_rewriting_timestamps(stamp, day):
    from anzhu.chat.context import owner_snapshot, owner_sources
    from anzhu.owner.model import update_profile

    content = {"profile": [{"label": "目标", "text": "尽快"}]}
    state = {"floor": {"price": 500, "confirmed_at": stamp}}
    row = update_profile(content, state, 0, {"confirm": True}, stamp)
    assert row["confirmed_at"] == stamp and row["src"] == "你确认的 · " + day
    row["src"] = "你改的 · 2026-12-31"
    refs = owner_sources(owner_snapshot(content, state))
    assert refs["M:floor"]["as_of"] == day
    assert day in refs["M:profile"]["value"]
    assert row["src"] == "你改的 · 2026-12-31"
