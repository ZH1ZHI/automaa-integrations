"""Public interface shared by Home Assistant and standalone consumers."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID


class InvalidStatus(ValueError):
    """Unsupported or malformed status data."""


@dataclass(frozen=True)
class Reading:
    number: int
    observed: int
    maximum: int
    observed_at: datetime
    estimated: int | None
    full_at: datetime | None


@dataclass(frozen=True)
class Plan:
    number: int
    accounts: int
    covered: int
    reading: Reading | None
    next_run: datetime | None
    needs_review: bool
    outcome: str | None
    failed: int | None
    unconfirmed: int | None
    pending: bool | None
    # Keep the HA summary above and the complete numeric detail for private queries.
    readings: tuple[Reading, ...] = ()
    needs_attention: bool = False

    @property
    def completed_notice(self) -> bool:
        return self.outcome == "completed" and self.needs_attention


@dataclass(frozen=True)
class Run:
    """Minimal local correlation data. Never forward a Run as a notification."""

    id: str
    plan_id: str
    started_at: datetime
    updated_at: datetime
    outcome: str
    failed: int | None
    unconfirmed: int | None
    needs_attention: bool = False
    has_report: bool = False

    @property
    def completed_notice(self) -> bool:
        return self.outcome == "completed" and self.needs_attention


@dataclass(frozen=True)
class ScheduleEvidence:
    """A same-plan start is evidence of activity, never of what triggered it."""

    started_at: datetime | None
    incomplete: bool


@dataclass(frozen=True)
class Snapshot:
    generated: datetime
    state: str
    active_plan: str | None
    progress: float | None
    stale: bool | None
    plans: dict[str, Plan]
    active: Run | None = None
    history: tuple[Run, ...] = ()
    history_complete: bool = True
    active_account: int | None = None

    @property
    def next_run(self) -> datetime | None:
        return min((p.next_run for p in self.plans.values() if p.next_run), default=None)

    def schedule_evidence(self, plan_id: str, due: datetime, now: datetime) -> ScheduleEvidence:
        """Match v1 records inside a slot already tracked by HA or Watch."""
        through = min(now, self.generated)
        runs = self.history + ((self.active,) if self.active else ())
        identities = {}
        ambiguous = set()
        for run in runs:
            identity = (run.plan_id, run.started_at)
            if (
                identities.setdefault(run.id, identity) != identity
                or not run.started_at <= run.updated_at <= self.generated
                or (run.plan_id == plan_id and run.started_at > through)
            ):
                ambiguous.add(run.id)
        # v1 shares its last 20 entries across all plans. Another start on the
        # boundary second may already have fallen out of view.
        incomplete = (
            bool(ambiguous)
            or not self.history_complete
            or (len(self.history) >= 20 and all(run.started_at >= due for run in self.history))
        )
        first = min(
            (
                run.started_at
                for run in runs
                if run.plan_id == plan_id
                and run.id not in ambiguous
                and due <= run.started_at <= through
            ),
            default=None,
        )
        return ScheduleEvidence(first, incomplete)


def _require(valid: bool) -> None:
    if not valid:
        raise InvalidStatus("Invalid AutoMAA v1 status")


def _number(value: object, minimum: int = 0) -> int:
    _require(type(value) is int and value >= minimum)
    return value


def _flag(value: object) -> bool:
    _require(type(value) is bool)
    return value


def _utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(
        value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value
    )
    _require(stamp.utcoffset() == timedelta(0))
    return stamp


def _run(entry: dict, plan_id: str) -> Run | None:
    # Older exports can still provide a summary without a usable run identity.
    if not all(key in entry for key in ("id", "startedAt", "updatedAt")):
        return None
    return Run(
        str(UUID(entry["id"])),
        plan_id,
        _utc(entry["startedAt"]),
        _utc(entry["updatedAt"]),
        entry["outcome"],
        _number(entry["failedSteps"]) if "failedSteps" in entry else None,
        _number(entry["unconfirmedSteps"]) if "unconfirmedSteps" in entry else None,
        entry.get("needsAttention") is True,
        entry.get("hasReport") is True,
    )


def _reading(data: dict) -> Reading:
    return Reading(
        _number(data["accountNumber"], 1),
        _number(data["current"]),
        _number(data["maximum"], 1),
        _utc(data["observedAt"]),
        _number(data["estimatedCurrent"]) if "estimatedCurrent" in data else None,
        _utc(data["fullAt"]) if "fullAt" in data else None,
    )


def _plan(raw: dict, latest: dict, prior: Plan | None) -> Plan:
    count = _number(raw["accountCount"])
    _require(isinstance(raw["sanity"], list))
    rows = [_reading(r) for r in raw["sanity"]]
    _require(len({r.number for r in rows}) == len(rows) and all(r.number <= count for r in rows))
    # Both platforms show a single account consistently. Legacy readings can lack ETAs.
    dated = [r for r in rows if r.full_at is not None]
    first = (
        min(dated, key=lambda r: (r.full_at, r.number))
        if dated
        else max(rows, key=lambda r: r.observed_at, default=None)
    )
    failed = _number(latest["failedSteps"]) if "failedSteps" in latest else None
    uncertain = _number(latest["unconfirmedSteps"]) if "unconfirmedSteps" in latest else None
    # No summary or an evicted history item cannot clear an existing reminder.
    pending = (True if prior and prior.pending else None) if uncertain is None else uncertain > 0
    return Plan(
        number=_number(raw["number"], 1),
        accounts=count,
        covered=len(rows),
        reading=first,
        next_run=_utc(raw["nextRunAt"]) if "nextRunAt" in raw else None,
        needs_review=_flag(raw["needsReview"]),
        outcome=latest.get("outcome"),
        failed=failed,
        unconfirmed=uncertain,
        pending=pending,
        readings=tuple(sorted(rows, key=lambda r: r.number)),
        needs_attention=latest.get("needsAttention") is True,
    )


def _parse(data: dict, previous: Snapshot | None) -> Snapshot:
    _require(_number(data["schemaVersion"]) == 1)
    stamp = _utc(data["generatedAt"])
    busy = _flag(data["busy"])
    state = "busy" if busy else "idle"
    active_plan = progress = stale = None
    active_run = None
    active = data.get("active")
    if active is not None:
        _require(busy and active["outcome"] == "running")
        state = "stopping" if _flag(active["stopping"]) else "running"
        active_plan = str(UUID(active["planID"]))
        active_run = _run(active, active_plan)
        value = active["progress"]
        _require(type(value) in (int, float) and 0 <= value <= 1)
        progress = round(100 * value, 1)
        stale = _flag(active["stale"])
    _require(isinstance(data["history"], list) and isinstance(data["plans"], list))
    recent = {}
    history = []
    for entry in data["history"]:
        _require(entry["outcome"] in {"completed", "partial", "failed", "stopped", "interrupted"})
        plan_id = str(UUID(entry["planID"]))
        recent.setdefault(plan_id, entry)
        if run := _run(entry, plan_id):
            history.append(run)
    plans = {}
    for raw in data["plans"]:
        key = str(UUID(raw["id"]))
        _require(key not in plans)
        prior = previous.plans.get(key) if previous else None
        plans[key] = _plan(raw, recent.get(key, {}), prior)
    active_account = None
    if active is not None and (plan := plans.get(active_plan)):
        # Optional position hints must agree with the current plan. A missing or
        # contradictory hint never invalidates an otherwise usable snapshot.
        number = active.get("accountNumber")
        count = active.get("accountCount", plan.accounts)
        plan_number = active.get("planNumber", plan.number)
        if (
            type(number) is int
            and 1 <= number <= plan.accounts
            and type(count) is int
            and count == plan.accounts
            and type(plan_number) is int
            and plan_number == plan.number
        ):
            active_account = number
    return Snapshot(
        stamp,
        state,
        active_plan,
        progress,
        stale,
        plans,
        active_run,
        tuple(history),
        history_complete=len(history) == len(data["history"]),
        active_account=active_account,
    )


def project(payload: dict[str, Any], previous: Snapshot | None = None) -> Snapshot:
    """Accept Runner JSON or the paired HTTP envelope. Retain only public metrics."""
    try:
        status = payload if "schemaVersion" in payload else payload["status"]
        return _parse(status, previous)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise InvalidStatus("Missing, incompatible or invalid AutoMAA status") from None


def read_snapshot(path: Path, previous: Snapshot | None = None) -> Snapshot:
    """Read one local export. Never launch a subprocess or perform a network request."""
    try:
        with path.open("rb") as stream:
            data = stream.read(2_000_001)
        _require(len(data) <= 2_000_000)
        return project(json.loads(data), previous)
    except (ValueError, RecursionError, OSError):
        raise InvalidStatus("Unable to read AutoMAA snapshot") from None
