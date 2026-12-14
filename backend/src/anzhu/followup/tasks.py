"""保存跟进请求，按批准公开的周报快照执行已支持的条件。"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from copy import deepcopy
from datetime import date, datetime, timezone
from typing import Any


WEEKLY = "openhouse_weekly"
ACTIVE = "进行中"
PAUSED = "已暂停"
ENDED = "已结束"


MAX_TASKS = 200
TASK_ACTIONS = {"go:feed", "go:mine", "go:follow", "chat:visit", "chat:analyze", "chat:open",
                "ask:openhouse-weekly"}


class InvalidTask(ValueError):
    pass


def _actions(items, ident):
    if not isinstance(items, list) or len(items) > 6:
        raise InvalidTask("invalid_actions")
    allowed = TASK_ACTIONS | {"pause:" + ident}
    actions = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"act", "label"}:
            raise InvalidTask("invalid_actions")
        act, label = item["act"], item["label"]
        if (not isinstance(act, str) or act not in allowed or not isinstance(label, str)
                or not 1 <= len(label.strip()) <= 40 or any(a["act"] == act for a in actions)):
            raise InvalidTask("invalid_actions")
        actions.append({"label": label.strip(), "act": act})
    return actions


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def weekly_request(text: str) -> bool:
    q = re.sub(r"\s+", "", text).lower()
    return (
        ("开放日" in q or "openhouse" in q)
        and "周报" in q
        and any(x in q for x in ("更新", "发布", "新一期"))
        and any(x in q for x in ("提醒", "盯", "通知", "跟进"))
    )


def _writable_rows(state: dict, seed: list[dict]) -> list[dict]:
    if "tasks" not in state:
        state["tasks"] = deepcopy(seed)
    return state["tasks"]


def create(state: dict[str, Any], seed: list[dict], body: dict) -> dict | None:
    if not isinstance(body.get("title", ""), str) or not isinstance(body.get("cond", ""), str):
        raise InvalidTask("invalid_task_text")
    title = body.get("title", "").strip()[:160]
    if not title:
        return None
    rows = state.get("tasks", seed)
    ident = str(body.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ident):
        ident = "t-" + uuid.uuid4().hex
    for row in rows:
        if row.get("id") == ident:
            return row
    cond = str(body.get("cond") or "").strip()[:400]
    weekly = weekly_request(title + " " + cond)
    if weekly:
        for row in rows:
            if row.get("status") == ACTIVE and (row.get("watch") or {}).get("rule") == WEEKLY:
                return row
    if len(rows) >= MAX_TASKS:
        raise InvalidTask("task_limit")
    if "due" in body:
        due = body["due"]
        if not isinstance(due, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", due):
            raise InvalidTask("invalid_due")
        try:
            date.fromisoformat(due)
        except ValueError as exc:
            raise InvalidTask("invalid_due") from exc
    actions = _actions(body.get("actions", []), ident)
    if not any(a.get("act") == "pause:" + ident for a in actions):
        actions.append({"label": "暂停", "act": "pause:" + ident})
    task = {"id": ident, "title": title, "cond": cond, "status": ACTIVE, "statusCls": "",
            "created_at": now_iso(), "latestTag": "新建", "latest": "", "actions": actions}
    if "due" in body:
        task["due"] = body["due"]
    if weekly:
        task["watch"] = {"rule": WEEKLY, "phase": "waiting_for_baseline"}
        if not any(a["act"] == "ask:openhouse-weekly" for a in actions):
            actions.insert(0, {"label": "看公开周报", "act": "ask:openhouse-weekly"})
    _writable_rows(state, seed).insert(0, task)
    return task


def patch(state: dict[str, Any], seed: list[dict], task_id: str, body: dict) -> dict | None:
    if set(body) != {"status"} or body["status"] not in (ACTIVE, PAUSED, ENDED):
        raise InvalidTask("invalid_task_status")
    for i, row in enumerate(state.get("tasks", seed)):
        if row.get("id") != task_id:
            continue
        if row.get("status") != body["status"]:
            row = _writable_rows(state, seed)[i]
            row["status"] = body["status"]
        return row
    return None


def watches(rows: list[dict]) -> bool:
    return any(t.get("status") == ACTIVE and (t.get("watch") or {}).get("rule") == WEEKLY for t in rows)


def label(task: dict) -> str:
    status = task.get("status")
    if status in (PAUSED, ENDED):
        return status
    phase = (task.get("watch") or {}).get("phase")
    return {"monitoring": "自动跟进", "waiting_for_baseline": "等待首查"}.get(phase, "已记录")


def observe_weekly(rows: list[dict], source: dict) -> int:
    as_of = str(source.get("as_of") or "")[:10]
    observed_at = source.get("observed_at")
    value = source.get("value")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of) or not observed_at or not value:
        return 0
    fingerprint = hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    changed = 0
    for row in rows:
        watch = row.get("watch") or {}
        if row.get("status") != ACTIVE or watch.get("rule") != WEEKLY:
            continue
        old_date = watch.get("as_of", "")
        if as_of < old_date or observed_at < watch.get("observed_at", 0):
            continue
        is_update = bool(old_date) and (as_of != old_date or fingerprint != watch.get("fingerprint"))
        watch.update(phase="monitoring", as_of=as_of, fingerprint=fingerprint, observed_at=observed_at)
        if is_update:
            row.update(latest=f"开放日公开周报有更新，数据日期 {as_of}。",
                       latestTag="周报更新", updated_at=now_iso())
            watch["notice_at"] = row["updated_at"]
            changed += 1
    return changed
