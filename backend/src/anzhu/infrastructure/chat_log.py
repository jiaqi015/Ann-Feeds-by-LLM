"""Keep operational metadata without persisting raw questions or answers."""
from __future__ import annotations

import json
import time
from typing import Any


class ChatLog:
    def __init__(self, path):
        self.log_path = path

    def __call__(self, question: str, post_id: str, intent: dict[str, Any], out: dict[str, Any]) -> None:
        if not self.log_path:
            return
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {
                            "ts": int(time.time()),
                            "question_chars": len(question),
                            "post": post_id,
                            "intent": intent.get("intent"),
                            "source": out.get("source"),
                            "meta": out.get("meta"),
                            "sources": [s["id"] for s in out.get("sources", [])],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError:
            pass
