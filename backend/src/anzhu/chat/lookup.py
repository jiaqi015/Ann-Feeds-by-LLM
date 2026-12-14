"""Answers backed by approved public metrics, listing records or DSH tool receipts."""
from __future__ import annotations

import time
from typing import Any

from anzhu.chat import presentation, prompts
from anzhu.chat.claims import number_checks
from anzhu.chat.generation import TextSink
from anzhu.chat.registry import Registry, fact_line
from anzhu.chat.retrieval import owner_record_keys


class EvidenceLookup:
    def __init__(self, generator, dsh, reports, log):
        self.generator = generator
        self.dsh = dsh
        self.oh = reports
        self._log = log

    def business_reply(self, question: str, t0: float, reg: Registry) -> dict[str, Any] | None:
        """业务数据问题：直接用 OpenHouse 批准公开指标回答，带 provenance 引用。"""
        src = self.oh.sources()
        if not src:
            return None
        reg.extra.update(src)
        metrics = (
            ("O:weekly", "开放日公开周报", ("周报", "本周", "各城市", "多少场")),
            ("O:decision_multiple", "决策倍数", ("决策倍数", "统计口径")),
            ("O:exposure_multiplier", "曝光倍数", ("曝光倍数",)),
            ("O:viewing_multiplier", "带看倍数", ("带看倍数",)),
            ("O:intent_recovery", "意向挽回率", ("意向挽回",)),
        )
        selected = [item for item in metrics if any(word in question for word in item[2])] or list(
            metrics[:2]
        )
        points = []
        for key, label, _ in selected:
            item = src.get(key)
            if not item or item.get("value") is None:
                continue
            value = item["value"]
            date = str(item.get("as_of") or "")[:10]
            if key == "O:weekly":
                counts = value.get("city_counts") or {}
                distribution = "、".join(f"{city} {count} 场" for city, count in counts.items())
                tally = value.get("cumulative")
                summary = "；".join(
                    p for p in (distribution, f"累计 {tally} 场" if tally is not None else "") if p
                )
            elif item["confidence"] == "high":
                denominator = item.get("denominator")
                summary = str(value) + (
                    f"，分母 {denominator} 场已结束活动" if denominator is not None else ""
                )
            else:
                summary = "此批次仅可参考公开口径"
            if summary:
                points.append(
                    {
                        "text": f"{label} {summary}" + (f"（数据截至 {date}）" if date else ""),
                        "cites": [key],
                    }
                )
        if not points:
            return None
        steps, sources, cites = presentation.render(
            reg, {"lead": "这是 OpenHouse 批准公开的最新业务记录。", "points": points}
        )
        chips = [
            {"label": "看各城市活动分布", "ask": "本周各城市活动分布？"},
            {"label": "跟进周报更新", "ask": "开放日周报更新后提醒我"},
        ]
        out = {
            "title": "小安",
            "context": "OpenHouse 公开数据",
            "user": question,
            "steps": steps,
            "chips": chips,
            "sources": sources,
            "source": "openhouse",
            "model": "openhouse/portal_public",
            "meta": {
                "intent": "business",
                "label": "业务数据",
                "cites": len(cites),
                "latency_ms": int((time.time() - t0) * 1000),
                "context_sources": ["openhouse"],
                "as_of": self.oh.status().get("as_of"),
            },
        }
        self._log(question, "", {"intent": "business"}, out)
        return out

    def lookup_reply(
        self,
        question: str,
        post_id: str,
        ctx: dict[str, Any],
        reg: Registry,
        on_text: TextSink | None,
        record_keys: list[str],
    ) -> dict[str, Any] | None:
        """先取证，再结合当前问题和业主上下文回答。"""
        started = time.monotonic()
        synthesize = self.generator.h.available and (on_text is not None or bool(record_keys))
        if record_keys:
            res = {"ok": True, "text": "\n".join(map(fact_line, record_keys)), "tools": []}
        elif synthesize and not post_id and (keys := owner_record_keys(question)):
            res = self.dsh.ask(prompts.DSH_FIELD_LOOKUP.format(keys="、".join(keys)))
        else:
            brief = prompts.DSH_LOOKUP
            if ctx["blocks"]["current"]:
                brief += "\n当前动态：\n" + ctx["blocks"]["current"]
            res = self.dsh.ask(question, brief)
        if not res.get("ok") or (not record_keys and not res.get("tools")):
            self._log(
                question,
                post_id,
                {"intent": "tool"},
                {
                    "source": "dsh_failed",
                    "meta": {
                        "error": res.get("error") or "no_tool_receipt",
                        "tools": res.get("tools") or [],
                    },
                },
            )
            return None
        answer = res["text"]
        synthesis = None
        if synthesize:
            blocks = ctx["blocks"]
            task = (
                f"业主背景：{blocks['owner']}\n前文：{blocks['history']}\n"
                f"查到的资料：{answer}\n业主问题：{question}"
            )
            synthesis = self.generator.model_text(
                [
                    {"role": "system", "content": prompts.LOOKUP_SYNTHESIS},
                    {"role": "user", "content": task},
                ],
                on_text,
            )
        if record_keys and not synthesis:
            return None
        if synthesis:
            synthesis = presentation.ground_citations(reg, synthesis, answer)
        steps, sources, cites = presentation.render(reg, {"answer": synthesis or answer})
        out = {
            "title": "小安",
            "context": "AI 回答 · 本户档案" if record_keys else "AI 回答 · 工具检索（DSH）",
            "user": question,
            "steps": steps,
            "chips": [],
            "sources": sources,
            "source": "model" if record_keys else "dsh",
            "model": self.generator.h.model if record_keys else "dsh/" + self.dsh.profile,
            "meta": {
                "intent": "tool",
                "label": "本户档案" if record_keys else "工具检索",
                "cites": len(cites),
                "latency_ms": round((time.monotonic() - started) * 1000),
                "engine": "owner_record" if record_keys else "dsh",
                "tools": res["tools"],
                "usage": res.get("usage") or {},
                "model_synthesis": bool(synthesis),
                **number_checks(ctx, {"answer": synthesis or answer},
                                 answer if record_keys else "\n".join(
                                     fact_line(ref[2:]) for ref in cites
                                     if ref.startswith("F:") and ref[2:] in reg.facts
                                 )),
                "owner_guide": ctx["used"]["owner_guide"],
                "history_turns": ctx["used"]["history"],
                "scenario_refs": ctx["used"]["scenario_refs"],
            },
        }
        self._log(question, post_id, {"intent": "tool"}, out)
        return out
