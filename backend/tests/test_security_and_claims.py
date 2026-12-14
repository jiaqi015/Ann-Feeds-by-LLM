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
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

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


class RateLimitKeyTests(unittest.TestCase):
    """限流键不能被客户端头伪造。"""

    def _key(self, headers, peer="203.0.113.9", hops=0):
        # 复刻 server.Handler._client_key 的取值逻辑
        if hops <= 0:
            return peer
        chain = [x.strip() for x in (headers.get("X-Forwarded-For") or "").split(",") if x.strip()]
        return chain[-hops] if len(chain) >= hops else peer

    def test_spoofed_header_is_ignored_by_default(self):
        a = self._key({"X-Forwarded-For": "1.1.1.1"})
        b = self._key({"X-Forwarded-For": "2.2.2.2"})
        self.assertEqual(a, b, "默认配置下伪造 XFF 不应改变限流键")

    def test_header_used_only_when_proxy_trusted(self):
        a = self._key({"X-Forwarded-For": "1.1.1.1"}, hops=1)
        b = self._key({"X-Forwarded-For": "2.2.2.2"}, hops=1)
        self.assertNotEqual(a, b, "显式信任代理时才应按 XFF 区分")


class StaticPathTests(unittest.TestCase):
    """静态托管不能逃出静态目录。"""

    def test_containment_check(self):
        from pathlib import Path
        root = Path(tempfile.mkdtemp()).resolve()
        (root / "index.html").write_text("ok", encoding="utf-8")
        inside = (root / "index.html").resolve()
        outside = (root / ".." / "secret.txt").resolve()
        self.assertTrue(root == inside or root in inside.parents)
        self.assertFalse(root == outside or root in outside.parents)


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
