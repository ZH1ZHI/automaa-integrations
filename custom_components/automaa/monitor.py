"""Conservative local monitoring of public AutoMAA v1 observations.

No Home Assistant dependencies, network calls, actions or wall-clock reads. The
same state machine runs against the coordinator's existing read and the simulator.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from .automaa_status import Snapshot

HEALTH = (
    "healthy",
    "checking",
    "source_error",
    "service_error",
    "host_unreachable",
    "auth_required",
    "file_error",
    "stale",
    "clock_skew",
    "maintenance",
    "maintenance_unknown",
)
SCHEDULE = (
    "unscheduled",
    "watching",
    "grace",
    "deferred",
    "unobserved",
    "observed",
    "uncertain",
    "paused",
)
INCIDENTS = frozenset(HEALTH) - {"healthy", "checking", "maintenance", "maintenance_unknown"}
GRACE_MINUTES = 15
FAILURE_THRESHOLD = 3
MAX_GAP = timedelta(minutes=5)
CLOCK_ALLOWANCE = timedelta(seconds=60)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _parse(value: str | None) -> datetime | None:
    if value is None:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo != timezone.utc:
        raise ValueError("Expected UTC")
    return stamp


@dataclass(frozen=True)
class Check:
    """A single expected slot, plus the following slot learned before it starts."""

    state: str
    due: datetime | None = None
    following: datetime | None = None
    observed_at: datetime | None = None
    alerted: bool = False

    def checkpoint(self) -> dict:
        return dict(
            state=self.state,
            due=_iso(self.due),
            following=_iso(self.following),
            observed_at=_iso(self.observed_at),
            alerted=self.alerted,
        )

    @classmethod
    def load(cls, data: dict) -> Check:
        state = data["state"]
        due, following = _parse(data["due"]), _parse(data["following"])
        observed = _parse(data["observed_at"])
        alerted = data["alerted"]
        if (
            state not in SCHEDULE
            or type(alerted) is not bool
            or (due is None) != (state in {"unscheduled", "paused"})
            or (following and (not due or following <= due))
            or (observed is not None) != (state == "observed")
            or (observed and (not due or observed < due))
            or (alerted and state not in {"unobserved", "uncertain"})
            or (state == "unobserved" and not alerted)
        ):
            raise ValueError("Invalid schedule checkpoint")
        return cls(state, due, following, observed, alerted)


class Monitor:
    """One instance per source. Events contain only enums, plan numbers and UTC times."""

    def __init__(
        self,
        source: str,
        *,
        grace_minutes: int = GRACE_MINUTES,
        failure_threshold: int = FAILURE_THRESHOLD,
    ):
        if (
            source not in {"remote", "file"}
            or type(grace_minutes) is not int
            or not 1 <= grace_minutes <= 180
            or type(failure_threshold) is not int
            or not 1 <= failure_threshold <= 10
        ):
            raise ValueError("Invalid monitor configuration")
        self.source = source
        self.grace = timedelta(minutes=grace_minutes)
        self.threshold = failure_threshold
        self.health = "checking"
        self.failures = 0
        self.incident: str | None = None
        self.last_seen: datetime | None = None
        self.interrupted = False
        self.valid = False
        self.plans: dict[str, Check] = {}

    def checkpoint(self) -> dict:
        """Private HA storage only. Never expose internal keys in state attributes."""
        return {
            "source": self.source,
            "last_seen": _iso(self.last_seen),
            "interrupted": self.interrupted,
            "failures": self.failures,
            "incident": self.incident,
            "plans": {key: check.checkpoint() for key, check in self.plans.items()},
        }

    def restore(self, data: object) -> None:
        """Ignore incomplete state. Rebuild from fresh evidence instead of guessing."""
        if not isinstance(data, dict) or data.get("source") != self.source:
            return
        try:
            last_seen = _parse(data["last_seen"])
            incident, interrupted, failures = (
                data["incident"],
                data["interrupted"],
                data["failures"],
            )
            if (
                (incident is not None and incident not in INCIDENTS)
                or type(interrupted) is not bool
                or type(failures) is not int
                or not 0 <= failures <= 10
            ):
                return
            plans = {str(UUID(key)): Check.load(row) for key, row in data["plans"].items()}
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            return
        self.last_seen, self.interrupted = last_seen, interrupted
        self.incident, self.failures, self.plans = incident, failures, plans

    def _issue(
        self, snapshot: Snapshot | None, now: datetime, error: str | None, host: bool | None
    ) -> str | None:
        if snapshot is None:
            if self.source == "file":
                return "file_error"
            if error in {"invalid_auth", "control_granted"}:
                return "auth_required"
            if (
                error
                in {"invalid_response", "invalid_tls", "forbidden", "rate_limited", "service_error"}
                or host is True
            ):
                return "service_error"
            return "host_unreachable" if host is False else "source_error"
        stamp = snapshot.generated
        if now - stamp > MAX_GAP:
            return "stale"
        if stamp - now > CLOCK_ALLOWANCE or (self.last_seen and stamp < self.last_seen):
            return "clock_skew"
        return None

    def observe(
        self,
        snapshot: Snapshot | None,
        now: datetime,
        *,
        error: str | None = None,
        host: bool | None = None,
        maintenance: bool | None = False,
    ) -> list[dict]:
        """Process one completed read. Missing auxiliary HA entities carry no evidence."""
        reason = self._issue(snapshot, now, error, host)
        self.valid = reason is None
        if maintenance is not False:
            self.health = "maintenance" if maintenance else "maintenance_unknown"
            self.failures, self.interrupted = 0, True
            keys = snapshot.plans if snapshot else self.plans
            self.plans = dict.fromkeys(keys, Check("paused"))
            return []
        if reason:
            self.failures = min(self.failures + 1, self.threshold)
            self.interrupted = True
            if (
                self.incident is None
                and self.failures < self.threshold
                and reason != "auth_required"
            ):
                self.health = "checking"
                return []
            self.health = reason
            if self.incident:
                return []
            self.incident = reason
            kind = "source.auth_required" if reason == "auth_required" else "source.unavailable"
            return [dict(type=kind, source=self.source, reason=reason)]
        assert snapshot is not None
        events = []
        if self.incident:
            events.append(dict(type="source.recovered", source=self.source, reason=self.incident))
        stamp = min(now, snapshot.generated)
        gap = self.interrupted or not self.last_seen or stamp - self.last_seen > MAX_GAP
        self.incident, self.failures, self.health = None, 0, "healthy"
        self.plans = {key: self._check(snapshot, key, stamp, gap, events) for key in snapshot.plans}
        self.interrupted, self.last_seen = False, stamp
        return events

    def _check(self, snapshot: Snapshot, key: str, now: datetime, gap: bool, events: list) -> Check:
        plan = snapshot.plans[key]
        upcoming = plan.next_run
        future = upcoming if upcoming and upcoming > now else None
        previous = self.plans.get(key)
        if previous and previous.following and previous.following <= now:
            # A new occurrence cannot be the late recovery of yesterday's run.
            previous = Check("watching", previous.following)
        if not previous or not previous.due or now < previous.due:
            # Before the due time a new or absent nextRunAt replaces the expectation.
            return Check("watching", future) if future else Check("unscheduled")

        due = previous.due
        if previous.state == "observed":
            return Check("observed", due, future, previous.observed_at)
        payload = dict(source=self.source, plan=plan.number, scheduled_at=_iso(due))
        runs = snapshot.history + ((snapshot.active,) if snapshot.active else ())
        observed = min(
            (
                run.started_at
                for run in runs
                if run.plan_id == key
                and due <= run.started_at <= now
                and run.started_at <= run.updated_at <= snapshot.generated
            ),
            default=None,
        )
        if observed:
            if previous.alerted:
                events.append(dict(type="schedule.observed", observed_at=_iso(observed), **payload))
            return Check("observed", due, future, observed)
        if upcoming is None:
            return Check("unscheduled")

        # The last 20 global entries are not necessarily in chronological order.
        partial = (
            not snapshot.history_complete
            or (
                len(snapshot.history) >= 20
                and all(run.started_at >= due for run in snapshot.history)
            )
            or any(
                run.updated_at < run.started_at
                or run.updated_at > snapshot.generated
                or (run.plan_id == key and run.started_at > now)
                for run in runs
            )
        )
        if gap or partial or previous.state == "uncertain":
            return Check("uncertain", due, future, alerted=previous.alerted)
        if previous.alerted:
            return Check("unobserved", due, future, alerted=True)
        if snapshot.state != "idle":
            return Check("deferred", due, future)
        if now - due < self.grace:
            return Check("grace", due, future)
        events.append(dict(type="schedule.unobserved", **payload))
        return Check("unobserved", due, future, alerted=True)
