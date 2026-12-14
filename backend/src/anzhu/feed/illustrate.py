"""Produce an optional teaching image for an approved F1 card."""

from __future__ import annotations

import argparse
import json
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from anzhu.shared.schema import passed_evidence_review
from anzhu.feed.mix import catalog_posts
from anzhu.feed.model import CodexModel
from anzhu.feed.prompts import ART, DRAW, INSPECT


def generated_image(model: CodexModel, prompt: str) -> Path:
    reply = DRAW.run(model, {"prompt": prompt})
    image = Path(reply["path"]).resolve()
    root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve() / "generated_images"
    if root not in image.parents or image.suffix.lower() != ".png" or not image.is_file():
        raise ValueError("生图工具没有返回可读取的本地生成图片")
    return image


def illustrate(content: dict, post_id: str, model: CodexModel, output: Path, assets: Path) -> dict:
    post = catalog_posts(content)[post_id]
    if not passed_evidence_review(post):
        raise ValueError("请选择一张已通过审核的 Agent 新卡")
    if post.get("chart") is not None:
        raise ValueError("已有事实图表，不再叠加图片")
    plan = ART.run(
        model,
        {
            "title": post["title"],
            "analysis": post["analysis"],
            "facts": [{"label": f["label"], "value": f["value"]} for f in post["evidence"].values()],
        },
    )
    receipt = {"post_id": post_id, "plan": plan, "status": "skipped"}
    if plan["draw"]:
        from PIL import Image

        if not all(plan[k].strip() for k in ("prompt", "alt", "caption")):
            raise ValueError("配图计划缺少提示词、图注或替代文字")
        jpeg = output / "draft.jpg"
        receipt["attempts"] = []
        prompt = plan["prompt"]
        for _ in range(2):
            image = generated_image(model, prompt)
            with Image.open(image) as original:
                original.thumbnail((900, 720))
                original.convert("RGB").save(jpeg, "JPEG", quality=84, optimize=True)
            review = INSPECT.run(
                model,
                {
                    "title": post["title"],
                    "purpose": plan["reason"],
                    "prompt": plan["prompt"],
                    "caption": plan["caption"],
                    "alt": plan["alt"],
                    "labels": plan.get("labels", []),
                },
                image=jpeg,
            )
            receipt["attempts"].append({"prompt": prompt, "issues": review["issues"]})
            if not review["issues"]:
                break
            prompt = plan["prompt"] + "\n请针对上稿问题重画：" + " ".join(review["issues"])
        receipt["issues"] = review["issues"]
        receipt["status"] = "withheld"
        if not review["issues"]:
            name = "ai-" + sha256(jpeg.read_bytes()).hexdigest() + ".jpg"
            post["illustration"] = {"file": name, "caption": plan["caption"], "alt": plan["alt"]}
            if plan.get("labels"):
                post["illustration"]["labels"] = plan["labels"]
            catalog_posts(content)
            assets.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=assets) as staging:
                staged = Path(staging) / name
                staged.write_bytes(jpeg.read_bytes())
                staged.replace(assets / name)
            receipt.update(status="illustrated", file=name)
        jpeg.unlink()
    receipt["model_runs"] = model.receipts
    for name, data in (("content.json", content), ("illustration.json", receipt)):
        (output / name).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return receipt


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="为指定的 Agent 动态选图、生图、看图复审，生成新的 F1 内容快照"
    )
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--post", required=True, help="F1 动态 ID")
    ap.add_argument("--out", type=Path, required=True, help="新的候选目录")
    ap.add_argument("--assets", type=Path, required=True, help="目标前端的 assets/feed-photos")
    ap.add_argument("--work", type=Path, help="按输入和模型版本复用配图阶段检查点")
    ap.add_argument("--model", default="gpt-6.2-sol")
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args(argv)
    try:
        if args.out.exists() or args.timeout <= 0:
            raise ValueError("输出须为新目录，超时须为正数")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        content = json.loads(args.base.read_bytes())
        with TemporaryDirectory(dir=args.out.parent) as temp:
            output = Path(temp) / "candidate"
            output.mkdir()
            model = CodexModel(args.model, args.timeout, args.work)
            result = illustrate(content, args.post, model, output, args.assets)
            output.rename(args.out)
    except (ImportError, KeyError, OSError, ValueError, RuntimeError) as exc:
        ap.exit(1, f"配图中止 · {exc}\n")
    print(result["status"], args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
