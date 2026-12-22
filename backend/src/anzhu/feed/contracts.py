"""Model output contracts. Shared by adapters, independent of transport and credentials."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Protocol

from anzhu.shared.schema import CHANNELS


class TextModel(Protocol):
    model: str
    receipts: list[dict]

    def ask(self, stage: str, prompt: str, data: dict, schema: dict) -> dict: ...


def ask_many(
    model: TextModel,
    calls: list[tuple[str, str, dict, dict]],
    *,
    max_workers: int = 4,
) -> list[dict]:
    if len(calls) <= 1 or not getattr(model, "parallel_safe", False):
        return [model.ask(*call) for call in calls]
    with ThreadPoolExecutor(max_workers=min(max_workers, len(calls))) as pool:
        futures = [pool.submit(model.ask, *call) for call in calls]
        return [future.result() for future in futures]


def object_schema(**fields) -> dict:
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def array(items: dict) -> dict:
    return {"type": "array", "items": items}


TEXT = {"type": "string"}
BOOL = {"type": "boolean"}
CLAIM = object_schema(text=TEXT, facts=array(TEXT))
QUESTIONS = array(object_schema(label=TEXT, question=TEXT, answer=CLAIM))
STATUS_ROW = object_schema(fact=TEXT, label=TEXT, value=TEXT, done=BOOL)
GRAPHIC = object_schema(
    type={"type": "string", "enum": ["bars", "steps", "timeline", "gap", "week", "room", "quote"]},
    caption=TEXT,
    caption_facts=array(TEXT),
    items=array(object_schema(label=TEXT, fact=TEXT)),
)
# Choose one representation by construction, including when revising the graphic alone.
VISUAL_CHOICE = {
    "anyOf": [
        {"type": "null"},
        {"type": "string", "enum": ["comparison"]},
        object_schema(status_items=array(STATUS_ROW)),
        GRAPHIC,
    ]
}
ARTICLES = object_schema(
    cards=array(
        object_schema(
            event_id=TEXT,
            title=CLAIM,
            lead=CLAIM,
            analysis=CLAIM,
            why=CLAIM,
            lead_focus=TEXT,
            visual=VISUAL_CHOICE,
        )
    )
)
FOLLOWUPS = object_schema(
    cards=array(object_schema(event_id=TEXT, questions=QUESTIONS, single_reason=TEXT))
)
REVIEWS = object_schema(cards=array(object_schema(event_id=TEXT, issues=array(TEXT))))


# The same definitions govern writing, questioning, repair and review.
TARGETS = ("title", "lead", "analysis", "why", "visual", "q1", "q2", "questions")
CATEGORIES = ("evidence", "scope", "status", "decision", "promise", "repeat", "readability", "visual")
FINDINGS = object_schema(
    cards=array(
        object_schema(
            event_id=TEXT,
            defer_reason=TEXT,
            issues=array(
                object_schema(
                    field={"type": "string", "enum": list(TARGETS)},
                    code={"type": "string", "enum": list(CATEGORIES)},
                    problem=TEXT,
                )
            ),
        )
    )
)
PATCHES = {
    **{name: CLAIM for name in ("title", "lead", "analysis", "why")},
    "visual": VISUAL_CHOICE,
    "questions": object_schema(questions=QUESTIONS, single_reason=TEXT),
    "q1": QUESTIONS["items"],
    "q2": QUESTIONS["items"],
}

SELECTION = object_schema(
    overlaps=array(object_schema(keep=TEXT, basis=TEXT, skip=TEXT)),
    cards=array(
        object_schema(
            event_id=TEXT,
            selected=BOOL,
            trigger={"type": "string", "enum": ["answer", "decision", "conflict", "hold"]},
            pending_index={"type": "integer"},
            next_signal=TEXT,
            reason=TEXT,
            decision=TEXT,
            owner_need=TEXT,
            angle=TEXT,
            limit=TEXT,
            facts=array(TEXT),
            research_question=TEXT,
        )
    )
)


COMPARISON = object_schema(before=TEXT, after=TEXT, caption=TEXT, before_label=TEXT, after_label=TEXT)

SIMULATION = object_schema(
    events=array(
        object_schema(
            id=TEXT,
            subject_id=TEXT,
            scope={"type": "string", "enum": ["房源", "片区", "市场"]},
            type=TEXT,
            label=TEXT,
            topic=TEXT,
            channel={"type": "string", "enum": list(CHANNELS)},
            occurred_at=TEXT,
            effective_from=TEXT,
            effective_until=TEXT,
            appointment_entry=TEXT,
            source_label=TEXT,
            positive=BOOL,
            observe=BOOL,
            unknowns=array(TEXT),
            facts=array(
                object_schema(id=TEXT, label=TEXT, value={"anyOf": [TEXT, {"type": "number"}]}, unit=TEXT)
            ),
            comparison={"anyOf": [COMPARISON, {"type": "null"}]},
        )
    )
)

ART_PLAN = object_schema(draw=BOOL, reason=TEXT, prompt=TEXT, caption=TEXT, alt=TEXT, labels=array(TEXT))

PICKS = object_schema(picks=array(object_schema(event_id=TEXT, file=TEXT)))


def matches(value, schema):
    return not schema_error(value, schema)


def schema_error(value, schema, path="$"):
    """Report the first broken contract without echoing private model output."""
    if "anyOf" in schema:
        if any(matches(value, part) for part in schema["anyOf"]):
            return ""
        hint = "，无合适图形时填 null" if schema == VISUAL_CHOICE else ""
        return f"{path} 不符合可选结构{hint}"
    kind = schema["type"]
    if kind == "object" and isinstance(value, dict):
        fields = schema["properties"]
        if set(value) != set(fields):
            return f"{path} 必须且只能包含 {', '.join(fields)}"
        for key, sub in fields.items():
            if error := schema_error(value[key], sub, f"{path}.{key}"):
                return error
        return ""
    if kind == "array" and isinstance(value, list):
        for index, item in enumerate(value):
            if error := schema_error(item, schema["items"], f"{path}[{index}]"):
                return error
        return ""
    if "enum" in schema and value not in schema["enum"]:
        return f"{path} 只能选择 {schema['enum']}"
    valid = (
        (kind == "string" and isinstance(value, str))
        or (kind == "boolean" and type(value) == bool)
        or (kind == "null" and value is None)
        or (kind == "number" and type(value) in (int, float))
        or (kind == "integer" and type(value) == int)
    )
    return "" if valid else f"{path} 应为 {kind}"


def keyed_cards(output: dict, expected: Iterable[str]) -> dict:
    cards = output["cards"]
    keyed = {row["event_id"]: row for row in cards}
    if len(keyed) != len(cards) or set(keyed) != set(expected):
        raise ValueError("模型应当为每个事件只返回一条对应记录")
    return keyed
