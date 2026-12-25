"""Current plan review flags and persistent-in-memory reminder state."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import AutoMAAEntity, register

PARALLEL_UPDATES = 0


async def async_setup_entry(hass, entry, async_add_entities):
    register(entry, async_add_entities, AutoMAABinary, ("stale",), ("pending", "needs_review"))


class AutoMAABinary(AutoMAAEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self):
        if self.plan_id is None:
            return self.coordinator.data.stale
        return getattr(self.plan, self.key, None)

    @property
    def extra_state_attributes(self):
        if self.key == "pending" and self.plan:
            return {"count_known": self.plan.unconfirmed is not None}
        return None
