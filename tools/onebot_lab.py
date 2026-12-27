"""Exercise the ZIP in AstrBot's OneBot adapter and handler without connecting to a bot."""

import argparse
import asyncio
import base64
import importlib
import json
import logging
import os
import re
import sys
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "astrbot_plugin_automaa"
ATTEMPTS = []


def offline(event, args):
    if event in {
        "socket.connect",
        "socket.bind",
        "socket.getaddrinfo",
        "socket.sendto",
        "subprocess.Popen",
        "os.system",
    }:
        # urllib3 tests IPv6 availability at import. Deny even this loopback probe.
        if (
            event == "socket.bind"
            and args[1][:2] == ("::1", 0)
            and sys._getframe(1).f_globals.get("__name__") == "urllib3.util.connection"
        ):
            raise PermissionError("IPv6 probe disabled")
        ATTEMPTS.append(event)
        raise PermissionError("Offline test blocked " + event)


def payload(text, *, member=10001, group=None, bot=10000, subtype=None):
    """All identifiers and display names in this lab are synthetic."""
    raw = {
        "time": 1780000000,
        "post_type": "message",
        "self_id": bot,
        "message_id": 5001,
        "user_id": member,
        "sender": {"user_id": member, "nickname": "Lab only"},
        "message_type": "group" if group else "private",
        "sub_type": subtype or ("normal" if group else "friend"),
        "message": [{"type": "text", "data": {"text": text}}],
        "raw_message": text,
        "font": 0,
    }
    if group:
        raw["group_id"] = group
    return raw


