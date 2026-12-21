"""Export only completed batches, never a partial candidate."""

from __future__ import annotations

import json
import shutil
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.shared.schema import SCHEMA_VERSION, validate_post
from anzhu.recommendation.ranking import owner_posts


def put_json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def write_bundle(output: Path, result: dict) -> None:
    from anzhu.feed.preview import render

    if output.exists():
        raise FileExistsError(f"输出目录已存在：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".anzhu-feed-") as directory:
        pending = Path(directory) / "bundle"
        pending.mkdir()
        for post in result["posts"].values():
            if "illustration" in post:
                if validate_post(post):
                    raise ValueError(f"图文卡片不符合协议：{post['id']}")
                image = post["illustration"]["file"]
                assets = Path("assets") / "feed-photos"
                src = Path(__file__).resolve().parents[4] / "frontend" / assets / image
                if image != "ai-" + sha256(src.read_bytes()).hexdigest() + ".jpg":
                    raise ValueError(f"配图与审核记录不一致：{image}")
                (pending / assets).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, pending / assets / image)
        put_json(pending / "run.json", result)
        (pending / "index.html").write_text(render(result), encoding="utf-8")
        for oid, feed in result["feeds"].items():
            if not result["posts"]:
                continue
            target = pending / oid
            target.mkdir()
            posts = owner_posts(result["posts"], feed["ranking"])
            put_json(
                target / "content.json",
                {
                    "schema_version": SCHEMA_VERSION,
                    "posts": posts,
                    "house_of": {},
                    "tasks": [],
                    "prefs": [],
                    "profile": [
                        {
                            "label": "当前卖房重点",
                            "text": feed["owner"]["work"],
                            "src": "虚构业主状态" if result["mode"] == "simulated" else "输入的业主状态",
                        }
                    ],
                    "production": {
                        "scenario": result["scenario"],
                        "source_mode": result["mode"],
                        "owner_id": oid,
                        "home_id": result["source_records"]["home_id"],
                        "rank_version": result["rank_version"],
                        "owner_bound": len(result["source_records"]["owners"]) == 1,
                    },
                },
            )
        pending.rename(output)
