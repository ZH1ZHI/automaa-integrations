"""Only loaded by the standalone lab. Never bundled in the HA integration."""

import asyncio
from pathlib import Path

from homeassistant.helpers.event import async_track_state_change_event

from .scenes import SCENES, write_scene


async def async_setup(hass, config):
    if not Path(hass.config.path(".automaa-preview")).is_file():
        return False
    lock = asyncio.Lock()

    async def change(event):
        state = event.data.get("new_state")
        if not state or state.state not in SCENES:
            return
        async with lock:
            await hass.async_add_executor_job(write_scene, hass.config.config_dir, state.state)
            for entry in hass.config_entries.async_entries("automaa"):
                if entry.data.get("mode") in (
                    "file",
                    "mxu",
                    "maa-cli",
                    "maa-core",
                    "maa-wpf",
                ) and hasattr(entry, "runtime_data"):
                    await entry.runtime_data.async_refresh()

    async_track_state_change_event(hass, ["input_select.automaa_scene"], change)
    return True
