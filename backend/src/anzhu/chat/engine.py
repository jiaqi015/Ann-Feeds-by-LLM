"""Route each question through the appropriate evidence and generation policy."""
from __future__ import annotations

import re
import time
from typing import Any

from anzhu.chat import context as ctxmod
from anzhu.chat import presentation, tools
from anzhu.chat.claims import extract_numbers, number_checks
from anzhu.chat.generation import AnswerGenerator, TextSink
from anzhu.chat.intent import classify, needs_tools
from anzhu.chat.lookup import EvidenceLookup
from anzhu.chat.registry import Registry
from anzhu.chat.retrieval import decision_context, owner_record_keys
from anzhu.shared.schema import is_simulated_post, passed_evidence_review


_REPORT_FOLLOWUP = re.compile(r"周报|各城市|分母|统计口径|样本范围|累计")
_FEED_SUMMARY = re.compile(r"(总结|梳理).{0,4}(今天|今日)的?动态")
_FLOOR_SCOPE = re.compile(
    r"底[线价]|最低(?:价|能接受)|买家.{0,6}(?:出价|报价|出.?[0-9])|还价|到手价|接不接|接受这个价"
)
_TASK_SCOPE = re.compile(r"跟进|任务|提醒|还在盯")


class Engine:
    def __init__(self, harness, content, read_owner, *, dsh, reports, log):
        self.h = harness
        self.content = content
        self.read_owner = read_owner
        self.dsh = dsh
        self.oh = reports
        self._log = log
        self.generator = AnswerGenerator(harness, content)
        self.lookup = EvidenceLookup(self.generator, dsh, reports, log)

    def reply(
        self,
        question: str,
        history: list[dict[str, Any]] | None = None,
        post_id: str = "",
        engine: str = "",
        *,
        on_text: TextSink | None = None,
        on_activity: TextSink | None = None,
        on_opening: TextSink | None = None,
    ) -> dict[str, Any]:
        t0 = time.time()
        history = history or []
        entries = self.content.get("posts", [])
        post = next((p for p in entries if p["id"] == post_id), None) if post_id else None
        simulated = (self.content.get("production") or {}).get("source_mode") == "simulated" or bool(
            post and is_simulated_post(post)
        )
        if simulated:
            entries = [post] if post else [p for p in entries if is_simulated_post(p)]
            if post:
                history = ctxmod.card_history(history, post_id)
        else:
            entries = [p for p in entries if not is_simulated_post(p)]
        summary = not post and bool(_FEED_SUMMARY.search(question))
        if summary:
            entries = [item for item in entries if item.get("group") == "today"]
            history = []
        owner = {} if simulated else self.read_owner()
        if summary:
            owner = {"preferences": owner.get("preferences", {})}
        card_evidence = (post or {}).get("evidence") or {}
        reg = Registry(entries, {**ctxmod.owner_sources(owner), **card_evidence})
        selected = ctxmod.selected_followup(post, question)
        if selected:
            question = selected["ask"]
        if summary and not entries:
            empty = ("今日动态", {"answer": "今天还没有可总结的动态。"}, [])
            return self._tool_reply(empty, reg, question, post_id, history, t0)
        direct = tools.run(question, owner) if not engine and not simulated and not selected and not summary else None
        exact_floor = re.fullmatch(r"(?:我的|我家)?底线价(?:是)?多少[？?]?", question.strip())
        if direct and (direct[0] in ("准备跟进", "跟进能力") or exact_floor or not self.h.available):
            return self._tool_reply(direct, reg, question, post_id, history, t0)
        previous_question = next(
            (turn["text"] for turn in reversed(history) if turn.get("role") == "user"), ""
        )
        public_report = not simulated and not summary and (
            self.oh.relevant(question)
            or (
                self.oh.relevant(previous_question)
                and bool(_REPORT_FOLLOWUP.search(question))
                and not re.search(r"我家|这套|同片区|竞品", question)
            )
        )
        if not engine and not self.h.available and public_report:
            try:
                biz = self.lookup.business_reply(question, t0, reg)
            except Exception:
                biz = None
            if biz:
                return biz
        intent = classify(question, post)
        omit_sources = set()
        if not _FLOOR_SCOPE.search(question):
            omit_sources.add("M:floor")
        if not _TASK_SCOPE.search(question):
            omit_sources.add("M:tasks")
        facts, related, decision = ([], [], None) if simulated or summary else decision_context(question, entries)
        ctx = ctxmod.build(
            question,
            intent,
            facts,
            related,
            post,
            history,
            owner,
            guidance=not simulated and not summary,
            omit_owner_sources=omit_sources,
        )
        ctx["decision"] = decision
        ctx["simulated"] = simulated
        ctx["card_question"] = bool(simulated and selected)
        ctx["numbers"].update(extract_numbers(question))
        if summary:
            highlights = sorted(entries, key=lambda p: p.get("tier") != "hero")[:3]
            overview = "\n\n".join(ctxmod.post_block(item) for item in highlights)
            ctx["blocks"]["overview"] = overview
            ctx["card_numbers"].update(extract_numbers(overview))
            ctx["numbers"].update(extract_numbers(overview))
            ctx["used"]["posts"] = len(highlights)
        oh_sources: dict[str, Any] = {}
        if public_report:
            try:
                oh_sources = self.oh.sources()
            except Exception:
                oh_sources = {}
            if oh_sources:
                reg.extra.update(oh_sources)
                digest = self.oh.digest()
                ctx["used"]["openhouse"] = digest
                ctx["text"] += "\n\n" + digest
                ctx["numbers"].update(extract_numbers(digest))
        requested_lookup = needs_tools(question)
        use_dsh = not simulated and not summary and (
            engine == "dsh" or (engine != "self" and requested_lookup and self.dsh.available())
        )
        # 本户档案与 DSH 知识包来自同一份事实快照。指定工具或资料时保留实际检索。
        record_keys = []
        if (
            not simulated and not post_id and not engine and self.h.available
            and "档案" in question and not requested_lookup and not public_report
        ):
            record_keys = owner_record_keys(question)
        if use_dsh or record_keys:
            try:
                if on_activity:
                    on_activity("lookup")
                out = self.lookup.lookup_reply(question, post_id, ctx, reg, on_text, record_keys)
            except (BrokenPipeError, ConnectionResetError, InterruptedError):
                raise
            except Exception as exc:  # 工具链异常不影响主链路
                out = None
                self._log(
                    question,
                    post_id,
                    intent,
                    {"source": "dsh_failed" if use_dsh else "record_failed",
                     "meta": {"error": type(exc).__name__}},
                )
            if out:
                return out
        data = self.generator.converse(ctx, question, history, post, reg, on_text, on_activity, on_opening)
        if not data:
            if direct:
                return self._tool_reply(direct, reg, question, post_id, history, t0)
            out = self._unavailable(question, intent, t0)
            self._log(question, post_id, intent, out)
            return out
        steps, sources, cites = presentation.render(reg, data)
        asked = {turn["text"] for turn in history if turn.get("role") == "user"}
        chips = [
            {"label": row.get("label") or row["ask"], "ask": row["ask"]}
            for row in (post["q"] if selected else [])
            if row.get("ask") and row != selected and row["ask"] not in asked
        ]
        title = (
            ("聊 · " + (post.get("chat") or {}).get("name", post.get("title", ""))) if post else "小安"
        )
        out = {
            "title": title,
            "context": "虚构演练" if simulated else f"AI 回答 · {intent['label']}",
            "user": question,
            "steps": steps,
            "chips": chips,
            "sources": sources,
            "source": "model",
            "model": self.h.model,
            "meta": {
                "intent": intent["intent"],
                "label": intent["label"],
                "evidence_followup": bool(
                    selected and passed_evidence_review(post) and card_evidence.keys() & set(cites)
                ),
                "facts_used": ctx["used"]["facts"],
                "posts_used": ctx["used"]["posts"],
                "history_turns": ctx["used"]["history"],
                "cites": len(cites),
                "owner_guide": ctx["used"]["owner_guide"],
                "scenario_refs": ctx["used"]["scenario_refs"],
                **number_checks(ctx, data),
                "latency_ms": int((time.time() - t0) * 1000),
                "context_sources": ["openhouse"] if oh_sources else [],
                "opening_ms": ctx["used"].get("opening_ms"),
                "model_retries": ctx["used"].get("model_retries", []),
                **self.generator.model_stats(),
            },
        }
        self._log(question, post_id, intent, out)
        return out

    def summary(self) -> dict[str, Any]:
        out = self.reply("帮我总结今天的动态")
        simulated = (self.content.get("production") or {}).get("source_mode") == "simulated"
        count = sum(
            p.get("group") == "today" and is_simulated_post(p) == simulated
            for p in self.content.get("posts", [])
        )
        return {**out, "title": "AI 总结", "context": f"今天 · {count} 条动态", "count": count}

    def _tool_reply(self, direct, reg, question, post_id, history, t0):
        label, data, chips = direct
        steps, sources, cites = presentation.render(reg, data)
        out = {
            "title": "小安",
            "context": label,
            "user": question,
            "steps": steps,
            "chips": chips,
            "sources": sources,
            "source": "agent_tool",
            "meta": {
                "intent": "agent_tool",
                "label": label,
                "cites": len(cites),
                "latency_ms": int((time.time() - t0) * 1000),
                "history_turns": len(history),
                "owner_guide": bool(ctxmod.owner_guidance()),
            },
        }
        self._log(question, post_id, {"intent": "agent_tool"}, out)
        return out

    def _unavailable(self, question: str, intent: dict, t0: float) -> dict:
        return {
            "title": "小安",
            "context": "回答未完成",
            "user": question,
            "steps": ["<p>这轮没能完成回答，请重试。</p>"],
            "chips": [],
            "sources": [],
            "source": "fallback",
            "meta": {"intent": intent["intent"], "latency_ms": round((time.time() - t0) * 1000)},
        }
