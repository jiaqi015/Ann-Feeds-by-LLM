"""Produce a streamed answer, including opening, continuation and interrupted output recovery."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from contextlib import closing
from typing import Any

from anzhu.chat import context as ctxmod
from anzhu.chat import presentation, prompts
from anzhu.chat.claims import extract_numbers
from anzhu.chat.registry import Registry, fact_line
from anzhu.chat.retrieval import retrieve_facts, retrieve_posts
from anzhu.shared.schema import is_simulated_post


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


_ACK_ONLY = re.compile(r"(好(?:的|吧)?|嗯+|收到|明白|知道了|谢谢|行|先这样)[。！!，,. ]*")
_DRAFT_REQUEST = re.compile(
    r"(?:只|直接|帮我|替我|给我).{0,5}(?:回|发|给|写|拟).{0,16}(?:微信|原话|短信|消息|一句|一段)"
    r"|(?:代写|润色|改写|翻译)"
)
_FILLER_OPENING = re.compile(
    r"^(收到|好的|好嘞|没问题|我理解|我明白|请稍等|让我|我先(帮你|看看|分析|查)|我会(帮你|先|去))"
)
# 首句单独流出，数值分别存在也不能证明它们是同一统计周期。
_OPENING_ACTIVITY_COUNT = re.compile(
    r"(?:\d+|零)\s*(?:次|组)?\s*(?:浏览|带看)|(?:浏览|带看)\s*(?:只有|为)?\s*(?:\d+|零)\s*[次组]"
)
TextSink = Callable[[str], None]


class IncompleteModelReply(InterruptedError):
    def __init__(self, raw: str):
        super().__init__("model stream ended before the answer was complete")
        self.raw = raw


class AnswerGenerator:
    def __init__(self, harness, content):
        self.h = harness
        self.content = content

    def model_stats(self) -> dict[str, Any]:
        stats = getattr(self.h, "last_stats", {})
        return stats if isinstance(stats, dict) else {}

    def model_text(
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

    def plan_opening(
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
            or extract_numbers(visible) - numbers
            or visible.endswith(("？", "?"))
        ):
            return focus, ""
        return focus, opening

    def converse(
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
                    ctx["numbers"].update(extract_numbers(references))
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
                opening_numbers = extract_numbers(brief)
                for message in messages[1:]:
                    if message["role"] == "user":
                        opening_numbers.update(extract_numbers(message["content"]))
            else:
                brief = "\n\n".join(
                    blocks[key] for key in ("owner", "current", "overview", "facts") if blocks.get(key)
                )
                opening_numbers = ctx["numbers"]
            direction = prompts.SIMULATION if ctx["simulated"] else ""
            if ctx["card_question"]:
                direction = prompts.CARD_OPENING
            elif ctx.get("market_cause"):
                direction = prompts.MARKET_CAUSE
            elif blocks.get("overview"):
                direction = prompts.SUMMARY
            elif decision:
                direction = decision.opening_direction
            focus, opening = self.plan_opening(messages, brief, opening_numbers, direction)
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
                answer = self.model_text(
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
                tail = self.model_text(recovery, on_text, max_tokens=1200)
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
                return self.model_text(messages, on_text, max_tokens=2000 if decision else None)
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
