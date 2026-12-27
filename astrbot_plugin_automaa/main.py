"""OneBot queries and opt-in friend notifications. Never call an LLM or game controls."""

import asyncio
import re
import sqlite3
from pathlib import Path
from time import time

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.platform import MessageType
from astrbot.api.star import Context, Star, StarTools

from . import daily, quiet, run_report
from .brief import collect, digest
from .cards import build_card, render, report_card
from .diagnostics import inspect_connections
from .notifications import COMMAND, MODES, cancel_saved
from .queries import (
    MENU,
    MENU_HINT,
    MENU_TEXT,
    NOTIFY_OFF,
    PREFIX,
    REMINDER,
    SHORTCUTS,
    Caller,
    Queries,
    card_caption,
)
from .receiver import Receiver

HEALTH_ROUTE = "/astrbot_plugin_automaa/diagnostics"
SPECIAL = re.compile(r"(?i)/?maa[ \t]+(日报|提醒设置|状态图|理智图|日报图|出门图)")
SETTINGS_HELP = (
    "Watch 提醒类别\n异常、恢复、设备\n理智、计划、通知\n"
    "MAA 订阅 理智 异常\nMAA 订阅 全部\nMAA 取消提醒\n\n"
    "仅 Watch · 到期发摘要\nMAA 静默 45\nMAA 静默预览\nMAA 结束静默\n\n"
    "每天汇总 · 北京时间\nMAA 日报 查看一次\n"
    "MAA 日报 20:30\nMAA 取消日报\n\n"
    "MAA 16 查看设置\nMAA 退订 关闭全部"
)


def plain_message(event: AstrMessageEvent, message: str) -> bool:
    parts = event.message_obj.raw_message.get("message")
    if isinstance(parts, str):
        return parts.strip() == message
    return (
        isinstance(parts, list)
        and len(parts) == 1
        and isinstance(parts[0], dict)
        and parts[0].get("type") == "text"
        and isinstance(parts[0].get("data"), dict)
        and isinstance(parts[0]["data"].get("text"), str)
        and parts[0]["data"]["text"].strip() == message
    )


def identify(event: AstrMessageEvent) -> Caller | None:
    """Require a normal friend or group message and consistent adapter metadata."""
    if event.get_platform_name() != "aiocqhttp":
        return None
    raw = getattr(event.message_obj, "raw_message", None)
    if not isinstance(raw, dict) or raw.get("post_type") != "message":
        return None
    bot, user, group = event.get_self_id(), event.get_sender_id(), event.get_group_id()
    if str(raw.get("user_id")) != user or str(raw.get("self_id")) != bot:
        return None
    kind = raw.get("message_type")
    if kind == "private":
        if not event.is_private_chat() or raw.get("sub_type") != "friend" or raw.get("group_id"):
            return None
    elif kind == "group":
        if (
            event.get_message_type() != MessageType.GROUP_MESSAGE
            or raw.get("sub_type") != "normal"
            or raw.get("anonymous")
            or str(raw.get("group_id")) != group
        ):
            return None
    else:
        return None
    return Caller(event.get_platform_name(), bot, user, kind, group)


class MenuMessage(filter.CustomFilter):
    """Do not activate this plugin for unrelated digits in the same bot."""

    # AstrBot runs the filter before it calls the bound handler. Scope each prompt
    # to the adapter instance, bot and user, then recheck ownership in the handler.
    pending: dict[tuple[str, Caller], tuple[Queries, float]] = {}

    @classmethod
    def open(cls, key, queries):
        if len(cls.pending) >= 512:
            cls.pending.pop(next(iter(cls.pending)))
        cls.pending[key] = queries, time()

    @classmethod
    def available(cls, key, owner=None):
        item = cls.pending.get(key)
        if item is None:
            return False
        queries, start = item
        if (
            not 0 <= time() - start <= 120
            or queries.closed
            or queries.config.get("menu_numbers", True) is not True
            or not queries.authorized(key[1])
        ):
            cls.pending.pop(key, None)
            return False
        return owner is None or queries is owner

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:
        message = event.get_message_str().strip()
        if re.match(PREFIX, message):
            return True
        if message not in SHORTCUTS:
            return False
        caller = identify(event)
        if caller is None or caller.kind != "private":
            return False
        # Ignore quoted numbers, rich messages and multi-part messages.
        return plain_message(event, message) and self.available((event.get_platform_id(), caller))


def menu_image() -> bytes | None:
    """Only the bundled local PNG may be sent. A partial installation still has text."""
    try:
        png = Path(__file__).with_name("menu.png").read_bytes()
    except OSError:
        return None
    if len(png) <= 512_000 and png.startswith(b"\x89PNG\r\n\x1a\n"):
        return png
    return None


