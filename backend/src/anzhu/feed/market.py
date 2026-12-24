"""Coupled multi-domain housing, buyer, exposure, strategy, and policy simulation for f1-daily."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import timedelta

from anzhu.shared.values import timestamp

PREFERENCES = ("近地铁", "安静", "次卧方正", "可早交付", "双面通风", "采光好", "入学稳妥", "电梯适老")
FINANCE_TYPES = ("商贷首套", "组合贷", "连环换房", "高首付置换")
STEPS = ("咨询", "约看", "到访", "复看", "书面出价")

EXPOSURE_BOTTLENECKS = (
    ("首图点击到详情停留偏短", "补拍正午客厅至次卧连贯动线图，把次卧实测净宽标进户型图首屏"),
    ("户型图放大多但咨询追问少", "在房源首段补齐南北通风路径、厨房排烟改造情况与可看房时段"),
    ("收藏新增快但转约看偏慢", "周末开放固定两小时集中看房档，降低买方跨片区顺访的沟通门槛"),
    ("晚间浏览高但白天约看少", "补充傍晚亮灯与关窗实景图，并开放工作日晚间看房预约"),
    ("同价位对比点击多但留资少", "在房源亮点中明确腾空交接周期与可留家电清单，回应换房客顾虑"),
    ("老客回看详情页增多", "让维护经纪人对近两周回访超过两次的收藏客做一对一复看邀约"),
)

POLICY_THEMES = (
    ("商贷与组合贷批贷放款节奏", "买家付款方式涉及组合贷或商贷时，签约前先核对主办行最新面签与批贷排期"),
    ("卖旧买新个税退税核验窗口", "若自家同步准备换房买新，提前备齐原购房契税票据与网签时间节点"),
    ("连环单买方首付交割衔接期", "遇到需卖旧房凑首付的意向客，重点核实其前手买方批贷进度而非只听口头周期"),
    ("满五唯一与户口迁出履约约定", "进入议价阶段前先理清税费口径与户口迁出时限，可作为稳住实收价的谈判筹码"),
    ("季度信贷额度与过户预约排期", "近期过户号源与面签档期紧凑，谈定价格后宜同步锁定网签及资金监管节点"),
    ("公积金缴存核定与二套认定细则", "使用公积金组合贷的买方对评估成数敏感，谈首付比例时留出评估差额余地"),
)

COMMUNITY_THEMES = (
    "早高峰步行进地铁站口与安检排队实测",
    "晚间院内地面与地库停车周转及临停秩序",
    "冬日正午前后不同楼层南向采光与遮挡分界",
    "临路楼栋与内院楼栋开窗、关窗环境声响对比",
    "早晚高峰电梯候梯时长与大件家具搬运动线",
    "小区对口入学材料咨询季与周边托管接送动线",
    "社区北门与东门生鲜便民圈、快递驿站取件效率",
    "供暖季室内水温体感、门窗密封与物业报修响应",
    "雨雪或降温天气院内步道防滑、照明与门禁通行",
    "周末集中看房时段门岗登记与看房车进出衔接",
    "楼道公共空间整洁度、非机动车充电棚使用情况",
    "周边园区午晚高峰外溢人流对社区出入口的影响",
)

BUYER_ARCHETYPES = (
    {"id": "b1", "tag": "科技园首套年轻夫妻", "finance": "商贷首套", "focus": "近地铁与次卧书桌尺度", "stage": "已首访待复看"},
    {"id": "b2", "tag": "同片区卖一买一家庭", "finance": "连环换房", "focus": "腾空交房期与首付衔接", "stage": "线上追问交接期"},
    {"id": "b3", "tag": "父母助购重安静采光组", "finance": "高首付置换", "focus": "午后采光与关窗隔音", "stage": "对比同院两套中"},
    {"id": "b4", "tag": "高校及周边单位组合贷客", "finance": "组合贷", "focus": "户型得房率与贷款成数", "stage": "收藏回看户型图"},
)


def _digest(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _rng(*parts) -> random.Random:
    return random.Random(_digest(list(parts)))


def layout(seed: dict) -> tuple[dict[str, dict], dict[str, dict], str]:
    if seed.get("mode") != "simulated":
        raise ValueError("仅支持模拟资料隔离演练")
    subjects = {row["id"]: row for row in seed["subjects"]}
    pool = {k: row for k, row in subjects.items() if row.get("kind") == "peer"}
    areas = {row["community_id"]: row for row in subjects.values() if row.get("kind") == "community"}
    local = subjects[seed["home_id"]]["community_id"]
    return pool, areas, local


def _catalog(seed: dict) -> tuple[dict, dict[str, dict], dict[str, dict], str, str]:
    pool, areas, local = layout(seed)
    config = seed["market_model"]
    return config, pool, areas, local, _digest([config, sorted(pool.items())])


def _initial_stock(pool: dict[str, dict], rng: random.Random) -> dict[str, dict]:
    stock = {}
    for k, row in sorted(pool.items()):
        stock[k] = {
            "initial_ask": row["ask"],
            "prev_ask": row["ask"],
            "ask": row["ask"],
            "open": True,
            "featured": 0,
            "listed_days": rng.randint(14, 118),
            "cuts": 0,
            "cooldown": 0,
            "closing": False,
        }
    return stock


def _initial_people(count: int, areas: dict[str, dict], rng: random.Random, existing: list[dict] | None = None) -> list[dict]:
    area_ids = sorted(areas)
    kept = []
    if existing:
        for idx, p in enumerate(existing):
            kept.append({
                "id": f"g{idx:02d}",
                "want": p["want"] if p.get("want") in PREFERENCES else PREFERENCES[idx % len(PREFERENCES)],
                "finance": p.get("finance") or FINANCE_TYPES[idx % len(FINANCE_TYPES)],
                "budget": int(p["budget"]),
                "area": p["area"] if p.get("area") in areas else rng.choice(area_ids),
                "target": p.get("target"),
                "history": dict(p.get("history") or {}),
            })
    for n in range(len(kept), count):
        kept.append({
            "id": f"g{n:02d}",
            "want": PREFERENCES[n % len(PREFERENCES)],
            "finance": FINANCE_TYPES[(n // 2) % len(FINANCE_TYPES)],
            "budget": rng.randrange(510, 695, 5),
            "area": rng.choice(area_ids),
            "target": None,
            "history": {},
        })
    return kept


def _initial_home_metrics(rng: random.Random) -> dict:
    views = rng.randint(118, 148)
    clicks = rng.randint(46, 68)
    return {
        "prev_views": views - rng.choice((-16, -11, 12, 18)),
        "views": views,
        "prev_clicks": clicks - rng.choice((-9, -6, 7, 11)),
        "clicks": clicks,
        "saves": rng.randint(5, 11),
        "inquiries": rng.randint(2, 5),
        "peer_avg_views": rng.randint(104, 136),
        "bottleneck_idx": 0,
    }


def _initial_macro(rng: random.Random) -> dict:
    loan_days = rng.randint(9, 13)
    combo_days = rng.randint(16, 22)
    return {
        "prev_loan_days": loan_days + rng.choice((-2, 2, 3)),
        "loan_days": loan_days,
        "combo_days": combo_days,
        "chain_gap_days": rng.randint(18, 28),
        "tax_check_days": rng.randint(4, 7),
        "theme_idx": 0,
    }


def _initial(seed: dict, start_as_of: str) -> dict:
    config, pool, areas, _, catalog = _catalog(seed)
    rng = _rng("init", seed["id"], catalog)
    return {
        "version": config["version"],
        "catalog": catalog,
        "step": 0,
        "start": start_as_of,
        "as_of": start_as_of,
        "stock": _initial_stock(pool, rng),
        "people": _initial_people(config["households"], areas, rng),
        "changes": {},
        "moves": [],
        "deals": [],
        "focus": [],
        "home_metrics": _initial_home_metrics(rng),
        "macro": _initial_macro(rng),
        "buyers": [dict(item) for item in BUYER_ARCHETYPES],
    }


def _migrate_v1_to_v2(seed: dict, old: dict) -> dict:
    config, pool, areas, _, catalog = _catalog(seed)
    if not set(old.get("stock") or {}).issubset(set(pool)):
        raise ValueError("模拟片区存档与本轮不符")
    rng = _rng("migrate-v2", seed["id"], catalog, old["step"])
    stock = _initial_stock(pool, rng)
    for k, prev_item in old["stock"].items():
        base_ask = pool[k]["ask"]
        cur_ask = int(prev_item["ask"])
        feat = prev_item.get("featured", 0)
        stock[k].update({
            "initial_ask": base_ask,
            "prev_ask": cur_ask,
            "ask": cur_ask,
            "open": bool(prev_item.get("open", True)),
            "featured": int(feat) if isinstance(feat, int) else 0,
            "cuts": 1 if cur_ask < base_ask else 0,
        })
    people = _initial_people(config["households"], areas, rng, existing=old.get("people"))
    return {
        "version": config["version"],
        "catalog": catalog,
        "step": int(old["step"]),
        "start": old.get("start", old["as_of"]),
        "as_of": old["as_of"],
        "stock": stock,
        "people": people,
        "changes": dict(old.get("changes") or {}),
        "moves": list(old.get("moves") or []),
        "deals": list(old.get("deals") or []),
        "focus": list(old.get("focus") or []),
        "home_metrics": old.get("home_metrics") or _initial_home_metrics(rng),
        "macro": old.get("macro") or _initial_macro(rng),
        "buyers": old.get("buyers") or [dict(item) for item in BUYER_ARCHETYPES],
    }


def _fit(person: dict, home: dict, ask: int) -> int:
    gap = person["budget"] - ask
    if gap < 0:
        return -99
    score = 9 - min(6, gap // 18)
    if home["community_id"] == person["area"]:
        score += 3
    if home["advantage"] == person["want"]:
        score += 5
    if home["cost"] == person["want"]:
        score -= 4
    if person.get("finance") == "连环换房" and home["cost"] in ("交付较晚", "连环换房", "租约未满"):
        score += 2
    if person.get("finance") == "高首付置换" and home["advantage"] in ("安静", "采光好", "次卧方正", "电梯适老"):
        score += 2
    return score


def _ensure_nonzero_delta(prev_val: int, new_val: int, minimum: int, step: int = 3) -> int:
    if new_val != prev_val:
        return max(minimum, new_val)
    bumped = prev_val + step
    return bumped if bumped >= minimum else prev_val + abs(step)


def _pick_focus(pool: dict[str, dict], stock: dict[str, dict], moves: list[dict], changes: dict, deals: list[dict], step: int, items: list[str]) -> str:
    dealt = {d["id"] for d in deals}

    def score(k: str) -> tuple:
        rows = [m for m in moves if m["subject"] == k]
        activity = sum(
            {"谈妥成交": 6, "书面出价": 4, "复看": 3, "到访": 2, "约看": 1, "撤回出价": 2}.get(m["action"], 0)
            for m in rows
        )
        last_feat = int(stock[k].get("featured", 0))
        return (-last_feat, int(k in dealt), activity, int(k in changes), -stock[k]["ask"], k)

    choice = max(items, key=score)
    stock[choice]["featured"] = step
    return choice


def advance(seed: dict, previous: dict | None, at) -> dict:
    """Advance the coupled housing, buyer, exposure, deal, and policy world by one slot."""
    config, pool, areas, local, original = _catalog(seed)
    dt = timestamp(at) if isinstance(at, str) else at
    as_of = dt.isoformat()
    prev_as_of = (previous or {}).get("as_of")
    old = (previous or {}).get("market")
    if old:
        if old.get("as_of") != prev_as_of:
            raise ValueError("模拟片区存档与本轮不符")
        old_ver = old.get("version", 1)
        if old_ver < config["version"]:
            old = _migrate_v1_to_v2(seed, old)
        elif (
            old["catalog"] != original
            or set(old["stock"]) != set(pool)
            or len(old["people"]) != config["households"]
        ):
            raise ValueError("模拟片区存档与本轮不符")
    if not prev_as_of:
        gap = timedelta(hours={8: 5, 13: 5, 15: 2, 20: 5}.get(dt.hour, 7))
        prev_as_of = (dt - gap).isoformat()
    state = old or _initial(seed, prev_as_of)
    if timestamp(as_of) <= timestamp(state["as_of"]):
        raise ValueError("不允许倒序更新模拟片区")

    step = state["step"] + 1
    rng = _rng("step", seed["id"], original, step, as_of)
    stock = {}
    for k, v in state["stock"].items():
        was_closing = bool(v.get("closing", False))
        stock[k] = {
            "initial_ask": int(v.get("initial_ask", pool[k]["ask"])),
            "prev_ask": int(v["ask"]),
            "ask": int(v["ask"]),
            "open": False if was_closing else bool(v["open"]),
            "featured": int(v.get("featured", 0)),
            "listed_days": int(v.get("listed_days", 30)) + 1,
            "cuts": int(v.get("cuts", 0)),
            "cooldown": 1 if was_closing else max(0, int(v.get("cooldown", 0)) - 1),
            "closing": False,
        }

    changes: dict[str, dict] = {}
    for k in sorted(stock):
        item = stock[k]
        if not item["open"]:
            if item["cooldown"] == 0 and rng.random() < 0.45:
                fresh_ask = max(480, pool[k]["ask"] + rng.choice((-8, -4, 0, 4)))
                item.update({
                    "open": True,
                    "prev_ask": item["ask"],
                    "ask": fresh_ask,
                    "initial_ask": fresh_ask,
                    "listed_days": rng.randint(1, 5),
                    "cuts": 0,
                })
            continue
        if sum(x["open"] for x in stock.values()) > 48 and rng.random() < 0.025:
            item["open"] = False
            item["cooldown"] = 1
            continue
        if rng.random() < 0.16:
            delta = rng.choice((-10, -8, -5, -4, -3, 3))
            price = max(470, item["ask"] + delta)
            if price != item["ask"]:
                item["prev_ask"] = item["ask"]
                item["ask"] = price
                if delta < 0:
                    item["cuts"] += 1
                changes[k] = {"before": item["prev_ask"], "after": price, "delta": price - item["prev_ask"]}

    active = [k for k, v in sorted(stock.items()) if v["open"]]
    overnight = dt.hour == 8
    people = []
    moves = []
    new_deals = []
    deal_claimed: set[str] = set()

    for person in state["people"]:
        history = {k: v for k, v in person["history"].items() if stock.get(k, {}).get("open")}
        finance = person.get("finance") or FINANCE_TYPES[0]
        ranked = sorted(
            (k for k in active if k not in deal_claimed and _fit(person, pool[k], stock[k]["ask"]) >= 4),
            key=lambda k: (-_fit(person, pool[k], stock[k]["ask"]), stock[k]["ask"], k),
        )
        prev_local = [
            k for k, stage in history.items()
            if pool[k]["community_id"] == local and stage in ("到访", "复看", "书面出价")
        ]
        target = person.get("target")
        if ranked and rng.random() < 0.78:
            pick = ranked[0] if len(ranked) == 1 or rng.random() < 0.65 else rng.choice(ranked[:4])
            prior = history.get(pick)
            roll = rng.random()
            action = None
            if prior is None:
                action = "咨询" if (overnight or roll < 0.55) else "约看"
                history[pick] = action
            elif prior == "咨询":
                action = "约看"
                history[pick] = action
            elif prior == "约看":
                if roll < 0.18:
                    del history[pick]
                    action = "取消约看"
                elif not overnight:
                    action = "到访"
                    history[pick] = action
            elif prior == "到访":
                if not overnight:
                    action = "复看"
                    history[pick] = action
            elif prior == "复看":
                action = "书面出价"
                history[pick] = action
            elif prior == "书面出价":
                if roll < 0.25 and sum(x["open"] and not x["closing"] for x in stock.values()) > 48:
                    deal_gap = rng.choice((3, 5, 6, 8))
                    deal_price = max(465, stock[pick]["ask"] - deal_gap)
                    stock[pick]["closing"] = True
                    deal_claimed.add(pick)
                    del history[pick]
                    action = "谈妥成交"
                    new_deals.append({
                        "id": pick,
                        "community_id": pool[pick]["community_id"],
                        "ask": stock[pick]["ask"],
                        "deal_price": deal_price,
                        "discount_wan": stock[pick]["ask"] - deal_price,
                        "listed_days": stock[pick]["listed_days"],
                        "finance": finance,
                        "household": person["id"],
                        "step": step,
                    })
                elif roll < 0.52:
                    history[pick] = "复看"
                    action = "撤回出价"

            if action is not None:
                switched_from = (
                    prev_local[0]
                    if prev_local and pool[pick]["community_id"] != local and pick not in prev_local
                    else None
                )
                target = pick
                moves.append({
                    "group": person["id"],
                    "subject": pick,
                    "action": action,
                    "previous": prior,
                    "want": person["want"],
                    "finance": finance,
                    "switched_from": switched_from,
                })
        people.append({**person, "finance": finance, "target": target, "history": history})

    local_pool = [k for k in active if pool[k]["community_id"] == local]
    nearby_pool = [k for k in active if pool[k]["community_id"] != local]
    focus = [
        _pick_focus(pool, stock, moves, changes, new_deals, step, local_pool),
        _pick_focus(pool, stock, moves, changes, new_deals, step, nearby_pool),
    ]

    old_hm = state.get("home_metrics") or _initial_home_metrics(rng)
    prev_views = int(old_hm["views"])
    raw_views = prev_views + rng.choice((-22, -15, -9, 11, 16, 24, 29))
    views = _ensure_nonzero_delta(prev_views, max(82, min(215, raw_views)), 82, 11)
    prev_clicks = int(old_hm["clicks"])
    raw_clicks = max(28, min(108, int(views * rng.uniform(0.36, 0.49))))
    clicks = _ensure_nonzero_delta(prev_clicks, raw_clicks, 28, 6)
    saves = max(3, min(18, int(clicks * rng.uniform(0.11, 0.21))))
    inquiries = max(1, min(8, int(saves * rng.uniform(0.32, 0.62))))
    peer_avg_views = max(78, min(195, views + rng.choice((-19, -12, -7, 8, 14, 21))))
    home_metrics = {
        "prev_views": prev_views,
        "views": views,
        "prev_clicks": prev_clicks,
        "clicks": clicks,
        "saves": saves,
        "inquiries": inquiries,
        "peer_avg_views": peer_avg_views,
        "bottleneck_idx": (int(old_hm.get("bottleneck_idx", 0)) + 1 + rng.randint(0, 1)) % len(EXPOSURE_BOTTLENECKS),
    }

    old_macro = state.get("macro") or _initial_macro(rng)
    prev_loan = int(old_macro["loan_days"])
    raw_loan = max(6, min(18, prev_loan + rng.choice((-3, -2, -1, 1, 2, 3))))
    loan_days = _ensure_nonzero_delta(prev_loan, raw_loan, 6, 2)
    combo_days = max(loan_days + 5, min(28, int(old_macro.get("combo_days", 18)) + rng.choice((-2, -1, 0, 1, 2))))
    chain_gap_days = max(14, min(35, int(old_macro.get("chain_gap_days", 22)) + rng.choice((-3, -1, 1, 2, 3))))
    tax_check_days = max(3, min(9, int(old_macro.get("tax_check_days", 5)) + rng.choice((-1, 0, 1))))
    macro = {
        "prev_loan_days": prev_loan,
        "loan_days": loan_days,
        "combo_days": combo_days,
        "chain_gap_days": chain_gap_days,
        "tax_check_days": tax_check_days,
        "theme_idx": (int(old_macro.get("theme_idx", 0)) + 1) % len(POLICY_THEMES),
    }

    old_buyers = state.get("buyers") or [dict(item) for item in BUYER_ARCHETYPES]
    stage_cycle = ("收藏回看户型图", "线上追问交接期", "已约本周末实测", "已首访待复看", "复看核对采光尺寸", "试探付款与腾空条件")
    buyers = []
    for idx, b in enumerate(old_buyers):
        cur_stage = b.get("stage", stage_cycle[0])
        pos = stage_cycle.index(cur_stage) if cur_stage in stage_cycle else idx % len(stage_cycle)
        next_stage = stage_cycle[(pos + (1 if (step + idx) % 2 == 0 else 0)) % len(stage_cycle)]
        buyers.append({**b, "stage": next_stage})

    deals = (list(state.get("deals") or []) + new_deals)[-16:]

    return {
        "version": config["version"],
        "catalog": original,
        "step": step,
        "start": state["as_of"],
        "as_of": as_of,
        "stock": stock,
        "people": people,
        "changes": changes,
        "moves": moves,
        "deals": deals,
        "window_deals": new_deals,
        "focus": focus,
        "home_metrics": home_metrics,
        "macro": macro,
        "buyers": buyers,
    }


def _counts(moves: list[dict], subject: str | None = None) -> dict[str, int]:
    rows = [m for m in moves if subject is None or m["subject"] == subject]
    return {name: sum(m["action"] == name for m in rows) for name in (*STEPS, "取消约看", "撤回出价", "谈妥成交")}


def _pair(
    eid: str,
    subject_id: str,
    scope: str,
    channel: str,
    topic: str,
    event_type: str,
    label: str,
    source_label: str,
    as_of: str,
    rows: list[tuple],
    unknowns: list[str],
    *,
    comparison: dict | None = None,
    observe: bool = True,
    positive: bool = False,
) -> tuple[dict, dict]:
    sid = f"sim-{eid}"
    facts = [
        {
            "id": f"f{i}",
            "label": name,
            "value": value,
            "unit": unit,
        }
        for i, (name, value, unit) in enumerate(rows, 1)
    ]
    source = {
        "id": sid,
        "subject_id": subject_id,
        "label": source_label,
        "observed_at": as_of,
        "facts": facts,
        "mode": "simulated",
        "reference": f"模拟面板/{eid}",
    }
    event = {
        "id": eid,
        "subject_id": subject_id,
        "scope": scope,
        "type": event_type,
        "label": label,
        "topic": topic,
        "channel": channel,
        "occurred_at": as_of,
        "effective_from": "",
        "effective_until": "",
        "appointment_entry": "",
        "positive": positive,
        "observe": observe,
        "unknowns": unknowns,
        "comparison": comparison,
        "source_ids": [sid],
    }
    return event, source


def _window_label(state: dict) -> str:
    return f"{timestamp(state['start']).strftime('%m-%d %H:%M')}至{timestamp(state['as_of']).strftime('%m-%d %H:%M')}"


def _market_panel_pair(state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    moves = state["moves"]
    counts = _counts(moves)
    active = sum(v["open"] for v in state["stock"].values())
    rows = [
        ("统计时段", window, ""),
        ("在售对照房源", active, "套"),
        ("本轮调价房源", len(state["changes"]), "套"),
        ("本轮谈妥成交", counts["谈妥成交"], "套"),
        ("本轮有动作的客户", len(moves), "组"),
        ("本轮咨询", counts["咨询"], "组"),
        ("本轮约看", counts["约看"], "组"),
        ("本轮到访", counts["到访"], "组"),
        ("本轮复看", counts["复看"], "组"),
        ("本轮书面出价", counts["书面出价"], "组"),
        ("本轮取消约看", counts["取消约看"], "组"),
        ("本轮撤回出价", counts["撤回出价"], "组"),
    ]
    return _pair(
        f"{prefix}-market",
        "district",
        "市场",
        "相似房动态",
        "相似房竞争",
        "market_panel",
        "片区样本面板",
        "中关村片区两居与换房模拟面板",
        state["as_of"],
        rows,
        ["各环节记录来自9个小区60套对照房源，宜按同预算梯队横向对照"],
    )


def _peer_pair(
    seed: dict,
    pool: dict[str, dict],
    areas: dict[str, dict],
    state: dict,
    eid: str,
    listing: str,
    scope: str,
    window: str,
) -> tuple[dict, dict]:
    home = pool[listing]
    mine = next(r for r in seed["subjects"] if r["id"] == seed["home_id"])
    mine_ask = int(mine.get("ask", 549))
    stock_item = state["stock"][listing]
    counts = _counts(state["moves"], listing)
    deal = next((d for d in (state.get("window_deals") or []) if d["id"] == listing), None)
    change = state["changes"].get(listing)
    switched = sum(1 for m in state["moves"] if m["subject"] == listing and m.get("switched_from"))
    active_holders = sum(1 for p in state["people"] if listing in p["history"])

    rows: list[tuple] = [
        ("统计时段", window, ""),
        ("突出条件", home["advantage"], ""),
        ("主要顾虑", home["cost"], ""),
    ]
    comparison = None
    event_type = "peer_activity"
    label = "同小区竞品" if scope == "房源" else "片区替代盘"

    if deal:
        rows.extend([
            ("成交前挂牌价", deal["ask"], "万"),
            ("谈妥成交价", deal["deal_price"], "万"),
            ("议价让步幅度", deal["discount_wan"], "万"),
            ("挂牌成交周期", deal["listed_days"], "天"),
            ("买方付款结构", deal["finance"], ""),
        ])
        if deal["ask"] != deal["deal_price"]:
            comparison = {
                "caption": "这套房挂牌价与谈妥价",
                "before": "f4",
                "after": "f5",
                "before_label": "成交前挂牌",
                "after_label": "谈妥成交价",
            }
        label = "同小区成交样本" if scope == "房源" else "周边成交样本"
    elif change and change["before"] != change["after"]:
        rows.extend([
            ("调价前挂牌价", change["before"], "万"),
            ("当前挂牌价", change["after"], "万"),
            ("与本房报价差额", abs(change["after"] - mine_ask), "万"),
            ("本轮实测到访", counts["到访"] + counts["复看"], "组"),
            ("在跟进意向家庭", active_holders, "组"),
            ("本轮书面出价", counts["书面出价"], "组"),
        ])
        comparison = {
            "caption": "这套房调价前后报价",
            "before": "f4",
            "after": "f5",
            "before_label": "调价前挂牌",
            "after_label": "最新挂牌价",
        }
        if change["after"] < change["before"]:
            event_type = "price_reduction"
            label = "同小区调价" if scope == "房源" else "替代盘调价"
    else:
        rows.extend([
            ("当前挂牌价", stock_item["ask"], "万"),
            ("与本房报价差额", abs(stock_item["ask"] - mine_ask), "万"),
            ("本轮新增咨询与约看", counts["咨询"] + counts["约看"], "组"),
            ("本轮实测到访与复看", counts["到访"] + counts["复看"], "组"),
            ("在跟进意向家庭", active_holders, "组"),
        ])
        if switched:
            rows.append(("从华清嘉园跨盘来看房", switched, "组"))
        elif counts["书面出价"]:
            rows.append(("本轮书面出价", counts["书面出价"], "组"))

    area_name = areas[home["community_id"]]["label"]
    unknowns = (
        ["买方后续批贷与过户交割进度仍在推进中"]
        if deal
        else ["记录反映该套房源看房家庭的条件取舍，需结合本房楼层采光与交房期对照判断"]
    )
    return _pair(
        eid,
        listing,
        scope,
        "相似房动态",
        "相似房竞争",
        event_type,
        label,
        f"{area_name}对照房动态记录",
        state["as_of"],
        rows,
        unknowns,
        comparison=comparison,
    )


def _strategy_pair(seed: dict, pool: dict[str, dict], local: str, state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    mine = next(r for r in seed["subjects"] if r["id"] == seed["home_id"])
    mine_ask = int(mine.get("ask", 549))
    active = [k for k, v in state["stock"].items() if v["open"]]
    same_band = [k for k in active if abs(state["stock"][k]["ask"] - mine_ask) <= 22]
    local_open = [k for k in active if pool[k]["community_id"] == local]
    cuts_in_band = [
        k for k, c in state["changes"].items()
        if c["delta"] < 0 and abs(c["after"] - mine_ask) <= 25
    ]
    moves = state["moves"]
    band_visits = sum(
        1 for m in moves
        if m["subject"] in same_band and m["action"] in ("到访", "复看", "书面出价")
    )
    chain_buyers = sum(
        1 for m in moves
        if m["subject"] in same_band and m.get("finance") == "连环换房"
    )
    recent_deals = state.get("deals") or []
    avg_discount = (
        round(sum(d["discount_wan"] for d in recent_deals[-4:]) / len(recent_deals[-4:]))
        if recent_deals
        else 6
    )
    rows = [
        ("统计时段", window, ""),
        ("本房当前挂牌价", mine_ask, "万"),
        ("片区近期成交常见让步", avg_discount, "万"),
        ("片区在售对照总量", len(active), "套"),
        ("527至571万同档在售", len(same_band), "套"),
        ("华清嘉园在售对照房", len(local_open), "套"),
        ("同档位本轮降价房源", len(cuts_in_band), "套"),
        ("同档位本轮到访复看", band_visits, "组"),
        ("其中连环换房买方", chain_buyers, "组"),
    ]
    return _pair(
        f"{prefix}-strategy",
        seed["home_id"],
        "房源",
        "卖房策略",
        "卖房策略",
        "pricing_band_diagnosis",
        "价格带与策略诊断",
        "本房所处价格带供需与议价诊断表",
        state["as_of"],
        rows,
        ["买方是否愿以原报价换取灵活腾空期或保留家电，需在本房复看谈判中验证"],
    )


def _exposure_pair(seed: dict, state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    hm = state["home_metrics"]
    bottleneck, tip = EXPOSURE_BOTTLENECKS[hm["bottleneck_idx"] % len(EXPOSURE_BOTTLENECKS)]
    rows = [
        ("统计时段", window, ""),
        ("上一窗口详情页浏览", hm["prev_views"], "次"),
        ("本窗口详情页浏览", hm["views"], "次"),
        ("本窗口首图点击", hm["clicks"], "次"),
        ("同小区同户型均浏览", hm["peer_avg_views"], "次"),
        ("新增收藏家庭", hm["saves"], "组"),
        ("线上追问咨询", hm["inquiries"], "组"),
        ("突出流失环节", bottleneck, ""),
        ("可核对展示抓手", tip, ""),
    ]
    comparison = (
        {
            "caption": "本房详情页两期浏览变化",
            "before": "f2",
            "after": "f3",
            "before_label": "上一观察窗口",
            "after_label": "本观察窗口",
        }
        if hm["prev_views"] != hm["views"]
        else None
    )
    return _pair(
        f"{prefix}-exposure",
        seed["home_id"],
        "房源",
        "营销推广",
        "展示转化",
        "listing_funnel_shift",
        "展示转化诊断",
        "本房线上曝光点击与咨询漏斗记录",
        state["as_of"],
        rows,
        ["优化首图或补充户型图尺寸说明后对线下约看的拉动，需观察下一周期反馈"],
        comparison=comparison,
        positive=hm["views"] > hm["prev_views"] and hm["views"] >= hm["peer_avg_views"],
    )


def _policy_pair(state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    macro = state["macro"]
    theme_title, theme_action = POLICY_THEMES[macro["theme_idx"] % len(POLICY_THEMES)]
    rows = [
        ("统计时段", window, ""),
        ("本期关注环节", theme_title, ""),
        ("上期商贷批贷至放款", macro["prev_loan_days"], "个工作日"),
        ("本期商贷批贷至放款", macro["loan_days"], "个工作日"),
        ("本期组合贷面签至放款", macro["combo_days"], "个工作日"),
        ("连环单首付常见衔接期", macro["chain_gap_days"], "个工作日"),
        ("换房退税与过户核验期", macro["tax_check_days"], "个工作日"),
        ("签约前核对重点", theme_action, ""),
    ]
    comparison = (
        {
            "caption": "商贷批贷至放款周期变化",
            "before": "f3",
            "after": "f4",
            "before_label": "上一统计窗口",
            "after_label": "本统计窗口",
        }
        if macro["prev_loan_days"] != macro["loan_days"]
        else None
    )
    return _pair(
        f"{prefix}-policy",
        "policy",
        "市场",
        "交易政策",
        "交易政策",
        "transaction_policy_window",
        "信贷与过户窗口",
        "海淀片区按揭放款与过户履约跟踪表",
        state["as_of"],
        rows,
        ["不同主办支行对具体买方流水与评估成数审核存在个案差异，签约前需逐单核实"],
        comparison=comparison,
        positive=macro["loan_days"] < macro["prev_loan_days"],
    )


def observations(seed: dict, state: dict, prefix: str, *, count: int = 5) -> list[tuple[dict, dict]]:
    """Project deterministic world state into `(event, source)` pairs."""
    pool, areas, local = layout(seed)
    local_id, nearby_id = state["focus"]
    window = _window_label(state)
    local_pair = _peer_pair(seed, pool, areas, state, f"{prefix}-local", local_id, "房源", window)
    nearby_pair = _peer_pair(seed, pool, areas, state, f"{prefix}-nearby", nearby_id, "市场", window)
    if count <= 5:
        return [
            _market_panel_pair(state, prefix, window),
            local_pair,
            nearby_pair,
        ]
    return [
        local_pair,
        nearby_pair,
        _strategy_pair(seed, pool, local, state, prefix, window),
        _exposure_pair(seed, state, prefix, window),
        _policy_pair(state, prefix, window),
    ]


def _select_communities(areas: dict[str, dict], local: str, step: int, needed: int) -> list[tuple[str, str]]:
    others = [areas[k] for k in sorted(areas) if k != local]
    ordered_others = [others[(step + i) % len(others)] for i in range(len(others))]
    if needed <= 1:
        pick = areas[local] if step % 2 == 0 else ordered_others[0]
        return [(pick["id"], "片区" if pick["community_id"] == local else "市场")]
    chosen = [(areas[local]["id"], "片区")]
    for area in ordered_others[: needed - 1]:
        chosen.append((area["id"], "市场"))
    return chosen


def context_brief(seed: dict, state: dict) -> str:
    counts = _counts(state["moves"])
    active = sum(v["open"] for v in state["stock"].values())
    dealt_n = len(state.get("window_deals") or [])
    local_theme = COMMUNITY_THEMES[state["step"] % len(COMMUNITY_THEMES)]
    area_theme = COMMUNITY_THEMES[(state["step"] + 5) % len(COMMUNITY_THEMES)]
    buyers = state.get("buyers") or BUYER_ARCHETYPES
    lead_buyer = buyers[state["step"] % len(buyers)]
    backup_buyer = buyers[(state["step"] + 1) % len(buyers)]
    return (
        f" 片区背景：9个小区在售两居及紧凑三居共{active}套，本轮{len(state['changes'])}套调价、"
        f"{dealt_n}套谈妥成交，96组买方家庭中约看{counts['约看']}组、到访{counts['到访']}组、"
        f"复看{counts['复看']}组、书面出价{counts['书面出价']}组。"
        f" 本房多线买家池：主跟进{lead_buyer['tag']}（{lead_buyer['finance']}，处于「{lead_buyer['stage']}」，"
        f"关注{lead_buyer['focus']}）；次跟进{backup_buyer['tag']}（{backup_buyer['finance']}，处于「{backup_buyer['stage']}」）。"
        "模拟本房事件（channel 用「买家带看」）请推进具体实测尺寸、采光隔音核验、复看对比或交房付款条件试探，避免总停在单组未回。"
        f" 社区与周边实测（channel 用「小区生活」）：本小区优先写「{local_theme}」，周边社区优先写「{area_theme}」，"
        "给具体时段、动线或实测观察，避开重复旧围挡施工。"
    )


def plan_window(seed: dict, state: dict, prefix: str, fixed_action: bool, *, count: int = 5) -> dict:
    _, areas, local = layout(seed)
    records = observations(seed, state, prefix, count=count)
    remaining = max(1, count - len(records) - (1 if fixed_action else 0))

    targets: dict[str, str] = {}
    if not fixed_action and remaining >= 2:
        targets[seed["home_id"]] = "房源"
        for cid, scope in _select_communities(areas, local, state["step"], remaining - 1):
            targets[cid] = scope
    else:
        for cid, scope in _select_communities(areas, local, state["step"], remaining):
            targets[cid] = scope

    return {
        "prefix": prefix,
        "start": state["start"],
        "as_of": state["as_of"],
        "step": state["step"],
        "records": records,
        "targets": targets,
        "brief": context_brief(seed, state),
        "limits": "片区面板与对照房样本均不含本户，各阶段组数来自9个小区60套对照房源与96组买方家庭，不能把异构样本直接当作本户转化率。",
    }


def fallback_targets(source: dict, panel: dict) -> list[tuple[dict, dict]]:
    """Deterministic multi-channel fallback events if LLM simulation exhausts retries."""
    subjects = {s["id"]: s for s in source["subjects"]}
    as_of = panel.get("as_of") or source["as_of"]
    step = int(panel.get("step", 1))
    prefix = panel["prefix"]
    window = f"{timestamp(panel['start']).strftime('%m-%d %H:%M')}至{timestamp(as_of).strftime('%m-%d %H:%M')}"
    out: list[tuple[dict, dict]] = []
    for idx, (sid, scope) in enumerate(panel["targets"].items()):
        subj = subjects[sid]
        eid = f"{prefix}-fallback-{sid}"
        if sid == source["home_id"]:
            buyer = BUYER_ARCHETYPES[step % len(BUYER_ARCHETYPES)]
            out.append(_pair(
                eid,
                sid,
                scope,
                "买家带看",
                "带看反馈",
                "buyer_followup",
                "本房买家跟进",
                "本房带看与回访登记",
                as_of,
                [
                    ("观察时段", window, ""),
                    ("跟进客群特征", buyer["tag"], ""),
                    ("买方资金结构", buyer["finance"], ""),
                    ("当前推进环节", buyer["stage"], ""),
                    ("重点核对事项", buyer["focus"], ""),
                ],
                ["买方与家人核对周末复看具体钟点后待进一步确认"],
            ))
        else:
            theme = COMMUNITY_THEMES[(step + idx * 4) % len(COMMUNITY_THEMES)]
            out.append(_pair(
                eid,
                sid,
                scope,
                "小区生活",
                "小区生活",
                "community_observation",
                "社区动线实测",
                f"{subj['label']}现场日常记录",
                as_of,
                [
                    ("观察时段", window, ""),
                    ("观察切口", theme, ""),
                    ("社区特点", subj.get("profile", "社区日常通行平稳"), ""),
                    ("现场状态", "通行与公共秩序正常，看房动线顺畅", ""),
                ],
                ["不同天气与早晚高峰时段体感仍有差异，可按买方通勤方向现场核对"],
            ))
    return out
