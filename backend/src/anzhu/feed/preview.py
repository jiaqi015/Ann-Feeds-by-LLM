"""Render a self-contained comparison of the actual produced feeds."""

from __future__ import annotations

from html import escape

STYLE = """
:root{color:#192b40;background:#f3f6fa;font:15px/1.65 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}
*{box-sizing:border-box}body{margin:0}button,summary{font:inherit;cursor:pointer}a{color:#2459b3}
main{max-width:1240px;margin:0 auto;padding:34px 28px 72px}
.workspace{display:grid;grid-template-columns:minmax(0,1.23fr) minmax(390px,1fr);gap:20px;align-items:start}
header{margin-bottom:23px}h1{font-size:32px;line-height:1.25;margin:0 0 6px;letter-spacing:-.02em}
h2{font-size:18px;margin:0 0 10px}h3{font-size:23px;line-height:1.4;margin:5px 0 9px}
p{margin:0 0 9px}small,.muted{color:#53657b}.simulation{color:#784c22;font-weight:650}
.comparison,.feed{background:white;border:1px solid #e2e9f3;border-radius:14px}
.comparison{padding:17px 18px;position:sticky;top:16px}
.comparison td{font-size:13px}.comparison th{font-size:13px}.comparison small{font-size:12px}
table{border-collapse:collapse;width:100%;text-align:left}th,td{border-bottom:1px solid #e9eef5;padding:8px 10px;vertical-align:top}
tbody tr:last-child td{border-bottom:0}th:first-child,td:first-child{padding-left:0;width:3em;color:#5b6c80}
td a{text-decoration:none;font-weight:600}td a:hover{text-decoration:underline}td small{display:block;line-height:1.45}
.tabs{display:flex;gap:8px;margin-bottom:12px}button{margin:0;padding:8px 14px;border:1px solid #d5dfed;border-radius:8px;color:#344b68;background:#fff}
button[aria-selected=true]{background:#1e4d96;border-color:#1e4d96;color:#fff}
.feed{padding:3px 22px 8px}article{border-bottom:1px solid #e6edf5;padding:20px 2px;scroll-margin-top:20px}
article:last-child{border-bottom:0}article:target{background:#f2f7ff}article p{color:#30343b;max-width:66ch}
.meta{font-size:13px;color:#4e6480;font-weight:600}.why{font-weight:600;color:#3e5776}
figure{margin:13px 0;max-width:580px}figure img{display:block;width:100%;height:auto;border-radius:10px}figcaption{color:#49607d;font-size:13px;font-weight:600;margin:5px 0}
.branches{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:12px 0}
.branches>div{border:1px solid #d8e2ec;border-radius:10px;padding:14px;background:#f6f8fb}
.branches>div:first-child{background:#eff8f6;border-color:#d5ebe7}
.branches h3{font-size:17px;margin:0 0 8px}.branches p{font-size:14px}
.chart{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.chart div{background:#edf3fc;padding:10px 12px;border-radius:8px;color:#3b5578}
.chart div+div{background:#e5efff}.chart strong{display:block;color:#193d71;font-size:22px}
.questions{margin:10px 0;display:flex;flex-wrap:wrap;gap:8px;align-items:flex-start}
details{color:#415976;margin:8px 0;font-size:13px}details p{margin:6px 0}
.questions details{margin:0;background:#f6f9ff;border:1px solid #dbe6f6;border-radius:10px;max-width:100%}
.questions summary{padding:5px 10px;color:#255290}.questions p{padding:0 10px}
ul{padding-left:20px;margin:5px 0 10px}
:focus-visible{outline:2px solid #467ac1;outline-offset:3px}.foot{margin-top:20px}
"""

