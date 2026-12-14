"""Write accepted owner changes and their recommendation signals in the same transaction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from anzhu.domain import owner
from anzhu.feed.taste import site_signal


def preference_view(content: dict, state: dict) -> dict:
    return {
        "preferences": owner.preferences(content, state),
        "floor": state.get("floor", content.get("floor", {})),
    }


@dataclass
class OwnerService:
    content: dict
    update: Callable[[Callable[[dict], dict | None]], dict | None]
    now: Callable[[], str]

    def record_reads(self, body: dict) -> dict:
        return self.update(lambda draft: owner.record_reads(draft, body.get("ids")))

    def change_preferences(self, body: dict) -> dict:
        def save(draft):
            stamp = self.now()
            accepted = owner.change_preferences(self.content, draft, body, stamp)
            if accepted:
                site_signal(
                    draft,
                    self.content,
                    "preference",
                    preferences=accepted,
                    at=stamp,
                )
            return {"prefs": draft.get("prefs"), **preference_view(self.content, draft)}

        return self.update(save)

    def update_profile(self, index: int, body: dict) -> dict | None:
        return self.update(
            lambda draft: owner.update_profile(self.content, draft, index, body, self.now())
        )
