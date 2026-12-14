"""An approved teaching image may illustrate a method. It is never listing evidence."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from anzhu.domain.schema import validate_post
from anzhu.feed.prompts import PHOTO


def choose(result, library: Path, model):
    posts = result["posts"]
    candidates = {
        eid: {k: post[k] for k in ("title", "lead", "analysis", "chart")}
        for eid, post in posts.items()
        if not post.get("illustration") and post.get("chart") is None
    }
    if not candidates:
        return
    assets = Path(__file__).resolve().parents[4] / "frontend" / "assets" / "feed-photos"
    images = {}
    for p in json.loads(library.read_bytes())["posts"]:
        if "illustration" not in p or p["meta"].get("check") != "pass" or validate_post(p):
            continue
        picture = p["illustration"]
        name = picture["file"]
        file = assets / name
        if file.is_file() and name == "ai-" + sha256(file.read_bytes()).hexdigest() + ".jpg":
            images[name] = picture
    if not images:
        return
    used, chosen = set(), {}
    picks = PHOTO.run(model, {"cards": candidates, "library": list(images.values())})
    for pair in picks["picks"]:
        eid, name = pair["event_id"], pair["file"]
        if eid not in candidates or eid in chosen or name not in images or name in used:
            raise ValueError("配图不在审核库中、与数据图冲突或重复")
        chosen[eid] = images[name]
        used.add(name)
    for eid, photo in chosen.items():
        posts[eid]["illustration"] = photo
