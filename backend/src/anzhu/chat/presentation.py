"""Translate model output into safely escaped paragraphs, citations and stream text."""

from __future__ import annotations

import html
import re
from typing import Any

from anzhu.chat.registry import Registry

INLINE = re.compile(r"\[(F|P|M|O):([A-Za-z0-9_.\-]+)\]")
CITE_TAIL = re.compile(r"\[(?:[FPMO](?::[A-Za-z0-9_.\-]*)?)?$")
LOOKUP_PREFIX = ("{", "`")


def visible_prefix(raw: str) -> str:
    plain = raw.lstrip()
    if plain.startswith(LOOKUP_PREFIX):
        return ""
    return INLINE.sub("", CITE_TAIL.sub("", plain))


def split_cites(text: str, declared: list[str]) -> tuple[str, list[str]]:
    """把正文里的 [F:id]/[P:id] 抽出来并入 cites，正文去掉标记（引用由 chip 呈现）。"""
    found = [f"{m.group(1)}:{m.group(2)}" for m in INLINE.finditer(text or "")]
    clean = INLINE.sub("", text or "")
    clean = re.sub(r"\s+([，。；：！？、])", r"\1", clean)
    clean = re.sub(r"\s{2,}", " ", clean).strip()
    merged: list[str] = []
    for c in list(declared or []) + found:
        if c not in merged:
            merged.append(c)
    return clean, merged


def ground_citations(reg: Registry, text: str, evidence: str, *, add_missing: bool = True) -> str:
    """仅保留查档结果中可解析的引用。漏引时单列查阅依据，不替模型逐句归因。"""
    _, refs = split_cites(evidence, [])
    known = [ref for ref in refs if reg.known(ref)]
    text = INLINE.sub(lambda m: m[0] if m[0][1:-1] in known else "", text)
    if not add_missing or not known or INLINE.search(text):
        return text
    if len(known) == 1:
        return f"{text} [{known[0]}]"
    groups = (" ".join(f"[{ref}]" for ref in known[i : i + 3]) for i in range(0, len(known), 3))
    return text + "\n查阅依据 " + "\n".join(groups)


def clip(text: Any, n: int) -> str:
    t = str(text or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def _esc(text: Any) -> str:
    """模型输出必须转义后再进 HTML（防 XSS）。"""
    return html.escape(str(text or ""), quote=False)


def _cite_html(reg: Registry, cites: list[str]) -> str:
    out = []
    for c in cites[:3]:
        src = reg.resolve(c)
        if not src:
            continue
        tip = html.escape(
            f"来源：{src.get('source') or '—'} · {src.get('as_of') or ''} · 置信度{src.get('confidence') or ''}"
        )
        if src["type"] == "openhouse":
            label = "业务数据"
        elif src["type"] == "owner":
            label = src["label"]
        elif src["type"] == "fact":
            label = src.get("label") or src.get("source") or "事实"
        else:
            label = clip(src.get("label"), 14) or "动态"
        out.append(
            f'<button class="cite" data-cite="{html.escape(c)}" title="{tip}">{html.escape(label)}</button>'
        )
    return "".join(out)


def render(reg: Registry, data: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]], list[str]]:
    steps: list[str] = []
    cites_all: list[str] = []

    def collect(cs):
        for c in cs or []:
            if c not in cites_all:
                cites_all.append(c)

    if data.get("answer"):
        paragraphs = []
        displayed: set[str] = set()
        for i, line in enumerate(data["answer"].splitlines()):
            if line.strip():
                body, refs = split_cites(line, [])
                valid = [ref for ref in refs if reg.known(ref)]
                new_refs = [ref for ref in valid if ref not in displayed][:3]
                collect(valid)
                displayed.update(new_refs)
                tag = '<p class="chat-opening">' if i == 0 and data.get("opening") else "<p>"
                paragraphs.append(tag + _esc(body) + _cite_html(reg, new_refs) + "</p>")
        return ["".join(paragraphs)], [reg.resolve(c) for c in cites_all], cites_all

    lead_raw, lead_cites = split_cites(str(data.get("lead") or ""), [])
    lead = _esc(clip(lead_raw, 60))
    valid_lead = [c for c in lead_cites if reg.known(c)]
    collect(valid_lead)
    steps.append('<span class="lead">' + lead + _cite_html(reg, valid_lead) + "</span>")
    points = [p for p in (data.get("points") or []) if isinstance(p, dict)][:4]
    if points:
        items = []
        for p in points:
            raw_txt, merged = split_cites(str(p.get("text") or ""), list(p.get("cites") or []))
            txt = _esc(clip(raw_txt, 120))
            cs = [c for c in merged if reg.known(c)]
            collect(cs)
            items.append("<li>" + txt + _cite_html(reg, cs) + "</li>")
        steps.append('<ul class="bullets">' + "".join(items) + "</ul>")
    meaning_raw, meaning_cites = split_cites(str(data.get("meaning") or ""), [])
    if meaning_raw:
        valid_meaning = [c for c in meaning_cites if reg.known(c)]
        collect(valid_meaning)
        steps.append(
            '<p class="meaning">' + _esc(clip(meaning_raw, 120)) + _cite_html(reg, valid_meaning) + "</p>"
        )
    actions = [a for a in (data.get("actions") or []) if isinstance(a, dict)][:3]
    if actions:
        items = []
        for i, a in enumerate(actions, 1):
            raw_txt, merged = split_cites(str(a.get("text") or ""), list(a.get("cites") or []))
            txt = _esc(clip(raw_txt, 80))
            when = _esc(clip(a.get("when"), 40))
            ok = _esc(clip(a.get("success"), 60))
            cs = [c for c in merged if reg.known(c)]
            collect(cs)
            meta = ""
            if when or ok:
                meta = (
                    '<span class="act-meta">'
                    + " · ".join(
                        x
                        for x in [("时间：" + when) if when else "", ("判断标准：" + ok) if ok else ""]
                        if x
                    )
                    + "</span>"
                )
            items.append(f'<li><b class="act-n">{i}</b>{txt}{_cite_html(reg, cs)}{meta}</li>')
        steps.append('<ol class="act-list">' + "".join(items) + "</ol>")
    sources = [reg.resolve(c) for c in cites_all]
    return steps, [s for s in sources if s], cites_all


def plain(data: dict[str, Any]) -> str:
    bits = [str(data.get("lead") or ""), str(data.get("meaning") or "")]
    for p in data.get("points") or []:
        if isinstance(p, dict):
            bits.append(str(p.get("text") or ""))
    for a in data.get("actions") or []:
        if isinstance(a, dict):
            bits.append(str(a.get("text") or "") + str(a.get("success") or ""))
    return INLINE.sub("", data.get("answer") or " ".join(bits))
