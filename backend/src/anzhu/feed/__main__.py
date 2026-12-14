"""Produce a standalone, versioned content bundle from an event and owner snapshot."""

from __future__ import annotations

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path

from anzhu.feed.bundle import write_bundle
from anzhu.feed.editorial import check_candidate_batch
from anzhu.feed.model import CodexModel
from anzhu.feed.production import NoUpdate, produce, select_source
from anzhu.feed.simulation import expand


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="用 Codex 生产并排序新的 F1 动态")
    parser.add_argument("--input", required=True, type=Path, help="事件、证据和业主上下文 JSON")
    parser.add_argument("--out", required=True, type=Path, help="新的隔离输出目录")
    parser.add_argument(
        "--feedback",
        type=Path,
        action="append",
        default=[],
        help="按时间导入业主偏好或匹配的 F1 状态，可重复。每次都从当前环境生成独立快照",
    )
    parser.add_argument(
        "--memory", type=Path, help="跨批次使用的私有业主反馈库，按业主、房源、资料模式隔离"
    )
    parser.add_argument("--photo-library", type=Path, help="供编辑选择的已审 F1 图文库 content.json")
    parser.add_argument("--owner", help="只为该业主选角度、写稿、审核和排序")
    parser.add_argument("--event", help="只从资料包中选择这一件事成卡")
    parser.add_argument(
        "--curate", action="store_true", help="只允许跳过明确不适合该业主的选题，证据或审核失败仍中止"
    )
    parser.add_argument("--new-only", action="store_true", help="只处理本次新增事件，未全部通过则退出")
    parser.add_argument("--simulate", help="让 Codex 按描述补充虚构原始事件，再走同一生产流程")
    parser.add_argument(
        "--simulate-count",
        type=int,
        choices=range(1, 11),
        metavar="1–10",
        help="要求确切数量的虚构事件全部独立成卡",
    )
    parser.add_argument(
        "--provider",
        choices=("codex", "runtime"),
        default="codex",
        help="runtime 使用 F1 已配置的文本模型",
    )
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--work", type=Path, help="保存本批模型回执，以便中断后接续")
    parser.add_argument(
        "--edited-drafts", type=Path, help="提交完整编辑稿，按原始上下文逐卡复审，不通过则整批退回"
    )
    parser.add_argument(
        "--reuse-articles", type=Path, help="复用同输入的已审 run.json 正文，只重编追问与对照图"
    )
    parser.add_argument("--timeout", default=150, type=int, help="每次模型调用的最长秒数")
    options = parser.parse_args(argv)
    if options.timeout <= 0:
        parser.error("--timeout 必须为正数")
    if options.simulate_count and not options.simulate:
        parser.error("--simulate-count 需要配合 --simulate")
    if (options.new_only or options.event) and options.simulate:
        parser.error("请将独立扩写保存的环境包交给 --new-only")
    if options.out.exists():
        parser.error(f"输出目录已存在：{options.out}")
    try:
        if options.provider == "runtime":
            from anzhu.feed.runtime import RuntimeModel

            model = RuntimeModel(options.timeout, options.work)
        else:
            model = CodexModel(options.model, options.timeout, options.work)
        raw = options.input.read_bytes()
        data = json.loads(raw)
        original_ids = {event["id"] for event in data["events"]} if options.simulate_count else set()
        if options.simulate:
            if options.simulate_count:
                from anzhu.feed.environment import build

                data = build(data, options.simulate, model, options.simulate_count)
            else:
                data = expand(data, options.simulate, model)
        data = select_source(data, options.owner, options.new_only, options.event)
        if options.curate and len(data["owners"]) != 1:
            raise ValueError("--curate 请用 --owner 选定一位业主")
        prior_data = data
        prior_feedback = [p.read_bytes() for p in options.feedback]
        if options.feedback or options.memory:
            from anzhu.recommendation.memory import apply_memory

            data = apply_memory(data, options.memory, options.feedback)
        prior_bytes = options.reuse_articles.read_bytes() if options.reuse_articles else None
        edits = json.loads(options.edited_drafts.read_bytes()) if options.edited_drafts else None
        result = produce(
            data,
            model,
            json.loads(prior_bytes) if prior_bytes is not None else None,
            edits=edits,
            personalize=len(data["owners"]) == 1,
        )
        if prior_bytes is not None:
            result["article_source_sha256"] = sha256(prior_bytes).hexdigest()
        check_candidate_batch(
            result,
            event=options.event,
            curated=options.curate,
            new_only=options.new_only,
            added_count=options.simulate_count,
            original_ids=original_ids,
        )
        if options.photo_library:
            from anzhu.feed.photos import choose

            choose(result, options.photo_library, model)
        if options.input.read_bytes() != raw or prior_feedback != [
            p.read_bytes() for p in options.feedback
        ]:
            raise ValueError("环境或反馈已更新，旧稿不进入候选，请重新选题")
        if options.memory and apply_memory(prior_data, options.memory, []) != data:
            raise ValueError("生产期间业主偏好或历史已改变，请重新选题")
        write_bundle(options.out.resolve(), result)
    except NoUpdate as outcome:
        strict = options.event or options.new_only or options.simulate_count
        print(str(outcome), file=sys.stderr if strict else sys.stdout)
        return 1 if strict else 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(f"生产中止 · {exc}", file=sys.stderr)
        return 1
    print(f"{len(result['posts'])} 张新卡 · {len(result['feeds'])} 套排序 · {options.out / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