SCRIPT = """
const tabs = [...document.querySelectorAll('[role=tab]')];
function selectTab(next) {
  for (const tab of tabs) {
    const selected = next === tab;
    tab.setAttribute('aria-selected', String(selected));
    tab.tabIndex = selected ? 0 : -1;
    document.getElementById(tab.getAttribute('aria-controls')).hidden = !selected;
  }
}
for (const tab of tabs) {
  tab.addEventListener('click', () => selectTab(tab));
  tab.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const step = event.key === 'ArrowLeft' ? -1 : 1;
    const at = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
      : (tabs.indexOf(tab) + step + tabs.length) % tabs.length;
    selectTab(tabs[at]);
    tabs[at].focus();
  });
}
function revealLink() {
  const card = document.getElementById(location.hash.slice(1));
  if (!card) return;
  const section = card.closest('[role=tabpanel]');
  selectTab(tabs.find(tab => tab.getAttribute('aria-controls') === section.id));
  card.scrollIntoView();
}
window.addEventListener('hashchange', revealLink);
revealLink();
"""


def e(value) -> str:
    return escape(str(value), quote=True)


def summary(row: dict) -> str:
    meaningful = [f["detail"] for f in row["factors"] if f["signal"] not in ("新鲜度", "与我家的关系")]
    return "。".join(meaningful or [row["factors"][0]["detail"]])


def chart_html(chart: dict | None) -> str:
    if not chart:
        return ""
    if chart["type"] in ("room","week","gap","quote"):
        items = "".join(f'<div>{r["label"]}<strong>{r["display"]}</strong></div>' for r in chart["items"])
        return f'<figure><figcaption>{chart["caption"]}</figcaption><div class="chart">{items}</div></figure>'
    if chart["type"] == "progress":
        items = "".join(f'<li>{"✓" if row["done"] else "○"} {row["label"]} · {row.get("value", "")}</li>' for row in chart["items"])
        return f'<figure><figcaption>{chart["caption"]}</figcaption><ul>{items}</ul></figure>'
    if chart["type"] in ("steps", "timeline", "bars"):
        rows = ([(r["label"], r["display"]) for r in chart["items"]] if chart["type"] == "bars"
                else chart["points"] if chart["type"] == "steps" else chart["items"])
        items = "".join(f'<div>{label}<strong>{value}</strong></div>' for label, value in rows)
        return f'<figure><figcaption>{chart["caption"]}</figcaption><div class="chart">{items}</div></figure>'
    sides = "".join(f'<div>{side["label"]}<strong>{side["value"]}</strong>{side.get("sub", "")}</div>' for side in chart["sides"])
    return f'<figure><figcaption>{chart["caption"]}</figcaption><div class="chart">{sides}</div></figure>'


def article(run: dict, oid: str, row: dict) -> str:
    eid = row["event_id"]
    post = run["posts"][eid]
    draft = run["drafts"][eid]
    paragraphs = [post["lead"], post["analysis"]]
    if not run.get("delivery") and run.get("rsi", {}).get("traffic", {}).get("layout_in") == "advice":
        paragraphs.reverse()
    facts = post["evidence"]
    image = post.get("illustration")
    figure = ""
    if image:
        labels = "".join(f'<span>{e(label)}</span>' for label in image.get("labels", []))
        if labels:
            labels = f'<div style="display:grid;grid-template-columns:1fr 1fr">{labels}</div>'
        figure = (f'<figure><img src="assets/feed-photos/{e(image["file"])}" alt="{e(image["alt"])}">'
                  f'<figcaption>{labels}AI 生成示意图 · {e(image["caption"])}</figcaption></figure>')
    why = e(row["priority_reason"]) if row.get("priority_reason") else post["why"]
    question_html = "".join(
        f'<details><summary>{e(q.get("label", q["question"]))}</summary><p>{e(q["answer"]["text"])}</p></details>'
        for q in draft["questions"]
    )
    rank_html = "".join(
        f'<li>{e(f["signal"])} +{f["points"]} · {e(f["detail"])}</li>' for f in row["factors"]
    )
    if row.get("placement"):
        rank_html += "<li>" + e(row["placement"]) + "</li>"
    sources = "".join(
        f'<li>{e(fact["label"])} · {e(fact["value"])} <small>（{e(fact["source"])}）</small></li>'
        for fact in facts.values()
    )
    return f'''<article id="{oid}-{eid}">
      <div class="meta">{row["position"]} · {post["time"]} · {e(post["channel"])}</div>
      <h3>{post["title"]}</h3>
      <p>{paragraphs[0]}</p>
      <p>{paragraphs[1]}</p>
      {figure or chart_html(post["chart"])}

      <div class="questions">{question_html}</div>
      <details><summary>为什么排第 {row["position"]} · {row["score"]} 分</summary><p>{why}</p><ul>{rank_html}</ul></details>
      <details><summary>这张卡用了哪些资料</summary><ul>{sources}</ul></details>
    </article>'''


