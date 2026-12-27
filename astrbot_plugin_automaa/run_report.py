"""An explicit private request for one completed AutoMAA run. Never used by the poller."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from . import pairing
from .automaa_status import Snapshot
from .automaa_status.remote import Client, RemoteError
from .automaa_status.report import (
    Account,
    ReportError,
    ReportView,
    offline_report,
)
from .mobile import OUTCOMES, dot, local

if TYPE_CHECKING:
    from .queries import Caller, Queries

COMMAND = re.compile(
    r"(?i)/?maa[ \t]+(?:AutoMAA[ \t]+)?报告(图)?(?:[ \t]+(?:方案[ \t]+)?([1-9][0-9]{0,5}))?"
)
PROBLEMS = {
    "unknown_plan": "未找到唯一的方案\n发 MAA 方案 查编号",
    "no_history": "暂无已结束的运行",
    "incomplete_history": "运行记录不完整\n无法确定最近一次",
    "no_report": "本次没有报告详情",
    "file": "本地文件只有摘要\n详情需只读 HTTPS 配对",
    "report_gone": "本次报告已不可用\n可能已移出近期历史",
    "invalid_report": "本次报告格式异常",
    "cannot_connect": "本次详情暂时不可用",
    "rate_limited": "查询过于频繁\n请稍后再试",
    "invalid_file": "本地快照不可用",
    "disabled": "AutoMAA 来源未启用",
    "stale": "快照已过期\n请刷新后查询",
    "clock": "快照时间异常\n请检查设备时钟",
}


def headline(view: ReportView) -> tuple[str, str]:
    state = OUTCOMES[view.outcome]
    if view.outcome == "completed":
        state = "已完成"
    alert = view.needs_attention or view.unconfirmed
    if view.failed or view.outcome in ("failed", "interrupted"):
        return "🔴", state
    if alert and view.outcome == "completed":
        return "🟡", "已完成，有提醒"
    return ("🟡" if alert else dot(view.outcome)), state


def facts(row: Account) -> list[str]:
    lines = list(row.alerts)
    if row.attention and not lines:
        lines.append("尚有任务未处理")
    if row.tasks:
        lines.append("完成 " + "、".join(row.tasks))
    lines.extend(row.battles)
    if row.hidden_drops:
        lines.append("其他掉落请在 Mac 查看")
    lines.extend(f"{d.name} × {d.quantity}" for d in row.drops)
    if row.sanity:
        lines.append(f"结束理智 {row.sanity.current}/{row.sanity.maximum}")
        lines.append("当时预计回满 " + local(row.sanity.full_at))
    return lines


def _narrow(value: str) -> str:
    """Wrap long account details before a narrow QQ chat bubble splits the text."""
    result = []
    line = ""
    width = 0
    for char in value:
        size = 1 if char.isascii() else 2
        if width + size > 24:
            at = max(line.rfind("，"), line.rfind("、"))
            if at < 4:
                at = line.rfind(" ")
            if at < 4:
                result.append(line)
                line = ""
            else:
                result.append(line[:at])
                line = line[at + 1 :]
            width = sum(1 if c.isascii() else 2 for c in line)
        line += char
        width += size
    return "\n".join([*result, line]).strip()


@dataclass(frozen=True)
class Reply:
    view: ReportView
    demo: bool
    generated: datetime = field(repr=False)
    device: pairing.Session | None = field(default=None, repr=False)

    @property
    def title(self) -> str:
        return f"方案 {self.view.number}" if self.view.number is not None else "历史方案"

    @property
    def caption(self) -> str:
        return (
            "【模拟】\n" if self.demo else ""
        ) + f"MAA 报告 · {self.title}\n{local(self.view.updated_at)}"

    async def for_delivery(self, queries: Queries, caller: Caller) -> Reply | str | None:
        """Check again after waiting for a renderer. Never send an old PNG."""
        if self.device:
            try:
                if self.device != await asyncio.to_thread(
                    pairing.read_session, queries.file.parent
                ):
                    return None
            except RemoteError:
                return None
        if (
            not queries.allowed(caller)
            or caller.kind != "private"
            or (self.device is not None and self.device != queries.device)
        ):
            return None
        issue = queries.timestamp_issue(
            self.generated, datetime.now(timezone.utc), private_check=True
        )
        if issue == "rewound":
            return "MAA 报告\n已有更新的状态\n请重新查询"
        if issue:
            return "MAA 报告\n" + PROBLEMS["clock" if issue == "future" else "stale"]
        return self

    def text(self) -> str:
        view = self.view
        sign, state = headline(view)
        parts = [self.caption, f"{sign} {state}"]
        if view.failed:
            parts.append(f"失败 {view.failed} 步")
        if view.unconfirmed:
            parts.append(f"未确认 {view.unconfirmed} 步")
        detail = view.detail
        if detail is None:
            parts.extend(["", PROBLEMS[view.problem]])
            return "\n".join(parts)
        if detail.common_tasks:
            parts.append(_narrow("共同完成 " + "、".join(detail.common_tasks)))
        if detail.carried:
            parts.append(f"沿用上次 {detail.carried} 个账号")
        shown = 0
        for row in detail.accounts[:6]:
            lines = [f"账号 {row.number} · {row.server}", f"已处理 {row.resolved}/{row.total} 步"]
            items = facts(row)
            lines.extend(_narrow(s) for s in items[:10])
            if len(items) > 10:
                lines.append("其余请在 Mac 查看")
            block = "\n".join(lines)
            if sum(map(len, parts)) + len(block) > 1100:
                break
            parts.extend(["", block])
            shown += 1
        if len(detail.accounts) > shown:
            parts.extend(["", f"另有 {len(detail.accounts) - shown} 个账号", "请在 Mac 查看"])
        if shown:
            parts.extend(["", "账号按运行时编号", "已处理含跳过和人工处理"])
        return "\n".join(parts)


async def read(queries: Queries, caller: Caller, number: int | None) -> Reply | str | None:
    """Re-check recipient and session during I/O. No detail in shared or persisted caches."""
    from .queries import ERRORS

    if not queries.allowed(caller):
        return None
    if caller.kind != "private":
        return "报告仅限授权好友私聊"
    device = None
    generated = None

    async def validate(status: Snapshot):
        nonlocal generated
        if device:
            if (
                device != await asyncio.to_thread(pairing.read_session, queries.file.parent)
                or queries.device != device
            ):
                raise RemoteError("session_changed")
        if not queries.allowed(caller):
            raise RemoteError("denied")
        now = datetime.now(timezone.utc)
        if issue := queries.timestamp_issue(
            status.generated, now, private_check=True, remember=True
        ):
            raise ReportError("stale" if issue in {"stale", "stale_private"} else "clock")
        generated = status.generated

    try:
        if queries.source == "https":
            device = await asyncio.to_thread(pairing.read_session, queries.file.parent)
            if not queries.allowed(caller):
                return None
            if device != queries.device:
                queries.device = device
                queries.last = queries.latest = None
            client = Client(device.origin, pairing.exchange)
            view = await client.latest_report(device.token, plan_number=number, validate=validate)
        else:
            status = await queries.native_snapshot()
            if isinstance(status, str):
                raise ReportError(status)
            await validate(status)
            view = await asyncio.to_thread(
                offline_report, status, number, demo=queries.source == "demo"
            )
        if generated is None or not queries.allowed(caller):
            return None
        return Reply(view, queries.source == "demo", generated, device)
    except (RemoteError, ReportError) as error:
        if not queries.allowed(caller) or str(error) == "denied":
            return None
        if (
            str(error)
            in {"invalid_auth", "forbidden", "control_granted", "session_changed", "unpaired"}
            and device == queries.device
        ):
            queries.device = queries.last = queries.latest = None
        reason = PROBLEMS.get(str(error)) or ERRORS.get(str(error)) or "报告暂不可用"
        return ("【模拟】\n" if queries.source == "demo" else "") + "MAA 报告\n" + reason
