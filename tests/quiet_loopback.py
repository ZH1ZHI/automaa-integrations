"""A real Watch hold on an isolated AstrBot Core. Synthetic loopback traffic only."""

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
from functools import partial
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from astrbot_delivery_loopback import (  # noqa: E402
    FRIENDS,
    Webhook,
    ask,
    lab,
    open_mock,
    read,
    receipt,
    require_local,
    run_core,
    watch_event,
)

ROOT = Path(__file__).resolve().parents[1]


async def silent_until(ws, until):
    delay = until - time.monotonic()
    if delay <= 0:
        return
    try:
        await asyncio.wait_for(ws.recv(), delay)
    except TimeoutError:
        return
    raise AssertionError("Unexpected delivery during a Watch hold")


async def exercise(root, settings, process, *, minutes):
    require_local({settings["ws"], settings["https"]})
    assert lab.HOST == "127.0.0.1"
    folder = root / lab.DATA
    hook = Webhook(
        f"https://{lab.HOST}:{settings['https']}/automaa/events",
        (folder / "watch.secret").read_text(),
    )
    first, second, third, fourth = FRIENDS
    deliveries = duplicates = reconnects = 0
    plugin = hashlib.sha256((ROOT / "dist" / (lab.PLUGIN + ".zip")).read_bytes()).hexdigest()

    async def submit(event):
        nonlocal deliveries, duplicates
        with patch.dict(os.environ, SSL_CERT_FILE=str(folder / "watch.crt")):
            assert await asyncio.to_thread(hook, event) == 202
            deliveries += 1
            assert await asyncio.to_thread(hook, event) == 204
            duplicates += 1

    ws = await open_mock(root, settings, process)
    try:
        for user in FRIENDS:
            await ask(ws, user, "订阅 异常" if user == second else "订阅 全部", "已订阅")
        for user in (third, fourth):
            await ask(ws, user, "静默 180", "已静默")
        start = time.monotonic()
        await ask(ws, first, f"静默 {minutes}", "日报不受影响")
        end = start + minutes * 60
        await ask(ws, first, "16", "静默至")
        for i in range(minutes):
            if i:
                await silent_until(ws, start + i * 60)
            if i and i % 10 == 0:
                await ws.close()
                ws = await open_mock(root, settings, process)
                reconnects += 1
                await ask(ws, first, "16", "静默至")
            await submit(watch_event("run.failed", plan=i + 1, failed_steps=2))
            echo, target, text = await read(ws)
            assert target == second and "2 步失败" in text and "静默" not in text
            await receipt(ws, echo)
            await submit(watch_event("source.recovered", reason="unavailable"))
            if not i:
                await ask(ws, fourth, "取消提醒", "已退订")
                await ask(ws, fourth, "16", "未订阅")
                # The early-end response and delivery may arrive in either order.
                command = lab.payload("MAA 结束静默")
                command["user_id"] = command["sender"]["user_id"] = third
                await ws.send(json.dumps(command))
                replies = []
                for _ in range(2):
                    echo, target, text = await read(ws)
                    assert target == third
                    await receipt(ws, echo)
                    replies.append(text)
                assert sum("已恢复" in r and "静默摘要" not in r for r in replies) == 1
                assert sum("静默摘要" in r and "共 2 条" in r for r in replies) == 1
                await ask(ws, third, "取消提醒", "已退订")
            command = lab.payload("MAA 静默预览")
            command["user_id"] = command["sender"]["user_id"] = first
            await ws.send(json.dumps(command))
            echo, target, preview = await read(ws)
            assert target == first and f"共 {2 * (i + 1)} 条" in preview
            assert f"异常 {i + 1} 条" in preview and f"恢复 {i + 1} 条" in preview
            assert f"方案 {i + 1}" in preview and "MAA 8" in preview
            await receipt(ws, echo)
            print(
                json.dumps(
                    dict(
                        minute=i + 1,
                        held=deliveries,
                        duplicates=duplicates,
                        immediate=i + 1,
                        reconnects=reconnects,
                        elapsed=round(time.monotonic() - start, 3),
                    )
                ),
                flush=True,
            )
        await ask(ws, second, "取消提醒", "已退订")
        # No extra inbound message to wake the receiver at expiry.
        await silent_until(ws, end - 1)
        echo, target, summary = await read(ws, 12)
        due = time.monotonic() - end
        assert -0.25 <= due <= 10 and target == first and preview == summary
        rejected = time.monotonic()
        await receipt(ws, echo, "reject")
        await ws.close()
        ws = await open_mock(root, settings, process)
        reconnects += 1
        await submit(watch_event("run.failed", plan=999, failed_steps=3))
        await ask(ws, first, "16", f"待送达 {2 * minutes + 1} 条")
        echo, target, again = await read(ws, 47)
        retry = time.monotonic() - rejected
        assert 29.5 <= retry and target == first and again == summary
        await receipt(ws, echo)
        echo, target, ordinary = await read(ws, 8)
        assert target == first and "方案 999" in ordinary and "静默" not in ordinary
        await receipt(ws, echo)
        await ask(ws, first, "16", "待送达 0")
        await ask(ws, first, "退订", "已退订")
        await silent_until(ws, time.monotonic() + 1)
        assert deliveries == duplicates == 2 * minutes + 1
        print(
            json.dumps(
                dict(
                    status="passed",
                    minutes=minutes,
                    events=deliveries,
                    duplicates=duplicates,
                    elapsed=round(time.monotonic() - start, 3),
                    instant=minutes,
                    held=2 * minutes,
                    early_end=1,
                    cancelled=1,
                    delay_s=round(due, 3),
                    retry_s=round(retry, 3),
                    reconnects=reconnects,
                    tail=1,
                    plugin=plugin,
                )
            ),
            flush=True,
        )
    finally:
        await ws.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=1, choices=range(1, 61), metavar="1..60")
    opts = parser.parse_args()
    run_core(partial(exercise, minutes=opts.minutes), users=FRIENDS)
