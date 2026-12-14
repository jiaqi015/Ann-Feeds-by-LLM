"""业主数据的变更规则。只修改仓储提供的草稿，时间由调用方传入。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any


class InvalidOwnerInput(ValueError):
    """Stable reason code for a rejected command."""


@dataclass(frozen=True)
class FloorPrice:
    """Confirmed owner limit, in units of ten thousand yuan."""

    price: int | float

    def __post_init__(self):
        if type(self.price) not in (int, float) or not 100 <= self.price <= 5000:
            raise InvalidOwnerInput("invalid_floor")

    def confirmed(self, stamp: str) -> dict:
        return {"price": self.price, "confirmed_at": stamp}


def beijing_date(stamp: str | None) -> str:
    if not isinstance(stamp, str) or not stamp:
        return ""
    try:
        value = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if value.tzinfo is not None:
            value = value.astimezone(timezone(timedelta(hours=8)))
        return value.date().isoformat()
    except (ValueError, OverflowError):
        return ""


def profile_view(content: dict, state: dict) -> list:
    rows = [dict(row) for row in state.get("profile", content.get("profile", []))]
    for row in rows:
        label = str(row.get("src", "")).partition(" · ")[0]
        day = beijing_date(row.get("confirmed_at"))
        if day and label in ("你确认的", "你改的"):
            row["src"] = label + " · " + day
    return rows


def preferences(content: dict[str, Any], state: dict[str, Any]) -> dict[str, bool]:
    stored = state.get("prefs")
    stored = stored if isinstance(stored, dict) else {}
    return {
        p["key"]: bool(stored.get(p["key"], p.get("def")))
        for p in content.get("prefs", [])
        if isinstance(p, dict) and p.get("key")
    }


def record_reads(draft: dict, ids: list) -> dict:
    if not isinstance(ids, list):
        raise InvalidOwnerInput("invalid_reads")
    additions = [str(i)[:64] for i in ids[:200] if i]
    unique = dict.fromkeys([*draft.get("reads", []), *additions])
    draft["reads"] = list(unique)[-500:]
    return {"reads": draft["reads"]}


def change_preferences(content: dict, draft: dict, changes: dict, stamp: str) -> dict:
    prefs = changes.get("prefs")
    floor = changes.get("floor")
    if floor is not None:
        floor = FloorPrice(floor.get("price") if isinstance(floor, dict) else None)
    if not isinstance(prefs, dict) and floor is None:
        raise InvalidOwnerInput("missing_preferences")
    accepted = {}
    if isinstance(prefs, dict):
        values = preferences(content, draft)
        accepted = {k: v for k, v in prefs.items() if k in values and isinstance(v, bool)}
        draft["prefs"] = {**values, **accepted}
    if floor is not None:
        draft["floor"] = floor.confirmed(stamp)
    return accepted


def update_profile(content: dict, draft: dict, index: int, changes: dict, stamp: str) -> dict | None:
    confirmed = changes.get("confirm") is True
    text = changes.get("text")
    if not confirmed and (not isinstance(text, str) or not text.strip()):
        raise InvalidOwnerInput("missing_profile_text")
    rows = draft.get("profile", content.get("profile", []))
    if not 0 <= index < len(rows):
        return None
    if "profile" not in draft:
        draft["profile"] = [dict(row) for row in rows]
    row = draft["profile"][index]
    if not confirmed:
        row["text"] = text.strip()[:300]
    row.update(src=("你确认的" if confirmed else "你改的") + " · " + beijing_date(stamp), confirmed_at=stamp)
    return row
