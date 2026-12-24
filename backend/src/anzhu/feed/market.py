"""Persistent fictional comparison pool. Observations only, never cards or A/B responses."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from random import Random

from anzhu.feed.history import digest
from anzhu.shared.values import timestamp

# A household can explore multiple homes over time, but makes at most one move per window.
PREFERENCES = ("近地铁", "安静", "次卧方正", "可早交付", "双面通风", "采光好")
STEPS = ("咨询", "约看", "到访", "复看", "书面出价")
QUESTIONS = {
    "近地铁": "通勤接驳和临街噪声", "安静": "关窗与开窗的声音差别",
    "次卧方正": "床、书桌与开门空间", "可早交付": "腾空和交接时间",
    "双面通风": "卧室与客厅能否通风", "采光好": "相邻楼栋的遮挡时段",
}


def layout(seed):
    peers = {s["id"]: s for s in seed["subjects"] if s.get("kind") == "peer"}
    areas = {s["community_id"]: s for s in seed["subjects"] if s.get("kind") == "community"}
    home = next(s for s in seed["subjects"] if s["id"] == seed["home_id"])
    local = home["community_id"]
    regions = Counter(p["community_id"] for p in peers.values())
    if (seed["mode"] != "simulated" or seed["market_model"]["version"] != 1
            or regions.get(local) != 10 or sorted(regions.values()) != [4, 4, 4, 4, 4, 10]
            or set(regions) != set(areas) or seed["home_id"] in peers
            or any(p["market_id"] != home["market_id"] for p in peers.values())):
        raise ValueError("模拟片区必须与本房隔离，包含同小区10套及周边5个小区各4套")
    return peers, areas, local


def move(person, peers, stock, rng, activity, can_visit):
    """Match against available alternatives, preserving the household's visit history per listing."""
    prior = person["target"]
    pool = [k for k, v in stock.items() if v["open"] and v["ask"] <= person["budget"]]
    if not pool or rng.random() >= activity:
        return None
    if prior in pool and rng.random() < .76:
        chosen = prior
    else:
        # Cost, type of home, location and personal preference all affect the shortlist.
        def appeal(k):
            home = peers[k]
            return (2 * (home["advantage"] == person["want"])
                    + (home["community_id"] == person["area"]) + (home["area"] - 56) / 12
                    + (person["budget"] - stock[k]["ask"]) / 80 + rng.uniform(0, 2))

        chosen = max(pool, key=appeal)
    history = person["history"]
    last = history.get(chosen)
    if last == "书面出价":
        # A written offer is not a sale. Only an explicit withdrawal closes it here.
        if rng.random() < .65:
            return None
        action = "撤回出价"
        del history[chosen]
        person["target"] = None
    else:
        action = STEPS[STEPS.index(last) + 1] if last else STEPS[0]
        if action in ("到访", "复看") and not can_visit:
            return None
        if last == "约看" and rng.random() < .22:
            action = "取消约看"
            history[chosen] = "咨询"
        else:
            history[chosen] = action
        person["target"] = chosen
    return dict(group=person["id"], subject=chosen, action=action, previous=last,
                switched_from=prior if prior and prior != chosen else None, want=person["want"])


def advance(seed, previous, at):
    peers, areas, local = layout(seed)
    config = seed["market_model"]
    original = digest([config, seed["subjects"]])
    old = previous.get("market")
    if old and (old["catalog"] != original or old["as_of"] != previous["as_of"]
                or set(old["stock"]) != set(peers) or len(old["people"]) != config["households"]):
        raise ValueError("模拟片区存档与本轮不符")
    start = timestamp(previous["as_of"]) if previous else at - timedelta(hours=5)
    if start >= at:
        raise ValueError("模拟片区不能倒序推进")
    rng = Random(digest([original, at.isoformat()]))
    if old:
        stock = {k: dict(old["stock"][k]) for k in peers}
        people = [dict(person, history=dict(person["history"])) for person in old["people"]]
    else:
        stock = {k: dict(ask=p["ask"], open=True, featured=0) for k, p in peers.items()}
        people = [dict(id=f"g{i:02}", want=PREFERENCES[i % len(PREFERENCES)],
                       area=rng.choice(sorted(areas)), budget=rng.randrange(510, 681, 10),
                       target=None, history={}) for i in range(config["households"])]
        # Seed the fictional panel with mixed starting stages, never with a sale or a home visit.
        for i, person in enumerate(people):
            if i % 4:
                target = rng.choice([k for k, v in stock.items() if v["ask"] <= person["budget"]])
                person["target"] = target
                person["history"][target] = STEPS[i % 4 - 1]
    # A short morning slot permits online activity but no fabricated overnight visits.
    can_visit = at.hour != 8 and (at.hour != 3 or start < at.replace(hour=0) - timedelta(hours=3))
    activity = rng.uniform(.22, .43) if not can_visit else rng.uniform(.38, .69)
    changes = {}
    if old:
        for k in rng.sample(list(peers), rng.randint(1, 3)):
            row = stock[k]
            before = dict(row)
            if not row["open"] or (sum(v["open"] for v in stock.values()) > 22 and rng.random() < .28):
                row["open"] = not row["open"]
            else:
                base = peers[k]["ask"]
                row["ask"] = max(base - 40, min(base + 20, row["ask"] + rng.choice([-8, -5, -3, 3])))
            if row != before:
                changes[k] = before
    moves = []
    for person in people:
        change = move(person, peers, stock, rng, activity, can_visit)
        if change:
            moves.append(change)
    step = old["step"] + 1 if old else 1
    focus = []
    for same in (True, False):
        candidates = [k for k, p in peers.items() if (p["community_id"] == local) == same]

        def priority(k):
            actions = [m["action"] for m in moves if m["subject"] == k]
            important = any(a in ("复看", "书面出价", "撤回出价", "取消约看") for a in actions)
            return (bool(actions or k in changes), step - stock[k]["featured"] + 3 * important
                    + 2 * (k in changes) + min(2, len(actions)), rng.random())
        selected = max(candidates, key=priority)
        stock[selected]["featured"] = step
        focus.append(selected)
    return dict(catalog=original, step=step, start=start.isoformat(), as_of=at.isoformat(),
                stock=stock, people=people, moves=moves, changes=changes, focus=focus)


