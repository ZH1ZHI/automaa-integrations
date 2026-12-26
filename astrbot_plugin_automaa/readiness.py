"""Mobile private checks, based exclusively on one current AutoMAA snapshot."""

from datetime import datetime

from .aliases import Aliases
from .automaa_status import Plan, Snapshot
from .automaa_status.insights import SanityInsight, login_hint, measured_sanity
from .mobile import local, progress_bar, state_line

LIMIT = 6
MAX_NUMBER = 999999
LOGIN_LABELS = {"soon": "10 分钟内有计划", "pending": "计划待核对", "idle": "当前未见占用"}
PEAK_LABELS = {
    "high": "理智偏高",
    "active": "正在执行",
    "busy_unknown": "占用方案未知",
    "scheduled": "2 小时内有计划",
}


def _login(snapshot: Snapshot, now: datetime, names: Aliases, compact: bool) -> str:
    hint = login_hint(snapshot, now)
    lines = []
    if hint.state in ("running", "busy", "stopping"):
        lines.append(state_line(snapshot))
        if snapshot.progress is not None:
            lines.append(progress_bar(snapshot.progress, compact=compact))
        if hint.active_plan is not None and hint.active_plan <= MAX_NUMBER:
            lines.append(f"当前方案 {hint.active_plan}")
            if hint.active_account and hint.active_account <= MAX_NUMBER:
                lines.append(
                    names.account_title(hint.active_plan, hint.active_account)
                    or f"账号 {hint.active_account}"
                )
        if snapshot.stale:
            lines.append("🟡 进度长时间未更新")
    else:
        icon = "⚪" if hint.state == "idle" else "🟡"
        lines.append(f"{icon} {LOGIN_LABELS[hint.state]}")
    if hint.next_at and hint.next_plan:
        label = f"下次方案 {hint.next_plan}" if hint.next_plan <= MAX_NUMBER else "下次定时"
        lines.extend([label, local(hint.next_at)])
    elif hint.state != "pending":
        lines.append("🟡 计划待核对" if snapshot.next_run else "暂无定时")
    lines.extend(["", "无法检测手机登录"])
    return "\n".join(lines)


def _reading(plan: Plan, insight: SanityInsight, now: datetime, names: Aliases) -> str:
    if plan.number > MAX_NUMBER:
        return "⚪ 方案编号过长\n请在 Mac 核对"
    rows = [f"方案 {plan.number}"]
    peak = insight.peak
    if plan.accounts > MAX_NUMBER or peak and max(peak.maximum, peak.observed) > MAX_NUMBER:
        return "\n".join([*rows, "⚪ 数值超出显示范围", "请在 Mac 核对"])
    if not peak:
        rows.append("⚪ 暂无近期实测")
    else:
        if flag := PEAK_LABELS.get(insight.state):
            sign = {"active": "🟠", "busy_unknown": "⚪"}.get(insight.state, "🟡")
            rows.append(f"{sign} {flag}")
        rows.extend(
            [
                names.account_title(plan.number, peak.number) or f"账号 {peak.number}",
                f"实测 {peak.observed}/{peak.maximum}",
                local(peak.observed_at),
            ]
        )
    rows.append(f"近期读数 {insight.recent}/{insight.accounts}")
    if not plan.next_run:
        rows.append("暂无定时")
    elif plan.next_run < now:
        rows.append("🟡 计划待核对")
    else:
        rows.append(f"下次 {local(plan.next_run)}")
    return "\n".join(rows)


def ranked_readings(
    snapshot: Snapshot, now: datetime, number: int | None = None
) -> list[tuple[Plan, SanityInsight]]:
    rows = [
        (plan, measured_sanity(snapshot, key, now))
        for key, plan in snapshot.plans.items()
        if number is None or plan.number == number
    ]
    rows.sort(key=lambda row: (row[1].state != "high", row[0].number))
    return rows


def readiness(
    snapshot: Snapshot, query: str, names: Aliases, now: datetime, *, compact: bool = False
) -> str:
    if query == "上号":
        return _login(snapshot, now, names, compact)
    _, *args = query.split()
    rows = ranked_readings(snapshot, now, int(args[0]) if args else None)
    if not rows:
        return "未找到该方案\n发送 MAA 方案 查看" if args else "暂无方案。"
    if len({plan.number for plan, _ in rows}) != len(rows):
        return "方案编号重复\n请在 Mac 核对"
    blocks = [_reading(plan, insight, now, names) for plan, insight in rows[:LIMIT]]
    if len(rows) > LIMIT:
        blocks.append(f"其余 {len(rows) - LIMIT} 个方案\n单查 MAA 出门 序号")
    return "\n\n".join(blocks)
