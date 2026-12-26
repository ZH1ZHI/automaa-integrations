"""Authorize read-only queries before touching a file or the paired device."""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import pairing
from .automaa_status import InvalidStatus, Snapshot, read_snapshot
from .automaa_status.ecosystem import SOURCES, Observation, read_observation
from .automaa_status.mxu import read_mxu
from .automaa_status.remote import Client, RemoteError
from .messages import SOURCE_NAMES
from .reports import OUTCOMES, STATES, details, local

PREFIX = r"(?i)^/?maa(?=\s|$)"
QUERY = re.compile(
    r"(?i)/?maa[ \t]+(?:(方舟|终末地|官方|AutoMAA|MXU|CLI|Core|Windows)[ \t]+)?"
    r"(状态|理智|上次|计划|回满|异常|今日|历史|进度|来源|"
    r"方案(?:[ \t]+[1-9][0-9]{0,5})?|账号(?:[ \t]+[1-9][0-9]{0,5}){0,2})"
)
TARGETS = {
    "终末地": "mxu",
    "mxu": "mxu",
    "cli": "maa-cli",
    "core": "maa-core",
    "windows": "maa-wpf",
    "automaa": "automaa",
}
SHORTCUTS = {
    "1": "状态",
    "2": "理智",
    "3": "上次",
    "4": "计划",
    "5": "官方 状态",
    "6": "AutoMAA 状态",
    "7": "回满",
    "8": "异常",
    "9": "今日",
    "10": "历史",
    "11": "进度",
    "12": "来源",
    "13": "账号",
    "14": "方案",
    "15": "官方 上次",
    "16": "提醒",
}
MENU = re.compile(r"(?i)/?maa[ \t]+(菜单|卡片|" + "|".join(SHORTCUTS) + ")")
REMINDER = re.compile(r"(?i)/?maa[ \t]+(?:提醒|16)")
NOTIFY_OFF = "管理员尚未开启主动提醒，或接收端暂不可用。"
MENU_TEXT = (
    "方舟 · 只读查询\n"
    + "\n".join(
        f"MAA {i} {SHORTCUTS[str(i)]}　·　MAA {i + 1} {SHORTCUTS[str(i + 1)]}"
        for i in range(1, len(SHORTCUTS), 2)
    )
    + "\n指定方案用 MAA 方案 2，查单个账号用 MAA 账号 1 2。"
)
ID = re.compile(r"[1-9][0-9]{0,19}")
HELP = "只读查询可用 MAA 状态、MAA 理智、MAA 上次、MAA 计划。发送 MAA 菜单 查看快捷指令。"
EXTRA_HELP = "\n可按来源查询，如 MAA 官方 状态、MAA 方舟 状态。"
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

    if query not in ("理智", "上次", "计划"):
        return details(status, query)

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


def extra_settings(config: dict) -> tuple[tuple[str, ...], int]:
    if config.get("source") not in ("file", "https", "off"):
        return (), 0
    values = config.get("extra_sources", [])
    port = config.get("mxu_port", 0)
    kinds = tuple(s for s in SOURCES if isinstance(values, list) and s in values)
    return kinds, port if type(port) is int and 0 <= port <= 65535 else -1


