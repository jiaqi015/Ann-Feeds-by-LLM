"""One task collection per site. Fetch remote data outside the write transaction."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Callable

from anzhu.followup import tasks


@dataclass
class TaskService:
    seed: list[dict]
    read: Callable
    update: Callable
    wake: Callable

    def list_tasks(self):
        return self.read().get("tasks", self.seed)

    def _save(self, command, *args):
        task = self.update(lambda draft: command(draft, self.seed, *args))
        if task and task.get("watch"):
            self.wake()
        return task

    def create(self, body):
        return self._save(tasks.create, body)

    def change(self, task_id, body):
        return self._save(tasks.patch, task_id, body)

    def refresh(self, fetch):
        if not tasks.watches(self.list_tasks()):
            return 0
        source = fetch().get("O:weekly") or {}
        # Recheck status after the network call. An owner may have paused meanwhile.
        def apply(draft):
            if "tasks" in draft:
                return tasks.observe_weekly(draft["tasks"], source)
            rows = deepcopy(self.seed)
            changed = tasks.observe_weekly(rows, source)
            if rows != self.seed:
                draft["tasks"] = rows
            return changed

        return self.update(apply)
