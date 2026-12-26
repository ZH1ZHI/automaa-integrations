"""Authorize read-only queries before touching a file or the paired device."""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import pairing
from .automaa_status import InvalidStatus, Snapshot, read_snapshot
from .automaa_status.remote import Client, RemoteError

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
ERRORS = {
    "unpaired": "请管理员先在 AstrBot 主机完成只读配对。",
    "invalid_auth": "配对已失效，请管理员重新配对。",
    "session_changed": "配对已变更，请重新查询。",
    "forbidden": "访问被拒绝，请管理员检查授权。",
    "control_granted": "当前设备有控制权限，已拒绝查询。请改用只读配对。",
    "rate_limited": "查询过于频繁，请稍后再试。",
    "invalid_tls": "HTTPS 证书验证失败，请管理员检查。",
    "invalid_response": "远程状态响应无效，请稍后再试。",
    "cannot_connect": "暂时无法获取 AutoMAA 最新状态。",
}


@dataclass(frozen=True)
class Caller:
    platform: str
    bot: str
    user: str
    kind: str
    group: str = ""


@dataclass(frozen=True)
class LastRead:
    generated: datetime
    received: datetime
    summary: str


def ids(values: object) -> frozenset[str]:
    if not isinstance(values, list):
        return frozenset()
    return frozenset(s for s in values if isinstance(s, str) and ID.fullmatch(s))


def local(stamp: datetime) -> str:
    try:
        return stamp.astimezone(BEIJING).strftime("%m-%d %H:%M")
    except OverflowError:
        return "时间无效"


def ago(seconds: float) -> str:
    for unit, size in (("天", 86400), ("小时", 3600), ("分钟", 60), ("秒", 1)):
        if seconds >= size:
            return f"{int(seconds // size)} {unit}前"
    return "刚刚"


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
        limit = config.get("max_age", 300)
        self.max_age = limit if type(limit) is int and 1 <= limit <= 86400 else 300
        self.last: LastRead | None = None
        self.device: pairing.Session | None = None
        self.pending: asyncio.Task | None = None
        self.closed = False

    def authorized(self, who: Caller) -> bool:
        return authorized(self.config, who)

    async def close(self) -> None:
        self.closed = True
        if self.pending:
            self.pending.cancel()
            with suppress(asyncio.CancelledError):
                await self.pending
        self.device = self.last = None

    async def _remote(self) -> Snapshot | str:
        home = self.file.parent
        try:
            device = await asyncio.to_thread(pairing.read_session, home)
            if device != self.device:
                self.last = None
                self.device = device
            client = Client(device.origin, pairing.exchange)
            try:
                result = await client.status(device.token)
            finally:
                # Pairing may have been removed or replaced while the Mac was responding.
                if device != await asyncio.to_thread(pairing.read_session, home):
                    raise RemoteError("session_changed")
            return result
        except RemoteError as error:
            if str(error) != "cannot_connect":
                self.device = self.last = None
            return str(error)
        finally:
            self.pending = None

    def _unavailable(self, reason: str, query: str, group: bool) -> str:
        if group:
            return "AutoMAA 状态暂不可用。"
        text = ERRORS.get(reason, "只读配对配置异常，请管理员检查。")
        if reason == "cannot_connect" and query == "状态" and self.last:
            elapsed = (datetime.now(timezone.utc) - self.last.received).total_seconds()
            if 0 <= elapsed <= 86400:
                text += f"\n上次成功读取 · {ago(elapsed)}"
                text += f"\n上次记录（北京时间 {local(self.last.generated)}）· {self.last.summary}"
        return text

    def _allowed(self, who: Caller) -> bool:
        return (
            not self.closed
            and self.authorized(who)
            and self.config.get("source", "demo") == self.source
        )

    async def answer(self, who: Caller, message: str) -> str | None:
        if not self._allowed(who):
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
        if self.source == "https":
            # Concurrent callers share the read, never the rendered reply or permissions.
            if self.pending is None:
                self.pending = asyncio.create_task(self._remote())
            try:
                status = await asyncio.shield(self.pending)
            except asyncio.CancelledError:
                if self.closed:
                    return None
                raise
        elif self.source in ("demo", "file"):
            path = Path(__file__).with_name("demo.json") if self.source == "demo" else self.file
            try:
                status = await asyncio.to_thread(read_snapshot, path)
            except InvalidStatus:
                return "AutoMAA 状态不可用，请检查快照。"
        else:
            return "AutoMAA 数据源不可用。"

        if not self._allowed(who):
            return None
        if isinstance(status, str):
            return self._unavailable(status, query, group)
        label = {"demo": "模拟", "file": "本地快照", "https": "远程快照"}[self.source]
        if self.source != "demo":
            now = datetime.now(timezone.utc)
            age = (now - status.generated).total_seconds()
            if age < -60:
                return f"{label}时间异常，请检查时钟。"
            if age > self.max_age:
                detail = "" if group else f"（{ago(age)}生成）"
                return f"{label}已过期{detail}，暂时无法确认当前状态。"
            if self.last and status.generated < self.last.generated:
                return f"{label}时间倒退，暂时无法确认当前状态。"
            self.last = LastRead(status.generated, now, render(status, "状态", False))
        if self.source == "https":
            label = "AutoMAA 在线"
            if not group:
                label += f" · {ago(age)}生成"
        elif not group:
            label += f" · 北京时间 {local(status.generated)}"
        return f"【{label}】\n{render(status, query, group)}"
