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

from .diagnostics import inspect_connections
from .notifications import COMMAND, MODES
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
        raw = event.message_obj.raw_message
        parts = raw.get("message")
        if isinstance(parts, str):
            plain = parts.strip() == message
        else:
            plain = (
                isinstance(parts, list)
                and len(parts) == 1
                and isinstance(parts[0], dict)
                and parts[0].get("type") == "text"
                and isinstance(parts[0].get("data"), dict)
                and str(parts[0]["data"].get("text", "")).strip() == message
            )
        return plain and self.available((event.get_platform_id(), caller))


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
        self._inspection = None
        self.menu_png = menu_image()

    async def initialize(self):
        register = getattr(self.context, "register_web_api", None)
        if callable(register):
            register(HEALTH_ROUTE, self.diagnostics, ["GET"], "MAA 连接自检")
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
                inspect_connections(self.queries, adapters, self.receiver)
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
        adapter = self.context.get_platform_inst(platform)
        if not adapter or adapter.meta().name != "aiocqhttp" or adapter.meta().id != platform:
            return False
        result = await adapter.get_client().send_private_msg(
            self_id=int(bot), user_id=int(user), message=[{"type": "text", "data": {"text": text}}]
        )
        if not isinstance(result, dict):
            return False
        message_id = result.get("message_id")
        return type(message_id) is int or (
            isinstance(message_id, str)
            and message_id.removeprefix("-").isascii()
            and message_id.removeprefix("-").isdigit()
        )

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
            if COMMAND.fullmatch(message.strip()) and self.queries.authorized(caller):
                if caller.kind != "private":
                    text = "提醒仅限授权好友私聊"
                elif self.receiver is None:
                    text = NOTIFY_OFF
                else:
                    try:
                        text = self.receiver.queue.command(caller, event.get_platform_id(), message)
                    except sqlite3.Error:
                        text = "提醒存储暂不可用\n请稍后再试"
            else:
                text = await self.queries.answer(caller, message)
            if text:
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