def arknights_sample(folder: Path, home: Path, observation):
    """Refresh only temporary synthetic files. Shift dates together to preserve intervals."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    raw = (folder / "demo.json").read_text()
    offset = now - datetime.fromisoformat(json.loads(raw)["generatedAt"].replace("Z", "+00:00"))

    def shifted(match):
        stamp = datetime.fromisoformat(match.group()[:-1] + "+00:00")
        return (stamp + offset).isoformat().replace("+00:00", "Z")

    sample = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", shifted, raw)
    files = home / "sources"
    files.mkdir(parents=True, exist_ok=True)
    (home / "status.json").write_text(sample)
    for item in (
        observation("maa-cli", now, "running", completed=2, failed=0),
        observation("maa-core", now, "idle", "completed", completed=3, failed=0),
        observation("maa-wpf", now, "polling"),
    ):
        (files / (item.kind + ".json")).write_bytes(item.encode())


async def run(directory, chat, pipe=False, notify=False):
    import astrbot

    logging.disable(logging.INFO)

    from aiocqhttp import Event
    from astrbot.api import AstrBotConfig
    from astrbot.core.config.default import DEFAULT_CONFIG
    from astrbot.core.pipeline.context import PipelineContext
    from astrbot.core.pipeline.process_stage.method.star_request import (
        StarRequestSubStage,
    )
    from astrbot.core.pipeline.process_stage.stage import ProcessStage
    from astrbot.core.pipeline.respond.stage import RespondStage
    from astrbot.core.pipeline.result_decorate.stage import ResultDecorateStage
    from astrbot.core.pipeline.scheduler import PipelineScheduler
    from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
        AiocqhttpAdapter,
    )
    from astrbot.core.star import PluginManager
    from astrbot.core.star.star_handler import star_handlers_registry
    from astrbot.core.star.updater import _PluginUpdater

    archive = ROOT / "dist/astrbot_plugin_automaa.zip"
    _PluginUpdater.validate_plugin_archive(str(archive))
    with ZipFile(archive) as z:
        z.extractall(directory / "data/plugins")
    folder = directory / "data/plugins" / PACKAGE
    metadata = PluginManager._load_plugin_metadata(str(folder))
    assert metadata.name == PACKAGE and metadata.version == "v0.10.0"
    module = importlib.import_module(f"data.plugins.{PACKAGE}.main")
    schema = json.loads((folder / "_conf_schema.json").read_text())
    cfg = AstrBotConfig(str(directory / "data/test-config.json"), schema=schema)
    assert cfg["users"] == [] and cfg["groups"] == [] and cfg["bot_id"] == ""
    assert cfg["source"] == "demo" and cfg["max_age"] == 300
    assert cfg["compact_progress"] is False
    assert cfg["account_aliases"] == []
    assert cfg["daily_enabled"] is False
    assert (
        cfg["extra_sources"] == [] and cfg["mxu_port"] == 0 and "off" in schema["source"]["options"]
    )
    assert "https" in schema["source"]["options"]
    assert cfg["notify_mode"] == "off" and cfg["notify_host"] == "127.0.0.1"
    handlers = star_handlers_registry.get_handlers_by_module_name(module.__name__)
    assert len(handlers) == 1 and len(handlers[0].event_filters) == 2
    handler = handlers[0]
    adapter = AiocqhttpAdapter(
        {"id": "local-mock", "ws_reverse_host": "127.0.0.1", "ws_reverse_port": 0},
        {},
        asyncio.Queue(),
    )
    plugin = module.AutoMAA(None, cfg)
    original = handler.handler
    count = 0

    class OfflineProcess(ProcessStage):
        async def initialize(self, ctx):
            self.ctx = ctx
            self.star_request_sub_stage = StarRequestSubStage()
            await self.star_request_sub_stage.initialize(ctx)
            # Any call to the model branch fails the test.
            self.agent_sub_stage = None

    class OfflinePipeline(PipelineScheduler):
        def __init__(self):
            config = deepcopy(DEFAULT_CONFIG)
            config["provider_settings"]["enable"] = True
            context = SimpleNamespace(get_using_tts_provider_async=AsyncMock(return_value=None))
            self.ctx = PipelineContext(config, SimpleNamespace(context=context), "offline")
            self.stages = [OfflineProcess(), ResultDecorateStage(), RespondStage()]

    pipeline = OfflinePipeline()
    for stage in pipeline.stages:
        await stage.initialize(pipeline.ctx)

    def is_picture(message):
        query = module.run_report.COMMAND.fullmatch(message)
        return message in ("MAA 状态图", "MAA 理智图", "MAA 日报图", "MAA 出门图") or bool(
            query and query[1]
        )

    images = []

    async def dispatch(raw):
        images.clear()
        ob = Event.from_payload(raw)
        received = await adapter.convert_message(ob)
        event = adapter.create_event(received)
        accepted = all(f.filter(event, cfg) for f in handler.event_filters)
        responses = []

        async def capture(chain):
            from astrbot.api.message_components import Image

            for component in chain.chain:
                if isinstance(component, Image):
                    assert component.file.startswith("base64://")
                    value = base64.b64decode(component.file[9:], validate=True)
                    if raw["raw_message"] == "MAA 卡片":
                        assert value == (folder / "menu.png").read_bytes()
                    else:
                        from io import BytesIO

                        from PIL import Image as PNG

                        assert is_picture(raw["raw_message"])
                        assert len(value) <= 512_000 and value.startswith(b"\x89PNG")
                        with PNG.open(BytesIO(value)) as image:
                            assert image.width == 864 and 600 <= image.height <= 1800
                            image.verify()
                    images.append(value)
            responses.append(chain.get_plain_text())

        event.send = capture
        if accepted:
            handler.handler = original.__get__(plugin, type(plugin))
            event.is_at_or_wake_command = True
            event.set_extra("activated_handlers", [handler])
            await pipeline.execute(event)
            assert event.is_stopped()
        assert len(responses) <= 1
        assert not ATTEMPTS, ATTEMPTS
        return accepted, "".join(responses)

    async def check(raw, expected=None, matched=True):
        nonlocal count
        accepted, reply = await dispatch(raw)
        assert accepted == matched, "unexpected filter outcome"
        expected_image = (
            expected and raw["raw_message"] == "MAA 卡片" and raw["message_type"] == "private"
        )
        if is_picture(raw["raw_message"]) and expected and raw["message_type"] == "private":
            assert len(images) == 1 or "文字版" in reply
        else:
            assert len(images) == int(bool(expected_image))
        if expected is None:
            assert not reply, "unauthorized content"
        else:
            assert expected in reply, (expected, reply)
        count += 1
        return reply

    if pipe:
        # Local, line-delimited JSON. This worker has no transport or access to QQ.
        identity = json.loads(input())
        cfg.update(
            {
                "bot_id": identity["bot"],
                "users": [identity["sender"]],
                "groups": [],
                "source": "demo",
            }
        )
        sample_arknights = identity.get("scenario") == "arknights"
        if sample_arknights:
            cfg.update(
                {
                    "source": "file",
                    "extra_sources": ["maa-cli", "maa-core", "maa-wpf"],
                    "account_aliases": ["1.1=主号", "1.2=副号", "2.1=备用"],
                }
            )
            obs = importlib.import_module(
                f"data.plugins.{PACKAGE}.automaa_status.ecosystem"
            ).Observation
            # File-backed samples are synthetic too. Put that label inside every image.
            read_brief = module.collect

            async def simulated_brief(q, **options):
                return replace(await read_brief(q, **options), demo=True)

            module.collect = simulated_brief
        plugin = module.AutoMAA(None, cfg)
        print("READY", flush=True)
        for line in sys.stdin:
            if sample_arknights:
                arknights_sample(folder, directory / "data/plugin_data" / PACKAGE, obs)
            event = json.loads(line)
            _, result = await dispatch(event)
            if result and sample_arknights and not result.startswith("【模拟】"):
                result = "【模拟】\n" + result
            answer = {"reply": result}
            if images and event.get("raw_message") == "MAA 卡片":
                answer["card"] = True
            elif images and is_picture(event.get("raw_message")):
                answer["png"] = base64.b64encode(images[0]).decode("ascii")
            print(json.dumps(answer, ensure_ascii=False), flush=True)
        await plugin.terminate()
        return
    print(f"AstrBot {astrbot.__version__} · {metadata.name} · {metadata.version}")
    await check(payload("MAA 状态"))
    cfg.update({"bot_id": "10000", "users": ["10001"], "groups": ["10002"]})
    plugin = module.AutoMAA(None, cfg)
    await plugin.initialize()
    assert plugin.receiver is None
    await check(payload("1"), matched=False)
    await check(payload("MAA 菜单"), "120 秒")
    await check(payload("1", group=10002), matched=False)
    await check(payload("1", member=10003), matched=False)
    await check(payload("1", bot=10004), matched=False)
    await check(payload("1", subtype="group"), matched=False)
    await check(payload("6"), "40%")
    await check(payload("6"), matched=False)
    caption = await check(payload("MAA 卡片"), "MAA 1")
    assert len(caption.splitlines()) <= 4 and "MAA 16" in caption and "120 秒" in caption
    await check(payload("2"), "130/135")
    await check(payload("MAA 菜单"), "1–16")
    await check(payload("17"), matched=False)
    await check(payload("13", member=10003), matched=False)
    await check(payload("13"), "120/135")
    await check(payload("13"), matched=False)
    for index, expected in enumerate(
        (
            "早于定时",
            "需核对",
            "2 次",
            "部分完成",
            "30 秒",
            "模拟",
            "无读数",
            "需核对",
            "未启用",
            "尚未开启",
        ),
        7,
    ):
        await check(payload(f"MAA {index}"), expected)
        await check(payload(f"MAA {index}", group=10002), "私聊")
    await check(payload("1"), matched=False)
    with patch.object(module, "time", return_value=100):
        await check(payload("MAA 菜单"), "MAA 1")
    with patch.object(module, "time", return_value=221):
        await check(payload("1"), matched=False)
    await check(payload("MAA 菜单"), "MAA 1")
    cfg["users"] = []
    await check(payload("1"), matched=False)
    cfg["users"] = ["10001"]
    await check(payload("1"), matched=False)
    cfg["menu_numbers"] = False
    assert "120 秒" not in await check(payload("MAA 菜单"), "MAA 1")
    caption = await check(payload("MAA 卡片"), "MAA 1")
    assert "120 秒" not in caption
    await check(payload("3"), matched=False)
    cfg["menu_numbers"] = True
    await check(payload("MAA 菜单"), "MAA 1")
    await check(payload("MAA 6"), "40%")
    await check(payload("2"), matched=False)
    caption = await check(payload("MAA 卡片"), "MAA 1")
    assert len(caption.splitlines()) <= 4 and "MAA 16" in caption and "120 秒" in caption
    await check(payload("MAA 卡片", member=10003))
    await check(payload("MAA 卡片", group=10002), "私聊")
    summary = await check(payload("MAA 1"), "40%")
    assert "🟠 运行中" in summary and "🟩" * 4 + "🟥" * 6 in summary.splitlines()
    cfg["compact_progress"] = True
    compact = await check(payload("MAA 11"), "40%")
    assert "🟩" * 2 + "🟥" * 3 in compact.splitlines()
    cfg["compact_progress"] = False
    assert await check(payload("MAA 1"), "40%") == summary
    cfg["account_aliases"] = ["1.2=主号"]
    assert await check(payload("MAA 账号 主号"), "主号") == await check(
        payload("MAA 账号 1 2"), "主号"
    )
    await check(payload("MAA 账号 主号", group=10002), "私聊")
    await check(payload("MAA 账号 主号", member=10003))
    for command, expected in (
        ("MAA 上号", "账号 2 · 主号"),
        ("MAA 出门", "实测 120/135"),
        ("MAA 出门 2", "暂无近期实测"),
    ):
        await check(payload(command), expected)
        await check(payload(command, group=10002), "私聊")
        await check(payload(command, member=10003))
    cfg["account_aliases"] = []
    await check(payload("MAA 2"), "130/135")
    await check(payload("MAA 3"), "未确认 1")
    await check(payload("MAA 4"), "07:30")
    await check(payload("MAA 5"), "未启用")
    await check(payload("MAA 6"), "40%")
    await check(payload("MAA 2", group=10002), "私聊")
    await check(payload("MAA 1", member=10003))
    await check(payload("1"), matched=False)
    await check(payload("MAA 订阅"), "尚未开启")
    for cmd in ("静默 45", "静默预览", "结束静默"):
        await check(payload("MAA " + cmd), "尚未开启")
        await check(payload("MAA " + cmd, member=10003))
        await check(payload("MAA " + cmd, group=10002), "私聊")
    await check(payload("MAA 订阅", member=10003))
    await check(payload("MAA 日报"), "快照内已结束")
    await check(payload("MAA 报告"), "已处理 0/1 步")
    await check(payload("/maa 报告 1"), "固源岩")
    for cmd in ("MAA 报告图", "MAA 报告图 1"):
        await check(payload(cmd), "MAA 报告")
        await check(payload(cmd, member=10003))
        await check(payload(cmd, group=10002), "私聊")
    await check(payload("MAA 报告", group=10002), "私聊")
    # A newer status arrives after the report lookup, while rendering the PNG.
    # Exercise the installed handler, including the final check before sending.
    report_api = module.run_report
    session = report_api.pairing.Session("https://example.invalid", "A" * 43 + "=")
    transient = module.Queries(dict(cfg, source="https"), directory / "unused.json")
    response = importlib.import_module(f"data.plugins.{PACKAGE}.automaa_status.remote").Response
    snapshot = json.loads((folder / "demo.json").read_bytes())
    reports = json.loads((folder / "demo_reports.json").read_bytes())
    now = datetime.now(timezone.utc)
    snapshot["generatedAt"] = (now - timedelta(seconds=5)).isoformat()
    responses = [
        response(200, json.dumps(dict(status=snapshot, device={"canControl": False})).encode()),
        response(200, json.dumps(reports[snapshot["history"][1]["id"].lower()]).encode()),
    ]
    render = module.render

    def delayed_render(card):
        image = render(card)
        transient.latest = now
        return image

    with (
        patch.object(plugin, "queries", transient),
        patch.object(report_api.pairing, "read_session", return_value=session),
        patch.object(report_api.pairing, "exchange", new=AsyncMock(side_effect=responses)),
        patch.object(module, "render", side_effect=delayed_render) as rendered,
    ):
        accepted, warning = await dispatch(payload("MAA 报告图 1"))
        rendered.assert_called_once()
        assert accepted and not images and "已有更新的状态" in warning and "固源岩" not in warning
        count += 1
    await transient.close()
    for command, label in (
        ("状态图", "运行状态"),
        ("理智图", "理智看板"),
        ("日报图", "每日汇总"),
        ("出门图", "出门检查"),
    ):
        await check(payload("MAA " + command), label)
        await check(payload("MAA " + command, member=10003))
        await check(payload("MAA " + command, group=10002), "私聊")
    await check(payload("MAA 日报", member=10003))
    await check(payload("MAA 日报", group=10002), "私聊")
    await check(payload("MAA 日报 20:30"), "未开启")
    await check(payload("MAA 提醒设置"), "MAA 订阅 理智")
    await check(payload("MAA 提醒设置"), "MAA 静默")
    await check(payload("MAA 日报状态", group=10002), "私聊")
    await check(payload("MAA 菜单"), "120 秒")
    await plugin.terminate()
    await check(payload("2"), matched=False)

    cfg["daily_enabled"] = True
    plugin = module.AutoMAA(None, cfg)
    await plugin.initialize()
    assert plugin.daily.worker and plugin.receiver is None
    await check(payload("MAA 日报 20:30", member=10003))
    await check(payload("MAA 日报 20:30", group=10002), "私聊")
    await check(payload("MAA 日报 25:90"), "24 小时制")
    await check(payload("MAA 日报状态"), "未开启")
    await check(payload("MAA 日报 20:30"), "20:30")
    await check(payload("MAA 16"), "20:30")
    await check(payload("MAA 取消日报"), "已关闭")
    await check(payload("MAA 日报 20:30"), "20:30")
    await check(payload("MAA 退订"), "已关闭")
    await check(payload("MAA 日报状态"), "未开启")
    await plugin.terminate()
    cfg["daily_enabled"] = False

    async def use_notifications(interactive=False):
        nonlocal plugin
        sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "dist/automaa-watch.pyz")]
        from notify_lab import preview

        def install(current):
            nonlocal plugin
            plugin = current

        await preview(
            module,
            cfg,
            adapter,
            directory,
            folder,
            install,
            dispatch,
            check,
            payload,
            interact if interactive else None,
            extended=not (notify or chat),
        )
        assert not ATTEMPTS, ATTEMPTS

    if notify or chat:
        await use_notifications(chat)
        return
    plugin = module.AutoMAA(None, cfg)
    for text, expected in [
        ("MAA 状态", "40%"),
        ("MAA 理智", "130/135"),
        ("MAA 上次", "未确认 1"),
        ("MAA 计划", "07:30"),
    ]:
        print("\n私聊", text)
        print(await check(payload(text), expected))
    group = await check(payload("MAA 状态", group=10002), "40%")
    assert not any(word in group for word in ("方案", "理智", "账号", "未确认", "计划"))
    print("\n群聊 MAA 状态\n" + group)
    for query in ("理智", "上次", "计划"):
        detail = await check(payload("MAA " + query, group=10002), "私聊")
        assert "方案" not in detail
    await check(payload("MAA 理智", group=10002, member=10003))
    await check(payload("MAA 状态", group=10003))
    await check(payload("MAA 状态", member=10003))
    await check(payload("MAA 状态", bot=10004))
    await check(payload("MAA 理智", subtype="group"))
    await check(payload("MAA 状态", group=10002, subtype="anonymous"))
    await check(payload("MAA 状态", member=10000))
    await check(dict(payload("MAA 理智"), user_id=11111))
    await check(payload("MAA 启动"), "只读")
    await check(payload("MAA 状态\n停止"), "只读")
    await check(payload("不要触发 MAA 理智"), matched=False)
    await check(payload("/maa 状态"), "40%")
    cfg.update({"source": "file"})
    plugin = module.AutoMAA(None, cfg)
    status = directory / "data/plugin_data" / PACKAGE / "status.json"
    assert plugin.queries.file.resolve() == status.resolve()
    await check(payload("MAA 状态"), "不可用")
    status.write_text("broken")
    await check(payload("MAA 状态"), "不可用")
    sample = json.loads((folder / "demo.json").read_bytes())
    sample["generatedAt"] = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    status.write_text(json.dumps(sample))
    expired = await check(payload("MAA 状态"), "过期")
    assert "40%" not in expired and "运行中" not in expired
    sample["generatedAt"] = datetime.now(timezone.utc).isoformat()
    status.write_text(json.dumps(sample))
    await check(payload("MAA 来源"), "本地快照")
    text = await check(payload("MAA 理智"), "AutoMAA · 理智")
    assert "模拟" not in text and "130/135" in text
    await plugin.terminate()
    cfg.update({"source": "https"})
    plugin = module.AutoMAA(None, cfg)
    await plugin.initialize()
    assert plugin.receiver is None
    await check(payload("MAA 状态"), "配对")
    pairing = importlib.import_module(f"data.plugins.{PACKAGE}.pairing")
    session = status.with_name("query.session.json")
    session.write_text(
        json.dumps(
            {
                "format": "automaa-astrbot-v1",
                "origin": "https://mock.invalid",
                "token": "a" * 43 + "=",
            }
        )
    )
    session.chmod(0o600)
    body = json.dumps({"device": {"canControl": False}, "status": sample}).encode()
    with patch.object(pairing, "exchange") as send:
        send.return_value = pairing.Response(200, body)
        await check(payload("MAA 状态", member=10003))
        await check(payload("MAA 理智", group=10002), "私聊")
        await check(payload("MAA 菜单"), "MAA 1")
        await check(payload("MAA 订阅"), "尚未开启")
        await check(payload("MAA 配对"), "只读")
        assert not send.await_count
        print("\n远程查询 · 模拟 AutoMAA")
        print(await check(payload("MAA 状态"), "在线"))
        assert "方案" not in await check(payload("MAA 状态", group=10002), "40%")
        await check(payload("MAA 上次"), "未确认 1")
        send.return_value = pairing.Response(503, b"")
        print(await check(payload("MAA 状态"), "上次记录"))
        assert "40%" not in await check(payload("MAA 状态", group=10002), "不可用")
        send.return_value = pairing.Response(401, b"")
        assert "40%" not in await check(payload("MAA 状态"), "配对")
        send.return_value = pairing.Response(200, body)
        await check(payload("MAA 状态"), "在线")
        assert all(
            call.args[:2] == ("GET", "https://mock.invalid/api/v1/status")
            for call in send.await_args_list
        )
    await plugin.terminate()
    session.unlink()
    sys.path.insert(0, str(ROOT / "lab/automaa_lab"))
    from scenes import client_samples

    api = importlib.import_module(f"data.plugins.{PACKAGE}.automaa_status.ecosystem")
    sources = status.parent / "sources"
    sources.mkdir()
    cfg.update({"source": "file", "extra_sources": list(api.SOURCES)})
    plugin = module.AutoMAA(None, cfg)
    await plugin.initialize()
    for scene, expected in (("运行中", "第 2/3 项"), ("作战失败", "失败 1"), ("已完成", "完成 3")):
        for kind, obs in client_samples(scene, datetime.now(timezone.utc), api).items():
            (sources / f"{kind}.json").write_bytes(obs.encode())
        text = await check(payload("MAA 终末地 状态"), expected)
        assert "方案" not in text and "private" not in text
        text = await check(payload("MAA 状态"), "40%")
        assert all(label in text for label in ("MXU", "MAA CLI", "MaaCore", "Windows"))
        if scene == "运行中":
            print("\n五个模拟来源 · MAA 状态\n" + text)
            assert "第 2/3 项" not in await check(payload("MAA 状态", group=10002), "MXU")
            await check(payload("MAA 终末地 状态", member=10003))
            await check(payload("MAA 终末地 理智"), "不提供")
            await check(payload("MAA 方舟 理智"), "130/135")
            await check(payload("MAA 官方 状态"), "MAA CLI")
            await check(payload("MAA Windows 状态"), "轮询")
        if scene == "作战失败":
            await check(payload("MAA CLI 上次"), "失败")
            await check(payload("MAA Core 上次"), "失败")
    await plugin.terminate()
    cfg.update({"source": "off"})
    plugin = module.AutoMAA(None, cfg)
    (sources / "maa-cli.json").write_bytes(b"broken")
    subset = await check(payload("MAA 状态"), "不可用")
    assert "MXU" in subset and "40%" not in subset and "模拟" not in subset
    await check(payload("MAA 理智"), "未启用")
    await plugin.terminate()
    cfg.update({"extra_sources": []})
    assert not ATTEMPTS, ATTEMPTS
    await use_notifications()
    print(f"\n通过 {count} 条合成 OneBot 事件。消息处理期间无联网或外部进程调用。")


async def interact(dispatch, simulate):
    modes = {"私聊": {}, "群聊": {"group": 10002}, "访客": {"member": 10003}}
    mode = "私聊"
    print("\nAutoMAA 离线模拟 QQ · 仅使用虚构快照")
    print("可输入  MAA 状态  /  MAA 理智  /  MAA 上次  /  MAA 计划")
    print("私聊输入 MAA 订阅、MAA 订阅状态 或 MAA 退订。")
    print("试试 MAA 静默 45、MAA 静默预览 和 MAA 结束静默。")
    print("试试 MAA 订阅 异常、MAA 日报 20:30 或 MAA 提醒设置。")
    print("输入 模拟异常、模拟恢复 或 模拟日报 产生本地测试事件。")
    print("输入 私聊、群聊、访客 切换场景，输入 退出 结束。\n")
    while True:
        try:
            text = (await asyncio.to_thread(input, f"{mode} › ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if text in {"退出", "exit", "quit"}:
            return
        if text in modes:
            mode = text
        elif text in ("模拟异常", "模拟恢复", "模拟日报"):
            await simulate(text)
        elif text:
            _, result = await dispatch(payload(text, **modes[mode]))
            print(result or "（插件没有回复）")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--notify",
        action="store_true",
        help="Replay signed Watch events to an offline OneBot inbox",
    )
    modes.add_argument("--chat", action="store_true", help="Run an offline chat loop")
    modes.add_argument(
        "--pipe",
        action="store_true",
        help="Read local OneBot JSON on stdin and write simulated replies on stdout",
    )
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    os.umask(0o077)
    with TemporaryDirectory(prefix="automaa-astrbot-") as work:
        root = Path(work).resolve()
        os.environ.clear()
        os.environ.update(
            HOME=work,
            ASTRBOT_ROOT=work,
            TMPDIR=work,
            PATH="/usr/bin:/bin",
            LANG="en_US.UTF-8",
        )
        sys.path.insert(0, work)
        old = Path.cwd()
        os.chdir(root)
        try:
            (root / "data/plugins").mkdir(parents=True)
            sys.addaudithook(offline)
            asyncio.run(run(root, args.chat, args.pipe, args.notify))
        finally:
            os.chdir(old)
