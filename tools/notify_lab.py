"""In-process Watch -> plugin -> aiocqhttp reverse WebSocket frames. No socket is opened."""

import asyncio
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from aiocqhttp.api_impl import ResultStore
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from astrbot.api.star import Context
from automaa_status import project
from automaa_status.remote import Response
from multidict import CIMultiDict

from automaa_watch.outbox import checkpoint
from automaa_watch.transport import Webhook

KEY = "only-a-synthetic-credential-in-this-lab"
ROUTE = "/automaa/events"
URL = "https://watch.invalid" + ROUTE


class Inbox:
    """Receive serialized API frames and supply local OneBot acknowledgements."""

    def __init__(self, live=False):
        self.live = live
        self.actions = []
        self.received = asyncio.Queue()
        self.ack = True
        self.rejected = False

    async def send(self, data):
        frame = json.loads(data)
        self.actions.append(frame)
        reply = {
            "echo": frame["echo"],
            "status": "ok",
            "retcode": 0,
            "data": {"message_id": len(self.actions)} if self.ack else {},
        }
        if self.rejected:
            reply.update(status="failed", retcode=100, data=None)
        asyncio.get_running_loop().call_soon(ResultStore.add, reply)
        if self.live and frame["params"]["message"][0]["data"]["text"].startswith("Watch 静默摘要"):
            self.show(frame, "Watch 静默摘要")
        else:
            self.received.put_nowait(frame)

    async def check(self, word):
        frame = await asyncio.wait_for(self.received.get(), timeout=2)
        return self.show(frame, word)

    @staticmethod
    def show(frame, word):
        assert frame["action"] == "send_private_msg", frame["action"]
        params = frame["params"]
        assert params["self_id"] == 10000 and params["user_id"] == 10001
        assert len(params["message"]) == 1 and params["message"][0]["type"] == "text"
        text = params["message"][0]["data"]["text"]
        assert word in text and KEY not in text and "private-fixture" not in text
        print("【模拟 QQ 私聊收件箱】\n" + text)
        return text


def sign(msg):
    with patch("automaa_watch.transport._request", return_value=Response(202, b"")) as sender:
        assert Webhook(URL, KEY)(msg) == 202
        _, method, headers, body = sender.call_args.args
        assert method == "POST"
        return body, CIMultiDict(headers)


async def request(app, body, headers):
    req = make_mocked_request("POST", ROUTE, headers=headers, app=app)
    req._read_bytes = body
    return (await app._handle(req)).status


async def verify_integrations(plugin, inbox, home):
    """Replay each actual collector output through a persisted outbox and a signed event."""
    from automaa_status import ecosystem
    from scenes import client_samples

    from automaa_watch.messages import SOURCE_NAMES

    before = len(inbox.actions)
    for kind in ecosystem.SOURCES:
        for scene in ("运行中", "作战失败", "已完成"):
            when = datetime.now(timezone.utc)
            if kind == "maa-wpf" and scene == "已完成":
                continue
            value = client_samples(scene, when, ecosystem)[kind]
            path = home / "sources" / f"{kind}.json"
            path.write_bytes(value.encode())
            with checkpoint(home / ("outbox-" + kind), kind, "inbox") as queue:
                value = ecosystem.read_observation(path, kind)
                queue.capture(value, when, kind=kind)
                queue.capture(value, when, kind=kind)
                if scene == "运行中":
                    assert not queue.pending
                    continue
                assert len(queue.pending) == 1
                event = queue.pending[0]
                assert event["data"] == {"source": kind}
                raw, headers = sign(event)
                assert await request(plugin.receiver.app, raw, headers) == 202
                assert await request(plugin.receiver.app, raw, headers) == 204
                text = await inbox.check(SOURCE_NAMES[kind])
                word = "通知" if kind == "maa-wpf" else "失败" if scene == "作战失败" else "完成"
                assert word in text and "private-" not in text
                async with plugin.receiver.queue.lock:
                    assert not ResultStore._futures
                queue.flush(when, lambda item: 204)
    assert len(inbox.actions) - before == 7


