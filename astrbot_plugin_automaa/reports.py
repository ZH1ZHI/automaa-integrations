"""Bounded, private reports from public numeric fields in one validated snapshot."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from math import ceil

from .aliases import Aliases
from .automaa_status import Plan, Run, Snapshot
from .mobile import BEIJING, OUTCOMES, dot, local, short_time


def _lines(rows: list[str], limit: int = 10) -> str:
    if len(rows) > limit:
        return "\n\n".join(rows[:limit] + [f"其余 {len(rows) - limit} 项\n请在 Mac 查看"])
    return "\n\n".join(rows)


def _duration(delta: timedelta, *, round_up: bool = False) -> str:
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return f"{seconds} 秒"
    minutes = ceil(delta.total_seconds() / 60) if round_up else seconds // 60
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} 分钟"
    return f"{hours} 小时 {minutes} 分钟" if minutes else f"{hours} 小时"


def _full(status: Snapshot, plans: list[Plan], aliases: Aliases) -> str:
    rows = [
        (r.full_at, p.number, r.number, p.next_run) for p in plans for r in p.readings if r.full_at
    ]
    blocks = []
    for when, plan, account, scheduled in sorted(rows, key=lambda row: row[:3]):
        lines = [f"方案 {plan} · 账号 {account}" + aliases.line(plan, account)]
        if when <= status.generated:
            lines.append("预计已回满")
        else:
            lines.append(f"{short_time(when, status.generated)} 回满")
            lines.append(f"还需 {_duration(when - status.generated, round_up=True)}")
        if scheduled and when < scheduled and scheduled > status.generated:
            lines.append("🟡 早于定时")
        blocks.append("\n".join(lines))
    missing = sum(p.accounts for p in plans) - len(rows)
    result = _lines(blocks) if blocks else "暂无可靠回满时间"
    if missing:
        result += f"\n\n⚪ {missing} 个账号\n缺少回满时间"
    return result


def _accounts(plans: list[Plan], number: int | None, aliases: Aliases) -> str:
    groups = []
    shown = 0
    total = 0
    for plan in plans:
        if number is not None and number > plan.accounts:
            return "未找到该账号\n发送 MAA 方案 查看"
        lines = [f"方案 {plan.number}"]
        for r in plan.readings:
            if number is not None and r.number != number:
                continue
            total += 1
            if shown >= 10:
                continue
            shown += 1
            value = f"预计 {r.estimated}" if r.estimated is not None else f"实测 {r.observed}"
            if number is None:
                label = aliases.account_title(plan.number, r.number)
                if label:
                    lines.extend([label, f"{value}/{r.maximum}"])
                else:
                    lines.append(f"账号 {r.number}　{value}/{r.maximum}")
            else:
                lines[0] += f" · 账号 {number}" + aliases.line(plan.number, number)
                if r.estimated is not None:
                    lines.append(f"预计 {r.estimated}/{r.maximum}")
                lines.extend([f"实测 {r.observed}/{r.maximum}", local(r.observed_at)])
                if r.full_at:
                    lines.extend(["", "预计回满", local(r.full_at)])
                else:
                    lines.append("回满时间未知")
        if number is not None and len(lines) == 1:
            label = aliases.line(plan.number, number)
            return f"方案 {plan.number} · 账号 {number}{label}\n⚪ 无读数"
        if number is None and plan.accounts > plan.covered:
            total += 1
            if shown < 10:
                lines.append(f"⚪ {plan.accounts - plan.covered} 个账号无读数")
                shown += 1
        if len(lines) > 1:
            groups.append("\n".join(lines))
    if not groups:
        return "暂无账号。"
    if total > shown:
        groups.append(f"其余 {total - shown} 项\n请在 Mac 查看")
    if number is None:
        example = next((p for p in plans if p.reading), None)
        if example:
            groups.append(f"单查 MAA 账号 {example.number} {example.reading.number}")
    return "\n\n".join(groups)


def _result(plan: Plan) -> str:
    key = plan.outcome
    if plan.failed:
        key = "failed"
    elif (plan.needs_review or plan.unconfirmed or plan.completed_notice) and key not in (
        "failed",
        "interrupted",
    ):
        key = "review"
    return f"{dot(key)} {OUTCOMES.get(plan.outcome, '暂无记录')}"


def _review(plan: Plan) -> list[str]:
    flags = []
    if plan.failed:
        flags.append(f"失败 {plan.failed} 步")
    if plan.unconfirmed:
        flags.append(f"未确认 {plan.unconfirmed} 步")
    if plan.needs_review:
        flags.append("需核对")
    if plan.completed_notice:
        flags.append("有提醒")
    return flags


def _plans(plans: list[Plan], aliases: Aliases, *, single: bool) -> str:
    blocks = []
    for plan in plans:
        timing = f"下次 {local(plan.next_run)}" if plan.next_run else "暂无定时"
        lines = [
            f"方案 {plan.number} · {plan.accounts} 个账号",
            f"读数 {plan.covered}/{plan.accounts}",
            timing,
            f"上次 {_result(plan)}",
            *_review(plan),
        ]
        if single and (first := plan.reading) and first.full_at:
            label = aliases.line(plan.number, first.number)
            lines.extend([f"最早回满 · 账号 {first.number}{label}", local(first.full_at)])
        blocks.append("\n".join(lines))
    if not blocks:
        return "暂无方案。"
    hint = f"查看 MAA 账号 {plans[0].number}" if single else f"详情 MAA 方案 {plans[0].number}"
    return _lines(blocks, 8) + "\n\n" + hint


def _issues(status: Snapshot, plans: list[Plan]) -> str:
    rows = ["🟡 进度长时间未更新"] if status.stale else []
    for p in plans:
        flags = _review(p)
        if flags or p.outcome in ("failed", "partial", "interrupted"):
            rows.append("\n".join([f"方案 {p.number}", _result(p), *flags]))
    if not status.history or not status.history_complete or any(p.outcome is None for p in plans):
        rows.append("⚪ 运行历史不足\n无法核对全部结果")
    return _lines(rows) or "未报告异常"


def _overview(plans: list[Plan], query: str, aliases: Aliases) -> str:
    blocks = []
    for plan in plans:
        lines = [f"方案 {plan.number}"]
        if query == "计划":
            lines.append(f"下次 {local(plan.next_run)}" if plan.next_run else "暂无定时")
        elif query == "上次":
            lines.append(_result(plan))
            if plan.outcome:
                failed = plan.failed if plan.failed is not None else "未知"
                pending = plan.unconfirmed if plan.unconfirmed is not None else "未知"
                if failed:
                    lines.append(f"失败 {failed}")
                if pending:
                    lines.append(f"未确认 {pending}")
            if plan.needs_review:
                lines.append("需在 Mac 核对")
            if plan.completed_notice:
                lines.append("有提醒")
        elif r := plan.reading:
            lines[0] += f" · 账号 {r.number}" + aliases.line(plan.number, r.number)
            value = f"预计 {r.estimated}" if r.estimated is not None else f"实测 {r.observed}"
            lines.append(f"{value}/{r.maximum}")
            if r.full_at:
                lines.append(f"回满 {local(r.full_at)}")
            lines.append(f"读数 {plan.covered}/{plan.accounts}")
        else:
            lines.append("⚪ 无可靠理智读数")
        blocks.append("\n".join(lines))
    return _lines(blocks, 12) or "暂无方案。"


def valid_runs(status: Snapshot) -> tuple[list[Run], bool]:
    # A snapshot only retains a window of history. Never count a repeated ID
    # twice or imply this is a complete daily log.
    seen: dict[str, Run] = {}
    incomplete = not status.history_complete
    for run in status.history:
        if run.id in seen or not run.started_at <= run.updated_at <= status.generated:
            incomplete = True
            continue
        seen[run.id] = run
    return list(seen.values()), incomplete


def _runs(status: Snapshot, *, today: bool) -> str:
    history, incomplete = valid_runs(status)
    rows = []
    if today:
        try:
            day = status.generated.astimezone(BEIJING).date()
        except OverflowError:
            return "快照日期无效。"
        same_day = [r for r in history if r.started_at.astimezone(BEIJING).date() == day]
        counts = Counter(r.outcome for r in same_day)
        total = sum(counts.values())
        rows.append("按北京时间开始日期")
        if total:
            rows.append(f"快照内已结束 {total} 次")
            rows.extend(
                f"{dot(key)} {label} {counts[key]}"
                for key, label in OUTCOMES.items()
                if counts[key]
            )
            if notices := sum(r.completed_notice for r in same_day):
                rows.append(f"🟡 其中 {notices} 次完成后有提醒")
        else:
            rows.append("当天暂无结束记录")
    else:
        for run in sorted(history, key=lambda r: r.started_at, reverse=True)[:5]:
            plan = status.plans.get(run.plan_id)
            label = f"方案 {plan.number}" if plan else "历史方案"
            key = "failed" if run.failed else "review" if run.completed_notice else run.outcome
            note = " · 有提醒" if run.completed_notice else ""
            rows.append(
                f"{label}\n{local(run.started_at)}\n{dot(key)} {OUTCOMES[run.outcome]}{note}"
            )
        if rows:
            rows.insert(0, "最近 5 条 · 按开始时间")
        else:
            rows.append("暂无历史记录")
    if incomplete:
        rows.append("🟡 历史不完整\n已略过无效或重复记录")
    return ("\n" if today else "\n\n").join(rows)


def _progress(status: Snapshot) -> str:
    run = status.active
    if run and run.started_at <= run.updated_at <= status.generated:
        elapsed = _duration(status.generated - run.started_at)
        since = status.generated - run.updated_at
        update = "刚刚更新" if since.total_seconds() < 1 else f"{_duration(since)}前更新"
        return f"已运行 {elapsed}\n{update}"
    return "运行时间未知" if status.state == "running" else ""


def details(status: Snapshot, query: str, aliases: Aliases | None = None) -> str:
    aliases = aliases or Aliases({})
    name, *args = query.split()
    plans = sorted(status.plans.values(), key=lambda plan: plan.number)
    if args:
        plans = [p for p in plans if p.number == int(args[0])]
        if not plans:
            return "未找到该方案\n发送 MAA 方案 查看"
        if len(plans) != 1:
            return "方案编号重复\n请在 Mac 核对"
    if name in ("上次", "计划", "理智"):
        return _overview(plans, name, aliases)
    if name == "账号":
        return _accounts(plans, int(args[1]) if len(args) == 2 else None, aliases)
    if name == "方案":
        return _plans(plans, aliases, single=bool(args))
    if name == "回满":
        return _full(status, plans, aliases)
    if name == "异常":
        return _issues(status, plans)
    if name in ("历史", "今日"):
        return _runs(status, today=name == "今日")
    if name == "进度":
        return _progress(status)
    return "暂无此项数据。"
