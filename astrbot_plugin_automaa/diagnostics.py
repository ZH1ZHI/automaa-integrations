"""On-demand, read-only checks. Return only fixed labels, counts and timestamps."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timezone

from .automaa_status import Snapshot
from .messages import SOURCE_NAMES
from .mobile import BEIJING, local
from .queries import ERRORS, ID, Queries, ago, ids

MODES = {"demo": "内置演示", "file": "本地文件", "https": "远程只读", "off": "仅额外来源"}


def _row(key: str, title: str, level: str, detail: str, action: str = "") -> dict:
    return dict(key=key, title=title, level=level, detail=detail, action=action)


async def _onebot(adapter, bot: str) -> str:
    """Address only the configured bot, even if this adapter has several clients."""
    try:
        client = adapter.get_client()
        info = await client.get_login_info(self_id=int(bot))
        if not isinstance(info, dict) or str(info.get("user_id")) != bot:
            return "mismatch"
        try:
            status = await client.get_status(self_id=int(bot))
        except Exception:
            return "unknown"
        if not isinstance(status, dict):
            return "unknown"
        if status.get("online") is False or status.get("good") is False:
            return "offline"
        return "online" if status.get("online") is True else "unknown"
    except Exception:
        # An adapter error may include its URL, raw identifiers or tokens.
        return "missing"


async def _connection(adapters, bot: str | None) -> dict:
    def row(*args):
        return _row("connection", "OneBot 连接", *args)

    if not bot:
        return row("info", "等待填写机器人 QQ 号")
    clients = [a for a in adapters if a.meta().name == "aiocqhttp"]
    if not clients:
        return row("error", "未启用 OneBot 适配器", "在消息平台启用 aiocqhttp 适配器。")
    results = await asyncio.gather(
        *(asyncio.wait_for(_onebot(a, bot), 3) for a in clients), return_exceptions=True
    )
    if "online" in results:
        return row("ok", "登录账号匹配，OneBot 报告在线")
    if "offline" in results:
        return row("error", "账号匹配，OneBot 报告异常", "在 OneBot 端检查登录和网络状态。")
    if "unknown" in results:
        return row("warn", "账号匹配，在线状态未知", "检查 OneBot 是否支持 get_status。")
    if "mismatch" in results:
        return row("error", "返回的账号与配置不符", "核对机器人 QQ 号和所选消息平台。")
    return row("error", "指定账号未响应", "核对机器人 QQ 号、反向 WebSocket 地址及连接状态。")


async def _native(q: Queries) -> tuple[dict | None, Snapshot | None]:
    if q.source == "off":
        return None, None
    key = ("automaa", "AutoMAA")
    try:
        status = await asyncio.wait_for(q.native_snapshot(), 7)
    except Exception:
        status = "cannot_connect"
    if isinstance(status, str):
        if status == "invalid_file":
            return _row(
                *key, "error", "无法读取快照", "检查 status.json 是否存在、格式正确且可读。"
            ), None
        reason = ERRORS.get(status, "请核对只读来源设置").replace("\n", "，")
        return _row(*key, "error", reason, "核对数据源和只读配对后重试。"), None
    if q.source == "demo":
        return _row(*key, "info", "内置演示可读，时间与进度为模拟值"), status
    now = datetime.now(timezone.utc)
    stamp = f"{local(status.generated)} · {ago((now - status.generated).total_seconds())}生成"
    if problem := q.snapshot_problem(status, now):
        return _row(
            *key,
            "error",
            problem.splitlines()[0],
            f"快照时间 {local(status.generated)}，检查更新任务和设备时钟。",
        ), None
    if status.stale:
        return _row(*key, "warn", stamp, "快照有效，但任务进度长时间未更新。"), status
    return _row(*key, "ok", stamp), status


async def _extra(q: Queries, kind: str) -> dict:
    title = SOURCE_NAMES[kind]
    try:
        result = await asyncio.wait_for(q.observation(kind), 6)
    except Exception:
        result = "来源读取失败"
    if isinstance(result, str):
        action = (
            "检查本机 MXU 端口。"
            if kind == "mxu" and q.port
            else f"检查 sources/{kind}.json 的内容和更新时间。"
        )
        return _row(kind, title, "error", result, action)
    return _row(kind, title, "ok", f"{local(result.generated)} · 快照有效")


def _queues(receiver) -> list[dict]:
    """The plugin has no visibility into the separate Watch process."""
    sender = _row(
        "watch_sender",
        "Watch 发送端",
        "info",
        "发送端未知",
        "请在运行 Watch 的设备上检查发送队列。",
    )
    queue = getattr(receiver, "queue", None)
    if queue is None:
        return [sender]
    try:
        counts = queue.pressure()
    except sqlite3.Error:
        return [
            _row("watch_receipts", "本机接收", "warn", "暂时无法读取队列", "稍后重新检查。"),
            sender,
        ]
    retained, limit = counts["retained"], counts["capacity"]
    full = retained >= limit
    note = "同一事件只占一条记录，投递后仍会保留用于去重。"
    if full:
        note = "接收库已满，新事件会被拒收。请保留两端队列。"
        if expires := counts.get("first_expiry"):
            stamp = datetime.fromtimestamp(expires, BEIJING)
            note += f"最早到期 {stamp:%m-%d %H:%M:%S}（北京时间）。"
    receipts = _row(
        "watch_receipts",
        "本机接收",
        "error" if full else "ok",
        f"保留期内的去重记录 {retained} / {limit} 条",
        note,
    )
    queued, held, retrying = counts["queued"], counts["held"], counts["retrying"]
    if retrying:
        state, hint = "warn", "静默和重试可以重叠。请核对 OneBot 连接和回执。"
    elif held:
        state, hint = "info", "按好友分别计数。静默结束后合并发送。"
    else:
        state, hint = "info" if queued else "ok", "按好友分别计数，数量不代表实际送达结果。"
    pending = _row(
        "watch_pending",
        "待发给好友",
        state,
        f"共 {queued} 项，静默中 {held} 项，等待重试 {retrying} 项",
        hint,
    )
    return [receipts, pending, sender]


async def inspect_connections(q: Queries, adapters: list, receiver, daily=None) -> dict:
    """Called only from the dashboard. No game control or test message is sent."""
    cfg = q.config
    raw = cfg.get("bot_id")
    bot = raw if isinstance(raw, str) and ID.fullmatch(raw) else None
    rows = [
        _row("bot", "机器人账号", "ok", "格式正确")
        if bot
        else _row(
            "bot", "机器人账号", "error", "缺少有效的机器人 QQ 号", "在 bot_id 填接收指令的账号。"
        )
    ]
    users = cfg.get("users", [])
    allowed = ids(users) - {bot}
    if not allowed:
        access = _row(
            "users",
            "好友白名单",
            "error",
            "没有可查询的好友",
            "在 users 中添加发送指令的好友号，不能填机器人自身。",
        )
    elif len(allowed) < len(users):
        access = _row(
            "users",
            "好友白名单",
            "warn",
            f"{len(allowed)} 个有效条目",
            "移除重复值、格式错误的号码或机器人自身。",
        )
    else:
        access = _row("users", "好友白名单", "ok", f"{len(allowed)} 个有效条目")
    connection, (native, status), *extras = await asyncio.gather(
        _connection(adapters, bot), _native(q), *(_extra(q, key) for key in q.extras)
    )
    rows.extend([connection, access])
    if native:
        rows.append(native)
    requested = cfg.get("extra_sources", [])
    if requested and (
        not isinstance(requested, list)
        or len(requested) != len(q.extras)
        or any(key not in q.extras for key in requested)
    ):
        action = (
            "演示模式只读内置样本。使用额外来源时请将 source 设为 file、https 或 off。"
            if q.source == "demo"
            else "检查 extra_sources 的可选值并移除重复项。"
        )
        rows.append(_row("extra_settings", "额外来源设置", "warn", "部分配置未生效", action))
    if not native and not extras:
        rows.append(
            _row(
                "sources",
                "数据来源",
                "error",
                "没有启用的来源",
                "选择 AutoMAA 来源或填写 extra_sources。",
            )
        )
    rows.extend(extras)
    aliases = q.aliases()
    if status is not None:
        aliases = aliases.for_snapshot(status)
    if aliases.invalid:
        rows.append(
            _row(
                "aliases",
                "账号别名",
                "warn",
                f"{aliases.invalid} 项未生效",
                "检查格式、重复别名、方案编号和账号序号。",
            )
        )
    elif aliases.names and status is not None:
        rows.append(_row("aliases", "账号别名", "ok", f"{len(aliases.names)} 项与快照中的位置匹配"))
    else:
        label = "未设置，按编号显示" if not aliases.names else "等待有效的 AutoMAA 快照"
        rows.append(_row("aliases", "账号别名", "info", label))
    if cfg.get("notify_mode", "off") == "off":
        watch = _row("watch", "Watch 提醒", "info", "未开启，不影响只读查询")
    elif receiver and not receiver.closing and receiver.worker and not receiver.worker.done():
        watch = _row("watch", "Watch 提醒", "ok", "接收端运行中，未测试实际投递")
    else:
        watch = _row(
            "watch",
            "Watch 提醒",
            "error",
            "接收端未就绪",
            "检查签名密钥、证书、监听端口和好友白名单。",
        )
    rows.append(watch)
    if watch["level"] == "ok":
        rows.extend(_queues(receiver))
    if cfg.get("daily_enabled") is True:
        if daily and daily.enabled() and daily.worker and not daily.worker.done():
            rows.append(_row("daily", "每日汇总", "ok", "服务运行中，仅投递给主动订阅的好友"))
        else:
            rows.append(
                _row("daily", "每日汇总", "error", "日报未就绪", "检查插件数据目录与权限。")
            )
    return {
        "checked_at": datetime.now(BEIJING).strftime("%m-%d %H:%M:%S"),
        "mode": MODES.get(q.source, "未知来源"),
        "checks": rows,
    }