async def preview(
    module,
    cfg,
    adapter,
    directory,
    folder,
    install,
    dispatch,
    check,
    payload,
    interact,
    *,
    extended=False,
):
    """Exercise the plugin installed from the archive with one mock and one decoy QQ bot."""
    inbox = Inbox(live=bool(interact))
    decoy = Inbox()
    clients = adapter.get_client()._wsr_api_clients
    clients["10000"] = inbox
    clients["10007"] = decoy
    context = SimpleNamespace(platform_manager=SimpleNamespace(platform_insts=[adapter]))
    context.get_platform_inst = Context.get_platform_inst.__get__(context)
    cfg.update(
        {"source": "demo", "notify_mode": "proxy", "notify_host": "127.0.0.1", "notify_port": 18419}
    )
    cfg["daily_enabled"] = True
    home = directory / "data/plugin_data/astrbot_plugin_automaa"
    home.mkdir(exist_ok=True, parents=True)
    key = home / "watch.secret"
    key.write_text(KEY + "\n")
    key.chmod(0o600)

    async def start():
        plugin = module.AutoMAA(context, cfg)
        install(plugin)
        with patch.object(web.TCPSite, "start", new_callable=AsyncMock) as bind:
            await plugin.initialize()
            bind.assert_awaited_once()
        assert plugin.receiver is not None
        return plugin

    plugin = await start()
    doc = json.loads((folder / "demo.json").read_bytes())
    doc["plans"][1]["name"] = "private-fixture"
    doc["history"][0].update(
        outcome="completed", unconfirmedSteps=0, needsAttention=False, reason="private-fixture"
    )
    doc["plans"][1]["needsReview"] = False
    print("\nAutoMAA Watch · 离线签名事件 · 模拟好友私聊")
    try:
        with checkpoint(None, "lab", "inbox") as monitor:

            def sample():
                stamp = datetime.now(timezone.utc)
                doc["generatedAt"] = stamp.isoformat()
                monitor.capture(project(doc), stamp)
                messages = []

                def capture(item):
                    messages.append(item)
                    return 202

                monitor.flush(stamp, capture)
                return messages

            assert sample() == []

            async def simulate(action):
                if action == "模拟日报":
                    schedule = plugin.daily.db.execute(
                        "SELECT minute FROM daily WHERE user='10001'"
                    ).fetchone()
                    if not schedule:
                        print("（请先发送 MAA 日报 20:30）")
                        return False
                    tomorrow = (int(time.time() + 28800) // 86400 + 1) * 86400 - 28800
                    if not await plugin.daily.tick(now=tomorrow + schedule[0] * 60):
                        print("（本轮模拟已送达，无重复投递）")
                        return False
                    await inbox.check("MAA 日报")
                    return True
                problem = action == "模拟异常"
                doc["plans"][1]["needsReview"] = problem
                doc["history"][0].update(
                    id=str(uuid4()),
                    outcome="partial" if problem else "completed",
                    needsAttention=problem,
                    unconfirmedSteps=int(problem),
                    updatedAt=datetime.now(timezone.utc).isoformat(),
                )
                events = sample()
                if not events:
                    print("（状态未变，无新提醒）")
                    return None
                assert len(events) == 1
                raw, headers = sign(events[0])
                assert await request(plugin.receiver.app, raw, headers) == 202
                if plugin.receiver.queue.subscribed_count() == 0:
                    print("（没有订阅者，未发送）")
                elif (
                    inbox.received.empty()
                    and not plugin.receiver.queue.db.execute(
                        "SELECT 1 FROM pending WHERE event=?", (events[0]["id"],)
                    ).fetchone()
                ):
                    print("（该类别未订阅，未发送）")
                elif plugin.receiver.queue.db.execute(
                    """SELECT 1 FROM pending p JOIN watch_quiet q ON q.subscriber=p.subscriber
                       WHERE p.event=? AND p.seq<=q.through""",
                    (events[0]["id"],),
                ).fetchone():
                    print("（本次提醒已加入 Watch 静默摘要）")
                else:
                    await inbox.check("核对" if problem else "解除")
                    # The frame arrives before aiocqhttp consumes the local result. Wait
                    # for the full acknowledgement and the durable per-user update.
                    async with plugin.receiver.queue.lock:
                        assert not ResultStore._futures
                return raw, headers

            if interact:

                async def next_message(raw):
                    # Piped input can arrive while the simulated inbox is printing
                    # the digest. Let its local acknowledgement finish first.
                    async with plugin.receiver.queue.lock:
                        pass
                    return await dispatch(raw)

                await interact(next_message, simulate)
                return

            await check(payload("MAA 订阅", member=10003))
            await check(payload("MAA 订阅", bot=10007))
            await check(payload("MAA 订阅", subtype="group"))
            await check(payload("MAA 订阅", group=10002), "私聊")
            await check(payload("MAA 订阅 10002"), "只读")
            await check(payload("MAA 订阅状态"), "未订阅")
            await check(payload("MAA 菜单"), "MAA 16")
            await check(payload("16"), "未订阅")
            await check(payload("MAA 提醒"), "未订阅")
            await check(payload("MAA 16", group=10002), "私聊")
            assert plugin.receiver.queue.subscribed_count() == 0
            print(await check(payload("MAA 订阅"), "已订阅"))
            await check(payload("/maa 订阅"), "已订阅")
            await check(payload("/maa 16"), "已订阅")
            await check(payload("MAA 提醒"), "已订阅")
            assert plugin.receiver.queue.subscribed_count() == 1

            first = await simulate("模拟异常")
            assert await simulate("模拟异常") is None
            app = plugin.receiver.app
            raw, headers = first
            assert await request(app, raw, headers) == 204
            assert await request(app, raw + b" ", headers) == 401
            duplicate = headers.copy()
            duplicate.add("X-AutoMAA-Signature", headers["X-AutoMAA-Signature"])
            assert await request(app, raw, duplicate) == 401
            assert await request(app, b"x" * 65537, headers) == 413
            wrong = headers.copy()
            wrong["Content-Type"] = "text/plain"
            assert await request(app, raw, wrong) == 415
            assert not await plugin.send_alert("wrong-adapter", "10000", "10001", "blocked")
            assert not await plugin.send_alert("local-mock", "10007", "10001", "blocked")
            assert not await plugin.send_alert("local-mock", "10000", "10005", "blocked")
            task = plugin.receiver.worker
            await plugin.terminate()
            assert task.done()
            plugin = await start()
            await check(payload("MAA 订阅状态"), "待送达 0")
            assert await request(plugin.receiver.app, raw, headers) == 204
            await simulate("模拟恢复")
            print(await check(payload("MAA 退订"), "已退订"))
            await simulate("模拟异常")
            # A plain query entitlement never suffices to send after an opt-out.
            assert not await plugin.send_alert("local-mock", "10000", "10001", "blocked")
            assert len(inbox.actions) == 2 and not decoy.actions
            assert not ResultStore._futures
            print("通过签名验收、重载去重、异常与恢复、退订和机器人路由检查。")
            if extended:
                print("模拟 OneBot 返回空回执，检查插件重载后的重试。")
                await check(payload("MAA 订阅"), "已订阅")
                inbox.ack = False
                await simulate("模拟恢复")
                await check(payload("MAA 订阅状态"), "待送达 1")
                await plugin.terminate()
                plugin = await start()
                await check(payload("MAA 订阅状态"), "待送达 1")
                inbox.ack = True
                assert (
                    await plugin.receiver.queue.deliver(
                        plugin.send_alert, now=int(time.time()) + 31
                    )
                    == 1
                )
                await inbox.check("解除")
                await check(payload("MAA 订阅状态"), "待送达 0")
                assert len(inbox.actions) == 4 and not decoy.actions
                assert not ResultStore._futures
                await verify_integrations(plugin, inbox, home)
                await check(payload("MAA 订阅状态"), "待送达 0")
                previous = len(inbox.actions)
                await check(payload("MAA 订阅 理智"), "类别 · 理智")
                await simulate("模拟异常")
                await check(payload("MAA 订阅状态"), "待送达 0")
                assert len(inbox.actions) == previous
                await check(payload("MAA 订阅 恢复"), "类别 · 恢复")
                await simulate("模拟恢复")
                assert len(inbox.actions) == previous + 1
                await check(payload("MAA 日报 20:30"), "20:30")
                await check(payload("MAA 取消提醒"), "已退订")
                await check(payload("MAA 16"), "20:30")
                assert plugin.receiver.queue.subscribed_count() == 0
                assert not await plugin.send_daily("local-mock", "10007", "10001", "blocked")
                assert not await plugin.send_daily("local-mock", "10000", "10005", "blocked")
                assert await simulate("模拟日报")
                assert not await simulate("模拟日报")
                assert len(inbox.actions) == previous + 2
                # A transport success without a message ID is ambiguous. A digest
                # must not re-send it, even if the plugin restarts a minute later.
                inbox.ack = False
                due = (int(time.time() + 28800) // 86400 + 2) * 86400 - 28800 + 1230 * 60
                assert await plugin.daily.tick(now=due) == 1
                await inbox.check("MAA 日报")
                await plugin.terminate()
                plugin = await start()
                inbox.ack = True
                assert await plugin.daily.tick(now=due + 60) == 0
                assert len(inbox.actions) == previous + 3
                # Only an explicit rejection should use the bounded retry.
                due += 86400
                inbox.rejected = True
                assert await plugin.daily.tick(now=due) == 1
                await inbox.check("MAA 日报")
                inbox.rejected = False
                assert await plugin.daily.tick(now=due + 59) == 0
                assert await plugin.daily.tick(now=due + 60) == 1
                await inbox.check("MAA 日报")
                assert await plugin.daily.tick(now=due + 360) == 0
                assert len(inbox.actions) == previous + 5
                await check(payload("MAA 退订"), "已关闭每日推送")
                assert not await simulate("模拟日报")
                assert not decoy.actions
                await check(payload("MAA 静默 45"), "未订阅")
                await check(payload("MAA 订阅"), "已订阅")
                await check(payload("MAA 静默 181"), "180 分钟")
                await check(payload("MAA 静默 2", group=10002), "私聊")
                await check(payload("MAA 静默 2", member=10003))
                await check(payload("MAA 静默 2", bot=10007))
                mixed = payload("MAA 静默 45")
                mixed["message"].append({"type": "text", "data": {"text": " "}})
                await check(mixed, "纯文字")
                assert "静默至" not in await check(payload("MAA 16"), "待送达 0")
                await check(payload("/maa 静默 45"), "日报不受影响")
                await check(payload("MAA 静默预览"), "暂无")
                await simulate("模拟异常")
                await simulate("模拟恢复")
                await check(payload("MAA 16"), "待送达 2")
                preview = await check(payload("MAA 静默预览"), "共 2 条")
                assert "异常 1" in preview and "恢复 1" in preview
                assert not decoy.actions and len(inbox.actions) == previous + 5
                await plugin.terminate()
                plugin = await start()
                await check(payload("MAA 16"), "静默至")
                await check(payload("MAA 结束静默"), "已恢复")
                assert await inbox.check("Watch 静默摘要") == preview
                async with plugin.receiver.queue.lock:
                    assert not ResultStore._futures
                await check(payload("MAA 16"), "待送达 0")
                assert len(inbox.actions) == previous + 6 and not decoy.actions
                await check(payload("MAA 退订"), "已退订")
                await plugin.terminate()
                key.write_text("too-short")
                plugin = module.AutoMAA(context, cfg)
                install(plugin)
                with patch.object(plugin.logger, "error") as warning:
                    await plugin.initialize()
                    warning.assert_called_once()
                    assert KEY not in str(warning.call_args)
                assert plugin.receiver is None
                await check(payload("MAA 静默 1"), "尚未开启")
                await check(payload("MAA 状态"), "40%")
                await check(payload("MAA 订阅"), "尚未开启")
    finally:
        await plugin.terminate()
        clients.clear()
