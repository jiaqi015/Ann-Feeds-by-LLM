"""Recheck two independent simulated runs on the same event, then render a local editorial proof."""

import argparse
import json
from collections import Counter
from html import escape
from pathlib import Path

from anzhu.shared.schema import SCHEMA_VERSION
from anzhu.feed.context import resolve_events
from anzhu.feed.history import digest
from anzhu.feed.mix import project
from anzhu.feed.presentation import check_questions

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f6f7fa;color:#182940;font:16px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
main{max-width:1120px;padding:46px 28px 80px;margin:auto}
h1{font-size:34px;line-height:1.25;letter-spacing:-.03em;margin:8px 0 16px}
h2{margin:16px 0 10px;font-size:21px;line-height:1.5;text-wrap:balance}
section{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px;margin:26px 0}
article{padding:24px 26px;background:white;border:1px solid #dce4ef;border-radius:20px}
p{margin:10px 0}small,footer{color:#506984;font-size:14px}
b{color:#184ea2;font-weight:660}
aside{border-left:3px solid #5990df;padding:1px 18px;margin:20px 0 26px}
article+article b,article+article summary{color:#006b5c}
header{padding-bottom:12px;border-bottom:1px solid #e4eaf1}
summary{cursor:pointer;font-weight:600;color:#184ea2}
details{margin:11px 0;background:#f4f7fb;border-radius:12px;padding:10px 15px}
details p{font-size:15px}
footer{padding-top:12px;border-top:1px solid #dce4ef}
"""


def review(run, event):
    src = run["source_records"]
    if src["mode"] != "simulated" or len(src["owners"]) != 1:
        raise ValueError("对照工具只接受单业主演练包")
    owner = src["owners"][0]
    view = project({"schema_version": SCHEMA_VERSION, "posts": []}, run, owner["id"])
    ctx = next(c for c in resolve_events(src).contexts if c.event["id"] == event)
    post = run["posts"][event]
    draft = run["drafts"][event]
    errors = check_questions(draft)
    if errors or post["id"] not in {p["id"] for p in view["posts"]}:
        raise ValueError(f"未通过追问或混排校验 {errors}")
    plan = run["editorial_plans"][event]
    records = run["model_runs"]
    counts = Counter(row["stage"] for row in records)
    if not plan.get("selected", plan.get("publish")) or not {"select", "write", "followups", "review"} <= counts.keys():
        raise ValueError("需要完整的选题、写作、追问和审稿记录")
    packet = ctx.packet()
    packet.pop("owner")
    html = ["<article><header><b>" + escape(owner["label"]) + "</b><p>" + escape(owner["work"]) + "</p>"]
    html.append(
        "<small>偏好　"
        + escape("、".join(owner.get("taste", {}).get("more", [])) or "未指定")
        + "</small></header>"
    )
    html.append("<h2>" + escape(draft["title"]["text"]) + "</h2>")
    html.extend("<p>" + escape(draft[k]["text"]) + "</p>" for k in ("lead", "analysis"))
    for q in draft["questions"]:
        html.append(
            "<details open><summary>"
            + escape(q["label"])
            + "</summary><p>"
            + escape(q["answer"]["text"])
            + "</p></details>"
        )
    html.append(
        "<details><summary>查看选题依据和取舍</summary><p>"
        + escape(plan["reason"])
        + "</p><p>"
        + escape(plan["limit"])
        + "</p></details>"
    )
    html.append(
        f"<small>全批记录　审稿 {counts['review']} 轮　返修 {counts['rewrite'] + counts['repair']} 轮　复用 {sum(bool(r.get('replayed')) for r in records)} 步</small></article>"
    )
    return owner["id"], packet, "".join(html), draft


def render(left, right, event):
    a, p, card1, d1 = review(left, event)
    b, q, card2, d2 = review(right, event)
    if a == b or digest(p) != digest(q):
        raise ValueError("两份成稿需要有相同的事件、主体、证据和时间，以及不同的业主")

    def answers(d):
        return [x["answer"]["text"] for x in d["questions"]]

    if d1["analysis"]["text"] == d2["analysis"]["text"] or answers(d1) == answers(d2):
        raise ValueError("解读或追问答复完全相同，请检查个性化是否生效")
    facts = "".join(
        "<p><small>" + escape(x["label"]) + "　</small>" + escape(x["display"]) + "</p>"
        for x in p["facts"].values()
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>同一件事，两位业主</title>
<style>{STYLE}</style><main><small>小安　/　业主动态　/　选题对照</small>
<h1>同一件事，两位业主各需要什么？</h1>
<aside><b>共同材料 · {escape(p["subject"])}</b>{facts}</aside>
<section>{card1}{card2}</section>
<footer>使用相同的模拟事件，分别读取两份业主资料和偏好。复核时请遮住上方的业主目标，看看仅凭解读和追问，能否分清谁需要哪一版。材料一致和文案不同可以自动检查，哪一版对人有用还需要业主反馈。</footer>
</main></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs=2)
    parser.add_argument("--event", required=True)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args()
    body = render(*(json.loads(p.read_bytes()) for p in opts.runs), opts.event)
    with opts.out.open("x", encoding="utf-8") as f:
        f.write(body)
