"""Stable identities scoped by source and plan, independent of display order."""

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .advice import ADVICE_STATES
from .coordinator import DOMAIN, AutoMAACoordinator, ObservationCoordinator


class AutoMAAEntity(CoordinatorEntity[AutoMAACoordinator | ObservationCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator, plan_id, key):
        super().__init__(coordinator)
        self.plan_id = plan_id
        self.key = key
        scope = f"{coordinator.mode}:{plan_id or 'hub'}"
        self._attr_translation_key = key
        self._attr_unique_id = f"{scope}:{key}"
        title = coordinator.title
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, scope)},
            name=f"{title} · {plan_id[:8]}" if plan_id else title,
            entry_type=DeviceEntryType.SERVICE,
            **(
                {"model": title, "model_id": coordinator.mode}
                if isinstance(coordinator, ObservationCoordinator)
                else {}
            ),
        )

    @property
    def available(self):
        if isinstance(self.coordinator, AutoMAACoordinator) and (
            monitor := self.coordinator.monitor
        ):
            if self.key in {"source_health", "schedule_status"}:
                return self.plan_id is None or self.plan_id in self.coordinator.data.plans
            if self.key in ADVICE_STATES and monitor.health != "healthy":
                return False
            if not monitor.valid:
                return False
        return super().available and (
            self.plan_id is None or self.plan_id in self.coordinator.data.plans
        )

    @property
    def plan(self):
        if self.plan_id is None:
            return None
        return self.coordinator.data.plans.get(self.plan_id)


def register(entry, add_entities, entity_type, global_keys, plan_keys):
    """Discover new plans on refresh. Removed plans stay unavailable until restored."""
    coordinator = entry.runtime_data
    added = set()
    add_entities([entity_type(coordinator, None, key) for key in global_keys])

    @callback
    def discover():
        new = [key for key in coordinator.data.plans if key not in added]
        if new:
            added.update(new)
            add_entities([entity_type(coordinator, p, key) for p in new for key in plan_keys])

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))