class AutoMAA(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context, config)
        self.config = config
        self.home = StarTools.get_data_dir("astrbot_plugin_automaa")
        self.queries = Queries(config, self.home / "status.json")
        self.receiver = None
        self.daily = None
        self.render_lock = asyncio.Lock()
        self._inspection = None
        self.menu_png = menu_image()

    async def initialize(self):
        register = getattr(self.context, "register_web_api", None)
        if callable(register):
            register(HEALTH_ROUTE, self.diagnostics, ["GET"], "MAA 连接自检")
        if self.daily is None and (
            self.config.get("daily_enabled") is True or (self.home / "daily.sqlite3").exists()
        ):
            try:
                self.daily = daily.DailyReports(self.home, self.queries, self.send_daily)
                self.daily.start()
            except (OSError, ValueError, sqlite3.Error):
                self.logger.error("日报未启动，请检查插件数据目录。")
        if self.config.get("notify_mode") not in MODES or self.receiver is not None:
            return
        try:
            receiver = Receiver(self.home, self.config, self.send_alert, self.logger)
            await receiver.start()
            self.receiver = receiver
        except (OSError, ValueError, sqlite3.Error):
            self.logger.error("AutoMAA 主动提醒未启动，请检查签名密钥、监听设置、证书和数据目录。")

    async def diagnostics(self):
        """Use only the logged-in dashboard owner and the plugin's saved configuration."""
        from astrbot.api import web

        headers = {"Cache-Control": "no-store"}
        username = web.request.username
        owner = self.context.get_config().get("dashboard", {}).get("username")
        if (
            not username
            or username != owner
            or username.startswith("api_key:")
            or self.queries.closed
        ):
            return web.error_response("仅供后台管理员使用", status_code=403, headers=headers)
        if self._inspection is None or self._inspection.done():
            adapters = list(self.context.platform_manager.get_insts())
            self._inspection = asyncio.create_task(
                inspect_connections(self.queries, adapters, self.receiver, self.daily)
            )
        try:
            report = await asyncio.shield(self._inspection)
        except Exception:
            return web.error_response("自检未完成，请重试", status_code=503, headers=headers)
        return web.json_response({"status": "ok", "data": report}, headers=headers)

    async def terminate(self):
        if self.context is not None:
            # AstrBot 4.29 keeps a shared registry. Never remove a replacement's route.
            registry = getattr(self.context, "registered_web_apis", [])
            registry[:] = [api for api in registry if api[1] != self.diagnostics]
        if self._inspection is not None:
            self._inspection.cancel()
            await asyncio.gather(self._inspection, return_exceptions=True)
            self._inspection = None
        for key, (owner, _) in tuple(MenuMessage.pending.items()):
            if owner is self.queries:
                del MenuMessage.pending[key]
        if self.daily is not None:
            reports, self.daily = self.daily, None
            await reports.stop()
        await self.queries.close()
        if self.receiver is not None:
            receiver, self.receiver = self.receiver, None
            await receiver.stop()

    async def send_alert(self, platform: str, bot: str, user: str, text: str) -> bool:
        """Pin the client and self_id even when a reverse WS adapter serves multiple accounts."""
        if not self.receiver or self.config.get("notify_mode") not in MODES:
            return False
        if not self.queries.authorized(Caller("aiocqhttp", bot, user, "private")):
            return False
        if not self.receiver.queue.subscribed(platform, bot, user):
            return False
        return await self._send_private(platform, bot, user, text)

    async def send_daily(self, platform: str, bot: str, user: str, text: str) -> bool:
        if not self.daily or not self.daily.subscribed(platform, bot, user):
            return False
        if not self.queries.allowed(Caller("aiocqhttp", bot, user, "private")):
            return False
        return await self._send_private(platform, bot, user, text)

    async def _send_private(self, platform: str, bot: str, user: str, text: str) -> bool:
        from aiocqhttp.exceptions import ActionFailed

        adapter = self.context.get_platform_inst(platform)
        if not adapter or adapter.meta().name != "aiocqhttp" or adapter.meta().id != platform:
            return False
        try:
            result = await adapter.get_client().send_private_msg(
                self_id=int(bot),
                user_id=int(user),
                message=[{"type": "text", "data": {"text": text}}],
            )
        except ActionFailed:
            return False
        # No ID is ambiguous. Watch prioritizes eventual delivery, whereas
        # daily digests suppress retries when a copy may have already arrived.
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if type(message_id) not in (str, int) or not re.fullmatch(
            r"-?[1-9][0-9]{0,19}", str(message_id)
        ):
            raise RuntimeError("Unconfirmed OneBot delivery")
        return True

    def _preferences(self, caller, platform, message):
        if hold := quiet.QUIET.fullmatch(message):
            if not self.receiver:
                return NOTIFY_OFF
            reply = self.receiver.queue.command(caller, platform, message)
            if hold[1] != "静默预览":
                # Recalculate the deadline after an early end or a shorter window.
                self.receiver.wake.set()
            return reply
        if daily.COMMAND.fullmatch(message):
            if self.daily is None:
                return daily.OFF if not self.config.get("daily_enabled") else "日报服务暂不可用"
            return self.daily.command(caller, platform, message)
        watch = COMMAND.fullmatch(message)
        replies = []
        if self.receiver:
            replies.append(self.receiver.queue.command(caller, platform, message))
        elif watch[1] == "订阅状态" or watch[1].startswith("订阅"):
            replies.append(NOTIFY_OFF)
        else:
            replies.append(cancel_saved(self.home, self.config, caller))
        if self.daily:
            if watch[1] in ("退订", "取消订阅"):
                replies.append(self.daily.command(caller, platform, "MAA 取消日报"))
            elif watch[1] == "订阅状态":
                replies.append(self.daily.command(caller, platform, "MAA 日报状态"))
        return "\n\n".join(item for item in replies if item) or NOTIFY_OFF

    @filter.platform_adapter_type(filter.PlatformAdapterType.AIOCQHTTP)
    @filter.custom_filter(MenuMessage, False, priority=50)
    async def query(self, event: AstrMessageEvent):
        """发送 MAA 菜单 查看 16 个只读选项。订阅和退订须另发文字指令。"""
        caller = identify(event)
        message = event.get_message_str().strip()
        if caller is not None:
            key = (event.get_platform_id(), caller)
            if message in SHORTCUTS:
                if not MenuMessage.available(key, self.queries):
                    return
                message = "MAA " + message
            MenuMessage.pending.pop(key, None)
        event.should_call_llm(False)
        if caller is not None:
            if REMINDER.fullmatch(message):
                message = "MAA 订阅状态"
            if not self.queries.allowed(caller):
                event.stop_event()
                return
            if request := run_report.COMMAND.fullmatch(message):
                if caller.kind != "private":
                    text = "报告仅限授权好友私聊"
                elif not plain_message(event, message):
                    text = "请单独发送纯文字指令"
                else:
                    number = int(request[2]) if request[2] else None
                    reply = await run_report.read(self.queries, caller, number)
                    if isinstance(reply, run_report.Reply):
                        picture = request[1] and reply.view.detail is not None
                        png = None
                        if picture:
                            async with self.render_lock:
                                if not await reply.allowed(self.queries, caller):
                                    event.stop_event()
                                    return
                                png = await asyncio.to_thread(render, report_card(reply))
                        if not await reply.allowed(self.queries, caller):
                            event.stop_event()
                            return
                        if png:
                            yield event.chain_result(
                                [Image.fromBytes(png), Plain(reply.caption)]
                            ).stop_event()
                            return
                        text = ("文字版\n" if picture else "") + reply.text()
                    else:
                        text = reply
            elif special := SPECIAL.fullmatch(message):
                if caller.kind != "private":
                    text = "仅限授权好友私聊"
                elif special[1] == "提醒设置":
                    text = SETTINGS_HELP
                elif special[1].endswith("图"):
                    view = await collect(self.queries, private_check=special[1] == "出门图")
                    aliases = self.queries.aliases()
                    card = build_card(view, special[1], aliases)
                    async with self.render_lock:
                        if not self.queries.allowed(caller):
                            event.stop_event()
                            return
                        png = await asyncio.to_thread(render, card)
                    if not self.queries.allowed(caller) or aliases != self.queries.aliases():
                        event.stop_event()
                        return
                    if png:
                        caption = (
                            ("【模拟】\n" if card.demo else "") + card.title + " · " + card.stamp
                        )
                        yield event.chain_result(
                            [Image.fromBytes(png), Plain(caption)]
                        ).stop_event()
                        return
                    text = "文字版\n" + card.text()
                else:
                    text = digest(await collect(self.queries))
            elif (
                COMMAND.fullmatch(message)
                or daily.COMMAND.fullmatch(message)
                or quiet.QUIET.fullmatch(message)
            ):
                if caller.kind != "private":
                    text = "提醒仅限授权好友私聊"
                elif not plain_message(event, event.get_message_str().strip()):
                    text = "请单独发送纯文字指令"
                else:
                    try:
                        text = self._preferences(caller, event.get_platform_id(), message)
                    except (sqlite3.Error, ValueError, OSError):
                        text = "提醒存储暂不可用\n请稍后再试"
            else:
                text = await self.queries.answer(caller, message)
            if text and self.queries.allowed(caller):
                if text == MENU_TEXT and caller.kind == "private":
                    shortcut = MENU.fullmatch(message)
                    numbers = self.config.get("menu_numbers", True) is True
                    if numbers:
                        MenuMessage.open(key, self.queries)
                        text += "\n\n" + MENU_HINT
                    if self.menu_png and shortcut and shortcut.group(1) == "卡片":
                        text = card_caption(numbers)
                        yield event.chain_result(
                            [Image.fromBytes(self.menu_png), Plain(text)]
                        ).stop_event()
                        return
                yield event.plain_result(text).stop_event()
                return
        event.stop_event()
