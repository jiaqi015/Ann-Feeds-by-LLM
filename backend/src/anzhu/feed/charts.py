"""图表构建工具：Agent 只产出 spec，前端固定渲染。"""

from __future__ import annotations


def bars(caption, items, hl_last=False, note=""):
    out = [{"label": a, "value": b, "display": c} for a, b, c in items]
    if hl_last and out:
        out[-1]["hl"] = True
    ch = {"type": "bars", "caption": caption, "items": out}
    if note:
        ch["note"] = note
    return ch


def steps(caption, pairs, note=""):
    ch = {"type": "steps", "caption": caption, "points": [[a, b] for a, b in pairs]}
    if note:
        ch["note"] = note
    return ch


def progress(caption, items, note=""):
    out = [{"label": a, "done": b, **({"value": c} if c else {})} for a, b, c in items]
    ch = {"type": "progress", "caption": caption, "items": out}
    if note:
        ch["note"] = note
    return ch


def vs(caption, left, right, note=""):
    ch = {
        "type": "vs",
        "caption": caption,
        "sides": [
            {"label": left[0], "value": left[1], "sub": left[2]},
            {"label": right[0], "value": right[1], "sub": right[2], "hl": True},
        ],
    }
    if note:
        ch["note"] = note
    return ch


def timeline(caption, items, note=""):
    ch = {"type": "timeline", "caption": caption, "items": [[a, b] for a, b in items]}
    if note:
        ch["note"] = note
    return ch
