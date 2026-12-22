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


def _exact_mcnemar_p(win_only: int, lose_only: int) -> float:
    discordant = win_only + lose_only
    if discordant == 0:
        return 1.0
    tail = min(win_only, lose_only)
    prob = 2.0 * sum(math.comb(discordant, i) for i in range(tail + 1)) / (2 ** discordant)
    return min(1.0, prob)


def _paired_discordant(rows: list[dict], best: str, other: str) -> dict | None:
    buckets: dict[int, dict[str, bool]] = {}
    for row in rows:
        pid = row.get("pair_id")
        if pid is None and isinstance(row.get("unit"), str) and re.fullmatch(r"v\d+", row["unit"]):
            pid = int(row["unit"][1:]) // 2
        if pid is None or row.get("arm") not in LAYOUTS:
            return None
        buckets.setdefault(int(pid), {})[row["arm"]] = bool(row.get("decision"))
    complete = [pair for pair in buckets.values() if len(pair) == 2]
    if len(complete) < 48:
        return None
    win_only = sum(1 for pair in complete if pair[best] and not pair[other])
    lose_only = sum(1 for pair in complete if pair[other] and not pair[best])
    p_val = _exact_mcnemar_p(win_only, lose_only)
    return {
        "pairs": len(complete),
        "discordant": {best: win_only, other: lose_only},
        "mcnemar_p": round(p_val, 6),
    }


def msprt_sequential(groups: dict, tau: float = 0.12) -> dict:
    a, b = (groups[k] for k in LAYOUTS)
    na, nb = a["assigned"], b["assigned"]
    if min(na, nb) < 48:
        return {"guarded": False, "e_value": 1.0, "always_valid_p": 1.0}
    pa, pb = a["decision"] / na, b["decision"] / nb
    delta = pb - pa
    var = max(pa * (1.0 - pa) / na + pb * (1.0 - pb) / nb, 0.5 / ((na + nb) ** 2))
    tau_sq = tau * tau
    log_e = 0.5 * math.log(var / (var + tau_sq)) + (delta * delta * tau_sq) / (2.0 * var * (var + tau_sq))
    e_val = math.exp(min(log_e, 60.0))
    return {
        "guarded": True,
        "e_value": round(e_val, 4),
        "always_valid_p": round(min(1.0, 1.0 / max(e_val, 1e-12)), 6),
    }


def compare(groups, rows=None):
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
           "intervals": {k: interval(v) for k, v in groups.items()},
           "sequential": msprt_sequential(groups)}
    if not a["assigned"] or not b["assigned"]:
        return out
    out["delta"] = rate(b, "decision") - rate(a, "decision")
    if min(a["assigned"], b["assigned"]) < 48:
        return out
    if abs(a["assigned"]-b["assigned"]) > 3*math.sqrt(a["assigned"]+b["assigned"]):
        return dict(out, reason="分组比例异常")
    best, other = sorted(LAYOUTS, key=lambda k: rate(groups[k], "decision"), reverse=True)
    paired = _paired_discordant(rows, best, other) if rows else None
    if paired is not None:
        out["paired"] = paired
    unpaired_sep = interval(groups[best])[0] > interval(groups[other])[1]
    paired_sep = bool(
        paired
        and paired["discordant"][best] > paired["discordant"][other]
        and paired["mcnemar_p"] < 0.05
    )
    if not unpaired_sep and not paired_sep:
        return dict(out, reason="区间重叠，保留原策略")
    if (rate(groups[best], "confused") > rate(groups[other], "confused")
            or rate(groups[best], "adopt") < rate(groups[other], "adopt")):
        return dict(out, reason="误解增加或采纳下降")
    reason = "决策变化区间分离，采纳和理解未退步" if unpaired_sep else "同画像配对检验显著分离，采纳和理解未退步"
    return dict(out, winner=best, reason=reason)


def content_id(title, lead, analysis, questions):
    fields = [title, lead, analysis, *questions]
    text = [unescape(re.sub(r"</?b>", "", field)).strip() for field in fields]
    return hashlib.sha256(json.dumps(text, ensure_ascii=False).encode()).hexdigest()[:24]


def _ppi_plusplus(sim_groups: dict, obs_groups: dict) -> dict:
    # Power-tuned PPI++ surrogate calibration: shrinks weight toward 0 under differential arm drift.
    sim_rates = {k: sim_groups[k]["decision"] / sim_groups[k]["assigned"] for k in LAYOUTS}
    obs_rates = {k: obs_groups[k]["decision"] / obs_groups[k]["assigned"] for k in LAYOUTS}
    sim_ate = sim_rates["advice"] - sim_rates["progress"]
    obs_ate = obs_rates["advice"] - obs_rates["progress"]
    obs_var = sum(
        max(obs_rates[k] * (1.0 - obs_rates[k]), 1e-4) / obs_groups[k]["assigned"]
        for k in LAYOUTS
    )
    sim_var = sum(
        max(sim_rates[k] * (1.0 - sim_rates[k]), 1e-4) / sim_groups[k]["assigned"]
        for k in LAYOUTS
    )
    drift = abs((obs_rates["advice"] - sim_rates["advice"]) - (obs_rates["progress"] - sim_rates["progress"]))
    raw_weight = obs_var / (obs_var + sim_var + drift * drift)
    lam = round(min(1.0, max(0.0, raw_weight * (1.0 if sim_ate * obs_ate > 0 else 0.0))), 4)
    calibrated_ate = (1.0 - lam) * obs_ate + lam * sim_ate
    se = math.sqrt((1.0 - lam) ** 2 * obs_var + (lam ** 2) * (sim_var + drift * drift))
    return {
        "lambda": lam,
        "ate": round(calibrated_ate, 6),
        "ci95": [round(calibrated_ate - 1.96 * se, 6), round(calibrated_ate + 1.96 * se, 6)],
    }


def calibration(panel, observed):
    if (panel.get("mode") != "simulated" or observed.get("mode") != "browser"
            or not panel.get("content_id") or panel.get("content_id") != observed.get("content_id")):
        raise ValueError("需要同一版本卡片的独立模拟与浏览器汇总")
    a, b = panel["groups"], observed["groups"]
    if min(b[k]["assigned"] for k in LAYOUTS) < 48 or min(b[k]["respondents"] for k in LAYOUTS) < 10:
        return {"status": "反馈不足", "auto_publish": False}
    actual, expected = compare(b), compare(a, panel.get("units"))
    gaps = {k: b[k]["decision"]/b[k]["assigned"] - a[k]["decision"]/a[k]["assigned"] for k in LAYOUTS}
    return {"status": "仅供复盘", "decision_rate_gap": gaps, "browser": actual, "simulated": expected,
            "ppi_plusplus": _ppi_plusplus(a, b),
            "auto_publish": False, "note": "自报人数受反馈意愿影响，分组单位和决策口径不同，不能据此推算成交。"}
