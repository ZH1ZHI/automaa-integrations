"""AstrBot entry point. Consume only OneBot messages without calling an LLM or send API."""

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.platform import MessageType
from astrbot.api.star import Context, Star, StarTools

from .queries import PREFIX, Caller, Queries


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
        self.queries = Queries(
            config, StarTools.get_data_dir("astrbot_plugin_automaa") / "status.json"
        )

    @filter.platform_adapter_type(filter.PlatformAdapterType.AIOCQHTTP)
    @filter.regex(PREFIX, priority=50)
    async def query(self, event: AstrMessageEvent):
        """MAA 状态、MAA 理智、MAA 上次、MAA 计划。"""
        event.should_call_llm(False)
        caller = identify(event)
        if caller is not None:
            text = await self.queries.answer(caller, event.get_message_str())
            if text:
                yield event.plain_result(text).stop_event()
                return
        event.stop_event()