def describe(obs: Observation, query: str, group: bool) -> str:
    state = {
        "idle": "空闲",
        "running": "运行中",
        "unknown": "运行状态未知",
        "no_instance": "无实例",
        "polling": "收到轮询，运行状态未知",
    }[obs.state]
    if group:
        return state
    result = {
        **OUTCOMES,
        "notice": "收到通知",
        "acknowledged": "命令回执成功",
        "rejected": "命令回执失败",
    }.get(obs.outcome)
    if query == "上次":
        return result or "暂无可确认的结果"
    parts = [state]
    if obs.instances:
        parts.append(f"已连接 {obs.connected}/{obs.instances}")
    if obs.position:
        parts.append(f"第 {obs.position}/{obs.total} 项")
    if obs.completed is not None:
        parts.append(f"完成 {obs.completed}，失败 {obs.failed}")
    elif obs.kind == "mxu":
        parts.append(f"共 {obs.total} 项，结果计数不完整")
    if result:
        parts.append(result)
    return " · ".join(parts)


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
        self.extras, self.port = extra_settings(config)
        self.reads: dict[str, asyncio.Task] = {}
        self.timestamps: dict[str, datetime] = {}
        self.closed = False

    def authorized(self, who: Caller) -> bool:
        return authorized(self.config, who)

    async def close(self) -> None:
        self.closed = True
        reads = list(self.reads.values())
        for task in reads:
            task.cancel()
        await asyncio.gather(*reads, return_exceptions=True)
        self.timestamps.clear()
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
            and extra_settings(self.config) == (self.extras, self.port)
        )

    async def _observe(self, kind: str) -> Observation | str:
        try:
            if kind == "mxu" and self.port:
                obs = await asyncio.to_thread(read_mxu, self.port)
            else:
                obs = await asyncio.to_thread(
                    read_observation, self.file.parent / "sources" / f"{kind}.json", kind
                )
            problem = obs.problem(
                datetime.now(timezone.utc), self.max_age, self.timestamps.get(kind)
            )
            if problem:
                return {
                    "stale": "快照已过期",
                    "future": "快照时间异常",
                    "rollback": "快照时间倒退",
                }[problem]
            self.timestamps[kind] = obs.generated
            return obs
        except InvalidStatus:
            return "状态暂不可用"
        finally:
            self.reads.pop(kind, None)

    async def _extra(self, kind: str, query: str, group: bool) -> str:
        label = SOURCE_NAMES[kind]
        if query not in ("上次", "状态", "异常", "来源"):
            return f"{label} 不提供{query}。"
        if kind not in self.reads:
            self.reads[kind] = asyncio.create_task(self._observe(kind))
        obs = await asyncio.shield(self.reads[kind])
        if isinstance(obs, str):
            return f"【{label}】状态暂不可用" if group else f"【{label}】{obs}"
        if query == "来源":
            age = (datetime.now(timezone.utc) - obs.generated).total_seconds()
            return f"【{label}】{ago(age)}生成 · {local(obs.generated)}"
        if query == "异常":
            if obs.outcome in ("failed", "rejected", "interrupted") or obs.failed:
                summary = describe(obs, "上次", False)
                if obs.failed:
                    summary = f"失败 {obs.failed} 项"
            elif obs.state in ("polling", "unknown", "no_instance"):
                summary = describe(obs, "状态", False)
            else:
                summary = "未报告异常"
            return f"【{label}】{summary}"
        stamp = "" if group else f" · {local(obs.generated)}"
        return f"【{label}{stamp}】{describe(obs, query, group)}"

    def _targets(self, target: str, query: str) -> list[str]:
        native = [] if self.source == "off" else ["automaa"]
        enabled = [*native, *self.extras]
        if target in TARGETS:
            kind = TARGETS[target]
            return [kind] if kind in enabled else []
        if target == "官方":
            return [k for k in self.extras if k != "mxu"]
        if query not in ("状态", "来源", "异常"):
            return native
        return [k for k in enabled if target != "方舟" or k != "mxu"]

    async def answer(self, who: Caller, message: str) -> str | None:
        if not self._allowed(who):
            return None
        message = message.strip()
        if not re.match(PREFIX, message):
            return None
        group = who.kind == "group"
        if shortcut := MENU.fullmatch(message):
            if group:
                return "快捷指令仅限授权好友私聊。"
            choice = shortcut.group(1)
            if choice not in SHORTCUTS:
                return MENU_TEXT
            message = "MAA " + SHORTCUTS[choice]
        if REMINDER.fullmatch(message):
            return "提醒只支持已授权的好友私聊。" if group else NOTIFY_OFF
        match = QUERY.fullmatch(message)
        if not match:
            return (
                "群聊仅支持只读查询 MAA 状态。"
                if group
                else HELP + (EXTRA_HELP if self.extras else "")
            )
        target, query = (match.group(1) or "").lower(), " ".join(match.group(2).split())
        if group and query != "状态":
            return "请在授权私聊中查询。"
        targets = self._targets(target, query)
        if not targets:
            return "该来源未启用。"
        try:
            replies = await asyncio.gather(
                *(
                    self._native(who, query, group)
                    if k == "automaa"
                    else self._extra(k, query, group)
                    for k in targets
                )
            )
        except asyncio.CancelledError:
            if self.closed:
                return None
            raise
        if not self._allowed(who) or None in replies:
            return None
        if query == "来源" and (self.extras or self.source != "demo"):
            replies.insert(0, f"已启用来源 · 有效期 {self.max_age} 秒 · 北京时间")
        return "\n".join(replies)

    async def _native(self, who: Caller, query: str, group: bool) -> str | None:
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
            if query in ("来源", "异常"):
                label = "AutoMAA · " + label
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
        if query == "来源":
            if self.source == "demo":
                return "【AutoMAA】内置模拟数据，不检查时效。"
            return f"【{label}】{ago(age)}生成 · {local(status.generated)}"
        if self.source == "https":
            label = "AutoMAA 在线"
            if not group:
                label += f" · {ago(age)}生成"
        elif not group:
            label += f" · 北京时间 {local(status.generated)}"
        return f"【{label}】\n{render(status, query, group)}"