def observations(seed, state, prefix):
    """Derive regional and listing records from the same window and the same single-action ledger."""
    peers, _, local = layout(seed)
    stock, moves = state["stock"], state["moves"]
    window = " 至 ".join(timestamp(state[key]).strftime("%m月%d日%H:%M") for key in ("start", "as_of"))
    counts = Counter(m["action"] for m in moves)
    rows = []

    def record(key, subject, scope, kind, topic, label, facts, unknown):
        eid = prefix + "-" + key
        sid = "sim-" + eid
        source = dict(id=sid, subject_id=subject, observed_at=state["as_of"], mode="simulated",
                      label="模拟片区观察记录", reference="Codex 虚构素材/" + eid,
                      facts=[dict(id=f"f{i}", label=name, value=value, unit=unit)
                             for i, (name, value, unit) in enumerate(facts, 1)])
        event = dict(id=eid, subject_id=subject, occurred_at=state["as_of"], scope=scope, type=kind,
                     label=label, topic=topic, channel="相似房动态", effective_from="", effective_until="",
                     appointment_entry="", positive=False, observe=True, unknowns=[unknown],
                     comparison=None, source_ids=[sid])
        rows.append((event, source))

    record("market", "district", "市场", "market_panel", "片区供需", "片区两居样本的供给与看房动作", [
        ("观察时段", window, ""), ("样本范围", "6个小区30套对照两居，不含本房，客户每组每轮最多一种动作", ""),
        ("期末可售", sum(v["open"] for v in stock.values()), "套"), ("观察客户", len(state["people"]), "组"),
        ("本轮有动作的客户", len(moves), "组"),
        *[("本轮" + action, counts[action], "组") for action in (*STEPS, "取消约看", "撤回出价")],
    ], "各项是不同客户在本时段的动作，不能相除当作转化率，不能外推全区行情或本房买家意愿。")
    for k in state["focus"]:
        p, row = peers[k], stock[k]
        same = p["community_id"] == local
        activity = [m for m in moves if m["subject"] == k]
        facts = [("观察时段", window, ""), ("对照房", p["label"], ""),
                 ("房源条件", f'{p["aspect"]}向，{p["advantage"]}，{p["cost"]}', ""),
                 ("当前挂牌状态", "在售" if row["open"] else "暂停售卖", ""),
                 ("当前挂牌价" if row["open"] else "暂停前挂牌价", row["ask"], "万元")]
        if k in state["changes"]:
            before = state["changes"][k]
            if before["ask"] != row["ask"]:
                facts.append(("上轮挂牌价", before["ask"], "万元"))
            else:
                facts.append(("上轮挂牌状态", "在售" if before["open"] else "暂停售卖", ""))
        facts.append(("本轮有动作的样本客户", len(activity), "组"))
        if activity:
            example = max(activity, key=lambda m: STEPS.index(m["action"]) if m["action"] in STEPS else 4)
            old = example["previous"]
            facts.append(("其中一组客户的关注点", QUESTIONS[example["want"]], ""))
            if old:
                facts.append(("同一组对这套房的上次记录", old, ""))
            facts.append(("该组本轮动作", example["action"], ""))
            if example["switched_from"]:
                facts.append(("该组上一个关注对象", peers[example["switched_from"]]["label"], ""))
        record("local" if same else "nearby", k, "房源" if same else "市场", "peer_activity",
               "相似房竞争", p["label"] + "的挂牌与客户动作", facts,
               "看房客户与本房没有身份关联证据，挂牌、看房或出价都不能证明成交。")
    return rows


