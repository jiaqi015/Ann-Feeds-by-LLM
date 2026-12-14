import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from anzhu.api.runtime import build_engine
from anzhu.feed.bundle import write_bundle
from anzhu.feed.cards import assemble
from anzhu.feed.context import resolve_events
from anzhu.feed.mix import blend, project
from anzhu.feed.production import produce
from anzhu.feed.validation import check_claim, check_draft
from anzhu.infrastructure.harness import Harness

INPUT = Path(__file__).resolve().parents[1] / "examples/feed_agent/qiyun.json"


class ModelDouble:
    receipts = []

    def __init__(self):
        self.rounds = []

    def ask(self, stage, prompt, data, schema):
        self.rounds.append(stage)
        if stage == "review":
            return {
                "cards": [
                    {"event_id": item["context"]["event_id"], "issues": []} for item in data["items"]
                ]
            }
        if stage == "followups":
            return {
                "cards": [
                    {
                        "event_id": item["context"]["event_id"],
                        "single_reason": "本条样例只给出了核对条件。",
                        "questions": [
                            {
                                "label": "先确认什么",
                                "question": "我需要先确认什么？",
                                "answer": {
                                    "text": "可以先确认时间和范围。",
                                    "facts": [next(iter(item["context"]["facts"]))],
                                },
                            }
                        ],
                    }
                    for item in data["items"]
                ]
            }
        cards = []
        for ctx in data["events"]:
            event_id = ctx["event_id"]
            fact = next(iter(ctx["facts"]))

            def text(value):
                return {"text": value, "facts": [fact]}

            cards.append(
                {
                    "event_id": event_id,
                    "title": text("这条变化值得先看一眼"),
                    "lead": text("这里是摘要。"),
                    "analysis": text("这里是如何理解变化。"),
                    "why": text("先了解与自己相关的变化。"),
                    "visual": "comparison" if ctx["comparison_available"] else None,
                    "lead_focus": "",
                }
            )
        return {"cards": cards}


