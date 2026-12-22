"""Publish the evidence-reviewed original to the F1 demo before any RSI trial."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from anzhu.feed.history import digest
from anzhu.feed.mix import project
from anzhu.shared.daily_feed import SCOPE, check_snapshot
from anzhu.shared.schema import SCHEMA_VERSION, published_post
from anzhu.shared.values import timestamp


def snapshot(run, seed):
    src = run["source_records"]
    if (src["id"] != SCOPE["scenario"] or src["mode"] != SCOPE["source_mode"]
            or src["home_id"] != SCOPE["home_id"] or [o["id"] for o in src["owners"]] != [SCOPE["owner_id"]]
            or any(src[k] != seed[k] for k in ("id", "mode", "home_id", "subjects", "owners"))
            or any(s["mode"] != "simulated" for s in src["sources"])):
        raise ValueError("模拟资料与已绑定种子不符")
    # Reconstruct from reviewed drafts and verify the source hash, evidence, eligibility and IDs.
    view = project({"schema_version": SCHEMA_VERSION, "posts": []}, run, SCOPE["owner_id"])
    by_id = {p["meta"]["event_id"]: p for p in view["posts"]}
    order = [row["event_id"] for row in run["feeds"][SCOPE["owner_id"]]["ranking"]]
    if len(order) != len(by_id) or set(order) != set(by_id) or set(order) != set(run["posts"]):
        raise ValueError("排序与已审动态不一致")
    at = timestamp(run["as_of"])
    posts = []
    for k in order:
        card = published_post(by_id[k])
        observed = timestamp(card["meta"]["event_time"]).astimezone(at.tzinfo)
        posts.append(dict(card, time=observed.strftime("%m-%d %H:%M")))
    batch = dict(scope=SCOPE, slot=at.strftime("%Y-%m-%dT%H"), as_of=run["as_of"], posts=posts)
    check_snapshot(batch)
    return batch


def public_posts():
    req = Request("https://keopenday.com/f1/api/posts", headers={"DNT": "1", "Cache-Control": "no-cache"})
    with urlopen(req, timeout=25) as response:
        return json.load(response)["posts"]


def deliver(folder: Path, batch):
    """Install without clobbering an earlier attempt. Only public readback authorizes RSI."""
    check_snapshot(batch)
    target = folder / (batch["slot"] + ".json")
    with TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "public"
        with path.open("w", encoding="utf-8") as f:
            json.dump(batch, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        if path.stat().st_size > 1024 * 1024:
            raise ValueError("增量文件过大")
        path.chmod(0o644)
        try:
            os.link(path, target)
        except FileExistsError:
            if target.is_symlink() or json.loads(target.read_bytes()) != batch:
                raise RuntimeError("本轮已投递不同版本，禁止覆盖")
    shown = public_posts()
    ids = [p["id"] for p in batch["posts"]]
    if shown[:len(ids)] != batch["posts"] or len({p["id"] for p in shown}) != len(shown):
        raise RuntimeError("公网尚未确认本批动态，保留原稿重试")
    return dict(slot=batch["slot"], ids=ids, sha256=digest(batch["posts"]),
                verified_at=datetime.now(timestamp(batch["as_of"]).tzinfo).isoformat(timespec="seconds"))
