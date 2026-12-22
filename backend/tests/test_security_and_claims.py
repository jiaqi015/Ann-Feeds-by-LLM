"""回归测试：覆盖 2026-12-11 CR 中修复的安全与口径问题。

每个用例对应一条曾经的缺陷，目的是「再犯就红」：
  - 静态文件路径穿越
  - 限流键可被 X-Forwarded-For 伪造
  - 写接口跨站提交
  - 数字白名单把卡片示例数字当可信
  - schema 闸门放过没有事实引用的卡
  - 混排把好消息压到后面
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import json
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import Mock, patch
from concurrent.futures import ThreadPoolExecutor
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from anzhu.api import server
from anzhu.chat import context as ctxmod  # noqa: E402
from anzhu.shared.schema import validate_post  # noqa: E402


class SchemaGateTests(unittest.TestCase):
    """schema 必须能区分「走过检查」和「没走过检查」。"""

    def _post(self, **meta):
        return {
            "id": "t1", "group": "today", "time": "09:00", "kind": "测试", "tier": "brief",
            "title": "标题", "lead": "结论", "why": "原因",
            "actions": [{"label": "看", "qid": "post:t1:detail"}],
            "chat": {"name": "n", "lead": "l", "points": ["a"], "next": "b"},
            "meta": {"facts": [], "check": "pass", **meta},
        }

    def test_pass_without_facts_is_rejected(self):
        self.assertIn("missing:facts", validate_post(self._post()))

    def test_legacy_and_editorial_are_accepted_but_labeled(self):
        self.assertEqual(validate_post(self._post(check="legacy")), [])
        self.assertEqual(validate_post(self._post(check="editorial")), [])

    def test_unknown_check_state_is_rejected(self):
        self.assertIn("check:not_pass", validate_post(self._post(check="whatever")))


class NumberSourceTests(unittest.TestCase):
    """卡片正文的数字不能被当成可信数字。"""

    def test_card_numbers_are_not_trusted(self):
        post = {
            "id": "p1", "kind": "竞品", "title": "同户型 558 万成交",
            "lead": "挂牌 572 万，议价 2.4%", "analysis": "", "q": [], "chat": {},
        }
        ctx = ctxmod.build(
            question="卖了多少钱",
            intent={"intent": "competitor", "label": "l", "shape": "", "followups": []},
            facts=["mine_list_price"], posts=[post], current=post, history=[],
            owner=None, guidance=False,
        )
        trusted = ctx["fact_numbers"] | ctx["owner_numbers"]
        for fake in ("558", "572", "2.4"):
            self.assertIn(fake, ctx["card_numbers"], f"{fake} 应被识别为卡片文案数字")
            self.assertNotIn(fake, trusted, f"{fake} 不应进入可信集合")

    def test_small_numbers_unit_swaps_and_list_markers(self):
        from anzhu.chat.claims import number_checks

        ctx = {
            "fact_numbers": {"2026", "12", "23", "19", "00"},
            "owner_numbers": {"549"},
            "card_numbers": set(),
            "fact_quantities": {"2026年", "12月", "23日", "19时", "0分"},
            "owner_quantities": {"549万", "5490000元"},
        }
        clean = number_checks(ctx, {"answer": "1. 23日19点先核对到场情况；2. 守住549万底线。"})
        self.assertEqual(clean["unverified_numbers"], [])
        self.assertEqual(clean["unverified_quantities"], [])
        self.assertEqual(clean["number_source"], "facts")

        small_hallucination = number_checks(ctx, {"answer": "1. 近一周来了3组买家，建议直降5万。"})
        self.assertEqual(small_hallucination["unverified_numbers"], ["3", "5"])
        self.assertEqual(small_hallucination["number_source"], "mixed")

        unit_swap = number_checks(ctx, {"answer": "已有19组买家出价，建议让步23万。"})
        self.assertEqual(unit_swap["unverified_numbers"], [])
        self.assertEqual(unit_swap["unverified_quantities"], ["19组", "23万"])
        self.assertEqual(unit_swap["number_source"], "mixed")

    def test_feed_validation_unit_dimension_and_modality_guard(self):
        from anzhu.feed.validation import check_claim

        facts = {
            "slot": {"label": "预约时段", "display": "2026-12-23 19:00，系统确认但买家尚未确认", "value": "2026-12-23 19:00", "unit": ""},
            "width": {"label": "过道净宽", "display": "120 厘米", "value": 120, "unit": "厘米"},
        }
        self.assertIsNone(check_claim({"text": "23日19点时段系统确认不等于买家已确认到场。", "facts": ["slot"]}, facts, (1, 80)))
        self.assertIn("待确认", check_claim({"text": "23日19点买家已确认到场。", "facts": ["slot"]}, facts, (1, 80)) or "")
        self.assertIn("单位与证据不符", check_claim({"text": "23万的议价空间仍待观察。", "facts": ["slot"]}, facts, (1, 80)) or "")
        self.assertIsNone(check_claim({"text": "过道实测约1.2米（120厘米）。", "facts": ["width"]}, facts, (1, 80)))


class HttpGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "static").mkdir()
        (root / "static/index.html").write_text("<html>home</html>")
        (root / "outside.txt").write_text("private")
        self.state = root / "state.json"
        for overrides in (
            patch.multiple(server, STATIC_DIR=str(root / "static"), STATE={}, STATE_DAMAGED=False, CONTENT={}, ENGINE=None,
                           TRUSTED_PROXY_HOPS=0, RATE_LIMIT=1, WRITE_TOKEN="", PUBLIC_ORIGIN=""),
            patch.dict(server._hits, clear=True),
            patch.object(server.repo, "DATA_DIR", str(root)),
        ):
            overrides.start()
            self.addCleanup(overrides.stop)
        http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.address = http.server_address
        self.origin = "http://%s:%d" % self.address
        worker = threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(http.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(http.shutdown)

    def request(self, method, path, origins=(), payload=None, **headers):
        conn = HTTPConnection(*self.address, timeout=3)
        try:
            body = json.dumps(payload if payload is not None else {"title": "test", "text": "test"}).encode()
            conn.putrequest(method, path, skip_host="Host" in headers)
            for origin in origins:
                conn.putheader("Origin", origin)
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            response = conn.getresponse()
            response.read()
            return response.status
        finally:
            conn.close()

    def test_disconnect_closes_provider_during_reasoning(self):
        from unittest.mock import MagicMock

        waiting = threading.Event()
        resume = threading.Event()
        closed = threading.Event()
        consumed = []

        def chunks():
            waiting.set()
            if not resume.wait(3):
                return
            for index in range(8):
                consumed.append(index)
                yield b'data: {"choices":[{"delta":{"reasoning_content":"thinking"}}]}'

        provider = MagicMock()
        provider.__enter__.return_value = chunks()
        provider.__exit__.side_effect = lambda *args: closed.set()
        harness = server.Harness(api_key="test")
        server.ENGINE = Mock()
        server.ENGINE.reply.side_effect = lambda *a, **kw: list(harness.stream_chat([], thinking=True))
        with patch("anzhu.infrastructure.harness.urllib.request.urlopen", return_value=provider) as request:
            conn = HTTPConnection(*self.address, timeout=3)
            try:
                conn.request("POST", "/api/conversation/stream", '{"text":"test"}', {"Origin": self.origin})
                response = conn.getresponse()
                self.assertEqual(json.loads(response.readline())["type"], "start")
                self.assertTrue(waiting.wait(2))
                response.close()
            finally:
                conn.close()
                resume.set()
            self.assertTrue(closed.wait(2))
            request.assert_called_once()
            self.assertLess(len(consumed), 8)

    def test_followup_feedback_respects_dnt_and_never_stores_chat_text(self):
        server.CONTENT = {
            "production": {"feed_agent": {"source_mode": "simulated", "owner_id": "owner", "home_id": "home"}},
            "posts": [{"id": "one", "channel": "买家带看", "meta": {"source_mode": "simulated"}}],
        }
        server.RATE_LIMIT = 5
        server.ENGINE = Mock()
        server.ENGINE.reply.return_value = {"steps": ["private-answer"], "meta": {"evidence_followup": True}}
        body = {"post_id": "one", "text": "private-question"}
        for path in ("/api/conversation", "/api/conversation/stream"):
            self.assertEqual(self.request("POST", path, [self.origin], body, DNT="1"), 200)
            self.assertFalse(self.state.exists())
        self.assertEqual(self.request("POST", "/api/conversation/stream", [self.origin], body), 200)
        saved = self.state.read_text()
        profile, = json.loads(saved)["editorial_memory"].values()
        self.assertEqual([(e["card"], e["action"]) for e in profile["events"]], [("one", "followup")])
        self.assertNotIn("private-", saved)

    def test_retired_turn_endpoints_do_not_start_a_second_model_path(self):
        server.ENGINE = Mock()
        for path in ("/api/turn", "/api/turn/t123/answer"):
            self.assertEqual(self.request("POST", path, [self.origin]), 404)
        self.assertFalse(server.ENGINE.mock_calls)

    def test_retired_model_get_routes_cannot_start_generation(self):
        server.CONTENT = {"posts": [{"id": "one"}]}
        server.ENGINE = Mock()
        for path in ("/api/summary", "/api/posts/one/conversation?intent=detail"):
            for origins in ([], ["https://other.example"], [self.origin]):
                self.assertEqual(self.request("GET", path, origins), 404)
        self.assertEqual(self.request("GET", "/api/posts/one"), 200)
        self.assertFalse(server.ENGINE.mock_calls)

    def test_task_validation_and_capacity_are_atomic(self):
        def create(**extra):
            return self.request("POST", "/api/tasks", [self.origin], {"title": "test", "id": "one", **extra})

        for due in ("not-a-date", "2026-02-29", "2024-02-29T00:00", "20261215", [], None):
            self.assertEqual(create(due=due), 400)
        good = {"act": "go:feed", "label": "看动态"}
        for items in ("go:feed", [1], [good] * 7, [dict(good, act="pause:other")],
                      [dict(good, act="javascript:alert(1)")], [dict(good, label=" ")],
                      [dict(good, act=[])], [dict(good, extra="x")]):
            self.assertEqual(create(actions=items), 400)
        self.assertFalse(self.state.exists())
        with patch.object(server.tasks, "MAX_TASKS", 1):
            self.assertEqual(create(due="2028-02-29", actions=[good]), 200)
            saved = self.state.read_bytes()
            self.assertEqual(create(id="two"), 409)
            self.assertEqual(create(), 200)
            self.assertEqual(self.state.read_bytes(), saved)
            task = json.loads(saved)["tasks"][0]
            self.assertEqual(task["due"], "2028-02-29")
            self.assertEqual(task["actions"][0], good)

    def test_patch_only_changes_status_for_an_existing_task(self):
        seed = {"id": "seed", "status": "进行中", "latest": "已核实"}
        server.CONTENT = {"tasks": [seed.copy()]}

        def change(body, ident="seed"):
            return self.request("PATCH", "/api/tasks/" + ident, [self.origin], body)

        self.assertEqual(change({"status": "已暂停"}, "missing"), 404)
        self.assertFalse(self.state.exists())
        for body in ({}, {"status": []}, {"status": "invalid"}, {"latest": "overwrite"},
                     {"status": "已暂停", "statusCls": "done"}):
            self.assertEqual(change(body), 400)
        self.assertFalse(self.state.exists())
        self.assertEqual(change({"status": "进行中"}), 200)
        self.assertFalse(self.state.exists())
        self.assertEqual(change({"status": "已暂停"}), 200)
        self.assertEqual(json.loads(self.state.read_bytes())["tasks"], [dict(seed, status="已暂停")])
        self.assertEqual(server.CONTENT["tasks"], [seed])

    def test_rejected_writes_leave_state_untouched(self):
        for origins in ([], [""], ["null"], ["https://other.example"], [self.origin, self.origin],
                        [self.origin.replace("http:", "https:")]):
            for method, path in (("POST", "/api/tasks"), ("POST", "/api/prefs"),
                                 ("PATCH", "/api/profile/0"), ("PATCH", "/api/tasks/test")):
                self.assertEqual(self.request(method, path, origins), 403)
        self.assertFalse(self.state.exists())
        self.assertEqual(server.STATE, {})
        self.assertEqual(self.request("POST", "/api/tasks", [self.origin]), 200)
        self.assertEqual(len(json.loads(self.state.read_bytes())["tasks"]), 1)

    def test_corrupt_state_is_never_replaced_with_an_empty_profile(self):
        for raw in (b"{", b"[]", b'{"tasks": "invalid"}', b"\xff"):
            self.state.write_bytes(raw)
            server.STATE, server.STATE_DAMAGED = server.load_site_state()
            self.assertEqual(self.request("GET", "/"), 200)
            self.assertEqual(self.request("GET", "/api/health"), 503)
            self.assertEqual(self.request("POST", "/api/tasks", [self.origin]), 503)
            self.assertEqual(self.state.read_bytes(), raw)

    def test_proxy_origin_and_token(self):
        server.PUBLIC_ORIGIN = "https://app.example"
        server.WRITE_TOKEN = "unit-test"
        headers = {"Host": "app.example", "X-Anzu-Token": "unit-test"}
        self.assertEqual(self.request("POST", "/api/tasks", ["null"], **headers), 403)
        self.assertEqual(self.request("POST", "/api/tasks", ["http://app.example"], **headers), 403)
        self.assertEqual(self.request("POST", "/api/tasks", [server.PUBLIC_ORIGIN], Host="app.example"), 401)
        self.assertEqual(self.request("POST", "/api/tasks", **headers), 200)
        self.assertEqual(self.request("POST", "/api/tasks", [server.PUBLIC_ORIGIN], **headers), 200)

    def test_limiter_uses_configured_peer(self):
        for hops, status in ((0, 429), (1, 200)):
            server.TRUSTED_PROXY_HOPS = hops
            server._hits.clear()
            for addr, expected in (("192.0.2.1", 200), ("192.0.2.2", status)):
                self.assertEqual(self.request("POST", "/api/conversation", [self.origin],
                                              **{"X-Forwarded-For": addr}), expected)

    def test_limiter_expires_idle_clients_without_resetting_active_ones(self):
        server.TRUSTED_PROXY_HOPS = 1
        server.RATE_LIMIT = 2

        def ask(addr):
            return self.request("POST", "/api/conversation", [self.origin], **{"X-Forwarded-For": addr})

        with patch.object(server, "time", wraps=server.time) as clock:
            clock.monotonic.return_value = 100
            self.assertEqual(ask("192.0.2.1"), 200)
            self.assertEqual(ask("192.0.2.2"), 200)
            clock.monotonic.return_value = 130
            self.assertEqual(ask("192.0.2.1"), 200)
            self.assertEqual(ask("192.0.2.1"), 429)
            clock.monotonic.return_value = 160
            self.assertEqual(ask("192.0.2.3"), 200)
            self.assertNotIn("192.0.2.2", server._hits)
            self.assertEqual(ask("192.0.2.1"), 200)
            self.assertEqual(ask("192.0.2.1"), 429)

    def test_limiter_admits_only_the_configured_concurrent_quota(self):
        server.RATE_LIMIT = 3
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(lambda _: self.request("POST", "/api/conversation", [self.origin]), range(18)))
        self.assertCountEqual(statuses, [200] * 3 + [429] * 15)

    def test_static_files_stay_inside_root(self):
        self.assertEqual(self.request("GET", "/index.html"), 200)
        self.assertEqual(self.request("GET", "/../outside.txt"), 403)


class MixOrderTests(unittest.TestCase):
    def test_rank_spreads_equal_score_channels_without_losing_posts(self):
        from copy import deepcopy
        from pathlib import Path
        import json

        from anzhu.feed.context import resolve_events
        from anzhu.recommendation.ranking import rank

        path = Path(__file__).resolve().parents[1] / "examples/feed_agent/qiyun.json"
        batch = resolve_events(json.loads(path.read_bytes()))
        source = next(c for c in batch.contexts if c.event["id"] == "daylight-cover")
        contexts, posts = [], {}
        for key, channel in (("a", "相似房动态"), ("b", "相似房动态"), ("c", "买家带看")):
            ctx = deepcopy(source)
            ctx.event["id"] = key
            contexts.append(ctx)
            posts[key] = {"id": key, "channel": channel}
        rows = rank(contexts, posts, batch.owners[0])
        self.assertEqual([row["post_id"] for row in rows], ["a", "c", "b"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
