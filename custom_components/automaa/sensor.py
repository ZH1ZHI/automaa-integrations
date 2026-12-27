"""Snapshot-level and per-plan sensors."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import PERCENTAGE

from .advice import ADVICE_STATES
from .automaa_status.ecosystem import OUTCOMES, SOURCES, STATES
from .entity import AutoMAAEntity, register
from .monitor import HEALTH, SCHEDULE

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
    **{k: list(v) for k, v in ADVICE_STATES.items()},
    "source_health": list(HEALTH),
    "schedule_status": list(SCHEDULE),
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
    if entry.runtime_data.monitor:
        advice = entry.runtime_data.advice
        extras = advice.enabled if advice else ()
        register(
            entry,
            async_add_entities,
            AutoMAASensor,
            (*GLOBAL, "source_health", *(key for key in extras if key == "login_hint")),
            (*PER_PLAN, "schedule_status", *(key for key in extras if key != "login_hint")),
        )
    else:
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
        if self.key in ADVICE_STATES:
            view = self.coordinator.advice.get(self.key, self.plan_id)
            return view.state if view else None
        if self.key == "source_health":
            return self.coordinator.monitor.health
        if self.key == "schedule_status":
            monitor = self.coordinator.monitor
            if monitor.health != "healthy":
                return "paused"
            check = monitor.plans.get(self.plan_id)
            return check.state if check else None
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
        if self.key in ADVICE_STATES:
            view = self.coordinator.advice.get(self.key, self.plan_id)
            return view.attributes if view else None
        if self.key == "source_health":
            monitor = self.coordinator.monitor
            return dict(
                automaa_source=self.coordinator.mode,
                consecutive_failures=monitor.failures,
                failure_threshold=monitor.threshold,
                last_valid_at=monitor.last_seen.isoformat()
                if monitor.last_seen and monitor.health != "healthy"
                else None,
            )
        if self.key == "schedule_status":
            monitor = self.coordinator.monitor
            check = monitor.plans.get(self.plan_id)
            if not check or monitor.health != "healthy":
                return None
            return dict(
                scheduled_at=check.due.isoformat() if check.due else None,
                observed_at=check.observed_at.isoformat() if check.observed_at else None,
                grace_minutes=monitor.grace.seconds // 60,
            )
        if self.key in {"state", "number", "integration_state"}:
            return {"automaa_source": self.coordinator.mode}
        if not (p := self.plan):
            return None
        if self.key == "outcome" and p.completed_notice:
            return {"needs_attention": True}
        if self.key == "coverage":
            return {"readings": p.covered, "accounts": p.accounts}
        if self.key in {"sanity", "observed", "full_at"} and (r := p.reading):
            return {
                "account_number": r.number,
                "maximum": r.maximum,
                "observed_at": r.observed_at.isoformat(),
            }
        return None
