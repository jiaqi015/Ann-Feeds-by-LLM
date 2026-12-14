"""Assemble a validated F1 site in isolation. No content generation or external calls."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend/src"), str(ROOT / "frontend")]
from anzhu.property.facts import FACTS
from anzhu.owner.model import preferences
from anzhu.shared.schema import is_simulated_post, published_content
from anzhu.feed.mix import catalog_posts
from build_frontend import render

DEFAULT_OUTPUT = ROOT / "release"
KB_FILES = ("SKILL.md", "07_业主与房源上下文.md", "08_业主与房源情景库.md")
RUNTIME = (
    "__init__.py",
    "api/*.py",
    "api/legacy_cards.json",
    "chat/*.py",
    "owner/__init__.py",
    "owner/model.py",
    "owner/service.py",
    "followup/*.py",
    "property/__init__.py",
    "property/facts.py",
    "property/listing.py",
    "shared/*.py",
    "infrastructure/*.py",
    "recommendation/__init__.py",
    "recommendation/taste.py",
)


def copy_files(src: Path, dest: Path, patterns: tuple[str, ...]):
    for pattern in patterns:
        files = list(src.glob(pattern))
        if not files:
            raise FileNotFoundError(src / pattern)
        for item in files:
            target = dest / item.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)


def write_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")


def assemble(destination: Path, raw: bytes):
    content = published_content(json.loads(raw))
    catalog_posts(content)
    ui = ROOT / "frontend"
    web = destination / "frontend"
    copy_files(
        ui,
        web,
        ("app.css", "app.js", "src/*.js", "assets/xiaoan-motion.webp", "assets/xiaoan-avatar.png"),
    )
    (web / "index.html").write_text(render(), encoding="utf-8")
    photos = "assets/feed-photos"
    from anzhu.api.bootstrap import card_views

    views = card_views(content["posts"])
    images = set()
    for post in content["posts"]:
        illustration = post.get("illustration")
        picture = illustration or views[post["id"]].get("photo")
        if not picture:
            continue
        name = picture["file"]
        if Path(name).name != name or not name.endswith((".jpg", ".png", ".webp")):
            raise ValueError(f"无效配图文件名 {post['id']}")
        if illustration:
            image_bytes = (ui / photos / name).read_bytes()
            if name != "ai-" + hashlib.sha256(image_bytes).hexdigest() + ".jpg":
                raise ValueError(f"配图与内容快照不匹配 {post['id']}")
        images.add(name)
    copy_files(ui / photos, web / photos, tuple(sorted(images)))
    copy_files(ROOT / "backend/src/anzhu", destination / "backend/src/anzhu", RUNTIME)
    copy_files(ROOT, destination, ("start.sh",))
    data = destination / "backend/data"
    kb = data / "kb"
    copy_files(ROOT / "backend/data/kb", kb, KB_FILES)
    (kb / "data").mkdir()
    keys = ("id", "group", "time", "kind", "title", "lead", "analysis", "house")
    public_posts = [
        {**{k: p.get(k) for k in keys}, "facts": (p.get("meta") or {}).get("facts") or []}
        for p in content["posts"]
        if not is_simulated_post(p)
    ]
    write_json(kb / "data/posts.json", public_posts)
    write_json(kb / "data/facts.json", FACTS)
    write_json(data / "content.json", content)
    write_json(
        data / "state.json",
        {
            "tasks": content.get("tasks", []),
            "profile": content.get("profile", []),
            "prefs": preferences(content, {}),
        },
    )
    for path in [destination, *destination.rglob("*")]:
        path.chmod(0o755 if path.is_dir() or path.name == "start.sh" else 0o644)


def build(content: Path, out: Path):
    if out.is_symlink() or (
        out.exists()
        and (
            out.resolve() != DEFAULT_OUTPUT
            or not all(
                (out / name).is_file()
                for name in ("start.sh", "frontend/index.html", "backend/data/content.json")
            )
        )
    ):
        raise FileExistsError(f"请指定未使用的输出目录 {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".f1-build-") as scratch:
        ready = Path(scratch) / "ready"
        assemble(ready, content.read_bytes())
        previous = Path(scratch) / "previous"
        if out.exists():
            out.rename(previous)
        try:
            ready.rename(out)
        except OSError:
            if previous.exists():
                previous.rename(out)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从指定内容快照生成独立 F1 服务包")
    parser.add_argument("--content", type=Path, default=ROOT / "backend/data/content.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    build(args.content, args.output)
    print(f"release ready {args.output} · content {args.content}")
