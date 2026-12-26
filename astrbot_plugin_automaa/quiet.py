"""Per-subscriber Watch holds. Reuse the delivery queue, expiry and retry policy."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone

from .mobile import local

QUIET = re.compile(r"(?i)/?maa[ \t]+(静默预览|结束静默|静默(?:[ \t]+([^\r\n]+))?)")
GUIDE = "只静默 Watch 提醒\n请填 1 到 180 分钟\n例 MAA 静默 45\n日报不受影响"
EMPTY = "暂无待合并的提醒"
ICONS = {"异常": "🔴", "恢复": "🟢", "设备": "⚪", "理智": "🟡", "计划": "🟠", "通知": "⚪"}


def label(until: float) -> str:
    stamp = datetime.fromtimestamp(until, timezone.utc)
    return f"静默至 {local(stamp)}:{stamp.second:02d}"


def digest(db: sqlite3.Connection, sid: int, through: int) -> str:
    """Count only retained and still eligible messages. Never infer current state."""
    counts = dict(
        db.execute(
            """SELECT e.topic,COUNT(*) FROM pending p
           LEFT JOIN event_topics e ON e.event=p.event
           WHERE p.subscriber=? AND p.seq<=? GROUP BY e.topic""",
            (sid, through),
        )
    )
    if not counts:
        return EMPTY
    total = sum(counts.values())
    lines = ["Watch 静默摘要", f"共 {total} 条"]
    for topic, icon in ICONS.items():
        if count := counts.get(topic):
            lines.append(f"{icon} {topic} {count} 条")
    legacy = total - sum(counts.get(topic, 0) for topic in ICONS)
    if legacy:
        lines.append(f"⚪ 其他 {legacy} 条")
    lines.extend(["", "最近收到 · 当时状态"])
    recent = db.execute(
        "SELECT text FROM pending WHERE subscriber=? AND seq<=? ORDER BY seq DESC LIMIT 2",
        (sid, through),
    )
    lines.append("\n\n".join(text for (text,) in recent))
    lines.extend(["", "MAA 8 查当前异常"])
    return "\n".join(lines)


def command(db: sqlite3.Connection, sid: int, match: re.Match[str], clock: float) -> str:
    """Inside the queue's transaction. Only called for the bound private adapter."""
    if match[1] == "静默预览":
        row = db.execute("SELECT through FROM watch_quiet WHERE subscriber=?", (sid,)).fetchone()
        return digest(db, sid, row[0]) if row else EMPTY
    if match[1] == "结束静默":
        changed = db.execute(
            "UPDATE watch_quiet SET until=0 WHERE subscriber=? AND until>?", (sid, clock)
        ).rowcount
        return "Watch 已恢复\n有积压时合并为摘要" if changed else "Watch 当前未静默"
    value = match[2] or ""
    if not re.fullmatch(r"[1-9][0-9]{0,2}", value) or int(value) > 180:
        return GUIDE
    until = clock + int(value) * 60
    # Pending sequence numbers are strictly increasing. Capture only this friend's
    # prefix, including already queued work, without copying any message text.
    db.execute(
        """INSERT INTO watch_quiet(subscriber,until,through)
           SELECT ?,?,COALESCE(MAX(seq),0) FROM pending WHERE subscriber=?
           ON CONFLICT(subscriber) DO UPDATE SET until=excluded.until,through=excluded.through""",
        (sid, until, sid),
    )
    return (
        f"Watch 已静默\n{label(until)}\n北京时间 · 含积压\n届时仅发一份摘要\n日报不受影响\n"
        "MAA 静默预览\nMAA 结束静默"
    )
