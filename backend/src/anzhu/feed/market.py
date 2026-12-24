"""Three-scale coupled world simulation (Macro × Meso × Micro) for f1-daily."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import timedelta
from statistics import median

from anzhu.shared.values import timestamp

PREFERENCES = ("近地铁", "安静", "次卧方正", "可早交付", "双面通风", "采光好", "入学稳妥", "电梯适老")
FINANCE_TYPES = ("商贷首套", "组合贷", "连环换房", "高首付置换")
STEPS = ("咨询", "约看", "到访", "复看", "书面出价")

CLUSTER_LABELS = {
    "commute": "地铁通勤枢纽簇",
    "academic_quiet": "学片静居宜居簇",
    "space_upgrade": "次新空间换房簇",
}

CREDIT_REGIMES = (
    {"name": "额度充裕提速", "loan_range": (6, 9), "combo_add": 6, "val_pct": 98, "impulse": 0.07},
    {"name": "常规稳健审批", "loan_range": (9, 12), "combo_add": 7, "val_pct": 96, "impulse": 0.0},
    {"name": "季末额度收紧", "loan_range": (13, 17), "combo_add": 9, "val_pct": 95, "impulse": -0.06},
    {"name": "评估成数趋严", "loan_range": (11, 15), "combo_add": 8, "val_pct": 93, "impulse": -0.08},
)

MESO_EVENTS = (
    {
        "id": "transit-signal",
        "title": "成府路至地铁口早高峰信号配时优化与非机动车接驳区扩建",
        "cluster": "commute",
        "communities": ("huaqing", "metro", "bridge"),
        "boost_want": "近地铁",
        "phases": ("施工围栏缩减与新标线施划公示", "早高峰进站实测通行提速发酵期", "接驳动线常态化运行与通勤客回流"),
    },
    {
        "id": "techpark-inflow",
        "title": "毗邻科技园二期研发团队集中入驻带动首套与先租后买看房潮",
        "cluster": "space_upgrade",
        "communities": ("hub", "huaqing", "metro"),
        "boost_want": "可早交付",
        "phases": ("园区新入驻团队集中询租询购启动", "周末年轻首套客跨小区连看高峰", "高意向首套客进入复看比价阶段"),
    },
    {
        "id": "school-verify",
        "title": "海淀学片信息采集前夕落户时限与学位占用核查升温",
        "cluster": "academic_quiet",
        "communities": ("scholar", "huaqing", "garden"),
        "boost_want": "入学稳妥",
        "phases": ("门店学片政策咨询量抬升", "重学片家庭集中核验户口与学位状态", "稳妥学片房源复看与锁单意愿分化"),
    },
    {
        "id": "noise-barrier",
        "title": "北四环辅路及高架桥畔隔音屏分段焕新与夜间降噪铺装",
        "cluster": "commute",
        "communities": ("bridge", "huaqing"),
        "boost_want": "安静",
        "phases": ("分段检修排期公示与临街看房顾虑", "新隔音屏合拢段关窗分贝实测改善", "临街与内院价差重估核验期"),
    },
    {
        "id": "joint-openhouse",
        "title": "片区多门店535至575万两居周末联卖开放日跨盘连看路线",
        "cluster": "space_upgrade",
        "communities": ("huaqing", "terrace", "court", "hub"),
        "boost_want": "次卧方正",
        "phases": ("联卖房源名单征集与线上集中预热", "买方半日连看四套同档房现场横比高峰", "连看后收藏回流与二访分化筛选"),
    },
    {
        "id": "pipe-renovation",
        "title": "片区成熟社区上下水立管与楼道保温分批改造样板验收",
        "cluster": "space_upgrade",
        "communities": ("court", "huaqing"),
        "boost_want": "双面通风",
        "phases": ("改造单元入户摸排与工期告知", "样板单元完工后管线水压现场核验", "老房翻新成本预期回稳"),
    },
    {
        "id": "park-amenity",
        "title": "社区公园环湖步道照明升级及便民长者食堂托育点试运营",
        "cluster": "academic_quiet",
        "communities": ("park", "garden"),
        "boost_want": "电梯适老",
        "phases": ("便民配套试运营开放通知", "父母助购与适老置换家庭顺访增加", "宜居静谧盘与近铁盘客群分流清晰"),
    },
    {
        "id": "shuttle-flow",
        "title": "园区通勤班车增设站点与换乘站早高峰导流口调整",
        "cluster": "commute",
        "communities": ("metro", "terrace", "hub"),
        "boost_want": "采光好",
        "phases": ("班车新停靠点时刻表试行", "跨片区15分钟通勤圈替代盘看房升温", "通勤时间拉平后买方转比采光与楼层"),
    },
)

WEATHER_STATES = (
    {"name": "晴冷通透", "sun_range": (4.8, 6.1), "temp_range": (22.6, 24.1), "wind_db": 1},
    {"name": "冬日暖阳", "sun_range": (5.1, 6.3), "temp_range": (23.0, 24.4), "wind_db": 0},
    {"name": "静稳多云", "sun_range": (2.6, 3.8), "temp_range": (22.0, 23.2), "wind_db": 0},
    {"name": "降温阵风", "sun_range": (4.2, 5.4), "temp_range": (21.5, 22.8), "wind_db": 4},
    {"name": "阴冷微雪", "sun_range": (1.8, 2.9), "temp_range": (21.6, 22.7), "wind_db": 2},
)

EXPOSURE_BOTTLENECKS = (
    ("首图点击到详情停留偏短", "补拍正午客厅至次卧连贯动线图，把次卧实测净宽标进户型图首屏"),
    ("户型图放大多但咨询追问少", "在房源首段补齐南北通风路径、厨房排烟改造情况与可看房时段"),
    ("收藏新增快但转约看偏慢", "周末开放固定两小时集中看房档，降低买方跨片区顺访的沟通门槛"),
    ("晚间浏览高但白天约看少", "补充傍晚亮灯与关窗实景图，并开放工作日晚间看房预约"),
    ("上档降价大房分流同价位点击", "在亮点首行突出近铁步行实测分钟数与满五税费省心优势，稳住通勤客"),
    ("老客回看户型图与详情页增多", "让维护经纪人对近两周回访超过两次的收藏客做一对一复看邀约"),
)

POLICY_THEMES = (
    ("商贷与组合贷批贷放款节奏", "买家付款方式涉及组合贷或商贷时，签约前先核对主办行最新面签与批贷排期"),
    ("卖旧买新个税退税核验窗口", "若自家同步准备换房买新，提前备齐原购房契税票据与网签时间节点"),
    ("连环单买方首付交割衔接期", "遇到需卖旧房凑首付的意向客，重点核实其前手买方批贷进度而非只听口头周期"),
    ("满五唯一与户口迁出履约约定", "进入议价阶段前先理清税费口径与户口迁出时限，可作为稳住实收价的谈判筹码"),
    ("银行评估成数与首付补差空间", "当评估成数趋严时，提醒贷款买方提前测算最高可贷额，避免签后卡在首付差额"),
    ("不动产过户号源与资金监管排期", "近期过户号源与面签档期紧凑，谈定价格后宜同步锁定网签及资金监管节点"),
)

COMMUNITY_THEMES = (
    "早高峰步行进地铁站口与安检排队实测",
    "晚间院内地面与地库停车周转及临停秩序",
    "冬日正午前后不同楼层南向采光进深与前排遮挡消退钟点",
    "临路楼栋与内院楼栋开窗、关闭双层中空窗分贝对比",
    "早晚高峰单元双梯候梯秒数与大件家具搬运动线",
    "小区对口入学材料咨询与周边托管接送动线",
    "社区北门与东门生鲜便民圈、快递驿站取件效率",
    "供暖季室内实测温度、门窗密封与厨房止逆阀排烟表现",
    "降温或微雪天气院内步道防滑、照明与门禁对讲响应",
    "周末联卖看房时段门岗登记与看房家庭进出衔接",
    "楼道公共空间整洁度、非机动车充电棚晚间空位情况",
    "周边园区午晚高峰外溢人流对社区出入口通行体感的影响",
)

BUYER_ARCHETYPES = (
    {"id": "b1", "tag": "科技园首套年轻夫妻", "finance": "商贷首套", "budget": 555, "focus": "近地铁与次卧书桌净宽", "stage": "已首访待复看"},
    {"id": "b2", "tag": "同片区卖一买一家庭", "finance": "连环换房", "budget": 560, "focus": "腾空交房宽限期与首付衔接", "stage": "线上追问交接期"},
    {"id": "b3", "tag": "父母助购重安静采光组", "finance": "高首付置换", "budget": 565, "focus": "午后日照进深与关窗隔音", "stage": "对比同档两套中"},
    {"id": "b4", "tag": "高校科研院所组合贷客", "finance": "组合贷", "budget": 548, "focus": "银行评估成数与满五税费", "stage": "收藏回看户型图"},
)


def _digest(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _rng(*parts) -> random.Random:
    return random.Random(_digest(list(parts)))


def _calendar_phase(dt) -> str:
    month = dt.month
    if month in (11, 12, 1):
        return "年末跨年信贷切换与冬至采光检验期"
    if month in (2, 3, 4):
        return "春季学片核验与园区年终入市期"
    if month in (5, 6, 7, 8):
        return "暑期刚需接棒与通风隔热检验期"
    return "金秋连环换房与年底前交割窗口期"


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


def _cluster_of(area_subj: dict) -> str:
    if area_subj.get("cluster") in CLUSTER_LABELS:
        return area_subj["cluster"]
    cid = area_subj["community_id"]
    if cid in ("huaqing", "metro", "bridge"):
        return "commute"
    if cid in ("scholar", "garden", "park"):
        return "academic_quiet"
    return "space_upgrade"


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


def _initial_macro(rng: random.Random, dt=None) -> dict:
    regime_idx = 1
    regime = CREDIT_REGIMES[regime_idx]
    loan_days = rng.randint(*regime["loan_range"])
    sentiment = rng.randint(54, 66)
    weekly_deals = rng.randint(68, 86)
    return {
        "regime_idx": regime_idx,
        "credit_regime": regime["name"],
        "valuation_pct": regime["val_pct"],
        "season_phase": _calendar_phase(dt) if dt else "年末跨年信贷切换与冬至采光检验期",
        "prev_sentiment": sentiment - rng.choice((-4, 4)),
        "sentiment_index": sentiment,
        "prev_weekly_deals": weekly_deals - rng.choice((-7, 6)),
        "district_weekly_deals": weekly_deals,
        "prev_loan_days": loan_days + rng.choice((-2, 2)),
        "loan_days": loan_days,
        "combo_days": loan_days + regime["combo_add"],
        "chain_gap_days": rng.randint(19, 27),
        "tax_check_days": rng.randint(4, 6),
        "transfer_lead_days": rng.randint(3, 6),
        "theme_idx": 0,
    }


def _initial_meso(pool: dict[str, dict], areas: dict[str, dict], stock: dict[str, dict], rng: random.Random) -> dict:
    communities = {}
    for cid, subj in sorted(areas.items()):
        c_items = [stock[k]["ask"] for k, r in pool.items() if r["community_id"] == cid and stock[k]["open"]]
        communities[cid] = {
            "cluster": _cluster_of(subj),
            "open_count": len(c_items),
            "median_ask": int(round(median(c_items))) if c_items else 550,
            "prev_heat": rng.randint(50, 66),
            "heat": rng.randint(52, 70),
            "visits": 0,
            "inflow_from_local": 0,
            "outflow_to_local": 0,
            "deals_count": 0,
        }
    core_n = sum(1 for v in stock.values() if v["open"] and 535 <= v["ask"] <= 575)
    return {
        "active_events": [
            {"event_idx": 0, "phase": 1},
            {"event_idx": 4, "phase": 2},
        ],
        "communities": communities,
        "price_bands": {
            "entry_count": sum(1 for v in stock.values() if v["open"] and v["ask"] < 535),
            "prev_core_count": max(1, core_n - 1),
            "core_count": core_n,
            "upper_count": sum(1 for v in stock.values() if v["open"] and v["ask"] > 575),
            "squeezed_down": 0,
        },
    }


def _initial_home_metrics(rng: random.Random) -> dict:
    views = rng.randint(122, 152)
    clicks = rng.randint(52, 74)
    impressions = rng.randint(680, 920)
    return {
        "impressions": impressions,
        "prev_views": views - rng.choice((-16, -11, 12, 18)),
        "views": views,
        "prev_clicks": clicks - rng.choice((-9, -6, 7, 11)),
        "clicks": clicks,
        "floorplan_views": max(18, int(views * 0.34)),
        "saves": rng.randint(5, 11),
        "inquiries": rng.randint(2, 5),
        "peer_avg_views": rng.randint(108, 138),
        "bottleneck_idx": 0,
    }


def _initial_micro(rng: random.Random) -> dict:
    w_idx = 0
    w = WEATHER_STATES[w_idx]
    return {
        "weather_idx": w_idx,
        "weather": w["name"],
        "sun_hours": round(rng.uniform(*w["sun_range"]), 1),
        "shade_note": "上午10:15后前排遮挡退至窗台以下，正午客厅进光充足",
        "noise_open_db": 55,
        "noise_closed_db": 36,
        "indoor_temp_c": round(rng.uniform(*w["temp_range"]), 1),
        "flue_note": "晚高峰做饭时段厨房止逆阀排烟顺畅无返味",
        "elevator_wait_sec": 44,
        "parking_free": 6,
    }


def _initial_buyers() -> list[dict]:
    return [dict(item, driver="常规看房跟进", offer_gap_wan=10 + i * 2) for i, item in enumerate(BUYER_ARCHETYPES)]


def _initial(seed: dict, start_as_of: str) -> dict:
    config, pool, areas, _, catalog = _catalog(seed)
    rng = _rng("init", seed["id"], catalog)
    stock = _initial_stock(pool, rng)
    dt = timestamp(start_as_of)
    hm = _initial_home_metrics(rng)
    macro = _initial_macro(rng, dt)
    meso = _initial_meso(pool, areas, stock, rng)
    micro = _initial_micro(rng)
    buyers = _initial_buyers()
    return {
        "version": config["version"],
        "catalog": catalog,
        "step": 0,
        "start": start_as_of,
        "as_of": start_as_of,
        "stock": stock,
        "people": _initial_people(config["households"], areas, rng),
        "changes": {},
        "moves": [],
        "deals": [],
        "window_deals": [],
        "focus": [],
        "macro": macro,
        "meso": meso,
        "micro": micro,
        "home_metrics": hm,
        "buyers": buyers,
        "scales": {},
    }


def _migrate_to_v3(seed: dict, old: dict) -> dict:
    config, pool, areas, _, catalog = _catalog(seed)
    if not set(old.get("stock") or {}).issubset(set(pool)):
        raise ValueError("模拟片区存档与本轮不符")
    rng = _rng("migrate-v3", seed["id"], catalog, old["step"])
    stock = _initial_stock(pool, rng)
    for k, prev_item in old["stock"].items():
        base_ask = pool[k]["ask"]
        cur_ask = int(prev_item["ask"])
        feat = prev_item.get("featured", 0)
        stock[k].update({
            "initial_ask": int(prev_item.get("initial_ask", base_ask)),
            "prev_ask": int(prev_item.get("prev_ask", cur_ask)),
            "ask": cur_ask,
            "open": bool(prev_item.get("open", True)),
            "featured": int(feat) if isinstance(feat, int) else 0,
            "listed_days": int(prev_item.get("listed_days", stock[k]["listed_days"])),
            "cuts": int(prev_item.get("cuts", 1 if cur_ask < base_ask else 0)),
            "cooldown": int(prev_item.get("cooldown", 0)),
            "closing": bool(prev_item.get("closing", False)),
        })
    people = _initial_people(config["households"], areas, rng, existing=old.get("people"))
    dt = timestamp(old["as_of"])
    base_macro = _initial_macro(rng, dt)
    if old.get("macro"):
        om = old["macro"]
        base_macro.update({
            "prev_loan_days": int(om.get("prev_loan_days", base_macro["prev_loan_days"])),
            "loan_days": int(om.get("loan_days", base_macro["loan_days"])),
            "combo_days": int(om.get("combo_days", base_macro["combo_days"])),
            "chain_gap_days": int(om.get("chain_gap_days", base_macro["chain_gap_days"])),
            "tax_check_days": int(om.get("tax_check_days", base_macro["tax_check_days"])),
            "theme_idx": int(om.get("theme_idx", 0)),
        })
    base_hm = _initial_home_metrics(rng)
    if old.get("home_metrics"):
        ohm = old["home_metrics"]
        for key in ("prev_views", "views", "prev_clicks", "clicks", "saves", "inquiries", "peer_avg_views", "bottleneck_idx"):
            if key in ohm:
                base_hm[key] = int(ohm[key])
        base_hm["floorplan_views"] = max(16, int(base_hm["views"] * 0.35))
        base_hm["impressions"] = max(480, int(base_hm["clicks"] * 12))
    base_buyers = _initial_buyers()
    if old.get("buyers"):
        for i, b in enumerate(old["buyers"][: len(base_buyers)]):
            base_buyers[i].update({k: v for k, v in b.items() if k in ("stage", "tag", "finance", "focus")})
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
        "window_deals": list(old.get("window_deals") or []),
        "focus": list(old.get("focus") or []),
        "macro": base_macro,
        "meso": old.get("meso") or _initial_meso(pool, areas, stock, rng),
        "micro": old.get("micro") or _initial_micro(rng),
        "home_metrics": base_hm,
        "buyers": base_buyers,
        "scales": dict(old.get("scales") or {}),
    }


def _ensure_nonzero_delta(prev_val: int, new_val: int, minimum: int, step: int = 3) -> int:
    if new_val != prev_val:
        return max(minimum, new_val)
    bumped = prev_val + step
    return bumped if bumped >= minimum else prev_val + abs(step)


def _active_meso_effects(meso: dict) -> tuple[dict[tuple[str, str], int], set[str], list[dict]]:
    """Compute meso-event preference boosts and cross-visit communities."""
    boosts: dict[tuple[str, str], int] = {}
    openhouse_cids: set[str] = set()
    descriptions: list[dict] = []
    for item in meso.get("active_events") or []:
        spec = MESO_EVENTS[item["event_idx"] % len(MESO_EVENTS)]
        phase = int(item.get("phase", 1))
        weight = 3 if phase == 2 else 2 if phase == 1 else 1
        for cid in spec["communities"]:
            boosts[(cid, spec["boost_want"])] = boosts.get((cid, spec["boost_want"]), 0) + weight
            if spec["id"] == "joint-openhouse":
                openhouse_cids.add(cid)
        descriptions.append({
            "id": spec["id"],
            "title": spec["title"],
            "cluster": spec["cluster"],
            "cluster_label": CLUSTER_LABELS[spec["cluster"]],
            "communities": list(spec["communities"]),
            "phase": phase,
            "phase_label": spec["phases"][(phase - 1) % len(spec["phases"])],
        })
    return boosts, openhouse_cids, descriptions


def _fit(person: dict, home: dict, ask: int, macro: dict, meso_boosts: dict[tuple[str, str], int]) -> int:
    gap = person["budget"] - ask
    if gap < 0:
        return -99
    # Tight bank valuation penalizes stretched loan/combo buyers near their max budget
    if person.get("finance") in ("商贷首套", "组合贷") and macro.get("valuation_pct", 96) <= 94 and gap < 12:
        return -99
    score = 9 - min(6, gap // 18)
    cid = home["community_id"]
    if cid == person["area"]:
        score += 3
    if home["advantage"] == person["want"]:
        score += 5
    if home["cost"] == person["want"]:
        score -= 4
    score += meso_boosts.get((cid, person["want"]), 0)
    if person.get("finance") == "连环换房" and home["cost"] in ("交付较晚", "连环换房", "租约未满"):
        score += 2
    if person.get("finance") == "高首付置换" and home["advantage"] in ("安静", "采光好", "次卧方正", "电梯适老"):
        score += 2
    return score


def _pick_focus(
    pool: dict[str, dict],
    stock: dict[str, dict],
    moves: list[dict],
    changes: dict,
    deals: list[dict],
    step: int,
    items: list[str],
) -> str:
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


def _advance_macro(old_macro: dict, prev_deals_n: int, prev_cuts_n: int, dt, rng: random.Random) -> dict:
    regime_idx = int(old_macro.get("regime_idx", 1)) % len(CREDIT_REGIMES)
    if rng.random() < 0.28:
        regime_idx = (regime_idx + rng.choice((-1, 1))) % len(CREDIT_REGIMES)
    regime = CREDIT_REGIMES[regime_idx]

    prev_loan = int(old_macro.get("loan_days", 10))
    lo, hi = regime["loan_range"]
    target_loan = rng.randint(lo, hi)
    raw_loan = prev_loan + (1 if target_loan > prev_loan else -1 if target_loan < prev_loan else rng.choice((-1, 1)))
    loan_days = _ensure_nonzero_delta(prev_loan, max(6, min(18, raw_loan)), 6, 1)
    combo_days = max(loan_days + 5, min(28, loan_days + regime["combo_add"] + rng.choice((-1, 0, 1))))
    val_pct = max(92, min(99, regime["val_pct"] + rng.choice((-1, 0, 1))))

    prev_sent = int(old_macro.get("sentiment_index", 58))
    weekend_lift = 3 if dt.weekday() >= 4 else -1
    deal_lift = min(5, prev_deals_n * 2) - min(4, prev_cuts_n // 3)
    regime_lift = int(round(regime["impulse"] * 30))
    raw_sent = max(36, min(86, prev_sent + deal_lift + weekend_lift + regime_lift + rng.choice((-3, -1, 2, 3))))
    sentiment = _ensure_nonzero_delta(prev_sent, raw_sent, 36, 2)

    prev_weekly = int(old_macro.get("district_weekly_deals", 74))
    raw_weekly = max(44, min(124, int(round(40 + sentiment * 0.72 + rng.choice((-6, -3, 4, 7))))))
    weekly_deals = _ensure_nonzero_delta(prev_weekly, raw_weekly, 44, 4)

    chain_gap = max(14, min(35, int(old_macro.get("chain_gap_days", 22)) + (2 if loan_days > 12 else -1) + rng.choice((-1, 0, 1))))
    tax_days = max(3, min(8, int(old_macro.get("tax_check_days", 5)) + rng.choice((-1, 0, 1))))
    transfer_days = max(2, min(7, int(old_macro.get("transfer_lead_days", 4)) + (1 if weekly_deals > 88 else 0) + rng.choice((-1, 0, 1))))

    return {
        "regime_idx": regime_idx,
        "credit_regime": regime["name"],
        "credit_impulse": regime["impulse"],
        "valuation_pct": val_pct,
        "season_phase": _calendar_phase(dt),
        "prev_sentiment": prev_sent,
        "sentiment_index": sentiment,
        "prev_weekly_deals": prev_weekly,
        "district_weekly_deals": weekly_deals,
        "prev_loan_days": prev_loan,
        "loan_days": loan_days,
        "combo_days": combo_days,
        "chain_gap_days": chain_gap,
        "tax_check_days": tax_days,
        "transfer_lead_days": transfer_days,
        "theme_idx": (int(old_macro.get("theme_idx", 0)) + 1) % len(POLICY_THEMES),
    }


def _advance_meso_events(old_meso: dict, step: int, rng: random.Random) -> list[dict]:
    prior = old_meso.get("active_events") or [{"event_idx": 0, "phase": 1}, {"event_idx": 4, "phase": 2}]
    updated: list[dict] = []
    used_indices = {int(x["event_idx"]) % len(MESO_EVENTS) for x in prior}
    for slot_i, item in enumerate(prior[:2]):
        idx = int(item["event_idx"]) % len(MESO_EVENTS)
        phase = int(item.get("phase", 1))
        if phase < 3:
            updated.append({"event_idx": idx, "phase": phase + 1})
        else:
            candidates = [
                i for i in range(len(MESO_EVENTS))
                if i not in used_indices and MESO_EVENTS[i]["cluster"] != MESO_EVENTS[idx]["cluster"]
            ] or [i for i in range(len(MESO_EVENTS)) if i not in used_indices]
            nxt = candidates[(step + slot_i) % len(candidates)]
            used_indices.add(nxt)
            updated.append({"event_idx": nxt, "phase": 1})
    return updated


def _advance_micro_climate(old_micro: dict, dt, rng: random.Random) -> dict:
    w_idx = int(old_micro.get("weather_idx", 0)) % len(WEATHER_STATES)
    if rng.random() < 0.36:
        w_idx = (w_idx + rng.choice((1, 2))) % len(WEATHER_STATES)
    w = WEATHER_STATES[w_idx]
    sun_hours = round(rng.uniform(*w["sun_range"]), 1)
    hour = dt.hour
    rush = hour in (8, 20)
    noise_open = 56 + (4 if rush else 0) + w["wind_db"] + rng.randint(-1, 2)
    noise_closed = 35 + (2 if rush else 0) + rng.randint(0, 2)
    temp_c = round(rng.uniform(*w["temp_range"]), 1)
    elev_sec = (54 if rush else 38) + rng.randint(-4, 14)
    parking_free = (3 if hour in (3, 20) else 8) + rng.randint(0, 3)

    if sun_hours >= 4.8:
        shade_note = f"{w['name']}，上午10:10后前排遮挡退至窗台下，13:00至15:15主卧与客厅斜阳进深充足"
    elif sun_hours >= 3.2:
        shade_note = f"{w['name']}，正午前后有约{sun_hours}小时柔和采光，次卧需补开暖光灯看细节"
    else:
        shade_note = f"{w['name']}散射光为主，适合带买方重点核验室内照明布局、供暖体感与门窗气密性"

    flue_note = (
        "阵风天气下厨房止逆阀密闭无倒灌、双层窗锁紧无风哨声"
        if w["wind_db"] >= 2
        else "晚高峰做饭时段厨房排烟顺畅无串味，南北开窗5分钟即可完成对流换气"
    )
    return {
        "weather_idx": w_idx,
        "weather": w["name"],
        "slot_hour": hour,
        "sun_hours": sun_hours,
        "shade_note": shade_note,
        "noise_open_db": noise_open,
        "noise_closed_db": noise_closed,
        "noise_drop_db": noise_open - noise_closed,
        "indoor_temp_c": temp_c,
        "flue_note": flue_note,
        "elevator_wait_sec": elev_sec,
        "parking_free": parking_free,
    }


def _advance_buyers(
    old_buyers: list[dict],
    macro: dict,
    meso_bands: dict,
    micro: dict,
    step: int,
) -> list[dict]:
    """Propagate Macro credit/chain, Meso price-band squeeze, and Micro climate into the 4 own-home buyer households."""
    stage_cycle = ("收藏回看户型图", "线上追问交接期", "已约本周末实测", "已首访待复看", "复看核对采光尺寸", "试探付款与腾空条件")
    updated = []
    squeezed = int(meso_bands.get("squeezed_down", 0))
    for idx, b in enumerate(old_buyers):
        cur_stage = b.get("stage", stage_cycle[0])
        pos = stage_cycle.index(cur_stage) if cur_stage in stage_cycle else idx % len(stage_cycle)
        advance_step = 1 if (step + idx) % 2 == 0 else 0
        next_stage = stage_cycle[(pos + advance_step) % len(stage_cycle)]
        fid = b["id"]
        if fid == "b1":
            driver = (
                f"受大环境「{macro['credit_regime']}」（商贷{macro['loan_days']}个工作日）带动，加快核对早高峰地铁步行分钟与次卧书桌净宽"
                if macro["loan_days"] <= 10
                else f"大环境商贷放款约{macro['loan_days']}个工作日，想先复测次卧1.5米床加书桌余量再定出价节奏"
            )
            gap = 7 if macro["loan_days"] <= 10 else 11
        elif fid == "b2":
            driver = (
                f"受连环单首付衔接期约{macro['chain_gap_days']}个工作日影响，希望确认能否用60至75天腾空交接期换取稳健报价"
            )
            gap = 8 + (3 if macro["chain_gap_days"] >= 24 else 0)
        elif fid == "b3":
            if squeezed > 0:
                driver = (
                    f"中环境有{squeezed}套原高价大房降入535至575万档，正拿本房{micro['sun_hours']}小时日照与关窗{micro['noise_closed_db']}分贝静音做横比"
                )
            else:
                driver = (
                    f"关注小环境「{micro['weather']}」下午后{micro['sun_hours']}小时日照、室内{micro['indoor_temp_c']}℃供暖与候梯{micro['elevator_wait_sec']}秒体验"
                )
            gap = 6 + min(6, squeezed * 2)
        else:
            driver = (
                f"大环境银行评估成数约{macro['valuation_pct']}%、组合贷约{macro['combo_days']}个工作日，重点核算满五税费与留存家电折价"
            )
            gap = 9 + (4 if macro["valuation_pct"] <= 94 else 1)
        updated.append({
            **b,
            "stage": next_stage,
            "driver": driver,
            "offer_gap_wan": gap,
        })
    return updated


def advance(seed: dict, previous: dict | None, at) -> dict:
    """Advance the three-scale (Macro × Meso × Micro) coupled world by one slot."""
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
            old = _migrate_to_v3(seed, old)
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
    rng = _rng("step-v3", seed["id"], original, step, as_of)

    # 1. Advance Macro-Environment (with bottom-up feedback from last window's deals & price cuts)
    prev_deals_n = len(state.get("window_deals") or [])
    prev_cuts_n = sum(1 for c in (state.get("changes") or {}).values() if c.get("delta", 0) < 0)
    macro = _advance_macro(state.get("macro") or _initial_macro(rng, dt), prev_deals_n, prev_cuts_n, dt, rng)

    # 2. Advance Meso-Environment Active Events (3-phase lifecycle)
    old_meso = state.get("meso") or _initial_meso(pool, areas, state["stock"], rng)
    active_meso_events = _advance_meso_events(old_meso, step, rng)
    meso_boosts, openhouse_cids, meso_event_views = _active_meso_effects({"active_events": active_meso_events})

    # 3. Advance 60-Listing Inventory (modulated by Macro sentiment & Meso cluster heat)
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
    cut_bias = (-10, -8, -6, -4, -3, 3) if macro["sentiment_index"] < 56 else (-8, -5, -4, -3, 3, 5)
    for k in sorted(stock):
        item = stock[k]
        if not item["open"]:
            if item["cooldown"] == 0 and rng.random() < 0.46:
                fresh_ask = max(480, pool[k]["ask"] + rng.choice((-8, -4, 0, 4, 6)))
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
        reprice_prob = 0.18 if item["listed_days"] > 65 else 0.14
        if rng.random() < reprice_prob:
            delta = rng.choice(cut_bias)
            price = max(470, item["ask"] + delta)
            if price != item["ask"]:
                item["prev_ask"] = item["ask"]
                item["ask"] = price
                if delta < 0:
                    item["cuts"] += 1
                changes[k] = {"before": item["prev_ask"], "after": price, "delta": price - item["prev_ask"]}

    # 4. Advance 96 Heterogeneous Buyer Households (coupled to Macro credit/chain + Meso events)
    active = [k for k, v in sorted(stock.items()) if v["open"]]
    overnight = dt.hour == 8
    people = []
    moves = []
    new_deals = []
    deal_claimed: set[str] = set()
    credit_impulse = float(macro.get("credit_impulse", 0.0))

    for person in state["people"]:
        history = {k: v for k, v in person["history"].items() if stock.get(k, {}).get("open")}
        finance = person.get("finance") or FINANCE_TYPES[0]
        ranked = sorted(
            (k for k in active if k not in deal_claimed and _fit(person, pool[k], stock[k]["ask"], macro, meso_boosts) >= 4),
            key=lambda k: (-_fit(person, pool[k], stock[k]["ask"], macro, meso_boosts), stock[k]["ask"], k),
        )
        prev_local = [
            k for k, stage in history.items()
            if pool[k]["community_id"] == local and stage in ("到访", "复看", "书面出价")
        ]
        prev_other = [
            k for k, stage in history.items()
            if pool[k]["community_id"] != local and stage in ("到访", "复看", "书面出价")
        ]
        target = person.get("target")
        move_prob = 0.78 + (credit_impulse if finance in ("商贷首套", "组合贷") else 0.0)
        if ranked and rng.random() < max(0.62, min(0.88, move_prob)):
            # Joint open-house meso event increases cross-community comparison breadth
            explore_top = 5 if (openhouse_cids and rng.random() < 0.45) else 3
            pick = ranked[0] if len(ranked) == 1 or rng.random() < 0.62 else rng.choice(ranked[:explore_top])
            prior = history.get(pick)
            roll = rng.random()
            action = None
            if prior is None:
                action = "咨询" if (overnight or roll < 0.54) else "约看"
                history[pick] = action
            elif prior == "咨询":
                action = "约看"
                history[pick] = action
            elif prior == "约看":
                if roll < 0.17:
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
                withdraw_prob = 0.30 if (finance == "连环换房" and macro["chain_gap_days"] >= 25) else 0.24
                if roll < 0.25 and sum(x["open"] and not x["closing"] for x in stock.values()) > 48:
                    deal_gap = rng.choice((4, 6, 8, 10)) if macro["sentiment_index"] < 56 else rng.choice((2, 4, 5, 7))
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
                elif roll < 0.25 + withdraw_prob:
                    history[pick] = "复看"
                    action = "撤回出价"

            if action is not None:
                switched_from = None
                if prev_local and pool[pick]["community_id"] != local and pick not in prev_local:
                    switched_from = prev_local[0]
                elif prev_other and pool[pick]["community_id"] == local and pick not in prev_other:
                    switched_from = prev_other[0]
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

    # 5. Aggregate Meso-Environment Matrix (9 communities, 3 clusters, 3 price bands & downward squeeze)
    old_comms = (old_meso.get("communities") or {})
    communities = {}
    for cid, subj in sorted(areas.items()):
        c_open = [k for k in active if pool[k]["community_id"] == cid]
        c_asks = [stock[k]["ask"] for k in c_open]
        c_moves = [m for m in moves if pool[m["subject"]]["community_id"] == cid]
        c_visits = sum(1 for m in c_moves if m["action"] in ("到访", "复看", "书面出价"))
        inflow = sum(
            1 for m in c_moves
            if cid != local and m.get("switched_from") and pool[m["switched_from"]]["community_id"] == local
        )
        outflow = sum(
            1 for m in moves
            if pool[m["subject"]]["community_id"] == local
            and m.get("switched_from")
            and pool[m["switched_from"]]["community_id"] == cid
        )
        c_deals = sum(1 for d in new_deals if d["community_id"] == cid)
        prev_h = int((old_comms.get(cid) or {}).get("heat", 58))
        raw_h = max(32, min(92, 42 + c_visits * 6 + c_deals * 8 + len(c_moves) * 2 + (macro["sentiment_index"] - 55) // 3))
        communities[cid] = {
            "cluster": _cluster_of(subj),
            "open_count": len(c_open),
            "median_ask": int(round(median(c_asks))) if c_asks else 550,
            "prev_heat": prev_h,
            "heat": raw_h,
            "visits": c_visits,
            "inflow_from_local": inflow,
            "outflow_to_local": outflow,
            "deals_count": c_deals,
        }

    entry_n = sum(1 for k in active if stock[k]["ask"] < 535)
    core_n = sum(1 for k in active if 535 <= stock[k]["ask"] <= 575)
    upper_n = sum(1 for k in active if stock[k]["ask"] > 575)
    prev_core_n = int((old_meso.get("price_bands") or {}).get("core_count", max(1, core_n - 1)))
    squeezed_down = sum(
        1 for k in active
        if stock[k]["initial_ask"] > 575 and 535 <= stock[k]["ask"] <= 575
    )
    meso = {
        "active_events": active_meso_events,
        "event_views": meso_event_views,
        "communities": communities,
        "price_bands": {
            "entry_count": entry_n,
            "prev_core_count": prev_core_n,
            "core_count": core_n,
            "upper_count": upper_n,
            "squeezed_down": squeezed_down,
        },
    }

    # 6. Advance Micro-Environment (Weather × Building Micro-Climate × 6-Stage Funnel × 4 Buyer Households)
    micro = _advance_micro_climate(state.get("micro") or _initial_micro(rng), dt, rng)

    old_hm = state.get("home_metrics") or _initial_home_metrics(rng)
    prev_views = int(old_hm["views"])
    sentiment_push = (macro["sentiment_index"] - 58) // 2
    squeeze_drag = -min(10, squeezed_down * 3)
    raw_views = prev_views + sentiment_push + squeeze_drag + rng.choice((-18, -11, 9, 15, 23))
    views = _ensure_nonzero_delta(prev_views, max(84, min(228, raw_views)), 84, 11)
    prev_clicks = int(old_hm["clicks"])
    raw_clicks = max(30, min(116, int(views * rng.uniform(0.38, 0.51))))
    clicks = _ensure_nonzero_delta(prev_clicks, raw_clicks, 30, 6)
    impressions = max(520, min(1680, int(clicks * rng.uniform(10.5, 14.2))))
    floorplan_views = max(18, min(views - 10, int(views * rng.uniform(0.31, 0.44))))
    saves = max(3, min(19, int(clicks * rng.uniform(0.11, 0.21))))
    inquiries = max(1, min(9, int(saves * rng.uniform(0.32, 0.62))))
    peer_avg_views = max(80, min(205, views + rng.choice((-21, -13, -7, 8, 14, 22))))
    b_idx = (
        4 if squeezed_down >= 2 and step % 3 == 0
        else (int(old_hm.get("bottleneck_idx", 0)) + 1 + rng.randint(0, 1)) % len(EXPOSURE_BOTTLENECKS)
    )
    home_metrics = {
        "impressions": impressions,
        "prev_views": prev_views,
        "views": views,
        "prev_clicks": prev_clicks,
        "clicks": clicks,
        "floorplan_views": floorplan_views,
        "saves": saves,
        "inquiries": inquiries,
        "peer_avg_views": peer_avg_views,
        "bottleneck_idx": b_idx,
    }

    buyers = _advance_buyers(
        state.get("buyers") or _initial_buyers(),
        macro,
        meso["price_bands"],
        micro,
        step,
    )

    local_pool = [k for k in active if pool[k]["community_id"] == local]
    nearby_pool = [k for k in active if pool[k]["community_id"] != local]
    focus = [
        _pick_focus(pool, stock, moves, changes, new_deals, step, local_pool),
        _pick_focus(pool, stock, moves, changes, new_deals, step, nearby_pool),
    ]

    deals = (list(state.get("deals") or []) + new_deals)[-20:]
    scales = {
        "macro": {
            "season": macro["season_phase"],
            "credit_regime": macro["credit_regime"],
            "sentiment_index": macro["sentiment_index"],
            "loan_days": macro["loan_days"],
            "valuation_pct": macro["valuation_pct"],
            "district_weekly_deals": macro["district_weekly_deals"],
        },
        "meso": {
            "active_events": [f"{e['title']}（{e['phase_label']}）" for e in meso_event_views],
            "price_bands": meso["price_bands"],
            "local_heat": communities[local]["heat"],
            "cross_outflow": sum(c["inflow_from_local"] for k, c in communities.items() if k != local),
            "cross_inflow": sum(c["outflow_to_local"] for k, c in communities.items() if k != local),
        },
        "micro": {
            "weather": micro["weather"],
            "sun_hours": micro["sun_hours"],
            "noise_closed_db": micro["noise_closed_db"],
            "indoor_temp_c": micro["indoor_temp_c"],
            "views": home_metrics["views"],
            "lead_buyer": f"{buyers[step % len(buyers)]['tag']}（{buyers[step % len(buyers)]['stage']}）",
        },
    }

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
        "macro": macro,
        "meso": meso,
        "micro": micro,
        "home_metrics": home_metrics,
        "buyers": buyers,
        "scales": scales,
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
        "reference": f"三层耦合模拟面板/{eid}",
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


def _macro_climate_pair(state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    """Macro-scale (大环境) sector heat, weekly signings, and supply-demand momentum."""
    macro = state["macro"]
    counts = _counts(state["moves"])
    active = sum(v["open"] for v in state["stock"].values())
    cuts_n = sum(1 for c in state["changes"].values() if c["delta"] < 0)
    rows = [
        ("统计时段", window, ""),
        ("时令阶段", macro["season_phase"], ""),
        ("信贷审批状态", macro["credit_regime"], ""),
        ("上期海淀片区周网签参考", macro["prev_weekly_deals"], "套"),
        ("本期海淀片区周网签参考", macro["district_weekly_deals"], "套"),
        ("样本池在售总量", active, "套"),
        ("本轮下调挂牌房源", cuts_n, "套"),
        ("样本池实测到访与复看", counts["到访"] + counts["复看"], "组"),
        ("样本池书面出价与成交", counts["书面出价"] + counts["谈妥成交"], "组"),
    ]
    comparison = (
        {
            "caption": "海淀片区两期周网签参考量",
            "before": "f4",
            "after": "f5",
            "before_label": "上一统计期",
            "after_label": "本统计期",
        }
        if macro["prev_weekly_deals"] != macro["district_weekly_deals"]
        else None
    )
    return _pair(
        f"{prefix}-macro",
        "district",
        "市场",
        "卖房策略",
        "卖房策略",
        "macro_market_regime",
        "大环境供需温度",
        "海淀北部及中关村板块宏观供需跟踪表",
        state["as_of"],
        rows,
        ["大环境网签与活跃度反映板块整体冷暖，具体到本房报价仍需结合同院楼层采光与竞品挤压判断"],
        comparison=comparison,
        positive=macro["district_weekly_deals"] > macro["prev_weekly_deals"],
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
    cid = home["community_id"]
    comm_state = ((state.get("meso") or {}).get("communities") or {}).get(cid) or {}
    cluster_label = CLUSTER_LABELS.get(comm_state.get("cluster", ""), "同片区对照簇")
    meso_hit = next(
        (e for e in ((state.get("meso") or {}).get("event_views") or []) if cid in e["communities"]),
        None,
    )

    rows: list[tuple] = [
        ("统计时段", window, ""),
        ("所属片区簇", cluster_label if scope == "市场" else "本小区同院直接对照", ""),
        ("突出条件", home["advantage"], ""),
        ("主要顾虑", home["cost"], ""),
    ]
    if meso_hit and scope == "市场":
        rows.append(("片区中观背景", f"{meso_hit['title']}（{meso_hit['phase_label']}）", ""))

    comparison = None
    event_type = "peer_activity"
    label = "小环境同院竞品" if scope == "房源" else "中环境跨盘竞品"
    before_idx = len(rows) + 1
    after_idx = len(rows) + 2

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
                "before": f"f{before_idx}",
                "after": f"f{after_idx}",
                "before_label": "成交前挂牌",
                "after_label": "谈妥成交价",
            }
        label = "同院成交样本" if scope == "房源" else "中环境成交样本"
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
            "before": f"f{before_idx}",
            "after": f"f{after_idx}",
            "before_label": "调价前挂牌",
            "after_label": "最新挂牌价",
        }
        if change["after"] < change["before"]:
            event_type = "price_reduction"
            label = "同院竞品调价" if scope == "房源" else "替代盘调价"
    else:
        rows.extend([
            ("当前挂牌价", stock_item["ask"], "万"),
            ("与本房报价差额", abs(stock_item["ask"] - mine_ask), "万"),
            ("本轮新增咨询与约看", counts["咨询"] + counts["约看"], "组"),
            ("本轮实测到访与复看", counts["到访"] + counts["复看"], "组"),
            ("在跟进意向家庭", active_holders, "组"),
        ])
        if switched:
            rows.append(("跨小区转看家庭", switched, "组"))
        elif counts["书面出价"]:
            rows.append(("本轮书面出价", counts["书面出价"], "组"))

    area_name = areas[cid]["label"]
    unknowns = (
        ["买方后续批贷与过户交割进度仍在推进中"]
        if deal
        else ["记录反映该套房源看房家庭在具体条件间的取舍，需结合本房楼层采光与交房期对照核验"]
    )
    return _pair(
        eid,
        listing,
        scope,
        "相似房动态",
        "相似房竞争",
        event_type,
        label,
        f"{area_name}房源微观与中观对照记录",
        state["as_of"],
        rows,
        unknowns,
        comparison=comparison,
    )


def _strategy_pair(seed: dict, pool: dict[str, dict], local: str, state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    """Meso-scale (中环境) three-tier price band squeeze & cross-cluster flow diagnosis for `mine`."""
    mine = next(r for r in seed["subjects"] if r["id"] == seed["home_id"])
    mine_ask = int(mine.get("ask", 549))
    meso = state.get("meso") or {}
    bands = meso.get("price_bands") or {}
    comms = meso.get("communities") or {}
    active = [k for k, v in state["stock"].items() if v["open"]]
    same_band = [k for k in active if 535 <= state["stock"][k]["ask"] <= 575]
    local_open = [k for k in active if pool[k]["community_id"] == local]
    squeezed = int(bands.get("squeezed_down", 0))
    moves = state["moves"]
    band_visits = sum(
        1 for m in moves
        if m["subject"] in same_band and m["action"] in ("到访", "复看", "书面出价")
    )
    outflow = sum(c.get("inflow_from_local", 0) for k, c in comms.items() if k != local)
    inflow = sum(c.get("outflow_to_local", 0) for k, c in comms.items() if k != local)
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
        ("535万以下上车档在售", int(bands.get("entry_count", 12)), "套"),
        ("535至575万本房同档在售", len(same_band), "套"),
        ("575万以上改善档在售", int(bands.get("upper_count", 18)), "套"),
        ("原高价房降入本档挤压套数", squeezed, "套"),
        ("华清嘉园本院在售对照", len(local_open), "套"),
        ("同档位本轮到访与复看", band_visits, "组"),
        ("本院与周边互转比价家庭", outflow + inflow, "组"),
    ]
    return _pair(
        f"{prefix}-strategy",
        seed["home_id"],
        "房源",
        "卖房策略",
        "卖房策略",
        "meso_band_squeeze",
        "中环境价格带挤压诊断",
        "片区三档价格梯队与跨簇客流挤压诊断表",
        state["as_of"],
        rows,
        ["买方在降价大户型与本房近铁低税费之间的最终倾向，需结合本房复看家庭的议价条件逐户验证"],
    )


def _exposure_pair(seed: dict, state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    """Micro-scale (小环境) six-stage online funnel & listing display experiment on `mine`."""
    hm = state["home_metrics"]
    bottleneck, tip = EXPOSURE_BOTTLENECKS[hm["bottleneck_idx"] % len(EXPOSURE_BOTTLENECKS)]
    rows = [
        ("统计时段", window, ""),
        ("本窗口推荐流曝光", hm["impressions"], "次"),
        ("上一窗口详情页浏览", hm["prev_views"], "次"),
        ("本窗口详情页浏览", hm["views"], "次"),
        ("本窗口首图点击", hm["clicks"], "次"),
        ("户型图放大查看", hm["floorplan_views"], "次"),
        ("同院同户型均浏览", hm["peer_avg_views"], "次"),
        ("新增收藏家庭", hm["saves"], "组"),
        ("线上追问咨询", hm["inquiries"], "组"),
        ("当前微漏斗卡点", bottleneck, ""),
        ("展示实验建议抓手", tip, ""),
    ]
    comparison = (
        {
            "caption": "本房详情页两期浏览变化",
            "before": "f3",
            "after": "f4",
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
        "小环境展示漏斗诊断",
        "本房六级线上曝光点击与咨询漏斗记录",
        state["as_of"],
        rows,
        ["调整首图动线或首段亮点后对线下实测约看的转化拉动，需跟踪下一窗口数据核实"],
        comparison=comparison,
        positive=hm["views"] > hm["prev_views"] and hm["views"] >= hm["peer_avg_views"],
    )


def _policy_pair(state: dict, prefix: str, window: str) -> tuple[dict, dict]:
    """Macro-scale (大环境) credit regime, valuation ratio, tax & settlement cycle record."""
    macro = state["macro"]
    theme_title, theme_action = POLICY_THEMES[macro["theme_idx"] % len(POLICY_THEMES)]
    rows = [
        ("统计时段", window, ""),
        ("大环境信贷体制", macro["credit_regime"], ""),
        ("本期重点履约议题", theme_title, ""),
        ("银行常见评估成数比例", macro["valuation_pct"], "%"),
        ("上期商贷批贷至放款", macro["prev_loan_days"], "个工作日"),
        ("本期商贷批贷至放款", macro["loan_days"], "个工作日"),
        ("本期组合贷面签至放款", macro["combo_days"], "个工作日"),
        ("连环单首付常见衔接期", macro["chain_gap_days"], "个工作日"),
        ("换房退税与过户核验期", macro["tax_check_days"], "个工作日"),
        ("不动产过户预约排期", macro["transfer_lead_days"], "个工作日"),
        ("签约前核对要点", theme_action, ""),
    ]
    comparison = (
        {
            "caption": "商贷批贷至放款周期变化",
            "before": "f5",
            "after": "f6",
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
        "大环境信贷与过户窗口",
        "海淀片区按揭评估、放款与过户履约跟踪表",
        state["as_of"],
        rows,
        ["各主办支行对买方征信、流水与房龄折算细则存在个案差异，签约前需按买方实际申请行逐单核对"],
        comparison=comparison,
        positive=macro["loan_days"] < macro["prev_loan_days"],
    )


def observations(seed: dict, state: dict, prefix: str, *, count: int = 5) -> list[tuple[dict, dict]]:
    """Project coupled Macro × Meso × Micro state into `(event, source)` pairs."""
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
    if count <= 8:
        return [
            local_pair,
            nearby_pair,
            _strategy_pair(seed, pool, local, state, prefix, window),
            _exposure_pair(seed, state, prefix, window),
            _policy_pair(state, prefix, window),
        ]
    return [
        _policy_pair(state, prefix, window),
        _macro_climate_pair(state, prefix, window),
        _strategy_pair(seed, pool, local, state, prefix, window),
        nearby_pair,
        local_pair,
        _exposure_pair(seed, state, prefix, window),
    ]


def _select_communities(
    areas: dict[str, dict],
    local: str,
    step: int,
    needed: int,
    meso: dict | None = None,
) -> list[tuple[str, str]]:
    event_cids = [
        cid
        for ev in ((meso or {}).get("event_views") or [])
        for cid in ev["communities"]
        if cid != local and cid in areas
    ]
    others = [areas[k] for k in sorted(areas) if k != local]
    rotated = [others[(step + i) % len(others)] for i in range(len(others))]
    if event_cids:
        prioritized_cid = event_cids[step % len(event_cids)]
        rotated = [areas[prioritized_cid]] + [a for a in rotated if a["community_id"] != prioritized_cid]
    if needed <= 1:
        pick = areas[local] if step % 2 == 0 else rotated[0]
        return [(pick["id"], "片区" if pick["community_id"] == local else "市场")]
    chosen = [(areas[local]["id"], "片区")]
    for area in rotated[: needed - 1]:
        chosen.append((area["id"], "市场"))
    return chosen


def context_brief(seed: dict, state: dict) -> str:
    macro = state["macro"]
    meso = state["meso"]
    micro = state["micro"]
    bands = meso["price_bands"]
    meso_events = meso.get("event_views") or []
    meso_line = "；".join(f"{e['title']}（{e['phase_label']}）" for e in meso_events) or "片区跨盘常规比选"
    buyers = state.get("buyers") or _initial_buyers()
    lead_buyer = buyers[state["step"] % len(buyers)]
    backup_buyer = buyers[(state["step"] + 1) % len(buyers)]
    local_theme = COMMUNITY_THEMES[state["step"] % len(COMMUNITY_THEMES)]

    return (
        f" 【大环境 Macro】当前处于「{macro['season_phase']}」，信贷体制为「{macro['credit_regime']}」"
        f"（商贷批贷放款{macro['loan_days']}个工作日、组合贷{macro['combo_days']}个工作日、银行评估成数约{macro['valuation_pct']}%、"
        f"连环单首付衔接期约{macro['chain_gap_days']}个工作日），海淀片区周网签参考{macro['district_weekly_deals']}套（情绪指数{macro['sentiment_index']}）。"
        f" 【中环境 Meso】9大微片区三大功能簇在售{sum(v['open'] for v in state['stock'].values())}套，"
        f"本房所在的535至575万核心交锋档在售{bands['core_count']}套（其中{bands['squeezed_down']}套由原高价大房降价下探形成挤压）；"
        f"当前持续演进的片区中观事件：{meso_line}。模拟周边社区事件（scope 为「市场」，channel 用「小区生活」或「相似房动态」）时，"
        "请紧扣上述中观片区事件在对应社区引发的通勤、看房动线、学片核验或跨盘比选实况。"
        f" 【小环境 Micro】本院当前天气「{micro['weather']}」，本栋南向实测有效日照约{micro['sun_hours']}小时（{micro['shade_note']}），"
        f"开窗{micro['noise_open_db']}分贝/关闭中空窗{micro['noise_closed_db']}分贝，室内供暖{micro['indoor_temp_c']}℃，"
        f"单元高峰候梯约{micro['elevator_wait_sec']}秒，晚间院内可协调临停位{micro['parking_free']}个（{micro['flue_note']}）。"
        f"模拟本小区事件（subject_id 为 community，channel 用「小区生活」）时，结合「{local_theme}」与上述本栋微气候实测细节展开，避开旧围挡复读。"
        f" 【本房买家跨层博弈】主跟进{lead_buyer['tag']}（{lead_buyer['finance']}，阶段「{lead_buyer['stage']}」，"
        f"受跨层驱动：{lead_buyer['driver']}）；次跟进{backup_buyer['tag']}（{backup_buyer['driver']}）。"
        "模拟本房事件（subject_id 为 mine，channel 用「买家带看」）请具体体现大环境信贷、中环境竞品挤压与小环境现场实测对买家反馈和议价条件的联动影响。"
    )


def plan_window(seed: dict, state: dict, prefix: str, fixed_action: bool, *, count: int = 5) -> dict:
    _, areas, local = layout(seed)
    records = observations(seed, state, prefix, count=count)
    remaining = max(1, count - len(records) - (1 if fixed_action else 0))

    targets: dict[str, str] = {}
    if not fixed_action and remaining >= 2:
        targets[seed["home_id"]] = "房源"
        for cid, scope in _select_communities(areas, local, state["step"], remaining - 1, state.get("meso")):
            targets[cid] = scope
    else:
        for cid, scope in _select_communities(areas, local, state["step"], remaining, state.get("meso")):
            targets[cid] = scope

    return {
        "prefix": prefix,
        "start": state["start"],
        "as_of": state["as_of"],
        "step": state["step"],
        "meso_events": (state.get("meso") or {}).get("event_views") or [],
        "micro": state.get("micro") or {},
        "buyers": state.get("buyers") or [],
        "records": records,
        "targets": targets,
        "brief": context_brief(seed, state),
        "limits": (
            "三层耦合模拟面板（大环境板块信贷、中环境9小区三大功能簇、小环境对照房样本）均不含本户真实成交结论，"
            "异构样本组数不能直接相除当作本户转化率，跨层关联需在本房带看与谈判中逐项核实。"
        ),
    }


def fallback_targets(source: dict, panel: dict) -> list[tuple[dict, dict]]:
    """Scale-aware deterministic fallback records if LLM simulation exhausts retries."""
    subjects = {s["id"]: s for s in source["subjects"]}
    as_of = panel.get("as_of") or source["as_of"]
    step = int(panel.get("step", 1))
    prefix = panel["prefix"]
    micro = panel.get("micro") or {}
    buyers = panel.get("buyers") or _initial_buyers()
    meso_events = panel.get("meso_events") or []
    window = f"{timestamp(panel['start']).strftime('%m-%d %H:%M')}至{timestamp(as_of).strftime('%m-%d %H:%M')}"
    out: list[tuple[dict, dict]] = []

    for idx, (sid, scope) in enumerate(panel["targets"].items()):
        subj = subjects[sid]
        eid = f"{prefix}-fallback-{sid}"
        if sid == source["home_id"]:
            buyer = buyers[step % len(buyers)]
            out.append(_pair(
                eid,
                sid,
                scope,
                "买家带看",
                "带看反馈",
                "buyer_followup",
                "小环境本房买家博弈",
                "本房带看与跨层条件核验登记",
                as_of,
                [
                    ("观察时段", window, ""),
                    ("跟进买方家庭", buyer["tag"], ""),
                    ("买方资金结构", buyer["finance"], ""),
                    ("当前推进阶段", buyer["stage"], ""),
                    ("跨层驱动焦点", buyer.get("driver", buyer["focus"]), ""),
                ],
                ["买方结合贷款成数与同档房对比后的正式复看或条件回复仍待确认"],
            ))
        elif sid == "community":
            theme = COMMUNITY_THEMES[step % len(COMMUNITY_THEMES)]
            out.append(_pair(
                eid,
                sid,
                scope,
                "小区生活",
                "小区生活",
                "micro_community_check",
                "小环境本院微气候与动线",
                f"{subj['label']}本栋微环境实测记录",
                as_of,
                [
                    ("观察时段", window, ""),
                    ("实测切口", theme, ""),
                    ("天气与日照", f"{micro.get('weather', '晴朗')}，有效日照约{micro.get('sun_hours', 4.5)}小时", ""),
                    ("隔音与供暖", f"开窗{micro.get('noise_open_db', 55)}分贝/关窗{micro.get('noise_closed_db', 36)}分贝，室温{micro.get('indoor_temp_c', 22.8)}℃", ""),
                    ("候梯与临停", f"高峰候梯约{micro.get('elevator_wait_sec', 44)}秒，晚间临停余位{micro.get('parking_free', 5)}个", ""),
                ],
                ["不同楼层朝向及周末看房高峰时段体感存在差异，可在带看现场逐项演示验证"],
            ))
        else:
            cid = subj.get("community_id", "")
            hit = next((e for e in meso_events if cid in e.get("communities", ())), None)
            meso_desc = f"{hit['title']}（{hit['phase_label']}）" if hit else COMMUNITY_THEMES[(step + idx * 3) % len(COMMUNITY_THEMES)]
            out.append(_pair(
                eid,
                sid,
                scope,
                "小区生活",
                "小区生活",
                "meso_cluster_observation",
                "中环境周边片区动态",
                f"{subj['label']}片区中观现场记录",
                as_of,
                [
                    ("观察时段", window, ""),
                    ("所属片区功能簇", CLUSTER_LABELS.get(_cluster_of(subj), "周边替代片区"), ""),
                    ("中观演进事项", meso_desc, ""),
                    ("社区基础特征", subj.get("profile", "社区通行与配套平稳"), ""),
                ],
                ["周边片区配套与通勤变化是否改变本房意向客的跨盘权衡，需结合复看问询核实"],
            ))
    return out
