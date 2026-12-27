"""All entities for one source share a single snapshot refresh."""

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.dt import utcnow

from . import transport
from .advice import Advice
from .automaa_status import InvalidStatus, Snapshot, read_snapshot
from .automaa_status.ecosystem import SOURCES, Observation, read_observation
from .automaa_status.mxu import read_mxu
from .automaa_status.remote import RemoteError
from .monitor import Monitor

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


def monitor_store(hass: HomeAssistant, entry: ConfigEntry) -> Store:
    return Store(hass, 1, f"{DOMAIN}.monitor.{entry.entry_id}", private=True, atomic_writes=True)


class AutoMAACoordinator(DataUpdateCoordinator[Snapshot]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        mode = entry.data["mode"]
        self.remote = (
            transport.client(
                hass, entry.data["origin"], monitor=entry.options.get("monitor_enabled", False)
            )
            if mode == REMOTE
            else None
        )
        if not self.remote:
            self.path = source(hass, mode)
        self.mode = mode
        self.title = entry.title
        self.monitor = None
        self.advice = None
        # Report queries run independently of polling. Keep only the newest
        # accepted source time so late replies cannot rewind a report.
        self.report_watermark: datetime | None = None
        self._checkpoint = None
        self._saved_stamp = None
        if mode in {FILE, REMOTE} and entry.options.get("monitor_enabled"):
            self.monitor = Monitor(
                mode,
                grace_minutes=entry.options["grace_minutes"],
                failure_threshold=entry.options["failure_threshold"],
            )
            self._store = monitor_store(hass, entry)
            if topics := entry.options.get("advice"):
                self.advice = Advice(mode, topics)
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=None if mode == DEMO else timedelta(seconds=60),
            always_update=self.monitor is not None,
        )

    async def _async_setup(self):
        if self.monitor:
            self._checkpoint = await self._store.async_load()
            self.monitor.restore(self._checkpoint)
            if self.advice and isinstance(self._checkpoint, dict):
                self.advice.restore(self._checkpoint.get("advice"))
            self._saved_stamp = self.monitor.last_seen
            self.report_watermark = self.monitor.last_seen
        elif self.config_entry.options.get("monitor_enabled") is False:
            await monitor_store(self.hass, self.config_entry).async_remove()

    def _signal(self, key, default=None):
        entity_id = self.config_entry.options.get(key)
        if not entity_id:
            return default
        state = self.hass.states.get(entity_id)
        return {"on": True, "off": False}.get(state.state) if state else None

    async def _observe(self, snapshot=None, error=None):
        if self.monitor is None:
            return
        now = utcnow()
        events = self.monitor.observe(
            snapshot,
            now,
            error=error,
            host=self._signal("host_sensor"),
            maintenance=self._signal("maintenance_entity", False),
        )
        data = self.monitor.checkpoint()
        if self.advice:
            if self.monitor.health == "healthy":
                events.extend(
                    self.advice.observe(
                        snapshot, now, self.monitor.plans, quiet=self._signal("quiet_entity", False)
                    )
                )
            else:
                self.advice.pause(
                    maintenance=self.monitor.health in {"maintenance", "maintenance_unknown"}
                )
            data["advice"] = self.advice.checkpoint()
        # Persist every transition, but avoid writing identical plans for each new
        # timestamp. A 2-minute checkpoint still fits within the 5-minute gap limit.
        changed = not isinstance(self._checkpoint, dict) or data != {
            **self._checkpoint,
            "last_seen": data["last_seen"],
        }
        if changed or (
            self.monitor.last_seen
            and (
                self._saved_stamp is None
                or self.monitor.last_seen - self._saved_stamp >= timedelta(minutes=2)
            )
        ):
            await self._store.async_save(data)
            self._checkpoint = data
            self._saved_stamp = self.monitor.last_seen
        for event in events:
            # Let the coordinator publish this refresh to entities before listeners run.
            self.hass.loop.call_soon(self.hass.bus.async_fire, "automaa_monitor", event)
        if snapshot is None and not self.last_update_success and self.data is not None:
            # HA normally suppresses listeners on consecutive failed reads.
            # Health must still cross the threshold even while normal sensors are down.
            self.async_update_listeners()

    async def _async_update_data(self) -> Snapshot:
        if self.remote:
            try:
                snapshot = await self.remote.status(
                    self.config_entry.data[CONF_ACCESS_TOKEN], self.data
                )
            except RemoteError as err:
                await self._observe(error=str(err))
                if str(err) in {"invalid_auth", "control_granted"}:
                    raise ConfigEntryAuthFailed(
                        "AutoMAA requires a new read-only pairing"
                    ) from None
                raise UpdateFailed(f"AutoMAA HTTPS status unavailable ({err})") from None
        else:
            try:
                snapshot = await self.hass.async_add_executor_job(
                    read_snapshot, self.path, self.data
                )
            except InvalidStatus as err:
                await self._observe(error="invalid_file")
                raise UpdateFailed("AutoMAA snapshot unavailable or invalid") from err
        if self.mode != DEMO and snapshot.generated <= utcnow() + timedelta(seconds=60):
            if self.report_watermark is None or snapshot.generated > self.report_watermark:
                self.report_watermark = snapshot.generated
        await self._observe(snapshot)
        return snapshot
