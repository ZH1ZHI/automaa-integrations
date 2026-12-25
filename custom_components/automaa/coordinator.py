"""All entities for one source share a single snapshot refresh."""

import logging
from datetime import timedelta
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import transport
from .automaa_status import InvalidStatus, Snapshot, read_snapshot
from .automaa_status.remote import RemoteError

DOMAIN = "automaa"
DEMO = "demo"
FILE = "file"
REMOTE = "remote"
LOGGER = logging.getLogger(__name__)


def source(hass: HomeAssistant, mode: str) -> Path:
    if mode == DEMO:
        return Path(__file__).with_name("demo.json")
    if mode == FILE:
        return Path(hass.config.path(DOMAIN, "status.json"))
    raise InvalidStatus("Unsupported source")


class AutoMAACoordinator(DataUpdateCoordinator[Snapshot]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        mode = entry.data["mode"]
        self.remote = transport.client(hass, entry.data["origin"]) if mode == REMOTE else None
        if not self.remote:
            self.path = source(hass, mode)
        self.mode = mode
        self.title = entry.title
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=None if mode == DEMO else timedelta(seconds=60),
            always_update=False,
        )

    async def _async_update_data(self) -> Snapshot:
        if self.remote:
            try:
                return await self.remote.status(
                    self.config_entry.data[CONF_ACCESS_TOKEN], self.data
                )
            except RemoteError as err:
                if str(err) in {"invalid_auth", "control_granted"}:
                    raise ConfigEntryAuthFailed(
                        "AutoMAA requires a new read-only pairing"
                    ) from None
                raise UpdateFailed(f"AutoMAA HTTPS status unavailable ({err})") from None
        try:
            return await self.hass.async_add_executor_job(read_snapshot, self.path, self.data)
        except InvalidStatus as err:
            raise UpdateFailed("AutoMAA snapshot unavailable or invalid") from err
