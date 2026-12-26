"""All entities for one source share a single snapshot refresh."""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import transport
from .automaa_status import InvalidStatus, Snapshot, read_snapshot
from .automaa_status.ecosystem import SOURCES, Observation, read_observation
from .automaa_status.mxu import read_mxu
from .automaa_status.remote import RemoteError

DOMAIN = "automaa"
DEMO = "demo"
FILE = "file"
REMOTE = "remote"
ECOSYSTEM = "ecosystem"
LOGGER = logging.getLogger(__name__)


def source(hass: HomeAssistant, mode: str) -> Path:
    if mode == DEMO:
        return Path(__file__).with_name("demo.json")
    if mode == FILE:
        return Path(hass.config.path(DOMAIN, "status.json"))
    raise InvalidStatus("Unsupported source")


def observe(
    hass: HomeAssistant, kind: str, port: int, previous: Observation | None = None
) -> Observation:
    """One redacted snapshot per source, always run in an executor."""
    if kind not in SOURCES or type(port) is not int or (port and kind != "mxu"):
        raise InvalidStatus("Invalid source configuration")
    value = (
        read_mxu(port)
        if port
        else read_observation(Path(hass.config.path(DOMAIN, "sources", f"{kind}.json")), kind)
    )
    if value.problem(datetime.now(timezone.utc), previous=previous.generated if previous else None):
        raise InvalidStatus("Observation is stale or outside the allowed time range")
    return value


class ObservationCoordinator(DataUpdateCoordinator[Observation]):
    """A single local client, without account, plan or remote credentials."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        self.mode = entry.data["mode"]
        self.title = entry.title
        self.port = entry.data["port"]
        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN}.{self.mode}",
            config_entry=entry,
            update_interval=timedelta(seconds=30),
            always_update=False,
        )

    async def _async_update_data(self) -> Observation:
        try:
            return await self.hass.async_add_executor_job(
                observe, self.hass, self.mode, self.port, self.data
            )
        except InvalidStatus:
            raise UpdateFailed("MAA observation unavailable, expired or invalid") from None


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
