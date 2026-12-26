"""OneBot queries and opt-in friend notifications. Never call an LLM or game controls."""

import sqlite3

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.platform import MessageType
from astrbot.api.star import Context, Star, StarTools

from .notifications import COMMAND, MODES
from .queries import PREFIX, Caller, Queries
from .receiver import Receiver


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


class AutoMAA(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context, config)
        self.config = config
        self.home = StarTools.get_data_dir("astrbot_plugin_automaa")
        self.queries = Queries(config, self.home / "status.json")
        self.receiver = None

    async def initialize(self):
        if self.config.get("notify_mode") not in MODES or self.receiver is not None:
            return
        try:
            receiver = Receiver(self.home, self.config, self.send_alert, self.logger)
            await receiver.start()
            self.receiver = receiver
        except (OSError, ValueError, sqlite3.Error):
            self.logger.error("AutoMAA 主动提醒未启动，请检查签名密钥、监听设置、证书和数据目录。")

    async def terminate(self):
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
    @filter.regex(PREFIX, priority=50)
    async def query(self, event: AstrMessageEvent):
        """MAA 状态、理智、上次、计划、订阅、订阅状态、退订。"""
        event.should_call_llm(False)
        caller = identify(event)
        if caller is not None:
            message = event.get_message_str()
            if COMMAND.fullmatch(message.strip()) and self.queries.authorized(caller):
                if caller.kind != "private":
                    text = "提醒只支持已授权的好友私聊。"
                elif self.receiver is None:
                    text = "管理员尚未开启主动提醒，或接收端暂不可用。"
                else:
                    try:
                        text = self.receiver.queue.command(caller, event.get_platform_id(), message)
                    except sqlite3.Error:
                        text = "提醒存储暂不可用，请稍后再试。"
            else:
                text = await self.queries.answer(caller, message)
            if text:
                yield event.plain_result(text).stop_event()
                return
        event.stop_event()
