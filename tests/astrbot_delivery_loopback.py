"""Exercise real-time scheduled pushes and Watch routing through one temporary local Core."""

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from astrbot_menu_loopback import REPO, lab, open_mock, run_core  # noqa: E402

sys.path.insert(0, str(REPO / "dist/automaa-watch.pyz"))
from automaa_watch.transport import Webhook  # noqa: E402

FRIENDS = (10001, 10002, 10003, 10004)
BEIJING = timezone(timedelta(hours=8))


def require_local(ports):
    # The Core has its own independent socket guard. This test driver needs only its two ports.
    guard = lab.guard(ports)

    def audit(event, args):
        if event in (
            "socket.connect",
            "socket.getaddrinfo",
            "socket.bind",
            "socket.sendto",
            "socket.sendmsg",
        ):
            guard(event, args)

    sys.addaudithook(audit)


async def read(ws, timeout=10):
    frame = json.loads(await asyncio.wait_for(ws.recv(), timeout))
    assert frame["action"] == "send_private_msg"
    params = frame["params"]
    assert int(params.get("self_id", lab.BOT)) == lab.BOT and "group_id" not in params
    user = int(params["user_id"])
    assert user in FRIENDS
    (part,) = params["message"]
    assert part["type"] == "text"
    return frame["echo"], user, part["data"]["text"]


async def receipt(ws, echo, outcome="ok"):
    ok = outcome != "reject"
    await ws.send(
        json.dumps(
            {
                "echo": echo,
                "status": "ok" if ok else "failed",
                "retcode": 0 if ok else 100,
                "data": {"message_id": lab.payload("mock")["message_id"]}
                if outcome == "ok"
                else {},
            }
        )
    )


async def ask(ws, user, command, expect):
    payload = lab.payload("MAA " + command)
    payload["user_id"] = payload["sender"]["user_id"] = user
    await ws.send(json.dumps(payload))
    echo, target, reply = await read(ws)
    assert user == target and expect in reply, command
    await receipt(ws, echo)


def watch_event(kind, **data):
    return dict(
        version=1,
        id=str(uuid4()),
        time=datetime.now(timezone.utc).isoformat(),
        type=kind,
        data=data,
    )


