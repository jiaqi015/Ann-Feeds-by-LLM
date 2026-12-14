"""Production stages. The catalog below is used both at runtime and by the prompt inspector."""

from dataclasses import dataclass, replace

from anzhu.feed import contracts as shapes
from anzhu.feed.prompts import editorial, environment, selection, visual


@dataclass(frozen=True)
class Stage:
    name: str
    purpose: str
    instruction: str
    output: dict

    def run(self, model: shapes.TextModel, data: dict, **options) -> dict:
        return model.ask(self.name, self.instruction, data, self.output, **options)


SIMULATE = Stage("simulate", "扩写环境事实", environment.SIMULATE, shapes.SIMULATION)
ENVIRONMENT_REVIEW = Stage(
    "environment-review",
    "核查新增素材",
    environment.REVIEW,
    shapes.object_schema(issues=shapes.array(shapes.TEXT)),
)
SELECT = Stage("select", "按业主决定选题", selection.SELECT, shapes.SELECTION)
WRITE = Stage("write", "标题、摘要、解读与图形", editorial.EDITORIAL, shapes.ARTICLES)
FOLLOWUPS = Stage("followups", "追问及首句回答", editorial.FOLLOWUP_EDITOR, shapes.FOLLOWUPS)
AUDIT = Stage("review", "整卡审核并定位字段", editorial.AUDIT, shapes.FINDINGS)
EDIT_CHECK = Stage("review", "人工稿只读审核", editorial.REVIEW, shapes.REVIEWS)
PHOTO = Stage("photo-selection", "匹配已审图片", visual.RULES, shapes.PICKS)
ART = Stage("art-direction", "决定是否需要配图", visual.ART, shapes.ART_PLAN)
DRAW = Stage("illustrate", "生成教学图", visual.DRAW, shapes.object_schema(path=shapes.TEXT))
INSPECT = Stage(
    "visual-review", "检查成图", visual.INSPECT, shapes.object_schema(issues=shapes.array(shapes.TEXT))
)


def repair(stage: str, targets: dict[str, list[str]]) -> Stage:
    """Scope both the instructions and the model output to this review's affected fields."""
    if stage not in ("rewrite", "repair"):
        raise ValueError("无效修订阶段")
    output = shapes.object_schema(
        **{
            eid: shapes.object_schema(**{name: shapes.PATCHES[name] for name in fields})
            for eid, fields in targets.items()
        }
    )
    fields = {field for values in targets.values() for field in values}
    return Stage(stage, "按字段修订", editorial.repair_instruction(fields), output)


def selection_stage(continuing: bool) -> Stage:
    if not continuing:
        return SELECT
    return replace(
        SELECT, instruction=SELECT.instruction + selection.CONTINUATION, purpose="已跟进主题的新进展"
    )


def audit_stage(locked: bool) -> Stage:
    if not locked:
        return AUDIT
    return replace(
        AUDIT, instruction=AUDIT.instruction + editorial.LOCKED, purpose="复用正文时审核追问和图"
    )


def for_appointments(stage: Stage, contexts) -> Stage:
    """Apply the same scope during writing, follow-ups, review and every targeted repair."""
    if not any(ctx.editorial_brief and ctx.editorial_brief.affected_visits for ctx in contexts):
        return stage
    instruction = stage.instruction + editorial.VIEWING_NOTICE
    if stage.name != "write":
        instruction += editorial.VIEWING_REPLY
    return replace(stage, instruction=instruction)