def experiments(report):
    stages = []
    for name, row in report.get("stages", {}).items():
        before = row["before"]["scores"]
        trial = row.get("trial", {}).get("scores", {})
        results = "　".join(f'{e(k)} {v}' + (f' → {trial[k]}' if trial else "") for k, v in before.items())
        notes = f'<p>{e(row["before"]["reason"])}</p>'
        if row.get("active"):
            notes += f'<p>沿用策略　{e(row["active"])}</p>'
        if row.get("method"):
            notes += f'<p>本轮尝试　{e(row["method"])}</p>'
        if trial:
            notes += f'<p>复评　{e(row["trial"]["reason"])}</p>'
        if name == "判断" and "candidate" in row:
            for field, label in (("reason", "判断"), ("prepare", "准备"), ("advise", "建议"), ("watch", "等待")):
                notes += f'<p><b>{label}</b>　{e(row["baseline"][field])} → {e(row["candidate"][field])}</p>'
        if "partial" in row:
            partial = row["partial"]
            final = "　".join(f'{e(k)} {v}' for k, v in partial["rating"]["scores"].items())
            notes += f'<p><b>局部修订复评</b>　{final}　{e(partial["rating"]["reason"])}</p>'
        if name == "选题":
            for k, plan in row["baseline"].items():
                alternative = row.get("candidate", {}).get(k)
                notes += f'<p>{e(k)} · {"选择" if plan["selected"] else "搁置"}　{e(plan["reason"])}'
                if alternative:
                    notes += f' → {"选择" if alternative["selected"] else "搁置"}　{e(alternative["reason"])}'
                notes += '</p>'
        stages.append(f'<details><summary><b>{e(name)}</b>　{results}　{e(row["stop"])}</summary>{notes}</details>')
    if not stages:
        return ""
    forecast = report.get("hypothesis")
    learning = []
    if forecast:
        learning.append(f'<b>模拟业主还想问</b>　{e(forecast["question"])}')
        learning.append(f'支持信号　{e(forecast["signal"])}')
        learning.append(f'反例　{e(forecast["counterexample"])}')
    methods = report["strategy_out"]["methods"]
    changes = [f'{e(k)} · {e(v)}' for k, v in methods.items()] + list(map(e, report["lessons"]))
    learning.append("下轮策略　" + ("、".join(changes) or "沿用基础规则"))
    for t in report.get("order_trials", []):
        note = "暂缓后重读" if "held" in t else "采用新顺序" if t["accepted"] else "保留原顺序"
        stages.append(f'<p>{note}　{" → ".join(map(e, t["order"]))}</p>')
    return ('<h2>模拟实验</h2><small>分数按原方案 → 试验方案展示。展开可看原因和最终取舍。</small>'
            + "".join(stages) + '<h2>下次模拟要验证什么</h2>' + "".join(f"<p>{v}</p>" for v in learning))



def traffic_summary(report):
    info = report.get("traffic")
    if not info:
        return ""
    if not info.get("groups"):
        return f'<p>模拟流量实验　{e(info["status"])}</p>'
    rows = "".join(f'<p><b>{e(info["labels"][arm])}</b>　分配 {g["assigned"]}　阅读 {g["read"]}　'
                   f'点开 {g["click"]}　追问 {g["followup"]}　采纳 {g["adopt"]}　'
                   f'改变决定 {g["decision"]}　误解 {g["confused"]}</p>' for arm, g in info["groups"].items())
    return (f'<h2>虚拟业主分组实验</h2>{rows}<p>{e(info["result"]["reason"])}。'
            f'下一轮模拟采用{e(info["labels"][info["layout_out"]])}。'
            '同一模型分批扮演业主，结果仅用于模拟，不能推断真实转化。</p>')