async def exercise(root, settings, process):
    require_local({settings["ws"], settings["https"]})
    assert lab.HOST == "127.0.0.1"
    folder = root / lab.DATA
    url = f"https://{lab.HOST}:{settings['https']}/automaa/events"
    hook = Webhook(url, (folder / "watch.secret").read_text())
    first, second, third, fourth = FRIENDS
    async with await open_mock(root, settings, process) as ws:
        await ask(ws, first, "订阅 理智 异常", "异常、理智")
        await ask(ws, second, "订阅 恢复", "类别 · 恢复")
        await ask(ws, third, "订阅 异常", "类别 · 异常")
        await ask(ws, fourth, "订阅 全部", "类别 · 全部")
        await ask(ws, fourth, "取消提醒", "已退订")
        await ask(ws, fourth, "16", "尚未订阅")
        await ask(ws, fourth, "订阅 计划", "类别 · 计划")
        start = datetime.now(timezone.utc) - timedelta(minutes=2)
        planned = start - timedelta(minutes=16)
        evidence = watch_event(
            "schedule.observed",
            plan=2,
            scheduled_at=planned.isoformat(),
            started_at=start.isoformat(),
        )
        with patch.dict(os.environ, SSL_CERT_FILE=str(folder / "watch.crt")):
            assert await asyncio.to_thread(hook, evidence) == 202
            assert await asyncio.to_thread(hook, evidence) == 204
        echo, target, text = await read(ws)
        assert target == fourth and "触发方式未知" in text and "🟢" not in text
        detected = datetime.fromisoformat(evidence["time"])
        assert text.splitlines()[2:5] == [
            f"计划 {planned.astimezone(BEIJING):%m-%d %H:%M}",
            f"启动 {start.astimezone(BEIJING):%m-%d %H:%M}",
            f"发现 {detected.astimezone(BEIJING):%m-%d %H:%M}",
        ]
        await receipt(ws, echo)
        await ask(ws, fourth, "取消提醒", "已退订")
        print(
            "Verified signed plan, start and detection times with a simulated OneBot friend.",
            flush=True,
        )
        # The subscription timestamp must precede the observation. A signed duplicate
        # must never create another per-user delivery, even during a retry.
        failure = watch_event("run.failed", plan=2, failed_steps=3)
        notice = watch_event("integration.notice", source="maa-wpf")
        with patch.dict(os.environ, SSL_CERT_FILE=str(folder / "watch.crt")):
            assert await asyncio.to_thread(hook, notice) == 202
            assert await asyncio.to_thread(hook, failure) == 202
            assert await asyncio.to_thread(hook, failure) == 204
        pending = {first, third}
        reject_at = None
        for _ in range(2):
            echo, target, text = await read(ws)
            assert "3 步失败" in text and target in pending
            pending.remove(target)
            if target == first:
                reject_at = time.monotonic()
                await receipt(ws, echo, "reject")
            else:
                await receipt(ws, echo)
        assert not pending
        with patch.dict(os.environ, SSL_CERT_FILE=str(folder / "watch.crt")):
            assert (
                await asyncio.to_thread(hook, watch_event("source.recovered", reason="unavailable"))
                == 202
            )
        echo, target, text = await read(ws)
        assert target == second and "恢复" in text
        await receipt(ws, echo)
        await ask(ws, first, "16", "待送达 1")
    async with await open_mock(root, settings, process) as ws:
        echo, target, text = await read(ws, 52)
        assert target == first and "3 步失败" in text
        assert time.monotonic() - reject_at >= 29.5
        await receipt(ws, echo)
        await ask(ws, first, "16", "待送达 0")
        print(
            "Watch: four different subscriptions, signed duplicates, filtering, rejection and reconnect passed.",
            flush=True,
        )

        # Leave at least a minute for setup. A rejected digest must be able to retry
        # on the same Beijing date, so avoid a slot in the last two minutes of a day.
        due = (int(time.time()) // 60 + 2) * 60
        while datetime.fromtimestamp(due, BEIJING).strftime("%H:%M") >= "23:58":
            due += 60
        clock = datetime.fromtimestamp(due, BEIJING).strftime("%H:%M")
        for user in FRIENDS:
            await ask(ws, user, "日报 " + clock, clock)
        await ask(ws, fourth, "取消日报", "已关闭")
        await ask(ws, first, "取消提醒", "已退订")
        await ask(ws, first, "16", clock)
        print(
            "Scheduled three synthetic deliveries for",
            clock,
            "Beijing. Waiting for the real timer.",
            flush=True,
        )
        replies = {first: "ok", second: "missing", third: "reject"}
        rejected = None
        for _ in range(3):
            echo, target, text = await read(ws, max(1, due + 50 - time.time()))
            assert due <= time.time() and text.startswith("【模拟】\nMAA 日报")
            assert target in replies and "副号" not in text
            if target == third:
                rejected = time.monotonic()
            await receipt(ws, echo, replies.pop(target))
        assert not replies
        echo, target, text = await read(ws, 100)
        assert target == third and text.startswith("【模拟】\nMAA 日报")
        assert time.monotonic() - rejected >= 59.5
        await receipt(ws, echo)
        for user in FRIENDS:
            await ask(ws, user, "退订", "已关闭每日推送")
            await ask(ws, user, "16", "尚未订阅")
        try:
            await asyncio.wait_for(ws.recv(), 1)
        except TimeoutError:
            pass
        else:
            raise AssertionError("Unexpected delivery")
        print(
            "Daily: cancellation, independent opt-outs, ambiguous result and one rejection retry passed."
        )


if __name__ == "__main__":
    run_core(exercise, users=FRIENDS)
