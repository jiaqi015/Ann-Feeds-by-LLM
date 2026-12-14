"""OpenHouse 公开业务上下文：已批准指标的只读拉取 + 引用。

数据源：http://111.228.14.141/skill-data/（portal_public bundle，公开只读）
只取批准公开的指标与周报，保留 authority / as_of / edition  provenance。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from typing import Any

BASE = os.environ.get("ANZU_OPENHOUSE_URL", "http://111.228.14.141/skill-data/")
TTL = 900

KEYWORDS = ("开放日", "openhouse", "决策倍数", "曝光倍数", "带看倍数", "意向挽回率", "各城市活动")


class OpenHouseContext:
    def __init__(self, base: str = ""):
        self.base = (base or BASE).rstrip("/") + "/"
        self._data: dict[str, Any] = {}
        self._ts = 0.0
        self._lock = threading.Lock()
        self.last_error = ""

    # ---------- 拉取 ----------
    def _get(self, name: str, timeout: int = 6) -> Any:
        try:
            with urllib.request.urlopen(self.base + name, timeout=timeout) as r:
                raw = r.read().decode("utf-8")
            return json.loads(raw) if name.endswith(".json") else [json.loads(x) for x in raw.splitlines() if x.strip()]
        except Exception as exc:  # 网络/解析失败都不能影响主链路
            self.last_error = f"{type(exc).__name__}: {exc}"[:160]
            return None

    def load(self) -> dict[str, Any]:
        with self._lock:
            if self._data and time.time() - self._ts < TTL:
                return self._data
            identity = self._get("identity.json") or {}
            metrics = self._get("metrics.json") or {}
            weekly = self._get("weekly.json") or {}
            data = {"identity": identity, "metrics": metrics, "weekly": weekly}
            if identity or metrics or weekly:
                self._data = data
                self._ts = time.time()
            return self._data

    # ---------- 取数 ----------
    def _hero(self) -> dict[str, Any] | None:
        b = (self._data.get("metrics") or {}).get("hero_bindings") or {}
        m = (b.get("decision_multiple") or {}).get("metric") or {}
        return m or None

    def _multiplier(self, key: str) -> dict[str, Any] | None:
        for r in (self._data.get("metrics") or {}).get("results") or []:
            if r.get("metric_key") == key and r.get("value") is not None:
                return r
        return None

    def sources(self) -> dict[str, dict[str, Any]]:
        self.load()
        ident = self._data.get("identity") or {}
        out: dict[str, dict[str, Any]] = {}
        hero = self._hero()
        if hero:
            out["O:decision_multiple"] = {
                "id": "O:decision_multiple", "type": "openhouse",
                "key": "decision_multiple", "label": "开放日决策倍数",
                "source": "OpenHouse 批准公开版本", "as_of": hero.get("as_of"),
                "confidence": "high" if hero.get("may_support_numeric_claim") else "medium",
                "value": hero.get("value"), "denominator": hero.get("denominator"),
                "authority": hero.get("authority"), "edition": (ident.get("edition_id") or "")[:40],
            }
        weekly_doc = self._data.get("weekly") or {}
        weekly = weekly_doc.get("weekly") or {}
        wk = weekly.get("activity_source") or {}
        if wk:
            out["O:weekly"] = {
                "id": "O:weekly", "type": "openhouse", "key": "weekly",
                "label": "开放日本周活动", "source": "OpenHouse 周报（批准公开）",
                "as_of": wk.get("source_as_of") or weekly.get("reference_date") or weekly_doc.get("as_of"),
                "observed_at": int(self._ts),
                "confidence": "medium",
                "value": {"city_counts": wk.get("city_counts"), "cumulative": wk.get("cumulative_through_period_end")},
                "authority": weekly_doc.get("authority"),
            }
        for key, cid in (("source.exposure.multiplier", "O:exposure_multiplier"),
                         ("source.viewing.multiplier", "O:viewing_multiplier"),
                         ("customer.intent_recovery_rate", "O:intent_recovery")):
            r = self._multiplier(key)
            if r:
                out[cid] = {"id": cid, "type": "openhouse", "key": key, "label": key,
                            "source": "OpenHouse 批准公开版本", "as_of": r.get("as_of"),
                            "confidence": "high", "value": r.get("value"),
                            "authority": r.get("authority")}
        return out

    # ---------- 上下文 ----------
    @staticmethod
    def relevant(question: str) -> bool:
        q = (question or "").lower()
        return any(k in q for k in KEYWORDS)

    def digest(self) -> str:
        src = self.sources()
        if not src:
            return ""
        lines = ["【OpenHouse 业务上下文（批准公开，可引用 [O:id]）】"]
        if "O:decision_multiple" in src:
            s = src["O:decision_multiple"]
            lines.append(f"[O:decision_multiple] 开放日项目「决策倍数」={s['value']}（分母 {s.get('denominator')} 场已结束活动，"
                         f"authority={s.get('authority')}，as_of={(s.get('as_of') or '')[:10]}）")
        if "O:weekly" in src:
            s = src["O:weekly"]
            cc = (s.get("value") or {}).get("city_counts") or {}
            lines.append("[O:weekly] 本周开放日活动：" + "、".join(f"{k} {v}" for k, v in cc.items())
                         + f"；累计 {(s.get('value') or {}).get('cumulative')}（approved_period_view，"
                         + f"as_of={(s.get('as_of') or '')[:10]}）")
        for cid, name in (("O:exposure_multiplier", "曝光倍数"), ("O:viewing_multiplier", "带看倍数"),
                          ("O:intent_recovery", "意向挽回率")):
            if cid in src:
                lines.append(f"[{cid}] {name}={src[cid]['value']}（current_approved_fact，as_of={(src[cid].get('as_of') or '')[:10]}）")
        return "\n".join(lines)

    def status(self) -> dict[str, Any]:
        self.load()
        ident = self._data.get("identity") or {}
        return {"available": bool(self._data), "base": self.base, "as_of": ident.get("as_of"),
                "edition": ident.get("edition_id"), "cached_at": int(self._ts) if self._ts else 0,
                "error": self.last_error}
