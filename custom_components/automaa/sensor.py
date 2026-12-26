"""Snapshot-level and per-plan sensors."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import PERCENTAGE

from .automaa_status.ecosystem import OUTCOMES, SOURCES, STATES
from .entity import AutoMAAEntity, register

PARALLEL_UPDATES = 0
GLOBAL = ("state", "progress", "active_plan", "next_run", "generated")
PER_PLAN = (
    "number",
    "outcome",
    "failed",
    "unconfirmed",
    "sanity",
    "observed",
    "full_at",
    "coverage",
    "schedule",
)
OPTIONS = {
    "integration_state": ["undetermined" if state == "unknown" else state for state in STATES],
    "integration_result": list(OUTCOMES),
    "state": ["idle", "busy", "running", "stopping"],
    "outcome": ["completed", "partial", "failed", "stopped", "interrupted"],
}


async def async_setup_entry(hass, entry, async_add_entities):
    mode = entry.runtime_data.mode
    if mode in SOURCES:
        fields = ["integration_state", "integration_result", "generated"]
        if mode == "maa-wpf":
            fields.append("notice_at")
        else:
            fields.extend(["completed", "failed"])
        if mode == "mxu":
            fields.extend(["instances", "connected", "running", "total", "position"])
        async_add_entities([AutoMAASensor(entry.runtime_data, None, key) for key in fields])
        return
    register(entry, async_add_entities, AutoMAASensor, GLOBAL, PER_PLAN)


class AutoMAASensor(AutoMAAEntity, SensorEntity):
    @property
    def device_class(self):
        if self.key in {"next_run", "generated", "schedule", "full_at", "notice_at"}:
            return SensorDeviceClass.TIMESTAMP
        if self.key in OPTIONS:
            return SensorDeviceClass.ENUM
        return None

    @property
    def options(self):
        return OPTIONS.get(self.key)

    @property
    def native_unit_of_measurement(self):
        return PERCENTAGE if self.key in {"progress", "coverage"} else None

    @property
    def native_value(self):
        status = self.coordinator.data
        if self.key == "integration_state":
            return "undetermined" if status.state == "unknown" else status.state
        if self.key == "integration_result":
            return status.outcome
        if self.key == "active_plan":
            active = status.plans.get(status.active_plan)
            return active.number if active else None
        if self.plan_id is None:
            return getattr(status, self.key)
        plan = self.plan
        if plan is None:
            return None
        if self.key == "coverage":
            return round(100 * plan.covered / plan.accounts, 1) if plan.accounts else None
        if self.key == "schedule":
            return plan.next_run
        if self.key in {"sanity", "observed", "full_at"}:
            field = "estimated" if self.key == "sanity" else self.key
            return getattr(plan.reading, field, None)
        return getattr(plan, self.key)

    @property
    def extra_state_attributes(self):
        if self.key in {"state", "number", "integration_state"}:
            return {"automaa_source": self.coordinator.mode}
        if not (p := self.plan):
            return None
        if self.key == "coverage":
            return {"readings": p.covered, "accounts": p.accounts}
        if self.key in {"sanity", "observed", "full_at"} and (r := p.reading):
            return {
                "account_number": r.number,
                "maximum": r.maximum,
                "observed_at": r.observed_at.isoformat(),
            }
        return None
