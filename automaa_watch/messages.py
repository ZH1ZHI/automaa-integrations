"""Readable summaries built only from the public event envelope."""

from datetime import datetime
from math import ceil

SOURCE_NAMES = {
    "mxu": "终末地 · MXU",
    "maa-cli": "MAA CLI",
    "maa-core": "MaaCore",
    "maa-wpf": "MAA Windows",
}
INTEGRATION_MESSAGES = {
    "integration.failed": "观察到任务失败或中断",
    "integration.recovered": "已观察到新的完成结果",
    "integration.unavailable": "暂时没有有效的新状态",
    "integration.restored": "已重新收到有效状态",
    "integration.notice": "收到一条客户端通知",
}

LABELS = {
    "plan.review_required": "请在 Mac 上核对作战结果",
    "plan.review_cleared": "核对提醒已解除",
    "run.failed": "本次运行失败",
    "run.partial": "本次运行仅部分完成，请检查结果",
    "run.interrupted": "运行中断，缺少结束记录",
    "run.stale": "连续两次观察到进度停滞",
    "run.progress_resumed": "进度已恢复更新",
    "source.auth_required": "只读授权失效或权限不符，请检查配对",
    "source.recovered": "已恢复读取状态",
    "schedule.unobserved": "已过宽限期，尚未观察到本次运行",
    "schedule.observed": "已观察到方案启动，触发方式未知",
}


def summary(message: dict) -> str:
    kind = message["type"]
    data = message["data"]
    if kind in INTEGRATION_MESSAGES:
        return f"{SOURCE_NAMES[data['source']]} · {INTEGRATION_MESSAGES[kind]}"
    if kind == "plan.review_required" and data.get("unconfirmed_steps"):
        return f"有 {data['unconfirmed_steps']} 步结果未确认，请在 Mac 上核对"
    if kind == "plan.review_required" and data.get("needs_review") is False:
        return "本次运行已完成，仍有提醒"
    if kind == "run.failed" and data.get("failed_steps"):
        return f"本次运行有 {data['failed_steps']} 步失败"
    if kind == "source.unavailable":
        reason = {
            "invalid": "无法读取有效状态",
            "stale": "状态时间异常或过期",
            "unavailable": "无法连接状态源",
        }[data["reason"]]
        return f"连续 {data['failures']} 次{reason}"
    if kind == "sanity.near_full":
        full = datetime.fromisoformat(data["full_at"])
        now = datetime.fromisoformat(message["time"])
        minutes = ceil((full - now).total_seconds() / 60)
        when = f"预计 {minutes} 分钟后回满理智" if minutes > 0 else "理智预计已满"
        return f"{when}，有读数的账号 {data['covered']}/{data['total']}"
    return LABELS[kind]


def format_event(message: dict) -> str:
    stamp = datetime.fromisoformat(message["time"])
    data = message["data"]
    label = f"方案 {data['plan']}" if "plan" in data else "AutoMAA"
    if message["type"] in ("schedule.observed", "schedule.unobserved"):
        planned = datetime.fromisoformat(data["scheduled_at"])
        times = [f"计划 {planned:%Y-%m-%d %H:%M:%S}"]
        if "started_at" in data:
            started = datetime.fromisoformat(data["started_at"])
            times.append(f"启动 {started:%Y-%m-%d %H:%M:%S}")
        times.append(f"发现 {stamp:%Y-%m-%d %H:%M:%S}")
        return f"{label}  {summary(message)}  UTC  {'  '.join(times)}"
    return f"{stamp:%Y-%m-%d %H:%M:%S} UTC  {label}  {summary(message)}"
