"""Bounded, private reports from public numeric fields in one validated snapshot."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from math import ceil

from .automaa_status import Plan, Run, Snapshot

BEIJING = timezone(timedelta(hours=8))
STATES = {"running": "运行中", "busy": "忙碌", "stopping": "停止中", "idle": "空闲"}
OUTCOMES = {
    "completed": "完成",
    "partial": "部分完成",
    "failed": "失败",
    "stopped": "已停止",
    "interrupted": "已中断",
}


def local(stamp: datetime) -> str:
    try:
        return stamp.astimezone(BEIJING).strftime("%m-%d %H:%M")
    except OverflowError:
        return "时间无效"


def _lines(rows: list[str], limit: int = 10) -> str:
    if len(rows) > limit:
        return "\n".join(rows[:limit] + [f"其余 {len(rows) - limit} 项请在 Mac 查看。"])
    return "\n".join(rows)


def _duration(delta: timedelta, *, round_up: bool = False) -> str:
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return f"{seconds} 秒"
    minutes = ceil(delta.total_seconds() / 60) if round_up else seconds // 60
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} 分钟"
    return f"{hours} 小时 {minutes} 分钟" if minutes else f"{hours} 小时"


def _full(status: Snapshot, plans: list[Plan]) -> str:
    rows = [
        (r.full_at, p.number, r.number, p.next_run) for p in plans for r in p.readings if r.full_at
    ]
    lines = []
    for when, plan, account, scheduled in sorted(rows, key=lambda row: row[:3]):
        if when <= status.generated:
            eta = "预计已回满"
        else:
            eta = f"{_duration(when - status.generated, round_up=True)}后 · {local(when)}"
        if scheduled and when < scheduled and scheduled > status.generated:
            eta += " · 早于定时"
        lines.append(f"方案 {plan} · 账号 {account}　{eta}")
    missing = sum(p.accounts for p in plans) - len(rows)
    result = "预计回满顺序 · 按快照时间\n" + _lines(lines) if rows else "暂无可靠回满时间。"
    if missing:
        result += (
            f"\n另有 {missing} 个账号缺少回满时间。"
            if rows
            else f"\n{missing} 个账号缺少回满时间。"
        )
    return result


def _accounts(plans: list[Plan], number: int | None) -> str:
    rows = []
    for plan in plans:
        label = f"方案 {plan.number}"
        if number is not None and number > plan.accounts:
            return "未找到该账号，请先发送 MAA 方案 查看账号数。"
        for r in plan.readings:
            if number is not None and r.number != number:
                continue
            value = f"实测 {r.observed}/{r.maximum}"
            if r.estimated is not None:
                value = f"预计 {r.estimated}/{r.maximum}"
            line = f"{label} · 账号 {r.number}　{value}"
            if number is not None:
                line += (
                    f"\n实测 {r.observed}/{r.maximum} · {local(r.observed_at)}"
                    if r.estimated is not None
                    else f" · {local(r.observed_at)}"
                )
                line += f"\n预计回满 {local(r.full_at)}" if r.full_at else "\n回满时间未知。"
            rows.append(line)
        if number is not None and not rows:
            rows.append(f"{label} · 账号 {number}　无读数")
        elif number is None and plan.accounts > plan.covered:
            rows.append(f"{label} · {plan.accounts - plan.covered} 个账号无读数")
    result = _lines(rows) or "暂无账号。"
    if number is None and rows:
        example = next((p for p in plans if p.reading), None)
        if example:
            result += f"\n查单个账号可发 MAA 账号 {example.number} {example.reading.number}。"
    return result


def _review(plan: Plan) -> str:
    flags = []
    if plan.needs_review:
        flags.append("需核对")
    if plan.failed:
        flags.append(f"失败 {plan.failed}")
    if plan.unconfirmed:
        flags.append(f"未确认 {plan.unconfirmed}")
    return "，".join(flags)


def _plans(plans: list[Plan], *, single: bool) -> str:
    rows = []
    for plan in plans:
        timing = f"下次 {local(plan.next_run)}" if plan.next_run else "暂无定时"
        result = OUTCOMES.get(plan.outcome, "暂无记录")
        flags = _review(plan)
        rows.append(
            f"方案 {plan.number} · {plan.accounts} 个账号 · {timing}\n"
            f"读数 {plan.covered}/{plan.accounts} · 上次{result}" + (f" · {flags}" if flags else "")
        )
    if not rows:
        return "暂无方案。"
    hint = (
        f"查看账号可发 MAA 账号 {plans[0].number}。"
        if single
        else f"查看详情可发 MAA 方案 {plans[0].number}。"
    )
    if single:
        first = plans[0].reading
        if first and first.full_at:
            rows.append(f"最早回满 · 账号 {first.number} · {local(first.full_at)}")
    return _lines(rows, 8) + "\n" + hint


def _issues(status: Snapshot, plans: list[Plan]) -> str:
    rows = ["当前进度长时间未更新"] if status.stale else []
    for p in plans:
        flags = _review(p)
        if flags or p.outcome in ("failed", "partial", "interrupted"):
            result = OUTCOMES.get(p.outcome, "暂无记录")
            rows.append(f"方案 {p.number} · {result}" + (f" · {flags}" if flags else ""))
    if not status.history or not status.history_complete or any(p.outcome is None for p in plans):
        rows.append("运行历史不足，无法核对全部结果。")
    return _lines(rows) or "AutoMAA 当前进度和各方案上次结果未报告异常。"


def _runs(status: Snapshot, *, today: bool) -> str:
    # A snapshot only retains a window of history. Never count a repeated ID
    # twice or imply this is a complete daily log.
    seen: dict[str, Run] = {}
    incomplete = not status.history_complete
    for run in status.history:
        if run.id in seen or not run.started_at <= run.updated_at <= status.generated:
            incomplete = True
            continue
        seen[run.id] = run
    rows = []
    if today:
        try:
            day = status.generated.astimezone(BEIJING).date()
        except OverflowError:
            return "快照日期无效。"
        counts = Counter(
            run.outcome for run in seen.values() if run.started_at.astimezone(BEIJING).date() == day
        )
        total = sum(counts.values())
        rows.append(f"今日 · {day:%m-%d} · 按北京时间开始日期")
        if total:
            rows.append(f"快照内已结束 {total} 次")
            rows.append(
                " · ".join(
                    f"{label} {counts[key]}" for key, label in OUTCOMES.items() if counts[key]
                )
            )
        else:
            rows.append("快照中暂无当天已结束的运行。")
    else:
        for run in sorted(seen.values(), key=lambda r: r.started_at, reverse=True)[:5]:
            plan = status.plans.get(run.plan_id)
            label = f"方案 {plan.number}" if plan else "历史方案"
            rows.append(f"{local(run.started_at)} · {label} · {OUTCOMES[run.outcome]}")
        if rows:
            rows.insert(0, "最近运行 · 按开始时间，最多 5 条")
        else:
            rows.append("暂无可核对的历史记录。")
    if incomplete:
        rows.append("历史不完整，已略过重复或无效记录。")
    return "\n".join(rows)


def _progress(status: Snapshot) -> str:
    plan = status.plans.get(status.active_plan)
    result = (f"方案 {plan.number} · " if plan else "") + STATES[status.state]
    if status.progress is not None:
        result += f" · {status.progress:g}%"
    run = status.active
    if run and run.started_at <= run.updated_at <= status.generated:
        result += f"\n已运行 {_duration(status.generated - run.started_at)}"
        since = status.generated - run.updated_at
        result += " · 刚刚更新" if since.total_seconds() < 1 else f" · {_duration(since)}前更新"
    elif status.state == "running":
        result += "\n运行时间未知。"
    if status.stale:
        result += "\n进度长时间未更新，请在 Mac 核对。"
    return result


def details(status: Snapshot, query: str) -> str:
    name, *args = query.split()
    plans = sorted(status.plans.values(), key=lambda plan: plan.number)
    if args:
        plans = [p for p in plans if p.number == int(args[0])]
        if not plans:
            return "未找到该方案。发送 MAA 方案 查看编号。"
        if len(plans) != 1:
            return "方案编号重复，请在 Mac 核对。"
    if name == "账号":
        return _accounts(plans, int(args[1]) if len(args) == 2 else None)
    if name == "方案":
        return _plans(plans, single=bool(args))
    if name == "回满":
        return _full(status, plans)
    if name == "异常":
        return _issues(status, plans)
    if name in ("历史", "今日"):
        return _runs(status, today=name == "今日")
    if name == "进度":
        return _progress(status)
    return "暂无此项数据。"
