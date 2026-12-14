"""The upstream snapshot and downstream editor must work without invoking one another."""

import json
from copy import deepcopy
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from anzhu.feed.context import resolve_events
from anzhu.feed.environment import build
from anzhu.feed.production import produce, select_source
from anzhu.feed.validation import check_draft

ROOT = Path(__file__).resolve().parents[1]


class EnvironmentModel:
    model = "test"

    def __init__(self):
        self.stages = []

    def ask(self, stage, prompt, data, schema):
        self.stages.append(stage)
        if stage == "environment-review":
            return {"issues": []}
        assert stage == "simulate"
        return {
            "events": [
                {
                    "subject_id": "mine",
                    "id": "doorway",
                    "source_label": "入户观察",
                    "type": "photo",
                    "scope": "房源",
                    "label": "入户视角",
                    "topic": "房源呈现",
                    "channel": "营销推广",
                    "occurred_at": data["as_of"],
                    "facts": [
                        {"id": "original", "label": "原取景", "value": "沙发"},
                        {"id": "second", "label": "新取景", "value": "餐桌与沙发"},
                    ],
                }
            ]
        }


class Stages(TestCase):
    def setUp(self):
        self.seed = json.loads((ROOT / "examples/feed_agent/f1-mix.json").read_bytes())

    def test_runtime_environment_cli(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from anzhu.feed.environment import main

        with TemporaryDirectory() as folder, patch("anzhu.feed.runtime.RuntimeModel", return_value=EnvironmentModel()):
            out = Path(folder) / "new.json"
            args = ["--input", str(ROOT / "examples/feed_agent/f1-mix.json"), "--out", str(out),
                    "--provider", "runtime", "--brief", "入户", "--count", "1"]
            self.assertEqual(main(args), 0)
            self.assertEqual(json.loads(out.read_bytes())["events"][0]["id"], "doorway")

    def test_only_environment_then_single_owner_input(self):
        original = deepcopy(self.seed)
        model = EnvironmentModel()
        snapshot = build(self.seed, "看看入户视角", model, 1)
        self.assertEqual(model.stages, ["simulate", "environment-review"])
        self.assertEqual(self.seed, original)
        self.assertNotIn("posts", snapshot)
        self.assertNotIn("title", snapshot["events"][0])
        self.assertIsNone(resolve_events(snapshot).contexts[0].packet()["owner"])
        owner = snapshot["owners"][0]
        owner.update(remember=["想知道客厅怎么拍", "底价不公开"], pending=["确认时间"])
        selected = select_source(snapshot, owner["id"], True)
        lens = resolve_events(selected).contexts[0].packet()["owner"]
        self.assertEqual(lens["remember"], ["想知道客厅怎么拍"])
        self.assertEqual(lens["pending"], ["确认时间"])
        self.assertNotIn(snapshot["owners"][1]["work"], str(selected))
        with self.assertRaises(ValueError):
            select_source(snapshot, "missing", True)
        self.assertNotIn("events", lens)
        self.assertEqual(len(select_source(snapshot, owner["id"], True, "doorway")["events"]), 1)
        with self.assertRaises(ValueError):
            select_source(snapshot, owner["id"], True, "other")
        snapshot["sources"][-1]["facts"][0]["value"] = "另一个值"
        with self.assertRaises(ValueError):
            select_source(snapshot, owner["id"], True)

    def test_no_promotion_or_verified_invention(self):
        model = EnvironmentModel()
        with self.assertRaises(ValueError):
            build(dict(self.seed, mode="verified"), "变化", model, 1)
        self.assertEqual(model.stages, [])
        snapshot = build(self.seed, "变化", model, 1)
        snapshot["mode"] = snapshot["sources"][0]["mode"] = "verified"
        with self.assertRaises(ValueError):
            resolve_events(snapshot)

    def test_conflicting_reviewer_cannot_emit_environment(self):
        model = EnvironmentModel()
        ask = model.ask
        model.ask = lambda stage, *args: (
            {"issues": ["与上次冲突"]} if stage == "environment-review" else ask(stage, *args)
        )
        with self.assertRaises(ValueError):
            build(self.seed, "入户", model, 1, rounds=2)
        self.assertEqual(model.stages, ["simulate", "simulate"])
        self.assertEqual(self.seed["events"], [])

    def test_missing_inputs_and_model_timeout_do_not_return_a_card(self):
        with self.assertRaises(ValueError):
            select_source(self.seed, None, True)
        m = Mock()
        m.ask.side_effect = TimeoutError()
        data = build(self.seed, "入户", EnvironmentModel(), 1)
        with self.assertRaises(TimeoutError):
            produce(select_source(data, "showings", True), m)
        self.assertEqual(m.ask.call_args.args[0], "write")
        self.assertNotIn("posts", data)

    def test_window_has_its_own_evidence_and_repeated_chart_is_rejected(self):
        s = json.loads((ROOT / "examples/feed_agent/qiyun.json").read_bytes())
        ctx = next(c for c in resolve_events(s).contexts if c.event["id"] == "gate-detour")
        self.assertEqual(ctx.facts["event-effective-until"]["value"], ctx.ends.isoformat())
        values = [ctx.comparison[k] for k in ("before", "after")]

        def claim(text):
            return {"text": text, "facts": [f["id"] for f in values]}

        draft = {
            "title": claim("从小区去地铁要绕路了"),
            "lead": claim("之前%s，现在%s" % tuple(f["display"] for f in values)),
            "analysis": claim("请留出路上的时间。"),
            "why": claim("约看的碰面地点需要变化。"),
            "comparison": True,
            "questions": [{"question": "怎么走", "answer": claim("门口集合。")}],
        }
        self.assertIn("正文已复述", str(check_draft(draft, ctx, publishing=True)))
        draft.update(lead=claim("早" * 101))
        self.assertIn("最多100字", str(check_draft(draft, ctx, publishing=True)))
        draft.update(lead=claim("约看时要换一条路线。"))
        self.assertNotIn("正文已复述", str(check_draft(draft, ctx, publishing=True)))
