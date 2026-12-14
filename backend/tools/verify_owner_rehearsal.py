"""Rehearse selection, delivery and deduplication for the simulated appointment fixture only."""

import json
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.shared.schema import SCHEMA_VERSION
from anzhu.feed.context import resolve_events
from anzhu.feed.history import filter_delivered_events
from anzhu.feed.ledger import record_snapshot
from anzhu.recommendation.memory import apply_memory
from anzhu.feed.mix import project, verify_inputs


def verify(run):
    src = json.loads(
        (
            Path(__file__).resolve().parents[1] / "examples/feed_agent/owner-decision/rehearsal.json"
        ).read_bytes()
    )
    owner = "showings"
    if src["mode"] != "simulated" or run["mode"] != "simulated":
        raise ValueError("只允许回放演练样本")
    with TemporaryDirectory() as tmp:
        memory = Path(tmp) / "scratch.json"
        verify_inputs(run, src, memory)
        readback = project({"schema_version": SCHEMA_VERSION, "posts": []}, run, owner)
        cards = readback["posts"]
        first = cards[0]
        if first["meta"]["event_id"] != "gate-detour" or not first["recommendation"]["key"]:
            raise ValueError("已约带看冲突没有置顶")
        if "parcel-weekend" in run["posts"]:
            raise ValueError("需复核取件服务与当前带看的关联")
        print("首条", first["title"], first["recommendation"]["reason"])
        for eid, row in run["editorial_plans"].items():
            print("选用" if row.get("selected", row.get("publish")) else "搁置", eid, row["reason"])
        n = record_snapshot(memory, run, readback, owner, src["as_of"])
        if n != len(cards) or record_snapshot(memory, run, readback, owner, src["as_of"]) != 0:
            raise ValueError("登记不一致")

        def remaining(data):
            loaded = apply_memory(data, memory, [])
            result = filter_delivered_events(resolve_events(loaded), loaded["editorial_history"])
            return {c.event["id"] for c in result.contexts}

        data = deepcopy(run["source_records"])
        if remaining(data) & set(run["posts"]):
            raise ValueError("已发稿被重新选入")
        # Removal is represented by the upstream scheduler deleting a visit from the active list.
        data["owners"][0]["appointments"].pop(0)
        if "gate-detour" in remaining(data):
            raise ValueError("取消一组后重复提醒")
        data["owners"][0]["appointments"].append({"entry": "north", "at": "2026-12-12T10:30:00+08:00"})
        if "gate-detour" not in remaining(data):
            raise ValueError("漏掉新预约冲突")
        print("演练库登记", n, "条。重放没有重复，取消没有重复提醒，新增北门预约重新入选。")
        print(
            "模型请求",
            len(run["model_runs"]),
            "次，复用",
            sum(bool(row.get("replayed")) for row in run["model_runs"]),
            "次。",
        )


if __name__ == "__main__":
    verify(json.loads(Path(sys.argv[1]).read_bytes()))
