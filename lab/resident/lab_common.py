"""Only synthetic identities and the local demo schema are supported in this lab."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from uuid import NAMESPACE_OID, uuid5

HOST = "127.0.0.1"
BOT, FRIEND = 10000, 10001
PLUGIN = "astrbot_plugin_automaa"
DATA = Path("astrbot/data/plugin_data") / PLUGIN
JOBS = ("core", "sim", "watch")


def write_json(path: Path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as output:
        try:
            json.dump(value, output, ensure_ascii=False)
            output.flush()
            os.replace(output.name, path)
        finally:
            Path(output.name).unlink(missing_ok=True)


def control(path, now):
    """A dead test driver cannot leave the mock disconnected or the status broken."""
    try:
        value = json.loads(path.read_bytes())
        if isinstance(value, dict) and now < value.get("until", 0) <= now + 30:
            return value
    except (OSError, TypeError, ValueError):
        pass
    return {}


def snapshot(template, now, suite, numbers):
    data = deepcopy(template)
    stamp = now.isoformat()
    data.pop("active", None)
    data.update(busy=False, generatedAt=stamp)
    for plan in data["plans"]:
        plan.update(needsReview=False, canStart=True, sanity=[])
        plan.pop("nextRunAt", None)
    source = data["history"][0]
    source.pop("stepSummary", None)
    data["history"] = [
        dict(
            source,
            id=str(uuid5(NAMESPACE_OID, f"{suite}/{n}")) if n else source["id"],
            outcome="failed" if n else "completed",
            startedAt=stamp,
            updatedAt=stamp,
            needsAttention=bool(n),
            failedSteps=n,
            unconfirmedSteps=0,
            totalSteps=n or 1,
            completedSteps=int(not n),
        )
        for n in reversed(numbers or [0])
    ]
    return data


def payload(command):
    return {
        "post_type": "message",
        "message_type": "private",
        "sub_type": "friend",
        "time": int(time.time()),
        "message_id": int(time.time_ns() // 1_000_000 % 2**31),
        "self_id": BOT,
        "user_id": FRIEND,
        "sender": {"user_id": FRIEND, "nickname": "Lab only"},
        "message": [{"type": "text", "data": {"text": command}}],
        "raw_message": command,
        "font": 0,
    }


def classify(frame):
    """Record only the expected label and sequence, never free-form message text."""
    p = frame.get("params", {})
    if (
        frame.get("action") != "send_private_msg"
        or str(p.get("user_id")) != str(FRIEND)
        or str(p.get("self_id", BOT)) != str(BOT)
        or "group_id" in p
    ):
        return "unexpected"
    parts = p.get("message")
    if not isinstance(parts, list) or len(parts) != 1 or parts[0].get("type") != "text":
        return "unexpected"
    text = parts[0]["data"]["text"].strip()
    if text.startswith("已订阅 AutoMAA 私聊提醒"):
        return "subscribed"
    if re.fullmatch(r"【本地快照 · 北京时间 \d\d-\d\d \d\d:\d\d】\n空闲", text):
        return "query"
    if re.fullmatch(r"AutoMAA\n\d\d-\d\d \d\d:\d\d\n⚪ 空闲", text):
        return "query"
    # A pending notice from the previous build can still be in the durable queue.
    if match := re.fullmatch(
        r"AutoMAA 提醒( · 方案 2)?\n北京时间 \d\d-\d\d \d\d:\d\d\n(.+)", text, re.DOTALL
    ):
        body = match[2]
        if match[1]:
            if m := re.fullmatch(r"🔴 ([0-9]+) 步失败", body):
                return "run:" + m[1]
        elif body == "⚪ 连续 3 次\n无法读取有效状态":
            return "invalid"
        elif body == "🟢 已恢复读取状态":
            return "recovered"
    if text.startswith("【AutoMAA 提醒 · 北京时间 "):
        body = text.partition("\n")[2]
        if m := re.fullmatch(r"方案 2 · 本次运行有 ([0-9]+) 步失败", body):
            return "run:" + m[1]
        if body == "连续 3 次无法读取有效状态":
            return "invalid"
        if body == "已恢复读取状态":
            return "recovered"
    return "unexpected"


def guard(ports):
    """Constrain Python socket operations and forbid external programs in every worker."""

    def check(event, args):
        if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"}:
            addr = args[1]
            if isinstance(addr, tuple) and addr[0] == HOST and addr[1] in ports:
                return
        elif event == "socket.getaddrinfo":
            if args[0] == HOST and args[1] in ports:
                return
        elif event not in {"os.system", "os.exec", "os.posix_spawn", "subprocess.Popen"}:
            return
        raise PermissionError("Blocked by mock-only worker policy: " + event)

    return check
