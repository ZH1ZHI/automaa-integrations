"""Read-only AutoMAA status for Home Assistant."""

from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN, Platform
from homeassistant.core import HomeAssistant

from . import transport
from .automaa_status.ecosystem import SOURCES
from .automaa_status.remote import RemoteError
from .coordinator import (
    FILE,
    LOGGER,
    REMOTE,
    AutoMAACoordinator,
    ObservationCoordinator,
    monitor_store,
)
from .report_service import register_report

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)
AutoMAAEntry = ConfigEntry[AutoMAACoordinator | ObservationCoordinator]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register once per HA process, including when several sources are configured."""
    register_report(hass)
    if "frontend" not in hass.config.components:
        return True
    from homeassistant.components import frontend
    from homeassistant.components.http import StaticPathConfig

    url = "/automaa-assets"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(url, str(Path(__file__).with_name("www")), False)]
    )
    frontend.add_extra_js_url(hass, f"{url}/automaa-card.js")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AutoMAAEntry) -> None:
    cls = ObservationCoordinator if entry.data["mode"] in SOURCES else AutoMAACoordinator
    entry.runtime_data = coordinator = cls(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: AutoMAAEntry) -> None:
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: AutoMAAEntry) -> None:
    """Forget just this pairing when removed. Unloads and restarts keep it."""
    if entry.data["mode"] in {REMOTE, FILE}:
        await monitor_store(hass, entry).async_remove()
    if entry.data["mode"] != REMOTE:
        return
    try:
        await transport.client(hass, entry.data["origin"]).logout(entry.data[CONF_ACCESS_TOKEN])
    except RemoteError as err:
        if str(err) != "invalid_auth":
            LOGGER.warning("Could not revoke AutoMAA pairing. Remove the device on the Mac")
