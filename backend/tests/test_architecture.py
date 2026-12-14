"""Business dependencies, transaction isolation and privacy are executable contracts."""

import ast
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from anzhu.api.runtime import build_engine, build_owner_service, build_task_service
from anzhu.followup import tasks
from anzhu.infrastructure import repo
from anzhu.owner.model import FloorPrice, InvalidOwnerInput

ROOT = Path(__file__).resolve().parents[1] / "src/anzhu"


def test_context_dependencies():
    # Include imports inside functions. Feature modules must not boot runtime adapters.
    allowed = {
        "shared": set(),
        "property": {"shared"},
        "owner": {"shared"},
        "followup": set(),
        "recommendation": {"property", "shared"},
        "infrastructure": {"shared"},
        "chat": {"shared", "property", "owner", "followup"},
        "feed": {"property", "shared", "owner", "recommendation"},
        "api": {"shared", "owner", "property", "followup", "recommendation", "infrastructure", "chat"},
    }
    for file in ROOT.rglob("*.py"):
        path = file.relative_to(ROOT)
        if path.name == "__init__.py" and len(path.parts) == 1:
            continue
        package = path.parts[0]
        permitted = allowed[package] | {package}
        if str(path) == "feed/runtime.py":
            permitted.add("infrastructure")
        if str(path) == "feed/prompts/__main__.py":
            permitted.add("chat")
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.ImportFrom):
                assert not node.level, path
                imports = [node.module] if node.module != "anzhu" else ["anzhu." + n.name for n in node.names]
            elif isinstance(node, ast.Import):
                imports = [n.name for n in node.names]
            else:
                continue
            for name in imports:
                if name.startswith("anzhu."):
                    assert name.split(".")[1] in permitted, (path, name)


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(repo, "DATA_DIR", str(tmp_path))
    return {"floor": {"price": 499}, "other": {"untouched": True}}


def test_cross_context_write_is_rejected_without_partial_save(state, tmp_path):
    store = repo.StateStore(state, "tasks")

    def bad_edit(draft):
        assert "floor" not in draft
        draft.update(tasks=[{}], floor={"price": 510})

    with pytest.raises(ValueError):
        store.update(bad_edit)
    assert state == {"floor": {"price": 499}, "other": {"untouched": True}}
    assert not list(tmp_path.iterdir())


def test_preference_and_signal_fail_together(state, tmp_path):
    service = build_owner_service({"prefs": [{"key": "lessLife"}]}, state)
    service.record_signal = Mock(side_effect=ValueError("signal rejected"))
    with pytest.raises(ValueError, match="signal rejected"):
        service.change_preferences({"floor": {"price": 525}, "prefs": {"lessLife": True}})
    assert state["floor"]["price"] == 499 and "prefs" not in state
    assert not list(tmp_path.iterdir())


def test_disk_failure_never_notifies_a_watch(state, monkeypatch):
    wake = Mock()
    service = build_task_service({}, state, wake)
    monkeypatch.setattr(repo.os, "replace", Mock(side_effect=OSError("disk")))
    with pytest.raises(OSError):
        service.create({"title": "开放日周报更新后提醒我"})
    assert "tasks" not in state
    wake.assert_not_called()


def test_concurrent_writes_and_retry_preserve_owner_data(state, tmp_path):
    service = build_task_service({}, state, Mock())
    owner = build_owner_service({}, state)

    def edit(i):
        task = service.create({"id": str(i), "title": "跟进"})
        task["title"] = "detached"
        owner.record_reads({"ids": [str(i)]})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(edit, list(range(40)) * 2))
    assert json.loads((tmp_path / "state.json").read_bytes()) == state
    assert len(state["tasks"]) == len(state["reads"]) == 40
    assert {row["id"] for row in state["tasks"]} == set(state["reads"]) == set(map(str, range(40)))
    assert all(row["title"] == "跟进" for row in state["tasks"])
    assert state["floor"]["price"] == 499 and state["other"]["untouched"]


def test_seed_watch_records_baseline_without_mutating_content(state):
    seed = [{"id": "seed", "status": tasks.ACTIVE, "watch": {"rule": tasks.WEEKLY}}]
    service = build_task_service({"tasks": seed}, state, Mock())
    assert service.refresh(lambda: {}) == 0
    assert "tasks" not in state
    source = {"observed_at": 1, "as_of": "2026-12-14", "value": {"cities": 9}}
    assert service.refresh(lambda: {"O:weekly": source}) == 0
    assert state["tasks"][0]["watch"]["phase"] == "monitoring"
    source.update(observed_at=2, as_of="2026-12-15")
    assert service.refresh(lambda: {"O:weekly": source}) == 1
    assert state["tasks"][0]["latestTag"] == "周报更新"
    assert seed[0]["watch"] == {"rule": tasks.WEEKLY}


def test_pause_during_fetch_cannot_apply_stale_weekly_update(state):
    service = build_task_service({}, state, Mock())
    task = service.create({"title": "开放日周报更新后提醒我"})

    def pause_during_fetch():
        service.change(task["id"], {"status": tasks.PAUSED})
        return {"O:weekly": {"observed_at": 1, "as_of": "2026-12-14", "value": {"cities": 9}}}

    assert service.refresh(pause_during_fetch) == 0
    assert "as_of" not in state["tasks"][0]["watch"]
    service.refresh(Mock(side_effect=AssertionError("paused")))


def test_simulation_does_not_read_owner_state_or_save_raw_questions(state, tmp_path):
    path = tmp_path / "chat.jsonl"
    engine = build_engine(Mock(available=False, model="offline"), {
        "posts": [], "production": {"source_mode": "simulated"}
    }, state, log_path=str(path))
    engine.read_owner = Mock(side_effect=AssertionError("owner data"))
    result = engine.reply("帮我总结今天的动态")
    assert result["source"] == "agent_tool"
    assert "帮我总结今天的动态" not in path.read_text()
    engine.read_owner.assert_not_called()


@pytest.mark.parametrize("price", [True, 99, 5001, float("nan"), "499"])
def test_invalid_floor_cannot_be_constructed(price):
    with pytest.raises(InvalidOwnerInput):
        FloorPrice(price)
