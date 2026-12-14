"""对话引擎：意图 → 检索 → 上下文 → 模型对话→ 引用/数字校验 → 渲染。"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from contextlib import closing
from typing import Any

from anzhu.chat import context as ctxmod
from anzhu.chat import presentation, prompts, tools
from anzhu.chat.intent import classify, needs_tools
from anzhu.chat.registry import Registry, fact_line
from anzhu.chat.retrieval import decision_context, owner_record_keys, retrieve_facts, retrieve_posts
from anzhu.context.openhouse import OpenHouseContext
from anzhu.domain.schema import is_simulated_post, passed_evidence_review
from anzhu.dsh_bridge import DshBridge


def _extract_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?|```$", "", t, flags=re.M).strip()
    start = t.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(t[start : i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _nums(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


_ACK_ONLY = re.compile(r"(好(?:的|吧)?|嗯+|收到|明白|知道了|谢谢|行|先这样)[。！!，,. ]*")
_DRAFT_REQUEST = re.compile(
    r"(?:只|直接|帮我|替我|给我).{0,5}(?:回|发|给|写|拟).{0,16}(?:微信|原话|短信|消息|一句|一段)"
    r"|(?:代写|润色|改写|翻译)"
)
_REPORT_FOLLOWUP = re.compile(r"周报|各城市|分母|统计口径|样本范围|累计")
_FEED_SUMMARY = re.compile(r"(总结|梳理).{0,4}(今天|今日)的?动态")
_FLOOR_SCOPE = re.compile(
    r"底[线价]|最低(?:价|能接受)|买家.{0,6}(?:出价|报价|出.?[0-9])|还价|到手价|接不接|接受这个价"
)
_TASK_SCOPE = re.compile(r"跟进|任务|提醒|还在盯")
_FILLER_OPENING = re.compile(
    r"^(收到|好的|好嘞|没问题|我理解|我明白|请稍等|让我|我先(帮你|看看|分析|查)|我会(帮你|先|去))"
)
# 首句单独流出，数值分别存在也不能证明它们是同一统计周期。
_OPENING_ACTIVITY_COUNT = re.compile(
    r"(?:\d+|零)\s*(?:次|组)?\s*(?:浏览|带看)|(?:浏览|带看)\s*(?:只有|为)?\s*(?:\d+|零)\s*[次组]"
)
TextSink = Callable[[str], None]


def _number_checks(ctx, data, evidence=""):
    trusted = ctx["fact_numbers"] | ctx["owner_numbers"] | _nums(presentation.INLINE.sub("", evidence))
    numbers = _nums(presentation.plain(data))
    return {
        "unverified_numbers": sorted(numbers - trusted - {str(i) for i in range(1, 13)}),
        "card_copy_numbers": sorted((numbers & ctx["card_numbers"]) - trusted),
        "number_source": "facts" if numbers and numbers <= trusted else "mixed",
    }


class IncompleteModelReply(InterruptedError):
    def __init__(self, raw: str):
        super().__init__("model stream ended before the answer was complete")
        self.raw = raw


ACKS = {
    "pricing": "先把价格这条线过一遍：你家挂牌、竞品报价和同类基准，再给数字。",
    "action": "先看你家现在卡在哪，再给按优先级排的动作，不空谈。",
    "diagnosis": "先拆因果：现象、原因、证据，再告诉你哪一环是瓶颈。",
    "customer": "先看客户结构和流向，再看哪类客户最值得先跟。",
    "competitor": "先把竞品和你家摆在一起比，价格、单价、带看、看房便利。",
    "negotiation": "先把三个选项和各自前提列出来，再给条件和判断标准。",
    "process": "先看流程节点和时间，再点出容易踩坑的地方。",
    "asset": "先把持有的账算清：月成本、机会成本，再比三条路。",
    "summary": "先扫一遍今天的动态，挑真正影响决策的三条讲。",
    "tool": "先去知识库里查口径，找到依据再回答，不凭印象说。",
    "business": "先取 OpenHouse 批准公开的指标，带口径和时间念给你，再说它意味着什么。",
}


def ack_for(intent: dict[str, Any], question: str) -> str:
    return ACKS.get(intent.get("intent", ""), "先看数据，再给判断。")


class Engine:
    def __init__(
        self,
        harness,
        content: dict[str, Any],
        state: dict[str, Any],
        log_path: str = "",
        dsh: DshBridge | None = None,
    ):
        self.h = harness
        self.dsh = dsh or DshBridge()
        self.content = content
        self.state = state
        self.log_path = log_path
        self.oh = OpenHouseContext()

    # ---------- 对外 ----------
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
        owner = {} if simulated else self._owner()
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
                biz = self._business_reply(question, t0, reg)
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
        ctx["numbers"].update(_nums(question))
        if summary:
            highlights = sorted(entries, key=lambda p: p.get("tier") != "hero")[:3]
            overview = "\n\n".join(ctxmod.post_block(item) for item in highlights)
            ctx["blocks"]["overview"] = overview
            ctx["card_numbers"].update(_nums(overview))
            ctx["numbers"].update(_nums(overview))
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
                ctx["numbers"].update(_nums(digest))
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
                out = self._lookup_reply(question, post_id, ctx, reg, on_text, record_keys)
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
        data = self._converse(ctx, question, history, post, reg, on_text, on_activity, on_opening)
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
                **_number_checks(ctx, data),
                "latency_ms": int((time.time() - t0) * 1000),
                "context_sources": ["openhouse"] if oh_sources else [],
                "opening_ms": ctx["used"].get("opening_ms"),
                "model_retries": ctx["used"].get("model_retries", []),
                **self._model_stats(),
            },
        }
        self._log(question, post_id, intent, out)
        return out

    def _business_reply(self, question: str, t0: float, reg: Registry) -> dict[str, Any] | None:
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

    def _lookup_reply(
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
        synthesize = self.h.available and (on_text is not None or bool(record_keys))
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
            synthesis = self._model_text(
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
            "model": self.h.model if record_keys else "dsh/" + self.dsh.profile,
            "meta": {
                "intent": "tool",
                "label": "本户档案" if record_keys else "工具检索",
                "cites": len(cites),
                "latency_ms": round((time.monotonic() - started) * 1000),
                "engine": "owner_record" if record_keys else "dsh",
                "tools": res["tools"],
                "usage": res.get("usage") or {},
                "model_synthesis": bool(synthesis),
                **_number_checks(ctx, {"answer": synthesis or answer},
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

    def acknowledge(self, question, post, history, intent):
        context = {"问题": question[:500], "卡片": (post or {}).get("title"), "上一轮": history[-2:]}
        reply = self.h.chat(
            [
                {"role": "system", "content": prompts.ACKNOWLEDGE},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
            max_tokens=100,
        )
        return (reply or ack_for(intent, question)).strip()

    def _owner(self) -> dict[str, Any]:
        return ctxmod.owner_snapshot(self.content, self.state)

    def _model_stats(self) -> dict[str, Any]:
        stats = getattr(self.h, "last_stats", {})
        return stats if isinstance(stats, dict) else {}

    def _model_text(
        self,
        messages: list[dict],
        on_text: TextSink | None,
        *,
        thinking: bool = False,
        first_text_timeout: float = 24,
        max_tokens: int | None = None,
    ) -> str | None:
        budget = max_tokens or (3600 if thinking else 1400)
        if on_text is None:
            return self.h.chat(messages, max_tokens=budget, thinking=thinking)
        raw = ""
        sent = 0
        with closing(
            self.h.stream_chat(
                messages, max_tokens=budget, thinking=thinking, first_text_timeout=first_text_timeout
            )
        ) as stream:
            for chunk in stream:
                raw += chunk
                visible = presentation.visible_prefix(raw)
                if len(visible) > sent:
                    on_text(visible[sent:])
                    sent = len(visible)
        if getattr(self.h, "last_error", ""):
            if sent:
                raise IncompleteModelReply(raw)
            return None
        return raw or None

    def _plan_opening(
        self, messages: list[dict], reference: str, numbers: set[str], direction: str = ""
    ) -> tuple[str, str]:
        guidance = "\n这轮判断的口径：" + direction if direction else ""
        prompt = [
            {"role": "system", "content": prompts.OPENING + guidance + "\n\n已知资料：\n" + reference},
            *messages[1:],
        ]
        raw = ""
        with closing(self.h.stream_chat(prompt, max_tokens=170, thinking=False, timeout=3.4)) as stream:
            for chunk in stream:
                raw += chunk
                if "}" in chunk:
                    break
        plan = _extract_json(raw)
        if not plan:
            return "", ""
        focus = presentation.clip(plan.get("focus"), 110)
        opening = " ".join(str(plan.get("opening") or "").split())
        first = re.match(r"[^。！？]+[。！？](?:\s*\[[FPMO]:[\w.-]+\])*", opening)
        if first:
            opening = first.group().strip()
        visible, _ = presentation.split_cites(opening, [])
        if (
            not 10 <= len(visible) <= 72
            or _FILLER_OPENING.search(visible)
            or _OPENING_ACTIVITY_COUNT.search(visible)
            or _nums(visible) - numbers
            or visible.endswith(("？", "?"))
        ):
            return focus, ""
        return focus, opening

    def _converse(
        self,
        ctx,
        question,
        history,
        post,
        reg: Registry,
        on_text: TextSink | None = None,
        on_activity: TextSink | None = None,
        on_opening: TextSink | None = None,
    ):
        labels = {
            "owner": "业主已存档状态",
            "current": "当前动态",
            "overview": "今天较值得看的动态",
            "facts": "本题可核对的事实",
            "posts": "本题相关动态",
            "guide": "资料使用口径",
            "scenarios": "提问与检查顺序参考",
        }
        reference = "\n\n".join(
            f"【{label}】\n{ctx['blocks'][key]}"
            for key, label in labels.items()
            if ctx["blocks"].get(key)
        )
        if ctx["used"].get("openhouse"):
            reference += "\n" + ctx["used"]["openhouse"]
        draft = bool(_DRAFT_REQUEST.search(question))
        decision = ctx["decision"]
        instructions = prompts.conversation(ctx, draft)
        messages = [{"role": "system", "content": instructions + "\n\n可用资料：\n" + reference}]
        recent = history[-ctxmod.HISTORY_LIMIT :]
        last_post = ""
        for turn in recent:
            role = "user" if turn.get("role") == "user" else "assistant"
            text = str(turn.get("text", ""))[:900]
            if role == "user":
                turn_post = turn.get("post_id") or ""
                if turn_post != last_post and turn_post in reg.posts:
                    text += "\n（当时从这条动态接着问：" + reg.posts[turn_post].get("title", "") + "）"
                last_post = turn_post
            else:
                evidence = []
                for cid in turn.get("source_ids", [])[:5]:
                    kind, _, key = cid.partition(":")
                    if kind == "P" and key in reg.posts:
                        evidence.append(f"[{cid}] {reg.posts[key].get('title', '')}")
                    elif not ctx["simulated"] and kind == "F" and key in reg.facts:
                        evidence.append(fact_line(key))
                if evidence:
                    references = "；".join(presentation.clip(line, 135) for line in evidence)
                    text += "\n（这段回答用过的来源：" + references + "）"
                    ctx["numbers"].update(_nums(references))
            messages.append({"role": role, "content": text})
        last_question = f"关于现在这条动态《{post['title']}》\n{question}" if post else question
        if post and "我家" in question and (post.get("meta") or {}).get("subject_id", "").startswith("peer-"):
            last_question += "\n卡片记录属于另一套房。问到我家时只借鉴做法，不能把那次到访、反馈或时刻当成我家的经历。"
        messages.append({"role": "user", "content": last_question})
        thinking = self.h.model.startswith("deepseek-v4") and not (
            draft or _ACK_ONLY.fullmatch(question.strip())
        )
        opening = ""
        if thinking and on_opening is not None and self.h.available:
            started = time.monotonic()
            blocks = ctx["blocks"]
            if decision and decision.opening_fact_ids:
                scoped_facts = "\n".join(fact_line(key) for key in decision.opening_fact_ids)
                brief = "\n\n".join(filter(None, (blocks["owner"], scoped_facts)))
                opening_numbers = _nums(brief)
                for message in messages[1:]:
                    if message["role"] == "user":
                        opening_numbers.update(_nums(message["content"]))
            else:
                brief = "\n\n".join(
                    blocks[key] for key in ("owner", "current", "overview", "facts") if blocks.get(key)
                )
                opening_numbers = ctx["numbers"]
            direction = prompts.SIMULATION if ctx["simulated"] else ""
            if ctx["card_question"]:
                direction = prompts.CARD_OPENING
            elif blocks.get("overview"):
                direction = prompts.SUMMARY
            elif decision:
                direction = decision.opening_direction
            focus, opening = self._plan_opening(messages, brief, opening_numbers, direction)
            if focus and not ctx["card_question"]:
                messages[0]["content"] += "\n\n本轮任务是：" + focus
            if opening:
                visible, _ = presentation.split_cites(opening, [])
                ctx["used"]["opening_ms"] = round((time.monotonic() - started) * 1000)
                on_opening(visible)
                if ctx["card_question"]:
                    messages.extend([
                        {"role": "assistant", "content": visible},
                        {"role": "user", "content": prompts.CARD_DETAIL},
                    ])
                else:
                    messages[0]["content"] += prompts.second_part(visible)
        if not opening and not draft and not _ACK_ONLY.fullmatch(question.strip()):
            messages[0]["content"] += prompts.TWO_PART

        def generate() -> str | None:
            early_decision = bool(opening and decision)
            try:
                answer = self._model_text(
                    messages,
                    on_text,
                    thinking=thinking,
                    first_text_timeout=48 if early_decision else 24,
                    max_tokens=4800 if early_decision else None,
                )
            except IncompleteModelReply as exc:
                error = self.h.last_error
                if not early_decision or error not in ("length", "stream_incomplete"):
                    raise
                ctx["used"].setdefault("model_retries", []).append(error)
                if on_activity:
                    on_activity("respond")
                fragment = presentation.CITE_TAIL.sub("", exc.raw)
                recovery = messages + [
                    {"role": "assistant", "content": fragment},
                    {
                        "role": "user",
                        "content": prompts.RESUME,
                    },
                ]
                tail = self._model_text(recovery, on_text, max_tokens=1200)
                if not tail or tail.lstrip().startswith(presentation.LOOKUP_PREFIX):
                    raise
                return fragment + tail
            error = getattr(self.h, "last_error", "")
            if (
                not answer
                and thinking
                and error
                in (
                    "length",
                    "no_text_deadline",
                    "stream_incomplete",
                    "TimeoutError",
                    "IncompleteRead",
                )
            ):
                ctx["used"].setdefault("model_retries", []).append(error)
                if on_activity:
                    on_activity("respond")
                return self._model_text(messages, on_text, max_tokens=2000 if decision else None)
            return answer

        if on_activity:
            on_activity("analyze" if thinking else "respond")
        answer = generate()
        if (answer or "").lstrip().startswith(presentation.LOOKUP_PREFIX):
            if ctx["simulated"] or ctx["blocks"].get("overview"):
                if opening:
                    raise InterruptedError("second part of the answer was unavailable")
                return None
            request = _extract_json(answer)
            if not isinstance(request, dict) or not isinstance(request.get("lookup"), str):
                if opening:
                    raise InterruptedError("second part of the answer was unavailable")
                return None
            query = request["lookup"][:240] or question
            if on_activity:
                on_activity("lookup")
            facts = retrieve_facts(query, k=6, include_baseline=False)
            others = (
                item
                for item in self.content.get("posts", [])
                if item["id"] != (post or {}).get("id") and not is_simulated_post(item)
            )
            posts = retrieve_posts(query, list(others), k=2)
            found = ctxmod.build(query, {}, facts, posts, None, [], None, guidance=False)
            ctx["numbers"].update(found["numbers"])
            for key in ("facts", "posts"):
                ctx["used"][key] = found["used"][key]
            messages.append({"role": "assistant", "content": answer})
            messages.append({"role": "user", "content": prompts.LOOKUP_RESULT + found["text"]})
            if on_activity:
                on_activity("respond")
            answer = generate()
            if (answer or "").lstrip().startswith(presentation.LOOKUP_PREFIX):
                answer = None
        if not answer or not answer.strip():
            if opening:
                raise InterruptedError("second part of the answer was unavailable")
            return None
        if ctx["card_question"] and not draft:
            lines = [line.strip() for line in answer.splitlines() if line.strip()]
            if not opening and len(lines) > 1:
                opening = lines.pop(0)
            answer = " ".join(lines)
        text = (opening + "\n" if opening else "") + answer.strip()
        if ctx["blocks"].get("overview"):
            text = presentation.ground_citations(reg, text, ctx["blocks"]["overview"], add_missing=False)
        elif post and post.get("evidence") and not draft:
            evidence = ctx["blocks"]["facts"] if ctx["simulated"] else reference
            text = presentation.ground_citations(reg, text, evidence, add_missing=False)
        return {"opening": opening, "answer": text}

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

    def _log(self, question: str, post_id: str, intent: dict[str, Any], out: dict[str, Any]) -> None:
        if not self.log_path:
            return
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {
                            "ts": int(time.time()),
                            "question_chars": len(question),
                            "post": post_id,
                            "intent": intent.get("intent"),
                            "source": out.get("source"),
                            "meta": out.get("meta"),
                            "sources": [s["id"] for s in out.get("sources", [])],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError:
            pass
