"""Inspect the exact static instructions and output contracts without loading owner data or a model."""

from __future__ import annotations

import argparse
import json

from anzhu.chat import prompts as chat
from anzhu.feed.contracts import PATCHES
from anzhu.feed.prompts import (
    ART,
    DRAW,
    EDIT_CHECK,
    ENVIRONMENT_REVIEW,
    FOLLOWUPS,
    INSPECT,
    PHOTO,
    SIMULATE,
    WRITE,
    Stage,
    audit_stage,
    editorial,
    repair,
    selection_stage,
)


def stages(fields: list[str]) -> dict[str, Stage]:
    # Keys distinguish multiple workflows sharing a model receipt name.
    targets = {"event_id": fields}
    return {
        "simulate": SIMULATE,
        "environment-review": ENVIRONMENT_REVIEW,
        "select": selection_stage(False),
        "continue": selection_stage(True),
        "write": WRITE,
        "followups": FOLLOWUPS,
        "review": audit_stage(False),
        "review-locked": audit_stage(True),
        "rewrite": repair("rewrite", targets),
        "repair": repair("repair", targets),
        "edit-check": EDIT_CHECK,
        "photo-selection": PHOTO,
        "art-direction": ART,
        "illustrate": DRAW,
        "visual-review": INSPECT,
    }


OTHER = {
    "viewing-notice": ("写稿、追问、复核和返修共用的预约冲突约束", editorial.VIEWING_NOTICE),
    "chat": ("多轮对话基础指令", chat.CONVERSATION),
    "two-part": ("未单独生成首段时的完整回答", chat.TWO_PART),
    "second-part": ("已发首段后的续答", chat.second_part("{首段}")),
    "resume": ("流被中断后的续写", chat.RESUME),
    "opening": ("首段判断", chat.OPENING),
    "ack": ("接收任务时的简短确认", chat.ACKNOWLEDGE),
    "lookup": ("DSH 只读查证", chat.DSH_LOOKUP),
    "lookup-fields": ("DSH 本户档案核验", chat.DSH_FIELD_LOOKUP),
    "lookup-result": ("检索结果续答", chat.LOOKUP_RESULT),
    "dsh": ("档案与工具检索后的回答", chat.LOOKUP_SYNTHESIS),
}


def main(argv=None):
    parser = argparse.ArgumentParser(description="查看生产指令和输出结构。只读，不访问模型或业主资料。")
    parser.add_argument("name", nargs="?", help="不指定时列出所有阶段")
    parser.add_argument(
        "--fields", nargs="+", choices=list(PATCHES), help="限定 rewrite 或 repair 的修订字段"
    )
    parser.add_argument("--schema", action="store_true", help="只输出对应 JSON Schema")
    args = parser.parse_args(argv)
    if args.fields and args.name not in ("rewrite", "repair"):
        parser.error("--fields 只用于 rewrite 和 repair")
    catalog = stages(args.fields or list(PATCHES))
    if not args.name:
        if args.schema:
            parser.error("--schema 需要指定生产阶段")
        for key, stage in catalog.items():
            print(f"{key:20} {stage.purpose}")
        for key, (description, _) in OTHER.items():
            print(f"{key:20} {description}")
    elif args.name in catalog:
        stage = catalog[args.name]
        print(
            json.dumps(stage.output, ensure_ascii=False, indent=2) if args.schema else stage.instruction
        )
    elif args.name in OTHER and not args.schema:
        print(OTHER[args.name][1])
    else:
        parser.error("找不到该阶段或对应结构，省略参数可查看目录")


if __name__ == "__main__":
    main()
