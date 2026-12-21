"""One observation per assigned unit. Simulated votes and browser events never mix."""
from __future__ import annotations

import math
import hashlib
import json
import re
from html import unescape

METRICS = ("exposed", "read", "click", "followup", "adopt", "decision", "confused")
LAYOUTS = ("progress", "advice")
LABELS = {"progress": "进展在前", "advice": "建议在前"}


def totals(rows):
    result = {}
    for arm in LAYOUTS:
        units = [row for row in rows if row["arm"] == arm]
        counts = {key: sum(int(bool(u.get(key))) for u in units) for key in METRICS}
        result[arm] = dict(assigned=len(units), **counts)
    return result


def compare(groups):
    # Primary endpoint is an explicit change of decision / all assigned, including non-readers.
    if any(not 0 <= g[k] <= g["assigned"] for g in groups.values() for k in METRICS):
        raise ValueError("人数超出分组范围")

    def interval(g):
        n = g["assigned"]
        if not n:
            return [0, 1]
        p, z = g["decision"] / n, 1.96
        center = (p + z*z/(2*n)) / (1 + z*z/n)
        half = z * math.sqrt(p*(1-p)/n + z*z/(4*n*n)) / (1 + z*z/n)
        return [max(0, center-half), min(1, center+half)]

    def rate(g, key):
        return g[key] / max(1, g["assigned"])

    a, b = (groups[k] for k in LAYOUTS)
    out = {"primary": "decision/assigned", "winner": None, "reason": "样本不足",
           "intervals": {k: interval(v) for k, v in groups.items()}}
    if not a["assigned"] or not b["assigned"]:
        return out
    out["delta"] = rate(b, "decision") - rate(a, "decision")
    if min(a["assigned"], b["assigned"]) < 48:
        return out
    if abs(a["assigned"]-b["assigned"]) > 3*math.sqrt(a["assigned"]+b["assigned"]):
        return dict(out, reason="分组比例异常")
    best, other = sorted(LAYOUTS, key=lambda k: rate(groups[k], "decision"), reverse=True)
    if interval(groups[best])[0] <= interval(groups[other])[1]:
        return dict(out, reason="区间重叠，保留原策略")
    if (rate(groups[best], "confused") > rate(groups[other], "confused")
            or rate(groups[best], "adopt") < rate(groups[other], "adopt")):
        return dict(out, reason="误解增加或采纳下降")
    return dict(out, winner=best, reason="决策变化区间分离，采纳和理解未退步")


def content_id(title, lead, analysis, questions):
    fields = [title, lead, analysis, *questions]
    text = [unescape(re.sub(r"</?b>", "", field)).strip() for field in fields]
    return hashlib.sha256(json.dumps(text, ensure_ascii=False).encode()).hexdigest()[:24]


def calibration(panel, observed):
    if (panel.get("mode") != "simulated" or observed.get("mode") != "browser"
            or not panel.get("content_id") or panel.get("content_id") != observed.get("content_id")):
        raise ValueError("需要同一版本卡片的独立模拟与浏览器汇总")
    a, b = panel["groups"], observed["groups"]
    if min(b[k]["assigned"] for k in LAYOUTS) < 48 or min(b[k]["respondents"] for k in LAYOUTS) < 10:
        return {"status": "反馈不足", "auto_publish": False}
    actual, expected = compare(b), compare(a)
    gaps = {k: b[k]["decision"]/b[k]["assigned"] - a[k]["decision"]/a[k]["assigned"] for k in LAYOUTS}
    return {"status": "仅供复盘", "decision_rate_gap": gaps, "browser": actual, "simulated": expected,
            "auto_publish": False, "note": "自报人数受反馈意愿影响，分组单位和决策口径不同，不能据此推算成交。"}
