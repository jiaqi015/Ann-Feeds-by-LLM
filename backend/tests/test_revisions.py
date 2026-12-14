"""Guard the failure modes from the multi-owner production replay."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from anzhu.feed.assessment import evidence_use
from anzhu.feed.cards import assemble, screen_visual
from anzhu.feed.context import resolve_events
from anzhu.feed.contracts import VISUAL_CHOICE, matches
from anzhu.feed.presentation import with_calendar_math
from anzhu.feed.production import produce
from anzhu.feed.review import review_batch, revise
from anzhu.feed.revisions import clean_inline_references, finding, heading_width, patch, visual_fields
from anzhu.feed.validation import check_claim, check_draft, check_graphic
from test_feed_agent import INPUT, ModelDouble


class RevisionTests(TestCase):
    def setUp(self):
        self.source = json.loads(INPUT.read_text())
        self.batch = resolve_events(self.source)
        self.ctx = self.batch.contexts[0]
        self.key = self.ctx.event["id"]
        self.row = produce(self.source, ModelDouble())["drafts"][self.key]

    def test_visual_union_cannot_request_two_charts(self):
        graphic = dict(type="steps", caption="报价", caption_facts=[], items=[])
        for choice in [None, "comparison", graphic, {"status_items": []}]:
            self.assertTrue(matches(choice, VISUAL_CHOICE))
            self.assertLessEqual(sum(bool(x) for x in visual_fields(choice).values()), 1)
        self.assertFalse(matches(dict(graphic, comparison=True), VISUAL_CHOICE))
        self.assertFalse(matches({"comparison": True, "status_items": []}, VISUAL_CHOICE))

    def test_caption_requires_its_own_support_without_adding_a_bar(self):
        ctx = next(c for c in self.batch.contexts if c.event["id"] == "weekend-interest")
        spec = dict(
            type="bars",
            caption="过去7天的周末申请",
            items=[{"label": "上午", "fact": "visit-am"}, {"label": "其他时间", "fact": "visit-other"}],
        )
        draft = {"graphic": spec}
        self.assertIsNotNone(check_graphic(draft, ctx.facts))
        spec["caption_facts"] = ["visit-window"]
        self.assertIsNone(check_graphic(draft, ctx.facts))
        self.assertEqual(len(screen_visual(draft, ctx)["items"]), 2)
        spec["caption_facts"] = ["outside"]
        self.assertIn("越界", check_graphic(draft, ctx.facts))

    def test_reviewer_sees_every_place_that_reuses_a_source(self):
        ref = next(iter(self.ctx.facts))
        self.row["analysis"]["facts"] = [ref]
        self.row["questions"][0]["answer"]["facts"] = [ref]
        self.row["graphic"] = {"caption_facts": [ref], "items": [{"fact": ref}]}
        uses = evidence_use(self.row, self.ctx)[ref]
        self.assertTrue({"analysis", "q1", "visual"}.issubset(uses))
        self.assertEqual(uses.count("visual"), 1)

    def test_question_fix_keeps_every_other_word(self):
        snapshot = deepcopy(self.row)
        self.row["questions"].append(deepcopy(self.row["questions"][0]))
        repaired = patch(self.row, {"q2": dict(self.row["questions"][0], label="怎么约看")})
        self.assertEqual(repaired["questions"][1]["label"], "怎么约看")
        repaired["questions"].pop()
        self.assertEqual(repaired, snapshot)
        self.assertEqual(self.row["questions"][1], snapshot["questions"][0])

    def test_generated_references_stay_in_metadata(self):
        self.ctx.facts.update(f1={"display": "已约"}, f2={"display": "待定"})
        answer = self.row["questions"][0]["answer"]
        answer.update(text="有预约（f1），待回复（f1、f2）。保留（东门）和（f3）。", facts=["f1", "f2"])
        self.row["lead"].update(text="锁定文案（f1）", facts=["f1"])
        clean_inline_references(self.row, self.ctx, locked=True)
        self.assertEqual(answer["text"], "有预约，待回复。保留（东门）和（f3）。")
        self.assertEqual(answer["facts"], ["f1", "f2"])
        self.assertEqual(self.row["lead"]["text"], "锁定文案（f1）")

    def test_repair_budget_deducts_the_locked_paragraph_without_trimming_it(self):
        model = Mock()
        model.ask.return_value = {self.key: {"analysis": self.row["analysis"]}}
        lead = self.row["lead"]["text"]
        self.row["analysis"]["text"] = "字" * (144 - len(lead))
        result = revise(
            model, "rewrite", {self.key: {}}, {self.key: self.row},
            {self.key: [finding("analysis", "readability", "摘要与解读超长")]}, {self.key: []},
        )
        task = model.ask.call_args.args[2]["tasks"][self.key]
        self.assertEqual(task["正文剩余字数"], 140 - len(lead))
        self.assertIn("至少删 4 字", task["精简要求"])
        self.assertEqual(result[self.key]["lead"]["text"], lead)

    def test_editor_cannot_rewrite_the_title_while_fixing_a_button(self):
        model = Mock()
        model.ask.return_value = {self.key: {"q1": self.row["questions"][0], "title": self.row["title"]}}
        with self.assertRaisesRegex(ValueError, "超出"):
            revise(
                model,
                "rewrite",
                {self.key: {}},
                {self.key: self.row},
                {self.key: [finding("q1", "promise", "没有回答按钮问题")]},
                {self.key: []},
            )

    def test_noop_rejected_and_saved_on_failure(self):
        class Same(ModelDouble):
            def ask(model, stage, prompt, data, schema):
                if stage == "rewrite":
                    return {self.key: {"lead": self.row["lead"]}}
                result = super().ask(stage, prompt, data, schema)
                if stage == "review":
                    result["cards"][0]["issues"] = [finding("lead", "scope", "未说明主体")]
                return result

        with TemporaryDirectory() as tmp:
            model = Same()
            model.work = Path(tmp)
            ok, held = review_batch({self.key: self.ctx}, self.batch.mode, model)
            self.assertFalse(ok)
            self.assertIn("返修未改变", held[self.key]["issues"][0])
            trace = json.loads((model.work / "revision-log.json").read_text())
            self.assertEqual(trace[self.key][-1]["stopped"], "cycle")

    def test_reuse_locks_body_even_when_review_requests_it(self):
        class Reject(ModelDouble):
            def ask(model, stage, prompt, data, schema):
                result = super().ask(stage, prompt, data, schema)
                if stage == "review":
                    result["cards"][0]["issues"] = [finding("lead", "scope", "对象错误")]
                return result

        model = Reject()
        ok, held = review_batch({self.key: self.ctx}, self.batch.mode, model, {self.key: self.row})
        self.assertFalse(ok)
        self.assertIn(self.key, held)
        self.assertEqual(model.rounds, ["followups", "review"])

    def test_gap_matches_reader_and_is_citable_only_with_both_dates(self):
        src = json.loads((INPUT.parent / "owner-benchmark/swap.json").read_text())
        batch = resolve_events(src)
        ctx = next(c for c in batch.contexts if c.event["id"] == "handoff")
        enriched = with_calendar_math(ctx)
        self.assertEqual(len(ctx.facts), 4)
        basis = ["handoff0", "handoff1"]
        days = next(f for f in enriched.facts.values() if f.get("basis") == basis)
        self.assertEqual(days["value"], 6)
        draft = produce(src, ModelDouble())["drafts"]["handoff"]
        draft["graphic"] = {
            "type": "gap",
            "caption": "双方提出的日期",
            "items": [{"label": "腾空提议", "fact": basis[0]}, {"label": "交钥匙提议", "fact": basis[1]}],
        }
        answer = {"text": "按目前提议，两个日期相隔6天。", "facts": [days["id"]]}
        self.assertIsNone(check_claim(answer, enriched.facts, (1, 145)))
        self.assertIsNotNone(check_claim(dict(answer, facts=basis), enriched.facts, (1, 145)))
        draft["questions"][0]["answer"] = answer
        self.assertEqual(check_draft(draft, ctx, publishing=True), [])
        post = assemble(batch, ctx, draft)
        self.assertEqual(screen_visual(draft, enriched), post["chart"])
        self.assertEqual(post["chart"]["days"], days["value"])
        self.assertTrue(
            all(any(k.endswith("-" + ref) for k in post["evidence"]) for ref in basis + [days["id"]])
        )
        ctx.facts.pop(basis[1])
        self.assertTrue(check_draft(draft, ctx, publishing=True))

    def test_title_budget_does_not_count_every_digit_as_a_full_character(self):
        self.assertLess(heading_width("便民生活圈，500 米内有 42 种业态"), 19.5)
        self.assertGreater(heading_width("你家入选「一刻钟便民生活圈」，500 米内 42 种业态"), 19.5)

    def test_benchmark_has_distinct_snapshots_and_a_control_pair(self):
        inputs = [
            json.loads(f.read_text()) for f in sorted((INPUT.parent / "owner-benchmark").glob("*.json"))
        ]
        by_owner = {s["owners"][0]["id"]: s for s in inputs}
        self.assertEqual(len(by_owner), 7)
        self.assertEqual(sum(len(resolve_events(s).contexts) for s in inputs), 23)
        for field in ("subjects", "events", "sources"):
            self.assertEqual(by_owner["compare"][field], by_owner["host"][field])
        self.assertNotEqual(by_owner["compare"]["owners"], by_owner["host"]["owners"])

    def test_window_binds_only_exact_same_day_range_on_generated_claims(self):
        from anzhu.feed.revisions import bind_window

        ctx = next(c for c in self.batch.contexts if c.event["id"] == "gate-detour")
        draft = deepcopy(self.row)
        draft["lead"] = {
            "text": "周六9点至12点北门计划封闭。",
            "facts": ["gate-hours", "event-effective-until"],
        }
        bound = bind_window(draft, ctx)
        self.assertEqual(
            bound["lead"]["facts"], ["gate-hours", "event-effective-until", "event-effective-from"]
        )
        self.assertEqual(len(draft["lead"]["facts"]), 2)
        self.assertEqual(bind_window(bound, ctx), bound)
        for text in ("09:30至12:00", "9点到12点30分", "19点至12点", "只约12点", "9点到13点"):
            draft["lead"]["text"] = text
            self.assertEqual(bind_window(draft, ctx), draft)
        draft["lead"] = {"text": "09:00至12:00", "facts": ["gate-hours"]}
        self.assertEqual(bind_window(draft, ctx), draft)
