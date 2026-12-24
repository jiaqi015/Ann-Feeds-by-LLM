"""Independent, append-only fictional environment generator. Never emits a Post."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.feed import market
from anzhu.feed.context import fingerprint, resolve_events
from anzhu.feed.prompts import ENVIRONMENT_REVIEW
from anzhu.feed.simulation import expand
from anzhu.shared.values import timestamp


def build(source, brief, model, count, *, rounds=4, panel=None):
    if source["mode"] != "simulated":
        raise ValueError("不能扩写核实资料")
    if not brief.strip() or not 1 <= count <= 16:
        raise ValueError("需要提供环境描述，数量为 1–16")
    original = resolve_events(source)
    existing = {e["id"] for e in source["events"]}
    staged = source
    targets = None
    if panel:
        # Keep the same market and same main action in retries and private RSI comparisons.
        staged = dict(source, events=source["events"] + [e for e, _ in panel["records"]],
                      sources=source["sources"] + [s for _, s in panel["records"]])
        targets = panel["targets"]
        if len(targets) + len(panel["records"]) != count:
            raise ValueError("模拟环境的主体配额与本轮数量不符")
        brief += panel["brief"]
    feedback = []
    for _ in range(rounds):
        try:
            result = expand(staged, brief, model, len(targets) if targets else count, feedback=feedback,
                            targets=targets)
            if panel:
                for event in result["events"][len(staged["events"]):]:
                    if (not event["id"].startswith(panel["prefix"] + "-")
                            or timestamp(event["occurred_at"]) <= timestamp(panel["start"])
                            or event["scope"] != targets[event["subject_id"]]):
                        raise ValueError("请核对本轮事件编号前缀、时间窗和主体范围：" + str(targets))
            batch = resolve_events(result)
            new = [c for c in batch.contexts if c.event["id"] not in existing]
            if len(new) != count:
                omitted = [r["event_id"] + " " + r["reason"] for r in batch.excluded
                           if r["event_id"] not in existing]
                raise ValueError("新增事件超范围、过期或缺少可用证据。" + "，".join(omitted) +
                                 "。统计期或观察时间写入事实，不用作有效期。")
            signatures = set()
            for ctx in original.contexts + new:
                values = [(f["label"], f["display"]) for f in ctx.facts.values()]
                signature = (ctx.subject["id"], tuple(sorted(values)))
                if ctx.event["id"] not in existing:
                    if signature in signatures or len(set(values)) < 2:
                        raise ValueError("相同对象的材料重复，或独立事实少于两项")
                    if ctx.event.get("comparison") and not ctx.comparison:
                        raise ValueError("对照数据缺少原值")
                    if ctx.comparison and ctx.facts["comparison-change"]["value"] == 0:
                        raise ValueError("前后无变化时不要做数值变化对比")
                signatures.add(signature)
            prior = sorted(original.contexts, key=lambda c: c.observed, reverse=True)[:16]

            def describe(c):
                return {
                    "id": c.event["id"],
                    "subject": c.subject["label"],
                    "time": c.observed.isoformat(),
                    "facts": [[f["label"], f["display"]] for f in c.facts.values()],
                    "unknowns": c.event.get("unknowns", []),
                }

            review = ENVIRONMENT_REVIEW.run(
                model,
                {
                    "now": source["as_of"],
                    "previous": [describe(c) for c in prior],
                    "changes": [describe(c) for c in new],
                    **({"sample_scope": panel["limits"]} if panel else {}),
                },
            )
            if review.get("issues") != []:
                raise ValueError("环境复核未过 " + str(review.get("issues")))
            result["expansion"] = {
                "version": 1,
                "review": "pass",
                "added": [c.event["id"] for c in new],
                "model": model.model,
                "attempts": 1 + len(feedback),
            }
            result["expansion"]["sha256"] = fingerprint(result)
            return result
        except (KeyError, TypeError, ValueError) as exc:
            feedback.append(str(exc)[:200])
    if panel and panel.get("allow_fallback"):
        extra = market.fallback_targets(source, panel)
        fallback = dict(
            staged,
            events=staged["events"] + [e for e, _ in extra],
            sources=staged["sources"] + [s for _, s in extra],
        )
        batch = resolve_events(fallback)
        new = [c for c in batch.contexts if c.event["id"] not in existing]
        if len(new) == count:
            fallback["expansion"] = {
                "version": 1,
                "review": "pass",
                "fallback": True,
                "prior_feedback": feedback,
                "added": [c.event["id"] for c in new],
                "model": model.model,
                "attempts": len(feedback),
            }
            fallback["expansion"]["sha256"] = fingerprint(fallback)
            return fallback
    raise ValueError(f"扩写未通过校验，未改原始资料。{feedback}")


def main(argv=None):
    from anzhu.feed.model import CodexModel

    p = argparse.ArgumentParser(description="只扩写环境变化，保存可直接交给动态编辑的独立事实包")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--count", type=int, default=4, choices=range(1, 17))
    p.add_argument("--work", type=Path)
    p.add_argument("--provider", choices=("codex", "runtime"), default="codex")
    p.add_argument("--model", default="gpt-6.2-sol")
    p.add_argument("--timeout", type=int, default=180)
    args = p.parse_args(argv)
    try:
        if args.out.exists() or args.timeout <= 0:
            raise ValueError("需要新的输出路径及正数超时")
        if args.provider == "runtime":
            from anzhu.feed.runtime import RuntimeModel

            model = RuntimeModel(args.timeout, args.work)
        else:
            model = CodexModel(args.model, args.timeout, args.work)
        result = build(
            json.loads(args.input.read_text(encoding="utf-8")),
            args.brief,
            model,
            args.count,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.out.parent) as folder:
            tmp = Path(folder) / "snapshot.json"
            tmp.write_text(
                json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
            # Fail atomically if another run completed first.
            os.link(tmp, args.out)
        print(f"已扩写 {args.count} 条变化 · {args.out}")
    except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
        print(f"扩写中止 · {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
