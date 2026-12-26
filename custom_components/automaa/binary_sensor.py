"""Current plan review flags and persistent-in-memory reminder state."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .automaa_status.ecosystem import SOURCES
from .entity import AutoMAAEntity, register

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.runtime_data.mode in SOURCES:
        if entry.runtime_data.mode != "maa-wpf":
            async_add_entities([AutoMAABinary(entry.runtime_data, None, "task_issue")])
        return
    register(entry, async_add_entities, AutoMAABinary, ("stale",), ("pending", "needs_review"))


class AutoMAABinary(AutoMAAEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self):
        if self.key == "task_issue":
            outcome = self.coordinator.data.outcome
            if outcome is None:
                return None
            return outcome in ("failed", "interrupted")
        if self.plan_id is None:
            return self.coordinator.data.stale
        return getattr(self.plan, self.key, None)

    @property
    def extra_state_attributes(self):
        if self.key == "pending" and self.plan:
            return {"count_known": self.plan.unconfirmed is not None}
        return None