def evolution_summary(report):
    info = report.get("evolution")
    if not info:
        return ""
    if "research" not in info:
        return f'<p>{e(info["status"])}　{e(info.get("error", ""))}</p>'
    research = info["research"]
    before, after = info["before"], info["after"]
    status = "采用新清单" if info["accepted"] else "沿用旧清单"
    tests = "".join(f'<p>{e(t[3])}　{e(t[0])}　{e(t[1])}</p>' for t in research["proposed"])
    return (f'<h2>评审与实验设计 · {status}</h2><p>{e(info["observation"]["reason"])}</p>'
            f'<p>独立模拟测试答对 {before["right"]} → {after["right"]} 道，共 {after["total"]} 道。'
            f'新方案误报 {after["false_alarms"]} 道。</p>'
            f'<p>下轮追加检查　{e("、".join(info["next"]))}</p>'
            f'<details><summary>新题可检出的错误类型　{len(research["before"])} → {len(research["retained"])}</summary>'
            f'<p>{e(research["gap"])}</p>{tests}</details>')


def action_summary(report):
    case = report.get("action")
    if not case:
        return ""
    if "arms" not in case:
        return f'<p class="muted">行动实验　{e(case["status"])}</p>'
    design = case["design"]
    criteria = design["common"]
    parts = []
    for key, label in (("act", "采纳建议 · 进入后续模拟"), ("wait", "暂不行动 · 仅供对照")):
        arm = case["arms"][key]
        parts.append(f'<div><h3>{label}　{e(case["outcomes"][key])}</h3>'
                     f'<p>经纪人　{e(arm["broker"])}</p><p>买家　{e(arm["buyer"])}</p>'
                     f'<small>待确认　{e(arm["unknown"])}</small></div>')
    review = report["stages"]["判断"]
    return (f'<h2>上轮建议做了会怎样 · {e(case["result"])}</h2>'
            f'<p><b>同一组买家</b>　{e(criteria["subject"])}　{e(criteria["condition"])}</p>'
            f'<p><b>只改变这一步</b>　{e(design["action"])}</p>'
            f'<p class="muted">目标　{e(design["target"])}　反效果　{e(design["harm"])}</p>'
            f'<div class="branches">{"".join(parts)}</div>'
            f'<p><b>本轮再试</b>　{e(case["challenge"])}　{e(review["stop"])}</p>'
            f'<p class="muted">以上由模型推演。主线在推演前指定，评分只用于复盘。</p>')


def daily_summary(run):
    if not run.get("daily"):
        return ""
    plan = run["daily"]["plan"]
    rows = "".join(f'<p><b>{label}</b>　{e(plan[key])}</p>' for key, label in
                   (("reason", "判断依据"), ("prepare", "小安可做"), ("advise", "业主可做"), ("watch", "继续关注")))
    report = run["rsi"]
    ratings = []
    for k, item in report["after"].items():
        before = report["before"][k]
        change = report["changes"].get(k, "")
        trial = report.get("trials", {}).get(k, {}).get("rating")
        if trial:
            change += f' · 试稿 {trial["content"]:.2f} 分，阅读 {trial["reading"]["final"]} 分'
        status = "候选" if k in run["posts"] else "待人工复核" if k in report.get("urgent_review", []) else "暂缓"
        if run.get("delivery"):
            status = "已发布 · 模拟"
        ratings.append(f'<div style="padding:12px 0;border-top:1px solid #e2e9f3">'
                       f'<b>{status} · {e(item["quote"])}</b>'
                       f'<p>内容 {before["content"]:.2f} → {item["content"]:.2f}　'
                       f'顺序阅读 {before["reading"]["final"]} → {item["reading"]["final"]}　{e(change)}</p>'
                       f'<p>{e(item["reason"])}</p><p>{e(item["reading"]["reason"])}</p></div>')
    label = ("模拟动态 · 已发布并回读 · 分数和修订仅供下轮参考" if run.get("delivery")
             else "模拟候选 · 尚未发布 · 评分前后对照")
    return (f'<section class="feed" style="margin-bottom:20px;padding:20px">'
            f'<p class="simulation">{label}</p>'
            f'{action_summary(report)}{evolution_summary(report)}{traffic_summary(report)}'
            f'<h2>今日判断 · {e(plan["stage"])}</h2>{rows}'
            f'<details open><summary>RSI 模拟评分 · 内容 v6 与顺序阅读 v2 · 仅供审稿</summary>'
            f'{"".join(ratings) or "本次没有成稿，保留待跟进事项。"}</details>{experiments(report)}</section>')


