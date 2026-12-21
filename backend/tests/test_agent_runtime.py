import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from anzhu.followup import tasks
from anzhu.infrastructure import repo
from anzhu.chat import context, prompts
from anzhu.chat.retrieval import owner_record_keys
from anzhu.api.runtime import build_engine
from anzhu.infrastructure.openhouse import OpenHouseContext
from anzhu.infrastructure.dsh_bridge import DshBridge
from anzhu.infrastructure.harness import Harness


class AgentRuntimeTests(unittest.TestCase):
    def test_area_price_question_uses_only_the_market_record_but_home_followup_can_use_owner(self):
        post = dict(id="area", title="片区成交增加", lead="均价环比持平", kind="成交")
        harness = Mock(model="test", available=True, last_error="")
        harness.chat.return_value = "现有记录不能确认原因。[P:area]"
        engine = build_engine(harness, {"posts": [post]}, {})
        engine.read_owner = Mock(return_value={"home": {"name": "独立测试房源"}})
        engine.reply("价为什么没涨", post_id="area", engine="self")
        prompt = harness.chat.call_args.args[0][0]["content"]
        engine.read_owner.assert_not_called()
        self.assertIn(prompts.MARKET_CAUSE, prompt)
        self.assertIn("均价环比持平", prompt)
        engine.reply("为什么我家也要调价？", post_id="area", engine="self")
        prompt = harness.chat.call_args.args[0][0]["content"]
        self.assertIn("独立测试房源", prompt)
        self.assertNotIn(prompts.MARKET_CAUSE, prompt)
        self.assertFalse(context.market_cause("成交价为什么没变", dict(post, title="楼上成交", lead="总价持平")))

    def test_market_explanations_keep_aggregate_and_individual_evidence_separate(self):
        for prompt in (prompts.OPENING, prompts.CONVERSATION, prompts.LOOKUP_SYNTHESIS):
            self.assertIn(prompts.MARKET_SCOPE, prompt)
        post = dict(id="month", title="片区成交", lead="均价持平", analysis="未经证实的因果推断")
        self.assertIn("均价持平", context.post_block(post, full=True))
        self.assertNotIn(post["analysis"], context.post_block(post, full=True))

    def test_weekly_business_metadata_uses_report_date(self):
        source = OpenHouseContext()
        source._ts = time.time()
        source._data = {
            "identity": {"edition_id": "edition-openhouse-data-20261206"},
            "weekly": {"weekly": {
                "reference_date": "2026-12-06",
                "activity_source": {"source_as_of": "2026-12-06", "city_counts": {"北京": 7}},
            }},
        }
        self.assertEqual(source.sources()["O:weekly"]["as_of"], "2026-12-06")

    def test_weekly_monitor_recovers_persisted_baseline_and_ignores_replays(self):
        original_dir = repo.DATA_DIR
        with tempfile.TemporaryDirectory() as directory:
            repo.DATA_DIR = directory
            try:
                state = {}
                body = {"id": "weekly-test", "title": "开放日周报更新后提醒我"}
                first = repo.update(state, lambda data: tasks.create(data, [], body))
                self.assertEqual(first["watch"]["phase"], "waiting_for_baseline")
                retry = repo.update(state, lambda data: tasks.create(data, [], body))
                self.assertEqual(first["id"], retry["id"])
                self.assertEqual(len(state["tasks"]), 1)
                baseline = {"as_of": "2026-12-10", "observed_at": 1, "value": {"city_counts": {"北京": 7}}}
                observe = lambda data, source: tasks.observe_weekly(data["tasks"], source)
                self.assertEqual(repo.update(state, lambda data: observe(data, baseline)), 0)
                state = repo.load_state()
                self.assertEqual(state["tasks"][0]["watch"]["phase"], "monitoring")
                updated = {"as_of": "2026-12-11", "observed_at": 2, "value": {"city_counts": {"北京": 8}}}
                repo.update(state, lambda data: tasks.patch(data, [], first["id"], {"status": tasks.PAUSED}))
                self.assertEqual(repo.update(state, lambda data: observe(data, updated)), 0)
                repo.update(state, lambda data: tasks.patch(data, [], first["id"], {"status": tasks.ACTIVE}))
                self.assertEqual(repo.update(state, lambda data: observe(data, updated)), 1)
                state = repo.load_state()
                self.assertIn("2026-12-11", state["tasks"][0]["latest"])
                self.assertEqual(repo.update(state, lambda data: observe(data, updated)), 0)
                self.assertEqual(repo.update(state, lambda data: observe(data, baseline)), 0)
                self.assertEqual(len(list(Path(directory).iterdir())), 1)
            finally:
                repo.DATA_DIR = original_dir

    def test_tools_read_current_owner_and_propose_without_saving(self):
        harness = Mock(model="test-model")
        harness.chat.side_effect = AssertionError("A direct tool should not call the model")
        content = {"posts": [], "me": {"name": "测试房源"}}
        state = {"floor": {"price": 517, "confirmed_at": "2026-12-11T00:00:00+00:00"}}
        engine = build_engine(harness, content, state)
        result = engine.reply("我的底线价是多少？")
        self.assertEqual(result["source"], "agent_tool")
        self.assertEqual([ref["id"] for ref in result["sources"]], ["M:floor"])
        self.assertIn("517 万", result["steps"][0])
        result = engine.reply("开放日周报更新后提醒我")
        self.assertEqual(result["chips"][0]["act"], "watch:openhouse-weekly")
        self.assertNotIn("tasks", state)

    def test_model_receives_owner_context_and_relevant_scenarios(self):
        harness = Mock(model="test-model")
        harness.chat.side_effect = [
            '{"lookup":"家人意见还不一致，该怎么定优先顺序？"}',
            "先核实家人的签约安排。[M:profile]",
        ]
        content = {"posts": [], "prefs": [{"key": "lessLife", "def": False}]}
        state = {"profile": [{"label": "卖房安排", "text": "家人周末才有空签字", "src": "你确认的"}],
                 "floor": {"price": 517},
                 "tasks": [{"title": "跟进某项资料", "status": "进行中"}],
                 "prefs": {"lessLife": True}}
        engine = build_engine(harness, content, state)
        result = engine.reply("家人意见还不一致，该怎么定优先顺序？", engine="self")
        first = harness.chat.call_args_list[0].args[0]
        self.assertIn("提问与检查顺序参考", first[0]["content"])
        self.assertNotIn("【其他相关动态", first[0]["content"])
        prompt = "\n".join(m["content"] for m in harness.chat.call_args.args[0])
        self.assertIn("家人周末才有空签字", prompt)
        self.assertIn("少看社区与居住", prompt)
        self.assertIn("提问与检查顺序参考", prompt)
        self.assertNotIn("[M:floor]", prompt)
        self.assertNotIn("[M:tasks]", prompt)
        self.assertTrue(result["meta"]["owner_guide"])
        self.assertIn("S03", result["meta"]["scenario_refs"])
        self.assertEqual(result["sources"][0]["id"], "M:profile")

    def test_stream_hides_lookup_reasoning_and_split_citations(self):
        def sse(*deltas, reasoning_tokens=0):
            events = [{"choices": [{"delta": delta}]} for delta in deltas]
            events.append({"choices": [], "usage": {"completion_tokens_details": {
                "reasoning_tokens": reasoning_tokens,
            }}})
            return io.BytesIO(b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
                              + b"data: [DONE]\n\n")

        harness = Harness(api_key="test", model="deepseek-v4-1-test")
        owner = {"profile": [{"label": "卖房安排", "text": "家人周末才有空签字", "src": "你确认的"}]}
        engine = build_engine(harness, {"posts": []}, owner)
        lookup = sse({"content": "{"}, {"content": '"lookup":"年前签约"}'})
        answer = sse({"reasoning_content": "private"}, {"content": "先约家人周末签字。["},
                     {"content": "M:pro"}, {"content": "file]"}, reasoning_tokens=17)
        chunks, phases = [], []
        with patch("anzhu.infrastructure.harness.urllib.request.urlopen", side_effect=[lookup, answer]) as request:
            result = engine.reply("年前签约先做哪一件？", engine="self",
                                  on_text=chunks.append, on_activity=phases.append)
        self.assertEqual(chunks, ["先约家人周末签字。"])
        self.assertEqual(phases, ["analyze", "lookup", "respond"])
        self.assertEqual([ref["id"] for ref in result["sources"]], ["M:profile"])
        self.assertEqual(result["meta"]["reasoning_tokens"], 17)
        self.assertTrue(result["meta"]["reasoning_observed"])
        payload = json.loads(request.call_args.args[0].data)
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "low")

    def test_supported_opening_is_published_before_second_request(self):
        harness = Harness(api_key="test", model="deepseek-v4-1-test")
        engine = build_engine(harness, {"posts": []}, {})
        sent = []
        requests = []
        opening = "周末已经有人想看，先把钥匙交接和能带看的时段定下来。"
        detail = "这会直接决定本周能不能带看。展示是否正常可以请维护人接着核。"

        def provider(req, timeout):
            payload = json.loads(req.data)
            requests.append(payload)
            if len(requests) == 1:
                self.assertEqual(timeout, 3.4)
                text = json.dumps({"focus": "排周末带看的先后", "opening": opening + "这里是另一句。"},
                                  ensure_ascii=False)
            else:
                self.assertEqual(sent, [("opening", opening)])
                self.assertIn("排周末带看的先后", payload["messages"][0]["content"])
                self.assertIn(opening, payload["messages"][0]["content"])
                text = detail
            event = {"choices": [{"delta": {"content": text}}]}
            return io.BytesIO(b"data: " + json.dumps(event).encode() + b"\n\ndata: [DONE]\n\n")

        with patch("anzhu.infrastructure.harness.urllib.request.urlopen", side_effect=provider):
            result = engine.reply("周末有人想看，我该先核实展示还是先拿钥匙？", engine="self",
                                  on_opening=lambda text: sent.append(("opening", text)),
                                  on_text=lambda text: sent.append(("detail", text)))
        self.assertEqual(sent, [("opening", opening), ("detail", detail)])
        self.assertEqual(requests[0]["thinking"], {"type": "disabled"})
        self.assertEqual(requests[1]["thinking"], {"type": "enabled"})
        self.assertIn('<p class="chat-opening">' + opening + "</p><p>" + detail, result["steps"][0])

    def test_owner_snapshot_separates_recent_and_lifetime_activity(self):
        content = {
            "production": {"feed_agent": {"source_mode": "simulated", "home_id": "mine"}},
            "me": {"name": "华清嘉园", "layout": "2室1厅", "area": "56.00㎡", "listed": "已挂 195 天",
                   "views": "近7天 2 浏览", "shows": "0 带看"},
        }
        def source():
            return context.owner_sources(context.owner_snapshot(content, {}))["M:home"]["value"]
        self.assertIn("已挂 195 天 · 近7天 2 浏览 · 近7天 0 带看 · 累计带看 3 组", source())
        self.assertNotIn("totalShows", content["me"])
        content["production"]["feed_agent"]["home_id"] = "other"
        self.assertNotIn("累计带看", source())
        content["me"].update(shows="昨天 1 组带看", totalShows="8 组")
        self.assertIn("昨天 1 组带看 · 累计带看 8 组", source())

    def test_opening_cannot_mix_listing_days_with_recent_showings(self):
        harness = Harness(api_key="test", model="deepseek-v4-1-test")
        engine = build_engine(harness, {"posts": []}, {})
        reference = "已挂 195 天 · 近7天 0 带看 · 累计带看 3 组"
        for claim in ("195天0带看", "挂牌195天，带看为0组", "195 天零带看"):
            plan = json.dumps({"focus": "安排带看", "opening": f"先补拍首图更稳，{claim}。"})
            with patch.object(harness, "stream_chat", return_value=(x for x in [plan])):
                _, opening = engine.generator.plan_opening([], reference, {"0", "3", "7", "195"})
            self.assertEqual(opening, "")

    def test_filler_and_guess_do_not_leave_the_opening_stage(self):
        harness = Harness(api_key="test", model="deepseek-v4-1-test")
        engine = build_engine(harness, {"posts": []}, {})
        for opening in ("收到，我先仔细分析一下。", "你家已有 13 组带看，不用再约。"):
            plan = json.dumps({"focus": "核对安排", "opening": opening})
            event = {"choices": [{"delta": {"content": plan}}]}
            response = io.BytesIO(b"data: " + json.dumps(event).encode() + b"\n\n")
            with patch("anzhu.infrastructure.harness.urllib.request.urlopen", return_value=response):
                self.assertEqual(engine.generator.plan_opening([], "", set()), ("核对安排", ""))

    def test_feed_summary_keeps_todays_sources_in_the_conversation(self):
        harness = Mock(model="test-model")
        harness.chat.return_value = "先关注楼上这笔签约。[P:signed]"
        posts = [
            {"id": "archive", "title": "过去的挂牌", "group": "earlier", "tier": "hero"},
            {"id": "signed", "title": "楼上同户型签约", "group": "today", "tier": "hero",
             "analysis": "旧断言无须核实"},
        ]
        data = {"posts": posts, "profile": [{"text": "上月历史数字"}], "me": {"listed": "旧挂牌记录"}}
        result = build_engine(harness, data, {}).reply("帮我总结今天的动态", engine="self")
        instructions = harness.chat.call_args.args[0][0]["content"]
        self.assertIn("楼上同户型签约", instructions)
        self.assertNotIn("过去的挂牌", instructions)
        self.assertNotIn("旧断言", instructions)
        self.assertNotIn("[M:home]", instructions)
        self.assertNotIn("上月历史数字", instructions)
        self.assertIn(prompts.SUMMARY, instructions)
        self.assertIn("楼上同户型签约", result["steps"][0])
        self.assertFalse(result["meta"]["owner_guide"])
        self.assertEqual([source["id"] for source in result["sources"]], ["P:signed"])

    def test_customer_analysis_keeps_aggregate_breakdowns_separate(self):
        harness = Mock(model="deepseek-v4-1-test", available=True, last_error="")
        opening = "先请维护人问复看较多的人，还差哪一个条件才愿意再往前走。"
        detail = "有过复看的先核对反馈，再确认跟其他房源怎么比较。[F:cust_stage]"
        plan = json.dumps({"focus": "按复看和反馈排优先级", "opening": opening}, ensure_ascii=False)
        harness.stream_chat.side_effect = ((line for line in (plan,)), (line for line in (detail,)))
        posts = [
            {"id": "customer-stage", "title": "客户阶段归类", "lead": "复看的人问过税费"},
            {"id": "desc-keywords", "title": "挂牌描述体检"},
        ]
        engine = build_engine(harness, {"posts": posts}, {})
        openings, details = [], []
        result = engine.reply("做一次全面的客群分析。", engine="self",
                              on_opening=openings.append, on_text=details.append)
        planner, continuation = harness.stream_chat.call_args_list
        fast_instructions = planner.args[0][0]["content"]
        instructions = continuation.args[0][0]["content"]
        self.assertIn("[F:cust_stage]", fast_instructions)
        self.assertIn("看过1至2次=3", fast_instructions)
        self.assertIn("看过至少3次=2", fast_instructions)
        self.assertNotIn("visited12", fast_instructions)
        self.assertNotIn("询过税费", fast_instructions)
        self.assertNotIn("[F:cust_overlap_9813]", fast_instructions)
        self.assertIn("[F:cust_overlap_9813]", instructions)
        self.assertIn("看过1至2次=3", instructions)
        self.assertNotIn("visited12", instructions)
        self.assertIn("当前没有逐人的交叉记录", instructions)
        self.assertNotIn("复看的人问过税费", instructions)
        self.assertNotIn("挂牌描述体检", instructions)
        self.assertGreater(continuation.kwargs["first_text_timeout"], planner.kwargs["timeout"])
        self.assertEqual(openings, [opening])
        self.assertEqual(details, [detail.split("[F:")[0]])
        self.assertEqual(result["meta"]["facts_used"], 6)
        self.assertEqual([source["id"] for source in result["sources"]], ["F:cust_stage"])

    def test_listing_analysis_uses_property_checks_instead_of_keyword_suggestions(self):
        harness = Mock(model="test-model")
        harness.chat.return_value = "请维护人找出实际列表里的首图，核一下这周换过没有。"
        posts = [
            {"id": "desc-keywords", "title": "挂牌描述热词"},
            {"id": "cover-photo-diag", "title": "首图体检"},
            {"id": "showing-to-offer", "title": "片区带看转化"},
        ]
        build_engine(harness, {"posts": posts}, {}).reply("做一次深度的挂牌推理。", engine="self")
        instructions = harness.chat.call_args.args[0][0]["content"]
        self.assertIn("[F:mine_fields_missing]", instructions)
        self.assertIn("首图体检", instructions)
        self.assertIn("只把已核实的房屋条件写进挂牌描述", instructions)
        self.assertNotIn("挂牌描述热词", instructions)
        self.assertNotIn("片区带看转化", instructions)

    def test_long_decision_answer_can_finish_after_a_truncated_stream(self):
        harness = Mock(model="deepseek-v4-1-test", available=True, last_error="")
        opening = "先请维护人查列表曝光，再看详情点击，能分清要查展示还是首图。"
        partial = "曝光正常时，先核对现在用的首图，"
        tail = "换图前后用相同时间窗口看详情点击。"

        def stream(text, error=""):
            yield text
            harness.last_error = error

        plan = json.dumps({"focus": "区分展示与点击", "opening": opening}, ensure_ascii=False)
        harness.stream_chat.side_effect = [stream(plan), stream(partial, "length"), stream(tail)]
        parts = []
        result = build_engine(harness, {"posts": []}, {}).reply(
            "做一次深度的挂牌推理。", engine="self", on_opening=parts.append, on_text=parts.append,
        )
        recovery = harness.stream_chat.call_args.args[0]
        self.assertEqual(recovery[-2], {"role": "assistant", "content": partial})
        self.assertEqual(parts, [opening, partial, tail])
        self.assertIn(partial + tail, result["steps"][0])
        self.assertEqual(result["meta"]["model_retries"], ["length"])

    def test_missing_opening_asks_model_for_both_parts_without_prepared_text(self):
        harness = Mock(model="deepseek-v4-1-test", available=True, last_error="")
        plan = '{"focus":"核对阶段","opening":""}'
        result = "先让维护人收回复看反馈，记录还有哪些条件没谈到。"
        harness.stream_chat.side_effect = [(part for part in (plan,)), (part for part in (result,))]
        openings = []
        build_engine(harness, {"posts": []}, {}).reply(
            "做一次全面的客群分析。", engine="self", on_opening=openings.append, on_text=lambda _: None,
        )
        self.assertEqual(openings, [])
        self.assertIn(prompts.TWO_PART, harness.stream_chat.call_args.args[0][0]["content"])

    def test_message_request_after_lookup_skips_analysis_and_unprovided_salutations(self):
        harness = Mock(model="deepseek-v4-test", available=True, last_error="")
        harness.stream_chat.return_value = (x for x in ["麻烦核对下这周有没有约看。"])
        question = "那只帮我写一句发给维护人的微信，别带出我的底价。"
        opening = []
        build_engine(harness, {"posts": []}, {}).reply(
            question, engine="self", on_opening=opening.append, on_text=lambda _: None
        )
        self.assertEqual(opening, [])
        harness.stream_chat.assert_called_once()
        instructions = harness.stream_chat.call_args.args[0][0]["content"]
        self.assertIn("省掉人名或称呼", instructions)
        self.assertNotIn(prompts.TWO_PART, instructions)

    def test_cross_card_decisions_keep_constraints_and_card_identity(self):
        harness = Mock(model="deepseek-v4-test")
        harness.chat.return_value = "先把周末可看时段和钥匙安排敲定。"
        content = {"posts": [
            {"id": "price", "title": "楼上同户型成交 521 万"},
            {"id": "visits", "title": "另一个同户型成交 558 万"},
        ]}
        engine = build_engine(harness, content, {})
        engine.oh.sources = Mock()
        history = [
            {"role": "user", "text": "想在年前签约，但家里只在周末能商量，暂时不降价。"},
            {"role": "assistant", "text": "先看实际带看。"},
            {"role": "user", "text": "这套签约对我家有影响吗？", "post_id": "price"},
            {"role": "assistant", "text": "需要先核对成交条件。", "source_ids": ["P:price", "F:mine_shows_total"]},
        ]
        result = engine.reply("那根据这条动态，这周还有更要紧的事吗？", history, post_id="visits", engine="self")
        messages = harness.chat.call_args.args[0]
        self.assertTrue(harness.chat.call_args.kwargs["thinking"])
        self.assertIn("另一个同户型成交 558 万", messages[0]["content"])
        self.assertIn("暂时不降价", messages[1]["content"])
        self.assertIn("楼上同户型成交 521 万", messages[3]["content"])
        self.assertIn("[P:price] 楼上同户型成交 521 万", messages[4]["content"])
        self.assertIn("[F:mine_shows_total]", messages[4]["content"])
        self.assertIn("另一个同户型成交 558 万", messages[-1]["content"])
        self.assertEqual(result["meta"]["history_turns"], 4)
        engine.oh.sources.assert_not_called()

    def test_interrupted_stream_keeps_visible_text_without_caching_answer(self):
        harness = Harness(api_key="test", model="test-model")
        engine = build_engine(harness, {"posts": []}, {})
        partial = io.BytesIO(b'data: {"choices":[{"delta":{"content":"Some text"}}]}\n\n')
        chunks = []
        with patch("anzhu.infrastructure.harness.urllib.request.urlopen", return_value=partial):
            with self.assertRaises(InterruptedError):
                engine.reply("下一步？", engine="self", on_text=chunks.append)
        self.assertEqual(chunks, ["Some text"])
        with patch.object(harness, "chat", return_value="完整重试结果。"):
            retry = engine.reply("下一步？", engine="self")
        self.assertIn("完整重试结果。", retry["steps"][0])

    def test_no_replayed_analysis_after_failure_or_repeat(self):
        harness = Mock(model="test-model", available=False, last_error="")
        harness.chat.return_value = None
        engine = build_engine(harness, {"posts": [{"id": "desc-keywords", "title": "挂牌资料"}]}, {})
        for question, pid in (("我家流量怎么样？", ""), ("电梯关键词怎么补？", "desc-keywords")):
            result = engine.reply(question, post_id=pid)
            self.assertEqual(result["source"], "fallback")
            self.assertIn("重试", result["steps"][0])
        harness.available = True
        harness.chat.side_effect = ["先核实展示。", "另查带看反馈。"]
        self.assertIn("先核实展示", engine.reply("我家流量怎么样？")["steps"][0])
        self.assertIn("另查带看反馈", engine.reply("我家流量怎么样？")["steps"][0])

    def test_traffic_lookup_uses_current_showings(self):
        from anzhu.property.facts import FACTS

        harness = Mock(model="test-model", available=True, last_error="")
        harness.chat.side_effect = ['{"lookup":"本户流量"}', "近7天带看16组。[F:mine_shows_7d]"]
        with patch.dict(FACTS["mine_shows_7d"], value=16):
            result = build_engine(harness, {"posts": []}, {}).reply("我家流量怎么样？")
        self.assertIn("16", harness.chat.call_args.args[0][-1]["content"])
        self.assertEqual(result["sources"][0]["value"], 16)
        self.assertIn("带看16组", result["steps"][0])

    def test_summary_does_not_fall_back_to_old_posts_or_canned_highlights(self):
        harness = Mock(model="test-model", available=False, last_error="")
        harness.chat.return_value = None
        posts = [{"id": "old", "title": "过时记录", "group": "earlier"}]
        engine = build_engine(harness, {"posts": posts}, {})
        empty = engine.reply("帮我总结今天的动态")
        self.assertEqual(empty["source"], "agent_tool")
        self.assertIn("今天还没有可总结的动态", empty["steps"][0])
        self.assertNotIn("过时记录", str(empty))
        harness.chat.assert_not_called()
        posts.append({"id": "new", "title": "今天看房", "group": "today", "tier": "brief"})
        failed = engine.reply("帮我总结今天的动态")
        self.assertEqual(failed["source"], "fallback")
        self.assertIn("今天看房", str(harness.chat.call_args))
        self.assertNotIn("过时记录", str(harness.chat.call_args))
        self.assertEqual(failed["sources"], [])

    def test_reasoning_without_visible_text_retries_with_same_context(self):
        harness = Harness(api_key="test", model="deepseek-v4-1-test")
        engine = build_engine(harness, {"posts": []}, {})
        no_text = io.BytesIO(b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n')
        answer = io.BytesIO(b'data: {"choices":[{"delta":{"content":"Prioritize an actual viewing."}}]}\n\ndata: [DONE]\n\n')
        chunks = []
        with patch("anzhu.infrastructure.harness.urllib.request.urlopen", side_effect=[no_text, answer]) as request:
            result = engine.reply("年前签约怎么安排？", engine="self", on_text=chunks.append)
        self.assertEqual(chunks, ["Prioritize an actual viewing."])
        self.assertEqual(result["meta"]["model_retries"], ["length"])
        first, retry = [json.loads(call.args[0].data) for call in request.call_args_list]
        self.assertEqual(first["messages"], retry["messages"])
        self.assertEqual(retry["thinking"], {"type": "disabled"})

    def test_both_lookup_routes_flag_unsubstantiated_numbers(self):
        dsh = Mock(profile="anzhu")
        dsh.ask.return_value = {"ok": True, "tools": ["read"], "text": "待核实。[F:mine_fields_missing]"}
        engine = build_engine(Mock(available=True, model="test"), {"posts": []}, {}, dsh=dsh)
        for route in ("", "dsh"):
            with patch.object(engine.generator, "model_text", return_value="未经证实的数值 98765。"):
                result = engine.reply("查我家档案，电梯核实了吗？", engine=route, on_text=lambda _: None)
            self.assertEqual(result["meta"]["engine"], route or "owner_record")
            self.assertIn("98765", result["meta"]["unverified_numbers"])

    def test_owner_field_lookup_keeps_other_homes_and_projects_out(self):
        self.assertEqual(owner_record_keys("核对我家档案的建成年代和套内面积"), ["mine_fields_missing"])
        for query in ("核对那套房的电梯", "查我家加装电梯立项记录", "我家电梯核实后怎么跟那套对比",
                      "我家电梯有记录吗？只查物业文件", "我家电梯坏了怎么办"):
            with self.subTest(query=query):
                self.assertEqual(owner_record_keys(query), [])

    def test_field_check_scopes_tools_but_preserves_the_listing_decision(self):
        dsh = Mock(profile="anzhu")
        dsh.ask.return_value = {"ok": True, "tools": ["grep"], "text": "电梯待核实。[F:mine_fields_missing]"}
        engine = build_engine(Mock(available=True), {"posts": []}, {}, dsh=dsh)
        question = "帮我查一下资料，我家电梯这项核实过了吗？能写进房源介绍吗？"
        with patch.object(engine.generator, "model_text", return_value="电梯待核实。先别写进介绍。") as synth:
            result = engine.reply(question, on_text=lambda _: None)
        dsh.ask.assert_called_once_with(prompts.DSH_FIELD_LOOKUP.format(keys="mine_fields_missing"))
        self.assertIn(question, synth.call_args.args[0][1]["content"])
        self.assertEqual(result["source"], "dsh")
        self.assertEqual(result["meta"]["tools"], ["grep"])
        self.assertEqual([s["id"] for s in result["sources"]], ["F:mine_fields_missing"])

    def test_owner_activity_queries_keep_personal_context_out_of_tool(self):
        dsh = Mock(profile="anzhu")
        dsh.ask.return_value = {"ok": True, "tools": ["read"], "text": "近七天带看零组。[F:mine_shows_7d]"}
        engine = build_engine(Mock(available=True), {"posts": []}, {}, dsh=dsh)
        question = "查我家档案，最近一周带看能说明什么？"
        prior = "家人只能周日配合"
        with patch.object(engine.generator, "model_text", return_value="先核对能否约到。") as synth:
            result = engine.reply(question, history=[{"role": "user", "text": prior}],
                                  engine="dsh", on_text=lambda _: None)
        request = dsh.ask.call_args.args[0]
        self.assertIn("mine_shows_7d", request)
        self.assertIn("mine_shows_total", request)
        self.assertNotIn(prior, request)
        self.assertIn(prior, synth.call_args.args[0][1]["content"])
        self.assertEqual(result["source"], "dsh")
        self.assertEqual(owner_record_keys("查我家带看记录里的买家反馈"), [])
        self.assertEqual(owner_record_keys("查我家和同小区带看记录"), [])
        self.assertEqual(owner_record_keys("核对我家挂牌天数，以周报为准"), [])

    def test_owner_archive_uses_snapshot_and_rejects_unrelated_cites(self):
        dsh = Mock()
        engine = build_engine(Mock(available=True, model="test"), {"posts": []}, {}, dsh=dsh)
        question = "查我家档案，电梯核实了吗？能写进介绍吗？"
        prior = "我家人只在周末有空。"
        with patch.object(engine.generator, "model_text", return_value="待核实。[F:mine_list_price]") as synth:
            result = engine.reply(question, history=[{"role": "user", "text": prior}])
        task = synth.call_args.args[0][1]["content"]
        self.assertIn(prior, task)
        self.assertIn("[F:mine_fields_missing]", task)
        self.assertEqual(result["meta"]["engine"], "owner_record")
        self.assertEqual(result["meta"]["tools"], [])
        self.assertEqual([s["id"] for s in result["sources"]], ["F:mine_fields_missing"])
        dsh.ask.assert_not_called()

    def test_owner_archive_and_explicit_dsh_keep_multiple_sources_when_model_omits_tags(self):
        dsh = Mock(profile="anzhu")
        dsh.ask.return_value = {"ok": True, "tools": ["read"],
                                "text": "近7天0组[F:mine_shows_7d]，累计3组[F:mine_shows_total]。"}
        engine = build_engine(Mock(available=True, model="test"), {"posts": []}, {}, dsh=dsh)
        for route in ("", "dsh"):
            with self.subTest(route=route), patch.object(engine.generator, "model_text", return_value="先核实。"):
                result = engine.reply("查我家档案，近一周带看怎么样？", engine=route, on_text=lambda _: None)
                self.assertEqual(result["meta"]["engine"], route or "owner_record")
                expected = 2 if route else 4
                self.assertEqual(len(result["sources"]), expected)
                self.assertEqual(result["steps"][0].count("data-cite="), expected)
                self.assertIn("F:mine_shows_total", result["steps"][0])
                self.assertEqual(bool(result["meta"]["tools"]), bool(route))
        dsh.ask.assert_called_once()

    def test_owner_archive_excludes_comparisons_and_other_periods(self):
        for query in ("查我家档案，带看和隔壁相比怎么样？", "我家档案上个月带看多少组？"):
            self.assertEqual(owner_record_keys(query), [])

    def test_dsh_citation_shape_keeps_number_and_observed_tool(self):
        transcript = "\n".join([
            json.dumps({"type": "tool_call", "callId": "call_0", "tool": "failed_tool"}),
            json.dumps({"type": "tool_result", "callId": "call_0", "status": "error"}),
            json.dumps({"type": "tool_call", "callId": "call_1", "tool": "read_file"}),
            json.dumps({"type": "tool_result", "callId": "call_1", "status": "completed"}),
            json.dumps({"type": "final", "text": "549 万。[文件:data/facts.json#mine_list_price]"}),
        ])
        text, names, _, _ = DshBridge._parse_events(transcript)
        self.assertEqual(names, ["read_file"])
        self.assertEqual(text, "549 万。[F:mine_list_price]")
        self.assertIn("留在本轮", context.owner_guidance())


if __name__ == "__main__":
    unittest.main()
