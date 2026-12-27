"""Small, display-safe subset of one AutoMAA v1 run report. No network or persistence."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import Run, Snapshot, _utc
from .drop_names import DROP_NAMES

SERVERS = {
    "简中服 · 官服": "官服",
    "简中服 · Bilibili": "B服",
    "国际服": "国际服",
    "日服": "日服",
    "韩服": "韩服",
    "繁中服": "繁中服",
}
TASKS = {"理智作战", "公开招募", "基建", "信用与购物", "领取奖励"}
ALERTS = {
    "作战待确认，请核对结算记录",
    "请检查游戏更新",
    "请检查登录状态",
    "可能正在维护",
    "请检查账号匹配",
    "请授予录屏权限",
    "执行超时",
    "连接异常，请检查网络和 MaaTools",
    "请检查游戏客户端",
    "尚有任务未执行",
}
REASONS = {
    "理智不足",
    "已达到指定次数",
    "本周剿灭奖励已满",
    "本周奖励已满",
    "已手动确认本周剿灭完成",
    "未能确认剿灭入口",
    "无法进入目标关卡",
    "未找到可用的常规关卡，尚未开始作战",
    "实际关卡与常规目标不符",
    "作战中断",
    "结算掉落未识别",
    "缺少结算证据",
    "MAA 执行失败，具体原因未确认",
    "未确认结算",
}
# Bound each segment, including separators. A grouped phone number or words
# joined with hyphens must not be interpreted as a stage code.
BATTLE = re.compile(
    r"(?:剿灭|作战|OF-F[1-4]|[0-9]{1,2}-[0-9]{1,2}|"
    r"[A-Z]{1,4}[0-9]{0,2}(?:-[A-Z]{1,3}){0,2}-[0-9]{1,2}(?:-[A-Z])?) "
    r"(?:(?:× [1-9][0-9]{0,5}|至少 [1-9][0-9]{0,5} 次)(?:（(?P<reason>[^）]+)）)?|· (?P<stop>.+))"
)


class ReportError(ValueError):
    """Only stable reason codes cross this boundary."""


@dataclass(frozen=True)
class Drop:
    name: str
    quantity: int


@dataclass(frozen=True)
class Sanity:
    current: int
    maximum: int
    full_at: datetime


@dataclass(frozen=True)
class Account:
    number: int
    server: str
    resolved: int
    total: int
    alerts: tuple[str, ...]
    tasks: tuple[str, ...]
    battles: tuple[str, ...]
    drops: tuple[Drop, ...]
    sanity: Sanity | None
    hidden_drops: bool = False

    @property
    def attention(self) -> bool:
        return bool(self.alerts) or self.resolved < self.total


@dataclass(frozen=True)
class Report:
    carried: int
    common_tasks: tuple[str, ...]
    accounts: tuple[Account, ...]


@dataclass(frozen=True)
class ReportView:
    """Never include an identifier, token, arbitrary reason or current account alias."""

    number: int | None
    updated_at: datetime
    outcome: str
    failed: int | None
    unconfirmed: int | None
    needs_attention: bool
    detail: Report | None = None
    problem: str | None = None


def select_run(snapshot: Snapshot, plan_number: int | None = None) -> Run:
    """Only choose an unambiguous ended run. Never select by availability of a report."""
    key = None
    if plan_number is not None:
        matches = [k for k, p in snapshot.plans.items() if p.number == plan_number]
        if type(plan_number) is not int or plan_number < 1 or len(matches) != 1:
            raise ReportError("unknown_plan")
        key = matches[0]
    if snapshot.state in {"running", "stopping"} and not snapshot.active:
        # A legacy status can describe an active run without an identifiable
        # record. We cannot rule out a collision with a history entry.
        raise ReportError("incomplete_history")
    seen = {snapshot.active.id} if snapshot.active else set()
    if not snapshot.history_complete or len(snapshot.history) > 20:
        raise ReportError("incomplete_history")
    candidates = []
    for run in snapshot.history:
        if run.id in seen or not run.started_at <= run.updated_at <= snapshot.generated:
            raise ReportError("incomplete_history")
        seen.add(run.id)
        if key is None or key == run.plan_id:
            candidates.append(run)
    if not candidates:
        raise ReportError("no_history")
    # The source order is retained only for equal (second-resolution) times.
    selected = max(candidates, key=lambda row: (row.updated_at, row.started_at))
    plan = snapshot.plans.get(selected.plan_id)
    if plan and sum(p.number == plan.number for p in snapshot.plans.values()) != 1:
        raise ReportError("unknown_plan")
    # The ordinary status parser also accepts legacy values. Apply the stricter
    # public report limits before using the selected ID in a detail request.
    if (plan and not 1 <= plan.number <= 999_999) or any(
        count is not None and not 0 <= count <= 999_999
        for count in (selected.failed, selected.unconfirmed)
    ):
        raise ReportError("incomplete_history")
    return selected


def summary(
    snapshot: Snapshot, run: Run, *, detail: Report | None = None, problem: str | None = None
) -> ReportView:
    plan = snapshot.plans.get(run.plan_id)
    return ReportView(
        plan.number if plan else None,
        run.updated_at,
        run.outcome,
        run.failed,
        run.unconfirmed,
        run.needs_attention or bool(detail and any(row.attention for row in detail.accounts)),
        detail,
        problem,
    )


def _count(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 999_999:
        raise ReportError("invalid_report")
    return value


def _items(values, limit):
    if not isinstance(values, list) or len(values) > limit:
        raise ReportError("invalid_report")
    return values


def _text(value):
    if not isinstance(value, str) or not value or len(value) > 128:
        raise ReportError("invalid_report")
    return value


def _tasks(values):
    return tuple(s if s in TASKS else "其他任务" for s in map(_text, _items(values, 16)))


def _alert(value):
    line = _text(value)
    if line in ALERTS or (line.endswith("失败") and all(t in TASKS for t in line[:-2].split("、"))):
        return line
    return "其他提醒，请在 Mac 查看"


def _battle(value):
    match = BATTLE.fullmatch(_text(value))
    if match:
        reason = match["reason"] or match["stop"]
        if not reason or reason in REASONS:
            return value
    return "结算详情请在 Mac 查看"


def _drops(values):
    for item in _items(values, 3):
        name = _text(item["name"])
        quantity = _count(item["quantity"], 1)
        if name in DROP_NAMES:
            yield Drop(name, quantity)


def _account(row):
    total = _count(row["total"])
    resolved = _count(row["resolved"])
    if resolved > total:
        raise ReportError("invalid_report")
    reading = row.get("sanity")
    sanity = None
    if reading is not None:
        sanity = Sanity(
            _count(reading["current"]), _count(reading["maximum"], 1), _utc(reading["fullAt"])
        )
    drops = tuple(_drops(row["drops"]))
    return Account(
        _count(row["number"], 1),
        SERVERS.get(_text(row["server"]), "服务器未知"),
        resolved,
        total,
        tuple(map(_alert, _items(row["alerts"], 16))),
        _tasks(row["tasks"]),
        tuple(map(_battle, _items(row["battles"], 32))),
        drops,
        sanity,
        hidden_drops=len(drops) != len(row["drops"]),
    )


def project_report(payload: dict) -> Report:
    try:
        carried = _count(payload["carried"])
        accounts = [_account(row) for row in _items(payload["accounts"], 512)]
        if (not accounts and not carried) or len({a.number for a in accounts}) != len(accounts):
            raise ReportError("invalid_report")
        accounts.sort(key=lambda a: not a.attention)
        return Report(carried, _tasks(payload["commonTasks"]), tuple(accounts))
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise ReportError("invalid_report") from None


def offline_report(snapshot: Snapshot, number: int | None, *, demo: bool) -> ReportView:
    run = select_run(snapshot, number)
    if not demo:
        return summary(snapshot, run, problem="file")
    try:
        records = json.loads((Path(__file__).parents[1] / "demo_reports.json").read_bytes())
        if run.has_report and run.id in records:
            return summary(snapshot, run, detail=project_report(records[run.id]))
    except (OSError, ValueError, TypeError, RecursionError):
        return summary(snapshot, run, problem="invalid_report")
    return summary(snapshot, run, problem="no_report")
