"""Offline Codex turn notice prototype. No hooks, configuration discovery or network."""

import asyncio
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

EVENT = "automaa_codex_turn"
LABELS = {
    "completed": "🟢 本轮结束",
    "failed": "🔴 本轮失败",
    "interrupted": "🟠 本轮中断",
}
Private = Callable[[str], Awaitable[bool | None]]
HomeAssistant = Callable[[str, dict], Awaitable[bool | None]]


def _identifier(value):
    return (
        type(value) is str
        and 0 < len(value) <= 128
        and value.isprintable()
        and value == value.strip()
    )


@dataclass(frozen=True)
class _Notice:
    status: str
    duration: int | None

    def payload(self):
        data = {"status": self.status, "simulation": True}
        if self.duration is not None:
            data["duration_ms"] = self.duration
        return data

    def text(self):
        lines = ["【模拟】Codex", LABELS[self.status]]
        if self.duration is not None:
            minutes, seconds = divmod(self.duration // 1000, 60)
            if minutes:
                lines.append(f"用时 {minutes} 分 {seconds} 秒")
            elif seconds:
                lines.append(f"用时 {seconds} 秒")
            else:
                lines.append("用时不足 1 秒")
        return "\n".join(lines)


def _project(message, thread_id):
    """Allow only terminal notifications from the client's explicitly selected thread."""
    if (
        not isinstance(message, dict)
        or "id" in message
        or message.get("method") != "turn/completed"
    ):
        return None
    params = message.get("params")
    if not isinstance(params, dict) or params.get("threadId") != thread_id:
        return None
    turn = params.get("turn")
    if not isinstance(turn, dict):
        return None
    key, status = turn.get("id"), turn.get("status")
    if not _identifier(key) or turn.get("rootTurnId", key) != key:
        return None
    if type(status) is not str or status not in LABELS:
        return None
    duration = turn.get("durationMs")
    if type(duration) is not int or not 0 <= duration <= 7 * 24 * 3600 * 1000:
        duration = None
    return key, _Notice(status, duration)


@dataclass
class _Attempt:
    notice: _Notice
    rejected: set[str] = field(default_factory=set)


class Bridge:
    """One instance per trusted thread. Callbacks are supplied by the host, never the event."""

    def __init__(
        self,
        thread_id: str,
        *,
        ha: HomeAssistant | None = None,
        private: Private | None = None,
        timeout: float = 5,
    ):
        if not _identifier(thread_id):
            raise ValueError("Expected a bound thread")
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ValueError("Expected a timeout in (0, 60]")
        self._thread_id = thread_id
        self._timeout = timeout
        self._sinks = {
            name: sink for name, sink in (("ha", ha), ("private", private)) if sink is not None
        }
        self._lock = asyncio.Lock()
        self._seen: OrderedDict[str, _Attempt] = OrderedDict()

    async def _deliver(self, name, notice):
        args = (EVENT, notice.payload()) if name == "ha" else (notice.text(),)
        try:
            result = await asyncio.wait_for(self._sinks[name](*args), timeout=self._timeout)
        except Exception:
            # A failed acknowledgement does not prove a message was never delivered.
            return "unknown"
        if result is True:
            return "accepted"
        return "rejected" if result is False else "unknown"

    async def consume(self, message, *, retry_rejected: bool = False) -> dict[str, str]:
        """Return receipts for attempted targets only. A replay is silent by default."""
        projection = _project(message, self._thread_id)
        del message
        if not projection or not self._sinks:
            return {}
        key, notice = projection
        async with self._lock:
            prior = self._seen.get(key)
            if prior is not None:
                if retry_rejected is not True or prior.notice != notice or not prior.rejected:
                    return {}
                targets = sorted(prior.rejected)
                prior.rejected.clear()
            else:
                if retry_rejected:
                    return {}
                # Reserve before dispatch, including on cancellation or ambiguous receipts.
                self._seen[key] = _Attempt(notice)
                if len(self._seen) > 256:
                    self._seen.popitem(last=False)
                targets = list(self._sinks)
            results = await asyncio.gather(*(self._deliver(name, notice) for name in targets))
            receipts = dict(zip(targets, results, strict=True))
            if prior is None:
                self._seen[key].rejected.update(
                    name for name in targets if receipts[name] == "rejected"
                )
            return receipts


async def samples():
    """Return local preview data. Neither callback sends anything."""
    output = []

    async def ha(event_type, data):
        output[-1]["event_type"] = event_type
        output[-1]["data"] = data
        return True

    async def private(text):
        output[-1]["private_preview"] = text
        return True

    bridge = Bridge("demo", ha=ha, private=private)
    for status, duration in zip(LABELS, (65_990, 12_000, 300), strict=True):
        output.append({})
        turn = {"id": f"sample-{status}", "status": status, "durationMs": duration}
        receipts = await bridge.consume(
            {"method": "turn/completed", "params": {"threadId": "demo", "turn": turn}}
        )
        if receipts != {"ha": "accepted", "private": "accepted"}:
            raise RuntimeError("Missing preview data")
    return output


if __name__ == "__main__":
    print(json.dumps(asyncio.run(samples()), ensure_ascii=False, indent=2))
