"""Acceptance tests of the persisted owner feed across consecutive production batches."""

import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from anzhu.shared.schema import SCHEMA_VERSION, published_post
from anzhu.feed.context import resolve_events
from anzhu.feed.history import filter_delivered_events
from anzhu.feed.ledger import record_snapshot, verify_live
from anzhu.recommendation.memory import apply_memory
from anzhu.feed.production import NoUpdate, produce, select_source
from anzhu.recommendation.taste import enrich, import_feedback
from test_feed_agent import INPUT, ModelDouble


class ContinuityTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "owner.json"
        self.source = select_source(json.loads(INPUT.read_bytes()), "showings", event_id="daylight-cover")
        self.at = self.source["as_of"]
        self.run = produce(self.source, ModelDouble())
        self.post = self.run["posts"]["daylight-cover"]
        self.served = {
            "schema_version": SCHEMA_VERSION,
            "production": {"owner_id": "showings", "home_id": "home", "source_mode": "simulated"},
            "posts": [deepcopy(self.post)],
        }

    def save(self):
        return record_snapshot(self.db, self.run, self.served, "showings", self.at)

    def test_no_new_material_never_calls_model_or_overwrites(self):
        self.assertFalse(self.db.exists())
        self.assertEqual(self.save(), 1)
        before = self.db.read_bytes()
        self.assertEqual(self.save(), 0)
        self.assertEqual(before, self.db.read_bytes())
        data = apply_memory(self.source, self.db, [])
        model = Mock()
        for eid in ("daylight-cover", "resubmitted"):
            data["events"][0]["id"] = eid
            with self.assertRaisesRegex(NoUpdate, "已发布相同事实"):
                produce(data, model, personalize=True)
        model.ask.assert_not_called()

    def test_delivered_questions_are_checked_without_editorial_answers(self):
        self.served["posts"] = [published_post(self.post)]
        self.assertEqual(record_snapshot(self.db, self.run, self.served, "showings", self.at), 1)
        self.served["posts"][0]["q"][0]["ask"] = "被替换的追问"
        with self.assertRaises(ValueError):
            record_snapshot(self.db, self.run, self.served, "showings", self.at)

    def test_unpublished_wrong_owner_or_mutation_are_rejected(self):
        self.served["posts"][0]["chat"]["followups"][0]["answer"] = "回读时内容变了"
        with self.assertRaisesRegex(ValueError, "回读不一致"):
            self.save()
        self.served["production"]["owner_id"] = "prelisting"
        with self.assertRaisesRegex(ValueError, "业主"):
            self.save()
        self.assertFalse(self.db.exists())

    def test_real_update_reaches_editor_with_only_new_fact_ids(self):
        self.save()
        data = apply_memory(self.source, self.db, [])
        data["sources"][0]["facts"][1]["value"] = "补拍改到周六上午"

        def candidates():
            return filter_delivered_events(resolve_events(data), data["editorial_history"])

        with self.assertRaisesRegex(ValueError, "未递增"):
            candidates()
        data["events"][0]["revision"] = 2
        c = candidates().contexts[0]
        self.assertEqual(
            c.owner["continuation"], {"previous_revision": 1, "changed_facts": ["cover-slot"]}
        )
        self.assertNotIn("周日下午", str(c.facts))

        class ChangedTitle(ModelDouble):
            def ask(self, stage, prompt, data, schema):
                output = super().ask(stage, prompt, data, schema)
                if stage == "write":
                    output["cards"][0]["title"] = {
                        "text": "客厅首图改到周六上午补拍",
                        "facts": ["cover-slot"],
                    }
                return output

        new = produce(data, ChangedTitle())
        self.served["posts"] = list(new["posts"].values())
        self.assertEqual(record_snapshot(self.db, new, self.served, "showings", self.at), 1)
        self.assertRaises(
            ValueError,
            record_snapshot,
            self.db,
            self.run,
            {**self.served, "posts": [self.post]},
            "showings",
            self.at,
        )
        with self.assertRaisesRegex(NoUpdate, "已发布更新版本"):
            produce(apply_memory(self.source, self.db, []), Mock())

    def test_exclude_stale_feedback_and_isolate_other_owners(self):
        self.save()
        saved = json.loads(self.db.read_bytes())
        feedback = {
            "mode": "simulated",
            "home_id": "home",
            "owner_id": "showings",
            "events": [
                dict(card=self.post["id"], revision=2, action="helpful", at=self.at, channel="营销推广")
            ],
        }
        self.assertEqual(import_feedback(self.source, saved, feedback), saved)
        feedback["events"][0]["revision"] = 1
        state = import_feedback(self.source, saved, feedback)
        owner = enrich(self.source, state)["owners"][0]
        self.assertEqual(owner["taste"]["signals"]["营销推广"], 4)
        data = enrich(self.source, state)
        data["owners"][0]["id"] = "prelisting"
        self.assertNotIn("editorial_history", enrich(data, state))

    def test_next_signal_and_shown_refs_are_bound_to_one_confirmed_event(self):
        from anzhu.feed.selection import topic_context
        from anzhu.feed.review import edit_followups
        from test_editorial_decisions import Editor

        self.run = produce(self.source, Editor(), personalize=True)
        self.served["posts"] = list(self.run["posts"].values())
        self.assertEqual(self.save(), 1)
        data = apply_memory(self.source, self.db, [])
        data["events"][0]["revision"] = 2
        facts = data["sources"][0]["facts"]
        facts[0]["id"] = "renamed"
        facts[1]["value"] = "周六上午补拍"
        batch = filter_delivered_events(resolve_events(data), data["editorial_history"])
        ctx = batch.contexts[0]
        packet = topic_context(ctx, False)
        self.assertEqual(packet["previously_shown"], ["renamed"])
        self.assertEqual(packet["previous_watch"], "预约安排发生变化")
        self.assertEqual(ctx.changed_facts, ["cover-slot"])
        draft = deepcopy(self.run["drafts"]["daylight-cover"])
        for name in ("lead", "analysis", "title", "why"):
            draft[name]["facts"] = ["cover-slot"]
        model = Editor()
        with patch.object(model, "ask", wraps=model.ask) as calls:
            edit_followups({"daylight-cover": ctx}, {"daylight-cover": draft}, model)
        item = calls.call_args.args[2]["items"][0]
        self.assertEqual(item["unused_facts"], ["cover-plan"])
        self.assertNotIn("previous_watch", item["context"]["owner"])
        data["events"][0]["type"] = "unrelated"
        with self.assertRaisesRegex(ValueError, "更换主体或类型"):
            filter_delivered_events(resolve_events(data), data["editorial_history"])

    def test_deleted_facts_alone_do_not_announce_a_new_outcome(self):
        self.save()
        data = apply_memory(self.source, self.db, [])
        data["events"][0]["revision"] = 2
        data["sources"][0]["facts"].pop(1)
        model = Mock()
        with self.assertRaises(NoUpdate) as result:
            produce(data, model, personalize=True)
        self.assertEqual(result.exception.excluded[0]["code"], "NO_PROGRESS")
        model.ask.assert_not_called()

    def test_identical_evidence_inside_batch_only_written_once(self):
        self.source["events"].append(dict(self.source["events"][0], id="copy"))
        result = filter_delivered_events(resolve_events(self.source), [])
        self.assertEqual(len(result.contexts), 1)
        self.assertEqual(result.excluded[0]["reason"], "本批相同事实")

    def test_only_new_appointment_conflicts_get_through(self):
        data = select_source(json.loads(INPUT.read_bytes()), "showings", event_id="gate-detour")
        data["events"] = data["events"][:1]
        run = produce(data, ModelDouble())
        self.served["posts"] = list(run["posts"].values())
        record_snapshot(self.db, run, self.served, "showings", self.at)
        data = apply_memory(data, self.db, [])

        def candidates():
            return filter_delivered_events(resolve_events(data), data["editorial_history"]).contexts

        self.assertFalse(candidates())
        # One original group cancels or its appointment passes; the other group was already told.
        earlier = data["owners"][0]["appointments"].pop(0)
        self.assertFalse(candidates())
        data["owners"][0]["appointments"].append(earlier)
        data["as_of"] = "2026-12-12T10:05:00+08:00"
        self.assertFalse(candidates())
        data["owners"][0]["appointments"].append({"at": "2026-12-12T10:30:00+08:00", "entry": "south"})
        self.assertFalse(candidates())
        data["owners"][0]["appointments"][-1]["entry"] = "north"
        self.assertEqual(len(candidates()), 1)
        data["events"][0]["revision"] = 2
        self.assertEqual(len(candidates()), 1)
        self.assertNotIn("10:00", self.db.read_text())

    def test_live_commit_rejects_mismatch_before_writing(self):
        from anzhu.feed.ledger import commit

        with patch("urllib.request.urlopen", return_value=BytesIO(b'{"posts": []}')):
            with self.assertRaisesRegex(ValueError, "公网动态"):
                commit(self.db, self.run, self.served, "showings", self.at)
        self.assertFalse(self.db.exists())

    def test_verify_public_posts_and_ignore_unrelated_state(self):
        with patch(
            "urllib.request.urlopen", return_value=BytesIO(b'{"posts": [],"profile":["private"]}')
        ):
            verify_live({"posts": []})
        with patch("urllib.request.urlopen", return_value=BytesIO(b'{"posts": []}')):
            self.assertRaises(ValueError, verify_live, self.served)

    def test_mixing_rechecks_owner_and_evidence_but_not_unrelated_events(self):
        from anzhu.feed.mix import verify_inputs

        data = json.loads(INPUT.read_bytes())
        verify_inputs(self.run, data)
        for field in ("owners", "events", "sources"):
            copy = deepcopy(data)
            if field == "owners":
                copy["owners"][0]["work"] = "准备签约"
            elif field == "events":
                copy["events"][2]["revision"] = 2
            else:
                copy["sources"][2]["facts"][0]["value"] = "首图已更新"
            self.assertRaisesRegex(ValueError, "重新选题", verify_inputs, self.run, copy)

    def test_memorized_feedback_changed_after_writing_prevents_mix(self):
        from anzhu.recommendation.memory import transaction
        from anzhu.feed.mix import verify_inputs
        from anzhu.recommendation.taste import record, scope

        data = apply_memory(self.source, self.db, [])
        run = produce(data, ModelDouble())
        verify_inputs(run, self.source, self.db)
        with transaction(self.db) as store:
            record(store, scope("simulated", "home", "showings"), "less", self.at, "营销推广")
        self.assertRaisesRegex(ValueError, "重新选题", verify_inputs, run, self.source, self.db)

    def test_only_substantial_text_gets_room_for_one_more_condition(self):
        from anzhu.feed.validation import body_limit, check_draft

        src = json.loads((INPUT.parent / "owner-decision/event.json").read_bytes())
        c = resolve_events(src).contexts[0]
        draft = deepcopy(self.run["drafts"]["daylight-cover"])
        for k in ("title", "lead", "analysis", "why"):
            draft[k]["facts"] = ["status"]
        draft["questions"][0]["answer"]["facts"] = ["status"]
        draft["lead"]["text"] = "甲" * 90
        draft["analysis"]["text"] = "乙" * 55
        self.assertEqual(body_limit(draft, c), 140)
        self.assertIn("当前145字", str(check_draft(draft, c, publishing=True)))
        draft["lead"]["facts"] = ["budget", "sample", "tradeoff"]
        self.assertEqual(body_limit(draft, c), 160)
        self.assertEqual(check_draft(draft, c, publishing=True), [])
        draft["comparison"] = True
        self.assertEqual(body_limit(draft, c), 140)

    def test_cross_profile_mix_fails_even_when_card_ids_match(self):
        from anzhu.feed.mix import project

        base = {"schema_version": SCHEMA_VERSION, "posts": []}
        same = project(base, self.run, "showings")
        self.assertTrue(same["production"]["feed_agent"]["owner_bound"])
        same["production"]["feed_agent"]["owner_id"] = "planning"
        self.assertRaisesRegex(ValueError, "个性化稿", project, same, self.run, "showings")
