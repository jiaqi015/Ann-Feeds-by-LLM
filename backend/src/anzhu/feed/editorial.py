"""Editorial decisions for one owner. No model, database or publication side effects."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from anzhu.owner.lens import safe_snippet


class Exclusion(Enum):
    NOT_SELECTED = "本次不推荐"
    ALREADY_DELIVERED = "已发布相同事实"
    NO_PROGRESS = "仅减少了资料，未提供新进展"
    SUPERSEDED = "已发布更新版本"
    DUPLICATE = "本批相同事实"
    DEFERRED = "审稿暂缓"
    REJECTED = "成卡审核未通过"

    def record(self, event_id, *issues):
        row = {"event_id": event_id, "code": self.name, "reason": self.value}
        if issues:
            row["issues"] = list(issues)
        return row


def deliberately_skipped(row):
    # Older saved batches only have the Chinese reason. Unknown codes always fail closed.
    if "code" in row:
        reason = Exclusion.__members__.get(row["code"])
    else:
        reason = next((x for x in Exclusion if x.value == row["reason"]), None)
    return reason is not None and reason is not Exclusion.REJECTED


@dataclass(frozen=True)
class EditorialBrief:
    """An accepted topic, scoped to the facts that can change this owner's decision."""

    owner_need: str
    decision: str
    angle: str
    research_question: str
    limit: str
    facts: tuple[str, ...]
    affected_visits: int
    trigger: str = "decision"
    pending_index: int = 0
    next_signal: str = ""

    @classmethod
    def from_selection(cls, row, available, changed, visits, *, pending=(), conflict=False):
        if type(row["selected"]) is not bool or not row["reason"].strip():
            raise ValueError("选题需要明确决定及理由")
        refs = tuple(dict.fromkeys(row["facts"]))
        if set(refs) - available.keys():
            raise ValueError("选题使用了事件以外的证据")
        trigger = row.get("trigger", "decision" if row["selected"] else "hold")
        index = row.get("pending_index", 0)
        if type(index) is not int or not 0 <= index <= len(pending):
            raise ValueError("pending_index 只能是本组业主待解问题的序号，没有对应问题时填 0")
        if trigger == "answer" and not index:
            raise ValueError("回答待解问题必须指明 pending_index")
        if trigger == "conflict" and not (visits or conflict):
            raise ValueError("未核实预约冲突，不能以冲突名义提醒")
        if row["selected"] != (trigger != "hold"):
            raise ValueError("hold 只能用于略过，选中时须说明触发原因")
        signal = safe_snippet(row.get("next_signal"))
        if "next_signal" in row and (not signal or signal != row["next_signal"].strip()):
            raise ValueError("next_signal 要写明可核实的后续变化，限 100 字，不得含私人资料")
        if not row["selected"]:
            if visits:
                raise ValueError("不能略过直接影响已约带看的事件")
            return None
        fields = {
            k: row[k].strip() for k in ("owner_need", "decision", "angle", "research_question", "limit")
        }
        if not refs or not all(fields.values()):
            raise ValueError("选题须有业主需要、取舍、切口、研究问题、依据和推断边界")
        if changed and not visits and set(refs).isdisjoint(changed):
            raise ValueError("续写选题必须引用这次新增或改变的事实")
        return cls(
            **fields, facts=refs, affected_visits=visits, trigger=trigger,
            pending_index=index, next_signal=signal,
        )

    def required_evidence(self, changed):
        if changed and not self.affected_visits:
            return set(self.facts).intersection(changed)
        return set(self.facts)


def check_candidate_batch(
    result: dict,
    *,
    event: str | None = None,
    curated: bool = False,
    new_only: bool = False,
    added_count: int | None = None,
    original_ids: set[str] | None = None,
) -> None:
    if added_count:
        new_count = len(result["posts"].keys() - (original_ids or set()))
        if new_count != added_count:
            raise ValueError(
                f"要求 {added_count} 张新增卡，审核后得到 {new_count} 张：{result['excluded']}"
            )
    if event and event not in result["posts"]:
        raise ValueError(f"指定事件未成卡。{result['excluded']}")
    if not (new_only or curated):
        return
    held = sum(map(deliberately_skipped, result["excluded"])) if curated and not new_only else 0
    if len(result["excluded"]) != held or len(result["posts"]) + held != result["input_events"]:
        raise ValueError(f"新增卡未全部通过，保留原有版本。{result['excluded']}")
