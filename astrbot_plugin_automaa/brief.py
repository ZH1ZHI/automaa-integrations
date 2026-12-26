"""Read one coherent, privacy-limited view for manual cards and daily summaries."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone

from .automaa_status import Snapshot
from .automaa_status.ecosystem import Observation
from .messages import SOURCE_NAMES
from .mobile import BEIJING, client_status, local, state_line
from .queries import ERRORS, Queries
from .reports import details


@dataclass(frozen=True)
class ClientRow:
    kind: str
    observation: Observation | None
    problem: str = ""

    def lines(self) -> list[str]:
        if self.observation:
            return client_status(self.observation, "状态", False).splitlines()
        return [SOURCE_NAMES[self.kind], "⚪ " + self.problem]


@dataclass(frozen=True)
class Brief:
    now: datetime
    demo: bool
    status: Snapshot | None
    problem: str
    clients: tuple[ClientRow, ...]

    @property
    def clock(self):
        return self.status.generated if self.demo and self.status else self.now

    @property
    def same_day(self):
        if not self.status:
            return False
        try:
            return (
                self.status.generated.astimezone(BEIJING).date()
                == self.clock.astimezone(BEIJING).date()
            )
        except OverflowError:
            return False


async def collect(q: Queries, *, now: datetime | None = None, private_check: bool = False) -> Brief:
    """Use the query reader and its time limits. Do not log or persist raw responses."""

    async def native():
        if q.source == "off":
            return None
        try:
            return await asyncio.wait_for(q.native_snapshot(), 7)
        except Exception:
            return "cannot_connect"

    async def extra(kind):
        try:
            item = await asyncio.wait_for(q.observation(kind), 6)
        except Exception:
            item = "状态暂不可用"
        if isinstance(item, Observation):
            return ClientRow(kind, item)
        safe = (
            item
            if item in ("快照已过期", "快照时间异常", "快照时间倒退", "来源未启用")
            else "状态暂不可用"
        )
        return ClientRow(kind, None, safe)

    sources = () if private_check else q.extras
    status, *others = await asyncio.gather(native(), *(extra(k) for k in sources))
    stamp = now or datetime.now(timezone.utc)
    problem = ""
    if isinstance(status, str):
        problem = ERRORS.get(status, "快照不可用").splitlines()[0]
        status = None
    if status and (issue := q.accept_snapshot(status, stamp, private_check=private_check)):
        problem = issue.splitlines()[0]
        status = None
    return Brief(stamp, q.source == "demo", status, problem, tuple(others))


def earliest(status: Snapshot):
    rows = [
        (r.full_at, p.number, r.number)
        for p in status.plans.values()
        for r in p.readings
        if r.full_at
    ]
    return min(rows, default=None)


def digest(view: Brief) -> str:
    """A bounded private text. Deliberately exclude local aliases and any event identifiers."""
    blocks = [("【模拟】\n" if view.demo else "") + f"MAA 日报 · 北京时间\n{local(view.clock)}"]
    if status := view.status:
        native = ["AutoMAA", state_line(status)]
        if status.stale:
            native.append("🟡 进度长时间未更新")
        if view.same_day:
            native.append(details(status, "今日"))
        else:
            native.append("快照跨日，未统计今天")
        review = sum(bool(p.needs_review or p.unconfirmed) for p in status.plans.values())
        if review:
            native.append(f"🟡 {review} 个方案需核对")
        blocks.append("\n".join(native))
        times = []
        if soon := earliest(status):
            when, plan, account = soon
            label = "预计已回满" if when <= status.generated else f"预计回满 {local(when)}"
            times.extend([f"方案 {plan} · 账号 {account}", label])
        elif status.plans:
            times.append("暂无可靠回满时间")
        if status.next_run:
            times.append(f"下次定时 {local(status.next_run)}")
        if times:
            blocks.append("\n".join(times))
    elif view.problem:
        blocks.append("AutoMAA\n⚪ " + view.problem)
    for client in view.clients:
        lines = client.lines()
        if client.observation:
            lines.pop(1)  # Each is a current snapshot, not a daily task count.
        blocks.append("\n".join(lines[:4]))
    if len(blocks) == 1:
        blocks.append("⚪ 没有启用的来源")
    if view.clients:
        blocks.append("客户端仅显示当前状态")
    return "\n\n".join(blocks)
