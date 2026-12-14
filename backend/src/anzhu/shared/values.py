"""Feed identifiers and instants shared by feedback collection and event ingestion."""

import re
from datetime import datetime


def timestamp(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"需要 ISO 8601 时间：{value!r}") from exc
    if result.utcoffset() is None:
        raise ValueError(f"时间缺少时区：{value}")
    return result


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value):
        raise ValueError(f"无效标识：{value!r}")
    return value
