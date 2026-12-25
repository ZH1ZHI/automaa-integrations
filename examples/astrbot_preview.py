"""Render replies locally. A future AstrBot plugin supplies the authenticated context."""

import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "custom_components" / "automaa"
if __name__ == "__main__" and (DEMO / "automaa_status").is_dir():
    sys.path.insert(0, str(DEMO))

from automaa_status import Snapshot, read_snapshot  # noqa: E402

STATES = {"running": "运行中", "busy": "忙碌", "stopping": "停止中", "idle": "空闲"}
OUTCOMES = {
    "completed": "完成",
    "partial": "部分完成",
    "failed": "失败",
    "stopped": "已停止",
    "interrupted": "运行中断",
}
QUERIES = ("MAA 状态", "MAA 理智", "MAA 上次", "MAA 计划")


def reply(
    status: Snapshot, command: str, *, authorized: bool = False, group: bool = False
) -> str | None:
    if not authorized:
        return None
    if command not in QUERIES:
        return "仅支持只读查询。"
    if command == "MAA 状态":
        text = STATES[status.state]
        if status.progress is not None:
            text += f"，进度 {status.progress:g}%"
        if status.stale:
            text += "（进度长时间未更新）"
        return text
    if group:
        return "请在授权私聊中查询。"
    if command == "MAA 计划":
        return f"下次定时 {status.next_run:%m-%d %H:%M} UTC" if status.next_run else "暂无定时。"
    lines = []
    for p in status.plans.values():
        label = f"方案 {p.number}"
        if command == "MAA 上次":
            outcome = OUTCOMES.get(p.outcome, "无近期记录")
            counts = ""
            if p.outcome:
                failed = p.failed if p.failed is not None else "未知"
                unconfirmed = p.unconfirmed if p.unconfirmed is not None else "未知"
                counts = f"，失败 {failed}，未确认 {unconfirmed}"
            lines.append(f"{label} · {outcome}{counts}")
        elif r := p.reading:
            value = f"预计 {r.estimated}" if r.estimated is not None else f"实测 {r.observed}"
            eta = f"，预计 {r.full_at:%m-%d %H:%M} UTC 回满" if r.full_at else ""
            lines.append(
                f"{label} · 账号 {r.number} {value}/{r.maximum}{eta} · 读数 {p.covered}/{p.accounts}"
            )
        else:
            lines.append(f"{label} · 无可靠理智读数")
    return "\n".join(lines) or "暂无方案。"


if __name__ == "__main__":
    snapshot = read_snapshot(DEMO / "demo.json")
    print(f"虚构数据 · {snapshot.generated:%Y-%m-%d %H:%M} UTC · 授权私聊预览")
    for query in QUERIES:
        print(query)
        print(reply(snapshot, query, authorized=True))
