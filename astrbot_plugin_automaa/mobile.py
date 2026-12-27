"""Short QQ lines. Keep each source, its own clock and its status together."""

from datetime import datetime, timedelta, timezone

from .aliases import Aliases
from .automaa_status import Snapshot
from .automaa_status.ecosystem import Observation
from .messages import SOURCE_NAMES

BEIJING = timezone(timedelta(hours=8))
STATES = {
    "running": "运行中",
    "busy": "忙碌",
    "stopping": "停止中",
    "idle": "空闲",
    "unknown": "状态未知",
    "polling": "状态未知",
    "no_instance": "无实例",
}
OUTCOMES = {
    "completed": "完成",
    "partial": "部分完成",
    "failed": "失败",
    "stopped": "已停止",
    "interrupted": "已中断",
    "notice": "收到通知",
    "acknowledged": "命令回执成功",
    "rejected": "命令回执失败",
}


def dot(key: str | None) -> str:
    if key in ("failed", "interrupted", "rejected"):
        return "🔴"
    if key == "completed":
        return "🟢"
    if key in ("running", "busy", "stopping"):
        return "🟠"
    if key in ("partial", "review", "stale"):
        return "🟡"
    return "⚪"


def local(stamp: datetime, *, seconds: bool = False) -> str:
    try:
        return stamp.astimezone(BEIJING).strftime("%m-%d %H:%M:%S" if seconds else "%m-%d %H:%M")
    except OverflowError:
        return "时间无效"


def short_time(stamp: datetime, reference: datetime) -> str:
    """Only omit the date when both values fall on the same Beijing day."""
    try:
        same_day = stamp.astimezone(BEIJING).date() == reference.astimezone(BEIJING).date()
    except OverflowError:
        return "时间无效"
    return local(stamp)[-5:] if same_day else local(stamp)


def progress_bar(percent: float, *, compact: bool = False) -> str:
    # Only credit whole cells. The text above carries the reported percentage.
    step = 20 if compact else 10
    cells = 100 // step
    filled = min(cells, max(0, int(percent // step)))
    return "🟩" * filled + "🟥" * (cells - filled)


def state_line(status: Snapshot) -> str:
    line = f"{dot(status.state)} {STATES[status.state]}"
    if status.progress is not None:
        line += f" · {status.progress:g}%"
    return line


def native_status(
    status: Snapshot, group: bool, time: str, *, aliases: Aliases, compact: bool = False
) -> str:
    title = "AutoMAA"
    plan = status.plans.get(status.active_plan)
    if not group and plan:
        title += f" · 方案 {plan.number}"
    rows = [title]
    if time:
        rows.append(time)
    rows.append(state_line(status))
    if status.progress is not None:
        rows.append(progress_bar(status.progress, compact=compact))
    if not group and plan and status.active_account:
        if label := aliases.account_title(plan.number, status.active_account):
            rows.append(label)
    if status.stale:
        rows.append("🟡 进度长时间未更新")
    if not group and status.state == "idle":
        previous = max(
            (r for r in status.history if r.started_at <= r.updated_at <= status.generated),
            key=lambda r: r.updated_at,
            default=None,
        )
        if previous:
            plan = status.plans.get(previous.plan_id)
            label = f"上次 · 方案 {plan.number}" if plan else "上次运行"
            key = (
                "failed"
                if previous.failed
                else "review"
                if (previous.unconfirmed or previous.completed_notice)
                and previous.outcome == "completed"
                else previous.outcome
            )
            rows.extend(
                [label, local(previous.updated_at), f"{dot(key)} {OUTCOMES[previous.outcome]}"]
            )
            if previous.failed:
                rows.append(f"失败 {previous.failed} 步")
            if previous.unconfirmed:
                rows.append(f"未确认 {previous.unconfirmed} 步")
            if previous.completed_notice:
                rows.append("有提醒")
    return "\n".join(rows)


def client_status(obs: Observation, query: str, group: bool) -> str:
    """A running task, its last result and a Windows receipt are different signals."""
    rows = [SOURCE_NAMES[obs.kind]]
    state = f"{dot(obs.state)} {STATES[obs.state]}"
    if group:
        return "\n".join([*rows, state])
    rows.append(local(obs.generated))
    result = OUTCOMES.get(obs.outcome)
    outcome = f"{dot(obs.outcome)} {result}" if result else "⚪ 暂无可确认的结果"
    if query == "上次":
        return "\n".join([*rows, outcome])
    if query == "异常" and obs.state not in ("unknown", "polling", "no_instance"):
        if obs.failed:
            rows.append(f"🔴 失败 {obs.failed} 项")
        elif obs.outcome in ("failed", "interrupted", "rejected"):
            rows.append(outcome)
        else:
            rows.append("⚪ 未报告异常")
        return "\n".join(rows)
    if obs.kind == "maa-wpf":
        rows.append(state)
        if obs.state == "polling":
            rows.append("仅收到轮询")
        elif result:
            rows.append(outcome if obs.outcome == "rejected" else result)
        return "\n".join(rows)

    # Don't repeat “空闲 · 完成 3 · 失败 0 · 完成”. A final result is the
    # useful summary of an idle client. Keep partial failures visible while running.
    if obs.state == "idle" and result:
        if obs.outcome == "completed" and obs.completed:
            rows.append(f"🟢 完成 {obs.completed} 项")
        elif obs.outcome == "failed" and obs.failed:
            rows.append(f"🔴 失败 {obs.failed} 项")
        else:
            rows.append(outcome)
    else:
        rows.append(state)
        if obs.failed:
            rows.append(f"🔴 失败 {obs.failed} 项")
        elif result:
            rows.append(outcome)
    if obs.completed and not (obs.state == "idle" and obs.outcome == "completed"):
        rows.append(f"已完成 {obs.completed} 项")
    if obs.instances:
        rows.append(f"已连接 {obs.connected}/{obs.instances}")
    if obs.position:
        rows.append(f"第 {obs.position}/{obs.total} 项")
    if obs.kind == "mxu" and obs.completed is None:
        rows.extend([f"共 {obs.total} 项", "结果计数不完整"])
    return "\n".join(rows)