class FeedAgentTest(TestCase):
    def setUp(self):
        self.source = json.loads(INPUT.read_text(encoding="utf-8"))

    def test_only_scoped_current_evidence_enters_the_writer(self):
        batch = resolve_events(self.source)
        self.assertEqual(len(batch.contexts), 8)
        self.assertEqual(
            {row["reason"] for row in batch.excluded},
            {
                "重复送达",
                "有效期已结束",
                "事件范围与本房源无关",
                "缺少同主体、同数据模式的有效证据",
            },
        )
        gate = next(c for c in batch.contexts if c.event["id"] == "gate-detour")
        self.assertEqual(gate.facts["comparison-change"]["value"], 6)
        self.assertEqual(gate.facts["comparison-change"]["basis"], ["north-min", "south-min"])
        self.assertEqual(gate.packet()["comparison"]["after"], "south-min")
        updated = deepcopy(self.source)
        updated["sources"][0]["mode"] = "verified"
        updated["sources"][0]["reference"] = "独立来源"
        self.assertNotIn("gate-detour", {c.event["id"] for c in resolve_events(updated).contexts})

    def test_district_scope_joins_by_market_and_keeps_other_communities_out(self):
        # 片区公共设施以片区为主体，其他小区自己的通知仍不能混进来。
        for event in self.source["events"]:
            if event["subject_id"] == "district":
                event["scope"] = "片区"
        batch = resolve_events(self.source)
        self.assertTrue(any(c.subject["id"] == "district" for c in batch.contexts))
        self.assertFalse(any(c.subject["id"] == "different-community" for c in batch.contexts))
        for subject in self.source["subjects"]:
            if subject["id"] == "district":
                subject["market_id"] = "other-market"
        self.assertFalse(any(c.subject["id"] == "district" for c in resolve_events(self.source).contexts))

    def test_numbers_must_be_supported_by_the_claims_own_references(self):
        ctx = next(c for c in resolve_events(self.source).contexts if c.event["id"] == "weekend-interest")
        self.assertIsNone(
            check_claim(
                {"text": "过去 7 天有 8 组申请。", "facts": ["visit-total", "visit-window"]},
                ctx.facts,
                (1, 105),
            )
        )
        self.assertIn(
            "这些数字：7",
            check_claim(
                {"text": "过去 7 天有 8 组申请。", "facts": ["visit-total"]}, ctx.facts, (1, 105)
            ),
        )
        self.assertIn(
            "不在", check_claim({"text": "走路要 4 分钟。", "facts": ["north-min"]}, ctx.facts, (1, 105))
        )

    def test_timestamp_window_yields_citable_duration_without_changing_source(self):
        source = next(row for row in self.source["sources"] if row["id"] == "src-weekend-interest")
        window = next(row for row in source["facts"] if row["id"] == "visit-window")
        raw = "2026-12-04T18:00:00+08:00至2026-12-11T18:00:00+08:00"
        window.update({"label": "统计窗口", "value": raw})
        context = next(c for c in resolve_events(self.source).contexts if c.event["id"] == "weekend-interest")
        self.assertEqual(context.facts["visit-window"]["value"], raw)
        claim = {"text": "近 7 天有 8 组申请。", "facts": ["visit-window", "visit-total"]}
        self.assertIsNone(check_claim(claim, context.facts, (1, 105)))

    def test_same_cards_rank_differently_and_identifiers_survive_revision(self):
        model = ModelDouble()
        run = produce(self.source, model)
        self.assertEqual(model.rounds, ["write", "followups", "review"])
        showings, prelisting = [run["feeds"][owner]["ranking"] for owner in ("showings", "prelisting")]
        self.assertEqual(
            set(row["post_id"] for row in showings), set(row["post_id"] for row in prelisting)
        )
        self.assertEqual(showings[0]["event_id"], "gate-detour")
        self.assertEqual(prelisting[0]["event_id"], "same-layout-price")
        self.assertTrue(any(row["points"] == 70 for row in showings[0]["factors"]))
        changed = deepcopy(self.source["events"][0])
        changed["revision"] = 2
        self.source["events"].append(changed)
        again = produce(self.source, ModelDouble())
        self.assertEqual(again["posts"]["gate-detour"]["id"], run["posts"]["gate-detour"]["id"])
        self.assertEqual(again["posts"]["gate-detour"]["meta"]["revision"], 2)

    def test_unresolved_card_gets_one_independent_repair_and_review(self):
        class RepairModel(ModelDouble):
            def __init__(self):
                super().__init__()
                self.reviewed = []

            def ask(self, stage, prompt, data, schema):
                if stage in ("rewrite", "repair"):
                    self.rounds.append(stage)
                    title = "周六北门有临时安排" if stage == "rewrite" else "周六北门计划九点到十二点封闭"
                    return {"gate-detour": {"title": {"text": title, "facts": ["gate-hours"]}}}
                result = super().ask(stage, prompt, data, schema)
                if stage == "review":
                    self.reviewed.append([card["event_id"] for card in result["cards"]])
                if stage == "review" and "repair" not in self.rounds:
                    for card in result["cards"]:
                        if card["event_id"] == "gate-detour":
                            card["issues"] = [
                                {"field": "title", "code": "status", "problem": "明确有效时段"}
                            ]
                return result

        model = RepairModel()
        run = produce(self.source, model)
        self.assertIn("gate-detour", run["posts"])
        self.assertEqual(model.reviewed[1:], [["gate-detour"]] * 2)
        self.assertEqual(
            model.rounds, ["write", "followups", "review", "rewrite", "review", "repair", "review"]
        )

    def test_offline_followup_exposes_failure_instead_of_replaying_saved_copy(self):
        run = produce(self.source, ModelDouble())
        post = run["posts"]["gate-detour"]
        with patch.dict("os.environ", {"ANZU_LLM_API_KEY": ""}):
            harness = Harness(model="offline")
        engine = build_engine(harness, {"posts": [post], "production": {"source_mode": "simulated"}}, {})
        answer = engine.reply("我需要先确认什么？", post_id=post["id"])
        self.assertEqual(answer["source"], "fallback")
        self.assertIn("重试", answer["steps"][0])
        self.assertNotIn("先确认时间和范围", answer["steps"][0])
        self.assertEqual(answer["sources"], [])

    def test_mixed_catalog_keeps_both_orders_and_can_replay_a_batch(self):
        run = produce(self.source, ModelDouble())
        with TemporaryDirectory() as folder:
            root = Path(folder) / "bundle"
            write_bundle(root, run)
            candidate = json.loads((root / "showings/content.json").read_bytes())
        schema = candidate["schema_version"]
        old = [
            dict(candidate["posts"][0], id=f"existing-{n}", meta={"check": "legacy"}) for n in range(3)
        ]
        base = {"schema_version": schema, "posts": old, "houses": [{"key": "home"}], "house_of": {}}
        cat = blend(base, candidate)
        self.assertEqual(cat["posts"][:3], old[:2] + candidate["posts"][:1])
        self.assertEqual([p for p in cat["posts"] if p["id"].startswith("existing-")], old)
        self.assertEqual([p for p in cat["posts"] if p["id"].startswith("feed-")], candidate["posts"])
        self.assertEqual(cat["house_of"][run["posts"]["daylight-cover"]["id"]], "home")
        self.assertEqual(blend(cat, candidate), cat)

        revised = deepcopy(candidate)
        revised["posts"][0]["meta"]["revision"] += 1
        revised["posts"][0]["title"] = "已重新核对这条情况"
        replacement = blend(cat, revised)
        self.assertEqual(replacement["posts"][2], revised["posts"][0])
        self.assertEqual(len(replacement["posts"]), len(cat["posts"]))

    def test_simulated_card_in_mixed_catalog_uses_only_its_evidence(self):
        run = produce(self.source, ModelDouble())
        card = run["posts"]["gate-detour"]
        old = dict(card, id="legacy-1", group="today", title="线上已保留的旧标题", meta={"check": "legacy"})
        with patch.dict("os.environ", {"ANZU_LLM_API_KEY": ""}):
            engine = build_engine(Harness(model="offline"), {"posts": [card, old]}, {})
        with (
            patch("anzhu.chat.engine.tools.run") as tool,
            patch("anzhu.chat.engine.decision_context") as lookup,
        ):
            ref = next(iter(card["evidence"]))
            with patch.object(engine.h, "chat", return_value=f"先核对入口。[{ref}]") as call:
                answer = engine.reply("我需要先确认什么？", post_id=card["id"])
            self.assertNotIn(old["title"], str(call.call_args))
            self.assertEqual(answer["source"], "model")
        tool.assert_not_called()
        lookup.assert_not_called()
        self.assertTrue(answer["sources"])
        self.assertTrue(all(src["confidence"] == "虚构演练" for src in answer["sources"]))
        with patch.object(engine.h, "chat", return_value="只看这条。[P:legacy-1]") as model:
            summary = engine.reply("帮我总结今天的动态")
        self.assertIn("线上已保留的旧标题", str(model.call_args))
        self.assertNotIn(card["title"], str(model.call_args))
        self.assertEqual(summary["source"], "model")
        self.assertEqual([s["id"] for s in summary["sources"]], ["P:legacy-1"])

    def test_bundle_keeps_both_feed_orders_and_renders_namespaced_references(self):
        run = produce(self.source, ModelDouble())
        with TemporaryDirectory() as base:
            root = Path(base) / "bundle"
            write_bundle(root, run)
            markup = (root / "index.html").read_text(encoding="utf-8")
            self.assertIn("虚构物业公告与实走计时", markup)
            self.assertIn("从同一个地铁口走到楼栋", markup)
            for oid, feed in run["feeds"].items():
                snapshot = json.loads((root / oid / "content.json").read_text())
                self.assertEqual(
                    [p["id"] for p in snapshot["posts"]], [r["post_id"] for r in feed["ranking"]]
                )

    def test_existing_mixed_view_changes_with_owner_and_expires_at_boundary(self):
        run = produce(self.source, ModelDouble())
        base = {"schema_version": "1.0", "posts": [], "house_of": {}}
        gate = run["posts"]["gate-detour"]
        old = dict(gate, id="kept", meta={"check": "legacy"})
        base["posts"] = [old]
        show = project(base, run, "showings")
        before = next(p for p in show["posts"] if p["id"] == gate["id"])
        self.assertTrue(before["recommendation"]["key"])
        self.assertIn("10:00", before["recommendation"]["reason"])
        prep = project(show, run, "prelisting")
        new = [p for p in prep["posts"] if p["id"] != old["id"]]
        self.assertEqual(new[0]["meta"]["event_id"], "same-layout-price")
        self.assertFalse(next(p for p in new if p["id"] == gate["id"])["recommendation"]["key"])
        self.assertEqual(project(prep, run, "prelisting"), prep)
        older_edition = deepcopy(prep)
        displayed = next(p for p in older_edition["posts"] if p["id"] == gate["id"])
        displayed["q"] = displayed["actions"] = [{"label": "旧稿入口", "qid": "misc:rank"}]
        self.assertEqual(project(older_edition, run, "prelisting"), prep)
        early = project(prep, run, "showings", "2026-12-12T11:59:59+08:00")
        expired = project(early, run, "showings", "2026-12-12T12:00:00+08:00")
        self.assertEqual(len(early["posts"]) - len(expired["posts"]), 1)
        self.assertNotIn(gate["id"], {p["id"] for p in expired["posts"]})
        self.assertIn(old, expired["posts"])

    def test_reedit_keeps_reviewed_article_fields_and_refuses_another_source(self):
        original = produce(self.source, ModelDouble())
        editor = ModelDouble()
        again = produce(self.source, editor, original)
        self.assertEqual(editor.rounds, ["followups", "review"])
        for eid, card in original["posts"].items():
            for key in ("title", "lead", "analysis", "why"):
                self.assertEqual(again["posts"][eid][key], card[key])
        other = deepcopy(self.source)
        other["as_of"] = "2026-12-12T09:00:00+08:00"
        with self.assertRaises(ValueError):
            produce(other, ModelDouble(), original)
        original["drafts"]["gate-detour"]["lead"]["text"] = "这段不是当时审过的摘要。"
        with self.assertRaises(ValueError):
            produce(self.source, ModelDouble(), original)

    def test_editorial_emphasis_and_status_rows_share_reviewed_facts(self):
        source = json.loads(
            (
                Path(__file__).resolve().parents[1] / "examples/feed_agent/f1-mix-accepted.json"
            ).read_bytes()
        )
        batch = resolve_events(source["source_records"])
        ctx = next(c for c in batch.contexts if c.event["id"] == "listing-check")
        draft = deepcopy(source["drafts"]["listing-check"])
        focus = "交房日期"
        draft.update(
            lead_focus=focus,
            comparison=False,
            status_items=[
                {"fact": "viewing-hours", "label": "可看时段", "value": "已核对", "done": True},
                {"fact": "handover", "label": "交房日期", "value": "等你确认", "done": False},
            ],
        )
        self.assertEqual(check_draft(draft, ctx), [])
        post = assemble(batch, ctx, draft)
        self.assertIn("<b>" + focus + "</b>", post["lead"])
        self.assertNotIn("<b>", post["chat"]["lead"])
        self.assertEqual([item["done"] for item in post["chart"]["items"]], [True, False])
        draft["status_items"][1]["fact"] = "outside"
        self.assertTrue(check_draft(draft, ctx))
        draft.update(status_items=[], lead_focus="不在原文里")
        self.assertTrue(check_draft(draft, ctx))

    def test_short_buttons_stream_a_new_judgment_and_detail_from_card_evidence(self):
        run = produce(self.source, ModelDouble())
        batch = resolve_events(self.source)
        ctx = next(c for c in batch.contexts if c.event["id"] == "gate-detour")
        draft = deepcopy(run["drafts"]["gate-detour"])
        draft["questions"] = [
            {
                "label": "从哪边走",
                "question": "买家这次来从哪边走更合适？",
                "answer": {"text": "先确认这次约定的入口。", "facts": ["north-min"]},
            },
            {
                "label": "帮我拟一句",
                "question": "怎么和买家重新确认碰面地点？",
                "answer": {"text": "可以说「我们再确认一下碰面地点」。", "facts": ["south-min"]},
            },
        ]
        self.assertEqual(check_draft(draft, ctx), [])
        card = assemble(batch, ctx, draft)
        self.assertEqual(card["q"][1]["ask"], draft["questions"][1]["question"])
        for selected in (card["q"][1]["label"], card["q"][1]["ask"]):
            harness = Harness(api_key="testing", model="deepseek-v4-test")
            engine = build_engine(harness, {"posts": [card]}, {})
            ref = f"F:{card['id']}-south-min"
            opening = "先约好双方都找得到的碰面地点。"
            detail = "再请买家确认到达的时间。"
            chunks = []
            history = [
                {"role": "user", "post_id": "other", "text": "不相关的房源"},
                {"role": "assistant", "text": "另一个买家"},
                {"role": "user", "post_id": card["id"], "text": "买家要步行过来"},
            ]
            streams = [(part for part in response) for response in (
                [json.dumps({"opening": opening})], [detail, f"\n\n核对路线。[{ref}]"]
            )]
            with patch.object(harness, "stream_chat", side_effect=streams) as call:
                answer = engine.reply(selected, history, post_id=card["id"],
                                      on_opening=chunks.append, on_text=chunks.append)
            self.assertEqual(chunks, [opening, detail, "\n\n核对路线。"])
            self.assertIn("核对路线。", answer["steps"][0])
            self.assertEqual(answer["source"], "model")
            self.assertTrue(answer["meta"]["evidence_followup"])
            self.assertEqual([s["id"] for s in answer["sources"]], [ref])
            self.assertEqual(answer["steps"][0].count("<p"), 2)
            self.assertEqual(answer["chips"][0]["ask"], card["q"][0]["ask"])
            continuation = call.call_args.args[0]
            self.assertEqual(continuation[-2], {"role": "assistant", "content": opening})
            self.assertEqual(continuation[-1]["role"], "user")
            prompt = str(call.call_args_list)
            self.assertIn(card["q"][1]["ask"], prompt)
            self.assertIn("买家要步行过来", prompt)
            for text in ("我们再确认一下碰面地点", "先确认这次", "不相关的房源", "另一个买家"):
                self.assertNotIn(text, prompt)
        history.append({"role": "user", "post_id": card["id"], "text": card["q"][0]["ask"]})
        with patch.object(harness, "chat", return_value=f"先约地点 [{ref}]。"):
            response = engine.reply(selected, history, post_id=card["id"])
        self.assertEqual(response["chips"], [])
        self.assertIn("先约地点。", response["steps"][0])
        draft["questions"][0]["label"] = "帮我拟一句"
        self.assertTrue(check_draft(draft, ctx))
