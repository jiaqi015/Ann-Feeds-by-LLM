"""Assemble the online conversation with explicit access to approved state and external sources."""
from datetime import datetime, timezone

from anzhu.chat.context import owner_snapshot
from anzhu.chat.engine import Engine
from anzhu.followup.service import TaskService
from anzhu.infrastructure.chat_log import ChatLog
from anzhu.infrastructure.dsh_bridge import DshBridge
from anzhu.infrastructure.openhouse import OpenHouseContext
from anzhu.infrastructure.repo import StateStore
from anzhu.owner.service import OwnerService
from anzhu.recommendation.taste import site_signal


def build_engine(harness, content, state, log_path="", dsh=None, reports=None):
    owner = StateStore(state, "profile", "floor", "tasks", "prefs")
    return Engine(
        harness,
        content,
        lambda: owner_snapshot(content, owner.read()),
        dsh=dsh if dsh is not None else DshBridge(),
        reports=reports if reports is not None else OpenHouseContext(),
        log=ChatLog(log_path),
    )


def build_owner_service(content, state):
    store = StateStore(state, "reads", "prefs", "floor", "profile", "editorial_memory")
    return OwnerService(content, store.update, lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        site_signal)


def build_task_service(content, state, wake):
    store = StateStore(state, "tasks")
    return TaskService(content.get("tasks", []), store.read, store.update, wake)
