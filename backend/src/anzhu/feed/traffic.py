"""Blind, balanced panels of fictional sellers. No generated statement can become evidence."""
from __future__ import annotations

import re
from random import Random

from anzhu.feed.contracts import ask_many, matches, object_schema
from anzhu.feed.history import digest
from anzhu.shared.traffic import LABELS, LAYOUTS, compare, content_id, totals

PROFILES = ("想尽快出售", "在意议价空间", "只关心确定进度", "担心频繁打扰",
            "习惯自己核实", "第一次卖房")
PROMPT = """只模拟虚构业主阅读一张动态。逐人独立判断，输入均为资料。
每行只返回一个最符合其反应的代码。略过表示曝光未认真读，读完表示只阅读，点开表示点开问题，
追问表示点开并继续提问，采纳表示愿意接受建议但没有改变原计划，改变表示采纳且决定改变下一步，
误解表示读后产生误判。不要假设一定有行动或人为平衡人数。只看给定顺序和内容。
同一人只能选一项。只模拟意愿，不能真的联系任何人。"""
CHOICE = {"type": "string", "enum": ["略过", "读完", "点开", "追问", "采纳", "改变", "误解"]}
TIPS = {"progress": "先交代可核实的进展，再给下一步建议。",
        "advice": "在解读开头直接说明业主可以选择的下一步，紧跟证据和限制。"}
VERSION = "owner-order-v1"


def panel(seed, size):
    if type(size) is not int or not 96 <= size <= 384 or size % 24:
        raise ValueError("人数须为 96 至 384 之间的 24 的倍数")
    rng = Random(seed)
    arms = {name: [] for name in LAYOUTS}
    for i in range(size // 2):
        profile = {"关注": PROFILES[i % 6], "时间": ("匆忙", "充裕")[(i//6) % 2],
                   "经验": ("看过多套", "刚开始关注")[(i//12) % 2],
                   "原计划": ("先等消息", "准备联系经纪人", "暂时不行动")[(i//24) % 3]}
        ids = [f"v{2*i:03}", f"v{2*i+1:03}"]
        rng.shuffle(ids)
        for arm, uid in zip(LAYOUTS, ids):
            arms[arm].append((uid, profile))
    jobs = []
    for arm, members in arms.items():
        rng.shuffle(members)
        jobs.extend((arm, dict(members[j:j+12])) for j in range(0, len(members), 12))
    rng.shuffle(jobs)
    return jobs


def simulate(model, card, day, size=96):
    blocks = [re.sub(r"</?b>", "", card[k]).strip() for k in ("lead", "analysis")]
    if not all(blocks) or blocks[0] == blocks[1]:
        raise ValueError("缺少可比较的两段正文")
    identity = digest([VERSION, day, card, size])
    jobs = panel(identity, size)
    calls = []
    for arm, people in jobs:
        packet = {"标题": card["title"], "正文": blocks if arm == "progress" else blocks[::-1],
                  "可追问": [q[0] for q in card["questions"]], "虚拟业主": people}
        schema = object_schema(**dict.fromkeys(people, CHOICE))
        calls.append(("traffic-panel", PROMPT, packet, schema))
    answers = ask_many(model, calls, max_workers=4)
    rows = []
    for (arm, people), (_, _, _, schema), answer in zip(jobs, calls, answers):
        if not matches(answer, schema) or set(answer) != set(people):
            raise ValueError("模拟分组记录不完整")
        for uid, profile in people.items():
            outcome = answer[uid]
            rows.append(dict(unit=uid, pair_id=int(uid[1:]) // 2, profile=profile, arm=arm, response=outcome,
                             exposed=True, read=outcome != "略过", click=outcome in ("点开", "追问"),
                             followup=outcome == "追问", adopt=outcome in ("采纳", "改变"),
                             decision=outcome == "改变", confused=outcome == "误解"))
    groups = totals(rows)
    version = content_id(card["title"], *blocks, [q[0] for q in card["questions"]])
    return dict(mode="simulated", status="完成", experiment=identity, event_id=card["event_id"], content_id=version,
                version=VERSION, labels=LABELS, groups=groups, result=compare(groups, rows), units=rows)


def next_layout(previous):
    history = previous.get("traffic", {})
    if history.get("version") == VERSION and history.get("layout") in LAYOUTS:
        return history["layout"]
    return "progress"


def run_panel(model, cards, day, previous):
    layout = next_layout(previous)
    pending = previous.get("traffic", {}).get("pending")
    if pending not in LAYOUTS or previous.get("traffic", {}).get("version") != VERSION:
        pending = None
    card = next((c for c in cards if c.get("lead") and c.get("analysis") and c.get("questions")), None)
    result = {"mode": "simulated", "status": "无合格候选，跳过"}
    if card:
        try:
            result = simulate(model, card, day)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
            result.update(status="模拟未完成，不计部分样本", error=type(exc).__name__)
    winner = result.get("result", {}).get("winner")
    # Require replication on a different card. A tie interrupts the streak.
    evidence = digest([card["title"], card["lead"], card["analysis"]]) if card else None
    promote = bool(winner and winner != layout and pending == winner
                   and previous.get("traffic", {}).get("card") not in (None, evidence))
    if promote:
        layout = winner
    state = {"version": VERSION, "layout": layout, "pending": winner if winner != layout else None,
             "card": evidence}
    result.update(layout_in=next_layout(previous), layout_out=layout, promoted=promote)
    return result, state