def render(run: dict) -> str:
    feeds = list(run["feeds"].items())
    headings = "".join(f'<th>{e(f["owner"]["label"])}</th>' for _, f in feeds)
    ranked_rows = []
    count = max((len(f["ranking"]) for _, f in feeds), default=0)
    for index in range(count):
        cells = [f"<td>{index + 1}</td>"]
        for oid, feed in feeds:
            row = feed["ranking"][index]
            event_id = row["event_id"]
            title = run["posts"][event_id]["title"]
            cells.append(f'<td><a href="#{oid}-{event_id}">{title}</a><small>{e(summary(row))}</small></td>')
        ranked_rows.append("<tr>" + "".join(cells) + "</tr>")
    tabs = []
    panels = []
    for index, (oid, feed) in enumerate(feeds):
        selected = index == 0
        hidden = "" if selected else " hidden"
        tabs.append(f'<button id="tab-{oid}" role="tab" aria-controls="panel-{oid}" aria-selected="{str(selected).lower()}" tabindex="{0 if selected else -1}">{e(feed["owner"]["label"])}</button>')
        items = "".join(article(run, oid, row) for row in feed["ranking"])
        if not items:
            items = "<p>这批素材暂时没有能成卡的事件。</p>"
        panels.append(f'<section id="panel-{oid}" role="tabpanel" aria-labelledby="tab-{oid}"{hidden}><p class="muted">{e(feed["owner"]["work"])}</p><div class="feed">{items}</div></section>')
    excluded = "".join(f'<li>{e(row["event_id"])} · {e(row["reason"])} '
                       f'{e(" ".join(map(str, row.get("issues", []))))}</li>' for row in run["excluded"])
    models = "、".join(dict.fromkeys(r["model"] for r in run["model_runs"]))
    mode = "虚构演练" if run["mode"] == "simulated" else "资料回放"
    ranking_title = "同一批动态，两种排序" if len(feeds) == 2 else "本次动态排序"
    return f'''<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>小安动态 · {mode}</title><style>{STYLE}</style>
<main>
  <header><h1>小安动态</h1><p><span class="simulation">{mode}</span> · {len(run["posts"])} 张新动态 · {e(run["as_of"][:10])}</p></header>
  {daily_summary(run)}
  <div class="workspace">
    <div>
      <div class="tabs" role="tablist" aria-label="选择业主状态">{"".join(tabs)}</div>
      {"".join(panels)}
    </div>
    <aside class="comparison" aria-label="{ranking_title}">
      <h2>{ranking_title}</h2>
      <table><thead><tr><th scope="col">顺位</th>{headings}</tr></thead><tbody>{"".join(ranked_rows)}</tbody></table>
    </aside>
  </div>
  <div class="foot">
    <p class="muted">模型 {e(models or "无合格输入")} · <a href="run.json">查看完整生产记录</a></p>
    <details><summary>本批未入列的事件 · {len(run["excluded"])}</summary><ul>{excluded}</ul></details>
  </div>
</main><script>{SCRIPT}</script></html>'''
