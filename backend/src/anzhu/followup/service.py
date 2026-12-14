"""One task collection per site. Fetch remote data outside the write transaction."""

from __future__ import annotations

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
        return self.update(lambda draft: tasks.observe_weekly(draft.get("tasks", []), source))
