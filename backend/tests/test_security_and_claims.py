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
from unittest.mock import patch
from collections import defaultdict, deque
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from anzhu.api import server
from anzhu.chat import context as ctxmod  # noqa: E402
from anzhu.domain.schema import validate_post  # noqa: E402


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
                           TRUSTED_PROXY_HOPS=0, RATE_LIMIT=1, WRITE_TOKEN="", PUBLIC_ORIGIN="",
                           _hits=defaultdict(deque)),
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

    def request(self, method, path, origins=(), **headers):
        conn = HTTPConnection(*self.address, timeout=3)
        try:
            body = json.dumps({"title": "test", "text": "test"}).encode()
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

    def test_static_files_stay_inside_root(self):
        self.assertEqual(self.request("GET", "/index.html"), 200)
        self.assertEqual(self.request("GET", "/../outside.txt"), 403)


class MixOrderTests(unittest.TestCase):
    def test_rank_spreads_equal_score_channels_without_losing_posts(self):
        from copy import deepcopy
        from pathlib import Path
        import json

        from anzhu.feed.context import resolve_events
        from anzhu.feed.ranking import rank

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