def plan_window(seed, state, prefix, fixed_action):
    """Reserve DSH slots for the seller and local context, separate from the comparison panel."""
    peers, areas, local = layout(seed)
    nearby = areas[peers[state["focus"][1]]["community_id"]]
    # Return to the home community when there is an unexpired notice, otherwise rotate angles and areas.
    recent_area = [e for e in seed["events"][-5:] if e["subject_id"] == areas[local]["id"]]
    local_threads = any(e.get("effective_until") for e in recent_area[-2:])
    community = areas[local] if local_threads or state["step"] % 3 != 0 else nearby
    area_id = community["id"]
    scope = "片区" if community == areas[local] else "市场"
    targets = {area_id: scope}
    if not fixed_action:
        targets[seed["home_id"]] = "房源"
    limits = ("片区是独立模拟样本，不含本户。每组客户每轮只记录一个动作，咨询、约看、到访、复看、书面出价"
              "不能当成同一批客户的转化。上次记录可来自样本初始状态。对照房客户不得当作本户买家。"
              "当轮快照的时间是观察截止时刻，实际动作在观察窗口内。")
    angle = ("进出路线和晚间到访", "楼栋噪声和开窗体验", "高峰通勤与换乘",
             "车位使用与停留限制", "日照时段与遮挡", "电梯使用和大件搬入")[(state["step"] - 1) % 6]
    brief = (f"\n{limits} recent 中本轮市场、同小区对照房及周边对照房的观察已锁定，不再生成。"
             f"只补如下主体，每个一条，subject_id 和 scope 必须准确：{targets}。"
             f"每个 id 以 {prefix}- 开头，发生时间严格晚于 {state['start']} 且不晚于 {state['as_of']}。"
             f"小区 {area_id} 仅模拟本小区现场，本轮重点观察{angle}，提供能影响选房比较或带看体验的新现场观察；"
             "若近期已多次记录同一门岗或围挡且无实质变化，主动切换到本轮新角度，不再原地重复复核旧围挡。"
             "先给实际观察，再写未核实的影响。22:00至次日07:30不安排室内带看或采光实测。"
             "已过截止时刻的报价、回价或临时告示视为已到期未达成，不得继续当作有效待定项；约定在未来时段的复看不得提前发生。")
    if not fixed_action:
        brief += ("本户单独观察一组买家的一步动作，保留身份线索和具体顾虑。区分到访、改期、撤回、"
                  "询问条件和书面出价。可以只有新的核查记录，不能强行成交或把片区趋势当作原因。")
    return dict(records=observations(seed, state, prefix), targets=targets, brief=brief,
                limits=limits, prefix=prefix, start=state["start"], as_of=state["as_of"])


def fallback_targets(seed, panel):
    """Last-resort truthful check records so a scheduled slot never drops on repeated LLM review friction."""
    subjects = {s["id"]: s for s in seed["subjects"]}
    window = " 至 ".join(timestamp(panel[k]).strftime("%m月%d日%H:%M") for k in ("start", "as_of"))
    rows = []
    for subject_id, scope in panel["targets"].items():
        eid = f"{panel['prefix']}-fallback-{subject_id}"
        sid = f"sim-{eid}"
        label_name = subjects[subject_id]["label"]
        if subject_id == seed["home_id"]:
            label = "本时段买家预约与留言核对"
            topic, kind, channel = "带看安排", "viewing_check", "买家带看"
            facts = [
                ("核对时段", window, ""),
                ("核对对象", label_name + "的预约系统与经纪人留言记录", ""),
                ("本时段新增临时改期", 0, "组"),
                ("截至期末核对状态", "原定待办条件维持跟进，本时段无新增书面变卦", ""),
            ]
            unknown = "下一观察窗口内买家是否给出新的复看时间或条件反馈。"
        else:
            label = label_name + "通行与现场例行观察"
            topic, kind, channel = "通行与配套", "community_check", "小区生活"
            facts = [
                ("观察时段", window, ""),
                ("观察位置", label_name + "主要出入口与单元动线", ""),
                ("临时受阻通道", 0, "条"),
                ("现场通行状态", "人行与日常进出正常，未见新增临时封闭告示", ""),
            ]
            unknown = "晚高峰或带看时段是否出现临时车流缓行。"
        source = dict(
            id=sid, subject_id=subject_id, observed_at=panel["as_of"], mode="simulated",
            label="模拟现场核对记录", reference="Codex 虚构素材/" + eid,
            facts=[dict(id=f"f{i}", label=k, value=v, unit=u) for i, (k, v, u) in enumerate(facts, 1)],
        )
        event = dict(
            id=eid, subject_id=subject_id, occurred_at=panel["as_of"], scope=scope, type=kind,
            label=label, topic=topic, channel=channel, effective_from="", effective_until="",
            appointment_entry="", positive=False, observe=True, unknowns=[unknown],
            comparison=None, source_ids=[sid],
        )
        rows.append((event, source))
    return rows
