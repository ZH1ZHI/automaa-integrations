"""Authorize read-only queries before touching a file or the paired device."""

from __future__ import annotations

import asyncio
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import pairing, run_report
from .aliases import LOOKUP, Aliases
from .automaa_status import InvalidStatus, Snapshot, read_snapshot
from .automaa_status.ecosystem import SOURCES, Observation, read_observation
from .automaa_status.mxu import read_mxu
from .automaa_status.remote import Client, RemoteError
from .messages import SOURCE_NAMES
from .mobile import STATES, client_status, local, native_status
from .readiness import readiness
from .reports import details

PREFIX = r"(?i)^/?maa(?=\s|$)"
QUERY = re.compile(
    r"(?i)/?maa[ \t]+(?:(方舟|终末地|官方|AutoMAA|MXU|CLI|Core|Windows)[ \t]+)?"
    r"(状态|理智|上次|计划|回满|异常|今日|历史|进度|来源|"
    r"上号|出门(?:[ \t]+[1-9][0-9]{0,5})?|"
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
NOTIFY_OFF = "⚪ Watch 提醒尚未开启\n或接收端暂不可用"
MENU_LABELS = (
    "全部状态",
    "当前理智",
    "上次运行",
    "定时计划",
    "官方 MAA",
    "AutoMAA",
    "回满顺序",
    "异常排查",
    "今日汇总",
    "最近记录",
    "运行进度",
    "数据时效",
    "账号理智",
    "方案详情",
    "官方结果",
    "提醒状态",
)
MENU_TEXT = (
    "方舟 · 只读查询\n"
    + "\n".join(
        ("\n" if int(n) in (5, 9, 13) else "") + f"MAA {n}　{label}"
        for n, label in zip(SHORTCUTS, MENU_LABELS, strict=True)
    )
    + "\n\n查方案　MAA 方案 2\n查账号　MAA 账号 1 2"
    + "\n\nMAA 上号\nMAA 出门\nMAA 出门图\n单查 MAA 出门 1"
    + "\n\nMAA 状态图\nMAA 理智图\nMAA 日报图\nMAA 提醒设置"
    + "\n\nMAA 报告\nMAA 报告图\n按方案 MAA 报告 2"
)
MENU_HINT = f"120 秒内可选一次\n回复编号 1–{len(SHORTCUTS)}"


def card_caption(numbers: bool) -> str:
    lines = [f"MAA 1 至 MAA {len(SHORTCUTS)}"]
    if numbers:
        lines.append("120 秒内可回一次编号")
    lines.append("例　MAA 7 查回满")
    return "\n".join(lines)


ID = re.compile(r"[1-9][0-9]{0,19}")
HELP = "只读查询\n发送 MAA 菜单 查看\n或试试 MAA 状态"
EXTRA_HELP = "\nMAA 官方 状态\nMAA 方舟 状态"
SNAPSHOT_ISSUES = {
    "future": "快照时间异常\n请检查设备时钟",
    "stale": "快照已过期",
    "rewound": "快照时间倒退",
    "stale_private": "快照已过期\n此项仅看 5 分钟内",
}
ERRORS = {
    "unpaired": "尚未配对\n请在主机做只读配对",
    "invalid_auth": "配对已失效\n请管理员重新配对",
    "session_changed": "配对已变更\n请重新查询",
    "forbidden": "访问被拒绝\n请管理员检查授权",
    "control_granted": "检测到控制权限\n已拒绝本次查询\n请改用只读配对",
    "rate_limited": "查询过于频繁\n请稍后再试",
    "invalid_tls": "证书验证失败\n请管理员检查",
    "invalid_response": "远程状态响应无效\n请稍后再试",
    "cannot_connect": "无法获取最新状态",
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


class Queries:
    def __init__(self, config: dict, path: Path):
        self.config = config
        self.source = config.get("source", "demo")
        self.file = path
        limit = config.get("max_age", 300)
        self.max_age = limit if type(limit) is int and 1 <= limit <= 86400 else 300
        self.last: LastRead | None = None
        self.latest: datetime | None = None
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
        self.device = self.last = self.latest = None

    async def _remote(self) -> Snapshot | str:
        home = self.file.parent
        try:
            device = await asyncio.to_thread(pairing.read_session, home)
            if device != self.device:
                self.last = self.latest = None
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
                self.device = self.last = self.latest = None
            return str(error)
        finally:
            self.pending = None

    def _unavailable(self, reason: str, query: str, group: bool) -> str:
        if group:
            return "AutoMAA\n⚪ 状态暂不可用"
        problem = ERRORS.get(reason, "只读配对配置异常\n请管理员检查")
        text = f"AutoMAA\n⚪ {problem}"
        if reason == "cannot_connect" and query == "状态" and self.last:
            elapsed = (datetime.now(timezone.utc) - self.last.received).total_seconds()
            if 0 <= elapsed <= 86400:
                text += f"\n\n上次记录 · {ago(elapsed)}"
                text += f"\n{local(self.last.generated)}\n{self.last.summary}"
        return text

    def allowed(self, who: Caller) -> bool:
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

    async def observation(self, kind: str) -> Observation | str:
        if self.closed or kind not in self.extras:
            return "来源未启用"
        if kind not in self.reads:
            self.reads[kind] = asyncio.create_task(self._observe(kind))
        return await asyncio.shield(self.reads[kind])

    async def _extra(self, kind: str, query: str, group: bool) -> str:
        label = SOURCE_NAMES[kind]
        if query not in ("上次", "状态", "异常", "来源"):
            return f"{label}\n不提供这项查询。"
        obs = await self.observation(kind)
        if isinstance(obs, str):
            reason = "状态暂不可用" if group else obs
            return f"{label}\n⚪ {reason}"
        if query == "来源":
            age = (datetime.now(timezone.utc) - obs.generated).total_seconds()
            return f"{label}\n{local(obs.generated)}\n{ago(age)}生成"
        return client_status(obs, query, group)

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
        if not self.allowed(who):
            return None
        message = message.strip()
        if not re.match(PREFIX, message):
            return None
        group = who.kind == "group"
        if shortcut := MENU.fullmatch(message):
            if group:
                return "快捷指令仅限好友私聊"
            choice = shortcut.group(1)
            if choice not in SHORTCUTS:
                return MENU_TEXT
            message = "MAA " + SHORTCUTS[choice]
        if REMINDER.fullmatch(message):
            return "提醒只支持已授权的好友私聊。" if group else NOTIFY_OFF
        if request := run_report.COMMAND.fullmatch(message):
            reply = await run_report.read(self, who, int(request[2]) if request[2] else None)
            if isinstance(reply, run_report.Reply):
                reply = await reply.for_delivery(self, who)
                if isinstance(reply, run_report.Reply):
                    return reply.text()
            return reply
        if alias := LOOKUP.fullmatch(message):
            if group:
                return "请在授权私聊中查询。"
            slot = self.aliases().resolve(alias[1])
            if slot is None:
                return "未找到该别名\n发送 MAA 账号 查看"
            message = f"MAA 账号 {slot[0]} {slot[1]}"
        match = QUERY.fullmatch(message)
        if not match:
            return (
                "群聊仅支持只读查询\nMAA 状态"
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
        if not self.allowed(who) or None in replies:
            return None
        if alias and self.aliases().resolve(alias[1]) != slot:
            return None
        if query == "来源" and (self.extras or self.source != "demo"):
            replies.insert(0, f"北京时间\n有效期 {self.max_age} 秒")
        return "\n\n".join(replies)

    def aliases(self) -> Aliases:
        return Aliases.parse(self.config.get("account_aliases", []))

    async def native_snapshot(self) -> Snapshot | str:
        """Shared read for authorized queries and dashboard diagnostics, without a chat reply."""
        if self.closed:
            return "closed"
        if self.source == "https":
            # Concurrent callers share the read, never the rendered reply or permissions.
            if self.pending is None:
                self.pending = asyncio.create_task(self._remote())
            return await asyncio.shield(self.pending)
        if self.source in ("demo", "file"):
            path = Path(__file__).with_name("demo.json") if self.source == "demo" else self.file
            try:
                return await asyncio.to_thread(read_snapshot, path)
            except InvalidStatus:
                return "invalid_file"
        return "disabled"

    def timestamp_issue(
        self,
        generated: datetime,
        now: datetime,
        *,
        private_check: bool = False,
        remember: bool = False,
    ) -> str | None:
        """Return stable codes. Only accepted queries advance the freshness check."""
        if self.source == "demo":
            return None
        age = (now - generated).total_seconds()
        if age < -60:
            return "future"
        if age > self.max_age:
            return "stale"
        if self.latest and generated < self.latest:
            return "rewound"
        if private_check and age > 300:
            return "stale_private"
        if remember:
            self.latest = generated
        return None

    def snapshot_problem(self, status: Snapshot, now: datetime) -> str | None:
        return SNAPSHOT_ISSUES.get(self.timestamp_issue(status.generated, now))

    def accept_snapshot(
        self, status: Snapshot, now: datetime, *, private_check: bool = False
    ) -> str | None:
        """Watch for time moving backwards even when the last query was an image.

        The timestamp is independent of the optional, explicitly historical
        status fallback. Short-lived hints must not inherit a long cache policy.
        """
        issue = self.timestamp_issue(
            status.generated, now, private_check=private_check, remember=True
        )
        return SNAPSHOT_ISSUES.get(issue)

    async def _native(self, who: Caller, query: str, group: bool) -> str | None:
        status = await self.native_snapshot()
        if not self.allowed(who):
            return None
        if status == "invalid_file":
            return "AutoMAA\n⚪ 状态不可用\n请检查快照"
        if status == "disabled":
            return "AutoMAA\n⚪ 数据源不可用"
        if isinstance(status, str):
            return self._unavailable(status, query, group)
        check = query.split()[0] in ("上号", "出门")
        if self.source == "demo":
            now = status.generated
            if query == "来源":
                return "【模拟】\nAutoMAA\n内置数据不检查时效"
            time = "" if group else local(status.generated)
            prefix = "【模拟】\n"
        else:
            now = datetime.now(timezone.utc)
            age = (now - status.generated).total_seconds()
            if problem := self.accept_snapshot(status, now, private_check=check):
                detail = f"\n{ago(age)}生成" if not group and age > self.max_age else ""
                return f"AutoMAA\n⚪ {problem}{detail}"
            # Cached replies are labelled historical and never carry a live status dot or bar.
            plan = status.plans.get(status.active_plan)
            summary = (f"方案 {plan.number} · " if plan else "") + STATES[status.state]
            if status.progress is not None:
                summary += f" {status.progress:g}%"
            if status.stale:
                summary += "\n进度长时间未更新"
            self.last = LastRead(status.generated, now, summary)
            remote = self.source == "https"
            if query == "来源":
                source = "远程快照" if remote else "本地快照"
                return f"AutoMAA · {source}\n{local(status.generated)}\n{ago(age)}生成"
            time = "" if group else local(status.generated)
            prefix = ""
            if remote:
                time = "在线" if group else f"{time}\n在线 · {ago(age)}生成"

        names = Aliases({}) if group else self.aliases().for_snapshot(status)
        if query in ("状态", "进度"):
            text = native_status(
                status,
                group,
                time,
                aliases=names,
                compact=self.config.get("compact_progress") is True,
            )
            if query == "进度":
                timing = details(status, query)
                if timing:
                    text += "\n" + timing
            return prefix + text
        if check:
            report = readiness(
                status, query, names, now, compact=self.config.get("compact_progress") is True
            )
        else:
            report = details(status, query, names)
        return f"{prefix}AutoMAA · {query.split()[0]}\n{time}\n\n{report}"
