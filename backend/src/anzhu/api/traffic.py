"""Opt-in, one published card per experiment. Offline panels have no access to this store."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from anzhu.shared.traffic import LAYOUTS, calibration, compare, content_id, totals
from anzhu.shared.schema import is_simulated_post

VOTES = ("adopt", "decision", "confused", "unchanged")
EVENTS = ("exposed", "read", "click", "followup") + VOTES
STORE = "traffic.sqlite3"


def config(content):
    key = os.getenv("ANZU_TRAFFIC_POST", "")
    limit = os.getenv("ANZU_TRAFFIC_PERCENT", "")
    if not key or not re.fullmatch(r"[1-9][0-9]?|100", limit):
        return None
    post = next((p for p in content.get("posts", []) if p["id"] == key), None)
    if (not post or is_simulated_post(post) or post.get("kind", "").startswith("虚构演练")
            or (content.get("production") or {}).get("source_mode") == "simulated"
            or (post.get("meta") or {}).get("prov") == "codex+evidence-review" or not post.get("analysis") or not post.get("lead")
            or not post.get("q") or post["lead"] == post["analysis"]):
        return None
    copy_id = content_id(post.get("title", ""), post["lead"], post["analysis"],
                         [q.get("ask") or q.get("label", "") for q in post["q"]])
    revision = hashlib.sha256(json.dumps(post, sort_keys=True).encode()).hexdigest()[:16]
    return dict(id=f"order-v1-{revision}-{limit}-{copy_id}", post=key, percent=int(limit))


def bucket(experiment, browser):
    # No shared owner ID, IP, post text or raw browser ID is persisted.
    unit = hashlib.sha256((experiment["id"] + "/" + browser).encode()).hexdigest()
    if int(unit[:8], 16) % 100 >= experiment["percent"]:
        return unit, None
    return unit, LAYOUTS[int(unit[8:16], 16) % 2]


def record(path, experiment, data):
    if not experiment or data.get("experiment") != experiment["id"]:
        raise ValueError("inactive")
    browser, event = data.get("browser"), data.get("event")
    if (set(data) != {"experiment", "browser", "event"} or not isinstance(browser, str)
            or not re.fullmatch("[0-9a-f]{32}", browser) or event not in ("join", *EVENTS, "leave")):
        raise ValueError("invalid_event")
    unit, arm = bucket(experiment, browser)
    if not arm and event != "leave":
        return {"arm": None}
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sample (
            experiment TEXT, unit TEXT, arm TEXT, created INTEGER,
            exposed INTEGER DEFAULT 0, read INTEGER DEFAULT 0, click INTEGER DEFAULT 0,
            followup INTEGER DEFAULT 0, vote TEXT DEFAULT '', PRIMARY KEY(experiment,unit))""")
        db.execute("BEGIN IMMEDIATE")
        identity = experiment["id"], unit
        where = " WHERE experiment=? AND unit=?"
        now = int(time.time())
        if event == "join":
            db.execute("DELETE FROM sample WHERE created < ?", (now-30*86400,))
            db.execute("INSERT OR IGNORE INTO sample(experiment,unit,arm,created) VALUES(?,?,?,?)",
                       (*identity, arm, now))
        elif event == "leave":
            db.execute("DELETE FROM sample" + where, identity)
            return {"arm": None}
        else:
            row = db.execute("SELECT exposed,click,read,created FROM sample" + where, identity).fetchone()
            if (not row or row[3] < now-30*86400 or (event != "exposed" and not row[0])
                    or (event == "followup" and not row[1]) or (event in VOTES and not row[2])):
                raise ValueError("out_of_order")
            if event in VOTES:
                db.execute("UPDATE sample SET vote=?" + where, (event, *identity))
            else:
                db.execute("UPDATE sample SET " + event + "=1" + where, identity)
        vote = db.execute("SELECT vote FROM sample" + where, identity).fetchone()[0]
    return {"arm": arm, "vote": vote}


def report(path, experiment):
    rows = []
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            for item in db.execute("SELECT arm,exposed,read,click,followup,vote FROM sample "
                                   "WHERE experiment=? AND created>=?", (experiment, int(time.time())-30*86400)):
                row = dict(item)
                row.update(adopt=row["vote"] in ("adopt", "decision"),
                           decision=row["vote"] == "decision", confused=row["vote"] == "confused")
                rows.append(row)
    groups = totals(rows)
    for arm, group in groups.items():
        group["respondents"] = sum(bool(r["vote"]) for r in rows if r["arm"] == arm)
    result = compare(groups)
    return dict(mode="browser", experiment=experiment, content_id=experiment.rsplit("-", 1)[-1],
                groups=groups, result=result, sequential=result["sequential"],
                auto_publish=False, metric="自报改变下一步的浏览器数 / 入组浏览器数")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("experiment")
    parser.add_argument("--panel", type=Path, help="同版卡片的模拟批次 run.json")
    args = parser.parse_args()
    summary = report(args.root / STORE, args.experiment)
    if args.panel:
        panel = json.loads(args.panel.read_text())["rsi"]["traffic"]
        summary["calibration"] = calibration(panel, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
