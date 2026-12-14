"""Write accepted owner changes and their recommendation signals in the same transaction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from anzhu.owner import model as owner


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
    record_signal: Callable

    def record_reads(self, body: dict) -> dict:
        return self.update(lambda draft: owner.record_reads(draft, body.get("ids")))

    def change_preferences(self, body: dict) -> dict:
        def save(draft):
            stamp = self.now()
            accepted = owner.change_preferences(self.content, draft, body, stamp)
            if accepted:
                self.record_signal(
                    draft,
                    self.content,
                    "preference",
                    preferences=accepted,
                    at=stamp,
                )
            return {"prefs": draft.get("prefs"), **preference_view(self.content, draft)}

        return self.update(save)

    def record_followup(self, post_id: str, answer: dict, *, opt_out: bool):
        if opt_out or not answer.get("meta", {}).get("evidence_followup"):
            return
        post = next((p for p in self.content.get("posts", []) if p["id"] == post_id), None)
        if post:
            self.update(lambda draft: self.record_signal(draft, self.content, "followup", post=post, at=self.now()))

    def update_profile(self, index: int, body: dict) -> dict | None:
        return self.update(
            lambda draft: owner.update_profile(self.content, draft, index, body, self.now())
        )
