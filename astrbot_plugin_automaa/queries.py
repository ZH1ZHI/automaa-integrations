"""QQ permissions and formatting independent of AstrBot, the network and LLMs."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .automaa_status import InvalidStatus, Snapshot, read_snapshot

PREFIX = r"(?i)^/?maa(?=\s|$)"
QUERY = re.compile(r"(?i)/?maa[ \t]+(状态|理智|上次|计划)")
ID = re.compile(r"[1-9][0-9]{0,19}")
BEIJING = timezone(timedelta(hours=8))
STATES = {"running": "运行中", "busy": "忙碌", "stopping": "停止中", "idle": "空闲"}
OUTCOMES = {
    "completed": "完成",
    "partial": "部分完成",
    "failed": "失败",
    "stopped": "已停止",
    "interrupted": "已中断",
}
HELP = "只读查询可用 MAA 状态、MAA 理智、MAA 上次、MAA 计划。"


@dataclass(frozen=True)
class Caller:
    platform: str
    bot: str
    user: str
    kind: str
    group: str = ""


def ids(values: object) -> frozenset[str]:
    if not isinstance(values, list):
        return frozenset()
    return frozenset(s for s in values if isinstance(s, str) and ID.fullmatch(s))


def local(stamp: datetime) -> str:
    return stamp.astimezone(BEIJING).strftime("%m-%d %H:%M")


def render(status: Snapshot, query: str, group: bool) -> str:
    if query == "状态":
        text = STATES[status.state]
        if status.progress is not None:
            text += f"，进度 {status.progress:g}%"
        if status.stale:
            text += "（进度长时间未更新）"
        if not group and (p := status.plans.get(status.active_plan)):
            text = f"方案 {p.number} · {text}"
        return text

    lines = []
    for p in sorted(status.plans.values(), key=lambda plan: plan.number):
        label = f"方案 {p.number}"
        if query == "计划":
            info = f"下次定时 {local(p.next_run)}" if p.next_run else "暂无定时"
        elif query == "上次":
            info = OUTCOMES.get(p.outcome, "暂无记录")
            if p.outcome:
                failed = p.failed if p.failed is not None else "未知"
                pending = p.unconfirmed if p.unconfirmed is not None else "未知"
                info += f"，失败 {failed}，未确认 {pending}"
            if p.needs_review:
                info += "，需在 Mac 核对"
        elif r := p.reading:
            value = f"预计 {r.estimated}" if r.estimated is not None else f"实测 {r.observed}"
            eta = f"，预计 {local(r.full_at)} 回满" if r.full_at else ""
            info = f"账号 {r.number} {value}/{r.maximum}{eta} · 读数 {p.covered}/{p.accounts}"
        else:
            info = "无可靠理智读数"
        lines.append(f"{label} · {info}")
        if len(lines) == 12 and len(status.plans) > 12:
            lines.append(f"其余 {len(status.plans) - 12} 个方案请在 Mac 查看。")
            break
    return "\n".join(lines) or "暂无方案。"


def authorized(config: dict, who: Caller) -> bool:
    """Apply the same current allowlists to queries, subscriptions and every delivery."""
    if who.platform != "aiocqhttp" or not isinstance(who.bot, str) or not ID.fullmatch(who.bot):
        return False
    if (
        who.bot != config.get("bot_id")
        or who.user not in ids(config.get("users"))
        or who.bot == who.user
    ):
        return False
    if who.kind == "private":
        return not who.group
    return who.kind == "group" and who.group in ids(config.get("groups"))


class Queries:
    def __init__(self, config: dict, path: Path):
        self.config = config
        self.source = config.get("source", "demo")
        self.file = path

    def authorized(self, who: Caller) -> bool:
        return authorized(self.config, who)

    async def answer(self, who: Caller, message: str) -> str | None:
        if not self.authorized(who):
            return None
        message = message.strip()
        if not re.match(PREFIX, message):
            return None
        group = who.kind == "group"
        match = QUERY.fullmatch(message)
        if not match:
            return "群聊仅支持只读查询 MAA 状态。" if group else HELP
        query = match.group(1)
        if group and query != "状态":
            return "请在授权私聊中查询。"
        if self.source not in ("demo", "file"):
            return "AutoMAA 数据源不可用。"
        demo = self.source == "demo"
        path = Path(__file__).with_name("demo.json") if demo else self.file
        try:
            status = await asyncio.to_thread(read_snapshot, path)
        except InvalidStatus:
            return "AutoMAA 状态不可用，请检查快照。"
        label = "模拟" if demo else "本地快照"
        if not group:
            label += f" · 北京时间 {local(status.generated)}"
        return f"【{label}】\n{render(status, query, group)}"
