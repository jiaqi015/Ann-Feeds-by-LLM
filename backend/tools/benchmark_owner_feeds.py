"""Replay isolated simulated owner batches. Never publish or update the shared owner ledger."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.shared.schema import SCHEMA_VERSION
from anzhu.feed.checkpoints import ReplayModel
from anzhu.feed.editorial import Exclusion, deliberately_skipped
from anzhu.feed.ledger import record_snapshot
from anzhu.feed.mix import project
from anzhu.feed.model import CodexModel
from anzhu.feed.production import NoUpdate, produce

FIXTURES = Path(__file__).resolve().parents[1] / "examples/feed_agent/owner-benchmark"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run_benchmark(source, model):
    try:
        return produce(source, model, personalize=True)
    except NoUpdate as outcome:
        return outcome.report


def check(run, source, owner):
    if run["source_records"] != source or source["mode"] != "simulated":
        raise ValueError("演练输入已变，请更换工作目录")
    selected = {k for k, v in run["editorial_plans"].items() if v.get("selected", v.get("publish"))}
    log = run["revision_log"]
    approved = set(run["posts"])
    failed = {x["event_id"] for x in run["excluded"] if not deliberately_skipped(x)}
    deferred = {r["event_id"] for r in run["excluded"] if r.get("code") == Exclusion.DEFERRED.name}
    if set(log) != selected or approved | failed | deferred != selected or approved & (failed | deferred):
        raise ValueError("选题、审稿记录与出稿结果不匹配")
    for key, rows in log.items():
        if (
            not 1 <= len(rows) <= 3
            or bool(rows[-1]["issues"]) != (key in failed)
            or bool(rows[-1].get("defer_reason")) != (key in deferred)
        ):
            raise ValueError(f"缺少有效复核结论 {key}")
    # Only use an empty, temporary history to exercise delivery readback and deduplication.
    if approved and not failed:
        view = project({"schema_version": SCHEMA_VERSION, "posts": []}, run, owner)
        with TemporaryDirectory() as tmp:
            args = (Path(tmp) / "history.json", run, view, owner, run["as_of"])
            if record_snapshot(*args) != len(approved) or record_snapshot(*args) != 0:
                raise ValueError("重复回读产生额外记录")
    return {
        "input": len(source["events"]),
        "selected": len(selected),
        "deferred": len(deferred),
        "first_pass": sum(not log[key][0]["issues"] for key in approved),
        "edits": sum(len(rows) - 1 + bool(rows[-1].get("stopped")) for rows in log.values()),
        "approved": len(approved),
        "passed_batch": int(not failed),
        "eligible_for_delivery": len(approved) if not failed else 0,
        "model_steps_after_selection": sum(r["stage"] != "select" for r in run["model_runs"]),
        "cached_steps": sum(bool(r.get("replayed")) for r in run["model_runs"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--replay", action="store_true", help="只用已有模型回执重跑生产，逐字段核对输出，不改原始记录"
    )
    mode.add_argument("--generate", action="store_true", help="调用模型为缺失的演练批次生成候选稿")
    parser.add_argument("--model", default="gpt-6.2-sol")
    args = parser.parse_args()
    totals, issues = Counter(), Counter()
    fixtures = sorted(FIXTURES.glob("*.json"))
    if not fixtures:
        raise SystemExit("找不到演练样本")
    for file in fixtures:
        source, owner = load(file), file.stem
        if source["mode"] != "simulated" or [o["id"] for o in source["owners"]] != [owner]:
            raise ValueError("只接受本业主的独立模拟环境")
        folder = args.work / owner
        out = folder / "result.json"
        if args.generate and not out.exists():
            model = CodexModel(args.model, timeout=145, work=folder / "cache")
            result = run_benchmark(source, model)
            with out.open("x", encoding="utf-8") as stream:
                json.dump(result, stream, ensure_ascii=False, indent=2)
        run = load(out)
        if args.replay:
            replay = ReplayModel(args.model, folder / "cache")
            current = run_benchmark(source, replay)
            changed = sorted(
                k
                for k in run.keys() | current.keys()
                if k != "model_runs" and run.get(k) != current.get(k)
            )
            if changed or [r["stage"] for r in current["model_runs"]] != [
                r["stage"] for r in run["model_runs"]
            ]:
                raise ValueError(f"{owner} 和基线不同：{changed or ['model_runs']}")
            run = current
        stats = check(run, source, owner)
        totals.update(stats)
        for rows in run["revision_log"].values():
            issues.update(issue["code"] for row in rows for issue in row["issues"])
        ranking = run["feeds"][owner]["ranking"]
        print(owner, json.dumps(stats), "lead", ranking[0]["event_id"] if ranking else "无新卡")
    print("total", json.dumps(totals), "issues", json.dumps(issues))
    return int(totals["passed_batch"] != len(fixtures))


if __name__ == "__main__":
    raise SystemExit(main())
