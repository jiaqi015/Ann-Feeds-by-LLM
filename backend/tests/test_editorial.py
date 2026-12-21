"""Regression cases for the personalized feed. No network, real owner data or CLI needed."""

import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from anzhu.api.server import SEED_TAG, _make_tail, _seed_document
from anzhu.feed.context import resolve_events
from anzhu.feed.contracts import REVIEWS, matches
from anzhu.feed.presentation import check_questions, details, schedule, writing_context
from anzhu.recommendation.ranking import assess_relevance
from anzhu.feed.runtime import RuntimeModel
from anzhu.feed.selection import case_for, select_topics
from anzhu.recommendation.taste import enrich, import_feedback, record, scope, site_signal, taste
from anzhu.shared.values import timestamp


class EditorialTests(TestCase):
    def setUp(self):
        self.data = json.loads(
            (Path(__file__).resolve().parents[1] / "examples/feed_agent/qiyun.json").read_bytes()
        )
        self.data["owners"] = self.data["owners"][:1]
        self.now = self.data["as_of"]
        self.o = self.data["owners"][0]
        self.key = scope(self.data["mode"], self.data["home_id"], self.o["id"])

    def test_scope(self):
        m = {}
        record(m, self.key, "more", self.now, "相似房动态")
        for other in (
            scope("verified", "another", "someone"),
            scope("simulated", self.data["home_id"], "different"),
        ):
            self.assertEqual(taste(m, other, self.now)["signals"], {})
        with self.assertRaises(ValueError):
            import_feedback(
                self.data, m, {"owner_id": "other", "mode": "verified", "home_id": "other", "events": []}
            )
        self.assertNotIn("taste", self.o)
        self.assertEqual(enrich(self.data, m)["owners"][0]["taste"]["more"], ["相似房动态"])

    def test_weak_signal_decay_and_repeats(self):
        m = {}
        for _ in range(5):
            record(m, self.key, "followup", self.now, "买家带看", "a", "原话")
        self.assertEqual(len(m[self.key]["events"]), 1)
        self.assertFalse(taste(m, self.key, self.now)["signals"])
        record(m, self.key, "followup", self.now, "买家带看", "b", "原话")
        self.assertEqual(taste(m, self.key, self.now)["signals"]["原话"], 2)
        self.assertFalse(
            taste(m, self.key, (timestamp(self.now) + timedelta(days=25)).isoformat())["signals"]
        )
        self.assertFalse(
            taste(m, self.key, (timestamp(self.now) - timedelta(days=1)).isoformat())["signals"]
        )
        record(m, self.key, "less", self.now, "买家带看")
        self.assertEqual(taste(m, self.key, self.now)["signals"]["买家带看"], -24)
        record(m, self.key, "clear", self.now, "买家带看")
        self.assertEqual(taste(m, self.key, self.now)["signals"]["买家带看"], 2)

    def test_site_import_has_no_question_text(self):
        state = {}
        production = {
            "source_mode": "simulated",
            "owner_id": self.o["id"],
            "home_id": self.data["home_id"],
        }
        content = {"production": {"feed_agent": production}}
        post = {
            "id": "card1",
            "channel": "小区生活",
            "meta": {"source_mode": "simulated"},
            "title": "PRIVATE",
            "chat": {"question": "PRIVATE"},
        }
        site_signal(state, content, "followup", post=post, at=self.now)
        site_signal(state, content, "preference", preferences={"lessLife": True}, at=self.now)
        self.assertNotIn("PRIVATE", json.dumps(state))
        self.assertEqual(
            taste(import_feedback(self.data, {}, state), self.key, self.now)["less"], ["小区生活"]
        )
        production["source_mode"] = "verified"
        s = {}
        site_signal(s, content, "followup", post=post, at=self.now)
        self.assertFalse(s)

    def test_editor_decision_is_visible_to_writer_but_not_evidence(self):
        batch = resolve_events(self.data)
        batch.contexts = batch.contexts[:6]
        rows = [
            dict(
                event_id=c.event["id"],
                selected=True,
                trigger="decision",
                pending_index=0,
                next_signal="新照片展示客厅全貌",
                reason="当前需求",
                owner_need="展示",
                decision="选图",
                angle="如何展示",
                limit="看不出宽度",
                facts=[next(iter(c.facts))],
                research_question="这张图能看出什么？",
            )
            for c in batch.contexts
        ]
        rows[-1]["selected"] = False
        rows[-1]["trigger"] = "hold"
        model = Mock()
        model.ask.return_value = {"overlaps": [], "cards": rows}
        result, plans = select_topics(batch, model)
        self.assertEqual(len(result.contexts), len(batch.contexts) - 1)
        self.assertEqual(writing_context(result.contexts[0])["editorial_brief"]["angle"], "如何展示")
        self.assertNotIn("editorial_brief", batch.contexts[0].facts)
        self.assertEqual(len(plans), len(rows))
        self.assertTrue(any(case_for(c) for c in batch.contexts))
        self.assertEqual(result.excluded[-1]["reason"], "本次不推荐")
        rows[0]["facts"] = ["unknown"]
        with self.assertRaises(ValueError):
            select_topics(batch, model)

    def test_preference_reaches_ranking(self):
        c = resolve_events(self.data).contexts[0]
        owner = dict(self.o, taste={"signals": {c.event["channel"]: -24}})
        self.assertIn(-24, [r["points"] for r in assess_relevance(c, owner).factors])

    def test_no_lifestyle_pair(self):
        d = {"questions": [{"question": "端热锅能过吗"}, {"question": "为啥试拿盘子"}]}
        self.assertTrue(check_questions(d))
        d["questions"][1]["question"] = "复看之后怎么问？"
        self.assertFalse(check_questions(d))

    def test_visual_facts(self):
        self.assertEqual(schedule("周三、周五各19:00至20:00")[1], ["周五", "19:00", "20:00"])
        for bad in ("周六20:00至11:00", "周日19:00至25:00", "周末再说"):
            with self.assertRaises(ValueError):
                schedule(bad)
        facts = [{"display": "2026-12-28，拟"}, {"display": "2027-01-04，拟"}]
        self.assertEqual(details("gap", facts)["days"], 7)
        with self.assertRaises(ValueError):
            details("gap", facts[::-1])
        with self.assertRaises(ValueError):
            details("quote", [{"label": "编辑意见"}])
        with self.assertRaises(ValueError):
            details("room", [{"label": "床", "unit": "元", "value": 1}] * 2)

    def test_seed_is_escaped_and_only_ten(self):
        posts = [{"title": "</script><script>"}] * 11
        rev, raw, _ = _make_tail(posts)
        with patch("anzhu.api.server._boot", return_value={"posts": posts}):
            seed = _seed_document(SEED_TAG, rev)
        self.assertEqual(seed.count(b"</script>"), 1)
        self.assertEqual(len(json.loads(raw)), 1)
        self.assertEqual(len(json.loads(seed.split(b">", 1)[1].split(b"</")[0])["posts"]), 10)

    def test_runtime_retries_wrong_event_before_caching(self):
        with TemporaryDirectory() as tmp, patch("anzhu.feed.runtime.Harness") as h:
            h.return_value.model = "test"
            h.return_value.chat.return_value = json.dumps({"cards": [{"event_id": "other", "issues": []}]})
            m = RuntimeModel(5, Path(tmp))
            with self.assertRaisesRegex(ValueError, "事件编号"):
                m.ask("review", "test", {"items": [{"context": {"event_id": "mine"}}]}, REVIEWS)
            self.assertEqual(h.return_value.chat.call_count, 2)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_invalid_model_shape_not_cached(self):
        self.assertFalse(matches({"cards": [{}]}, REVIEWS))
        good = {"cards": [{"event_id": "abc", "issues": []}]}
        with TemporaryDirectory() as tmp, patch("anzhu.feed.runtime.Harness") as h:
            h.return_value.model = "test"
            bad = {"cards": [{"event_id": "abc", "issues": "私密原文"}]}
            h.return_value.chat.side_effect = [json.dumps(bad), json.dumps(good)]
            m = RuntimeModel(5, Path(tmp))
            self.assertEqual(m.ask("review", "test", {}, REVIEWS), good)
            self.assertEqual(m.ask("review", "test", {}, REVIEWS), good)
            self.assertEqual(h.return_value.chat.call_count, 2)
            retry = h.return_value.chat.call_args.args[0][-1]["content"]
            self.assertIn("$.cards[0].issues", retry)
            self.assertNotIn("私密原文", retry)
            self.assertTrue(m.receipts[-1]["replayed"])
