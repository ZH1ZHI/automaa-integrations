"""Receive only projected synthetic events and observe them on a temporary HA bus."""

import asyncio
import json
import sys
from tempfile import TemporaryDirectory

from homeassistant import core


async def listen(root):
    hass = core.HomeAssistant(root)
    hass.config.skip_pip = True
    received = []

    @core.callback
    def observe(event):
        received.append([event.event_type, dict(event.data)])

    remove = hass.bus.async_listen("automaa_codex_turn", observe)
    try:
        while raw := await asyncio.to_thread(sys.stdin.buffer.readline, 1024):
            kind, data = json.loads(raw)
            assert kind == "automaa_codex_turn"
            assert data["simulation"] is True
            assert data["status"] in ("completed", "failed", "interrupted")
            assert type(data["duration_ms"]) is int
            assert set(data) == {"status", "simulation", "duration_ms"}
            hass.bus.async_fire(kind, data)
            await hass.async_block_till_done()
            assert received == [[kind, data]]
            print(json.dumps(received.pop()), flush=True)
    finally:
        remove()
        await hass.async_stop(force=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    with TemporaryDirectory(prefix="codex-ha-") as temp:
        asyncio.run(listen(temp))
