"""查询已保存资料和准备需要用户确认的站内跟进。"""
from __future__ import annotations

import re
from typing import Any

from anzhu.followup import tasks


def run(question: str, owner: dict[str, Any]) -> tuple[str, dict, list] | None:
    q = re.sub(r"\s+", "", question)
    if tasks.weekly_request(q):
        return "准备跟进", {"answer": "这份公开周报我可以帮你盯。点确认，我先对一下现在是哪一期，有新一期会在任务里告诉你。"}, [
            {"label": "确认跟进周报", "act": "watch:openhouse-weekly"},
        ]

    if re.search(r"帮我.{0,6}(盯|跟进)|有变化.{0,4}(提醒|告诉)|就.{0,3}(提醒|告诉)我", q) and re.search(
        r"同户型|竞品|降价|调价|带看|看房时间", q
    ):
        return "跟进能力", {
            "answer": "这条可以先记在任务里。房源有新价格或带看消息时，你把维护人的反馈发给我，我接着帮你判断要不要调整。",
        }, [{"label": "打开任务", "act": "go:follow"}]

    if "底线价" in q and any(word in q for word in ("多少", "记得", "确认过", "设了")):
        floor = (owner.get("floor") or {}).get("price")
        lead = f"你确认的底线价是 {floor} 万。[M:floor]" if floor else "你还没确认底线价。[M:floor]"
        return "读取已确认设置", {"lead": lead}, [{"label": "查看我家设置", "act": "go:mine"}]

    if any(word in q for word in ("记住了我", "记住的事", "我的画像", "我家画像", "记得我家")):
        rows = [row for row in owner.get("profile") or [] if row.get("text")]
        points = [{"text": f"{row.get('label')}：{row['text']}（{row.get('src') or '来源待确认'}）",
                   "cites": ["M:profile"]} for row in rows[:4]]
        lead = "这是小安保存的画像。" if points else "当前还没有保存画像。"
        return "读取画像", {"lead": lead, "points": points}, [{"label": "查看并修正画像", "act": "go:mine"}]

    if any(word in q for word in ("我的跟进", "我的任务", "在盯什么", "任务有什么进展")):
        rows = [row for row in owner.get("tasks") or [] if row.get("status") != tasks.ENDED]
        points = [{"text": f"{row.get('title')} · {tasks.label(row)}",
                   "cites": ["M:tasks"]} for row in rows[:4]]
        lead = f"任务清单里有 {len(rows)} 条未结束的记录。" if points else "目前没有未结束的跟进任务。"
        return "读取跟进", {"lead": lead, "points": points}, [{"label": "打开任务", "act": "go:follow"}]

    return None
