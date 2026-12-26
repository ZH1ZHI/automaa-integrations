"""Opt-in read-only HA advice. No wall clock, transport, or side effects."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from .automaa_status import Plan, Run, Snapshot
    from .monitor import Check

REASONS = ("unconfirmed", "review", "failed", "interrupted", "partial", "stale")
ADVICE_STATES = {
    "attention": ("clear", "undetermined", *REASONS),
    "sanity_notice": (
        "normal",
        "high",
        "scheduled",
        "no_schedule",
        "active",
        "partial",
        "undetermined",
    ),
    "login_hint": ("idle", "soon", "busy", "running", "stopping", "pending"),
}
ALL = tuple(ADVICE_STATES)
RECENT = timedelta(hours=1)
LONG_WAIT = timedelta(hours=2)
IMMINENT = timedelta(minutes=10)
HISTORY = 20
MAX_DIGEST_ITEMS = 8


@dataclass(frozen=True)
class View:
    state: str
    attributes: dict = field(default_factory=dict)


@dataclass
class Memory:
    """Keep only deduplication evidence. Never store readings, messages or account names."""

    reasons: tuple[str, ...] = ()
    queued: tuple[str, ...] = ()
    high: bool = False
    high_queued: bool = False
    latest: str | None = None
    tied: tuple[str, ...] = ()
    reported: tuple[str, ...] = ()
    stale_id: str | None = None
    stale_at: str | None = None

    def dump(self):
        return dict(
            reasons=list(self.reasons),
            queued=list(self.queued),
            high=self.high,
            high_queued=self.high_queued,
            latest=self.latest,
            tied=list(self.tied),
            reported=list(self.reported),
            stale_id=self.stale_id,
            stale_at=self.stale_at,
        )

    @classmethod
    def load(cls, row):
        def ids(values):
            if not isinstance(values, list) or len(values) > HISTORY:
                raise ValueError("Invalid run history")
            return tuple(str(UUID(value)) for value in values)

        if (
            any(type(row[name]) is not bool for name in ("high", "high_queued"))
            or not isinstance(row["reasons"], list)
            or len(row["reasons"]) > len(REASONS)
            or any(r not in REASONS for r in row["reasons"])
            or not isinstance(row["queued"], list)
            or len(row["queued"]) > len(REASONS)
            or any(r not in row["reasons"] for r in row["queued"])
            or (row["high_queued"] and not row["high"])
        ):
            raise ValueError("Invalid reminder state")
        stamp = row["stale_at"]
        if stamp is not None and datetime.fromisoformat(stamp).tzinfo != timezone.utc:
            raise ValueError("Expected UTC")
        return cls(
            tuple(row["reasons"]),
            tuple(row["queued"]),
            row["high"],
            row["high_queued"],
            str(UUID(row["latest"])) if row["latest"] else None,
            ids(row["tied"]),
            ids(row["reported"]),
            str(UUID(row["stale_id"])) if row["stale_id"] else None,
            stamp,
        )


def _latest(snapshot: Snapshot, key: str, memory: Memory) -> Run | None:
    # As in Watch, same-second ties can reorder. A newly seen ID takes priority.
    runs = [
        r
        for r in snapshot.history
        if r.plan_id == key and r.started_at <= r.updated_at <= snapshot.generated
    ]
    if not snapshot.history_complete or not runs:
        return None
    end = max((r.started_at, r.updated_at) for r in runs)
    tied = [r for r in runs if (r.started_at, r.updated_at) == end]
    choices = (
        [r for r in tied if r.id not in memory.tied]
        or [r for r in tied if r.id == memory.latest]
        or tied
    )
    latest = max(
        choices,
        key=lambda r: (
            bool(r.unconfirmed),
            r.unconfirmed is None,
            bool(r.failed),
            r.outcome != "completed",
            r.id,
        ),
    )
    memory.tied = tuple(sorted(r.id for r in tied)[:HISTORY])
    memory.latest = latest.id
    return latest


def _attention(snapshot: Snapshot, key: str, memory: Memory) -> tuple[str, bool]:
    plan = snapshot.plans[key]
    last = _latest(snapshot, key, memory)
    result = last or plan
    # A positive legacy summary may have no run object. A contradictory run
    # timestamp, however, is not a valid reason to notify or clear an incident.
    valid = last is not None or not any(
        row.plan_id == key and not row.started_at <= row.updated_at <= snapshot.generated
        for row in snapshot.history
    )
    unresolved = result.unconfirmed if valid else None
    outcome = result.outcome if valid else None
    reasons = []
    if unresolved or (unresolved is None and "unconfirmed" in memory.reasons):
        reasons.append("unconfirmed")
    if plan.needs_review:
        reasons.append("review")
    if (valid and result.failed) or outcome == "failed":
        reasons.append("failed")
    elif outcome == "interrupted":
        reasons.append("interrupted")
    elif outcome == "partial" and not unresolved:
        reasons.append("partial")
    run_ids = []
    if last and any(r != "review" for r in reasons):
        run_ids.append(last.id)
    active = snapshot.active
    if (
        active
        and active.plan_id == key
        and snapshot.stale
        and active.started_at <= active.updated_at <= snapshot.generated
    ):
        if memory.stale_id == active.id and memory.stale_at:
            elapsed = snapshot.generated - datetime.fromisoformat(memory.stale_at)
            if timedelta(0) < elapsed <= timedelta(minutes=5) or (
                not elapsed and "stale" in memory.reasons
            ):
                reasons.append("stale")
                run_ids.append(active.id)
        memory.stale_id = active.id
        memory.stale_at = snapshot.generated.isoformat()
    else:
        memory.stale_id = memory.stale_at = None

    new_review = "review" in reasons and "review" not in memory.reasons
    changed = any(r != "review" and r not in memory.reasons for r in reasons)
    new_failure = bool({"failed", "interrupted", "partial"} & set(reasons)) and bool(
        last and last.id not in memory.reported
    )
    notify = new_review or (
        (changed or new_failure) and (not run_ids or any(i not in memory.reported for i in run_ids))
    )
    memory.reported = tuple(dict.fromkeys((*run_ids, *memory.reported)))[:HISTORY]
    memory.reasons = tuple(reasons)
    if reasons:
        return reasons[0], notify
    return ("clear" if outcome is not None else "undetermined"), False


def _sanity(plan: Plan, now: datetime, generated: datetime, active: bool) -> View:
    rows = [
        r
        for r in plan.readings
        if r.observed_at <= generated and timedelta(0) <= now - r.observed_at <= RECENT
    ]
    attrs = {"recent": len(rows), "accounts": plan.accounts}
    if not rows:
        return View("undetermined", attrs)
    best = max(rows, key=lambda r: (Fraction(r.observed, r.maximum), r.observed_at, -r.number))
    attrs.update(
        account_number=best.number,
        observed=best.observed,
        maximum=best.maximum,
        observed_at=best.observed_at.isoformat(),
    )
    if best.observed * 10 < best.maximum * 9:
        return View("normal" if len(rows) == plan.accounts else "partial", attrs)
    if active:
        return View("active", attrs)
    if plan.next_run is None or plan.next_run < now:
        return View("no_schedule", attrs)
    if plan.next_run - now < LONG_WAIT:
        return View("scheduled", attrs)
    return View("high", attrs)


def _login(snapshot: Snapshot, now: datetime, checks: dict[str, Check]) -> View:
    active = snapshot.plans.get(snapshot.active_plan)
    next_run = min(
        (p for p in snapshot.plans.values() if p.next_run and p.next_run >= now),
        key=lambda p: (p.next_run, p.number),
        default=None,
    )
    attrs = dict(
        active_plan=active.number if active else None,
        active_account=snapshot.active_account,
        next_plan=next_run.number if next_run else None,
        next_at=next_run.next_run.isoformat() if next_run else None,
    )
    if snapshot.state != "idle":
        return View(snapshot.state, attrs)
    if next_run and next_run.next_run - now <= IMMINENT:
        return View("soon", attrs)
    if any(p.next_run and p.next_run < now for p in snapshot.plans.values()):
        # The target time has passed but the source has not rolled it forward yet.
        return View("pending", attrs)
    if any(
        check.state in {"grace", "deferred", "unobserved", "uncertain"} for check in checks.values()
    ):
        return View("pending", attrs)
    return View("idle", attrs)


class Advice:
    def __init__(self, source: str, enabled):
        self.source = source
        self.enabled = tuple(name for name in ALL if name in enabled)
        self.memory: dict[str, Memory] = {}
        self.views: dict[tuple[str, str | None], View] = {}

    def get(self, key: str, plan: str | None) -> View | None:
        return self.views.get((key, plan))

    def checkpoint(self):
        return dict(
            source=self.source,
            topics=[i for i in self.enabled if i != "login_hint"],
            plans={k: v.dump() for k, v in self.memory.items()},
        )

    def restore(self, data):
        try:
            if (
                not isinstance(data, dict)
                or data.get("source") != self.source
                or data.get("topics") != [i for i in self.enabled if i != "login_hint"]
            ):
                return
            self.memory = {str(UUID(k)): Memory.load(v) for k, v in data["plans"].items()}
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            self.memory = {}

    def pause(self, *, maintenance: bool):
        self.views.clear()
        if maintenance:
            self.memory.clear()
        for memory in self.memory.values():
            memory.stale_id = memory.stale_at = None

    def observe(
        self,
        snapshot: Snapshot,
        now: datetime,
        checks: dict[str, Check],
        *,
        quiet: bool | None = False,
    ) -> list[dict]:
        self.views.clear()
        if "login_hint" in self.enabled:
            self.views["login_hint", None] = _login(snapshot, now, checks)
        if not {"attention", "sanity_notice"}.intersection(self.enabled):
            return []
        events = []
        digest = []
        retained = {}
        for key, plan in snapshot.plans.items():
            first = key not in self.memory
            memory = self.memory.get(key) or Memory()
            retained[key] = memory
            pending = []
            mode = "undetermined" if quiet is None else "on" if quiet else "off"
            if "attention" in self.enabled:
                previous = memory.reasons
                prior_stale = memory.stale_id
                state, changed = _attention(snapshot, key, memory)
                notify = changed and not first
                # Keep only the reasons raised while muted. An older, unrelated
                # review flag must not cause a second notification on class exit.
                waiting = set(memory.queued).intersection(memory.reasons)
                if "stale" in memory.queued and prior_stale and memory.latest == prior_stale:
                    waiting.update(r for r in memory.reasons if r != "review")
                if notify and (quiet is not False or waiting):
                    waiting.update(
                        r
                        for r in memory.reasons
                        if r not in previous or r in {"failed", "partial", "interrupted"}
                    )
                memory.queued = tuple(r for r in memory.reasons if r in waiting)
                if memory.queued and quiet is False:
                    pending.extend(memory.queued)
                    memory.queued = ()
                elif notify and quiet is False:
                    events.append(
                        dict(
                            type="attention.required",
                            source=self.source,
                            plan=plan.number,
                            reasons=list(memory.reasons),
                        )
                    )
                self.views["attention", key] = View(
                    state,
                    dict(reasons=list(memory.reasons), quiet=mode, queued=bool(memory.queued)),
                )
            if "sanity_notice" in self.enabled:
                reading = _sanity(plan, now, snapshot.generated, snapshot.active_plan == key)
                high = reading.state == "high"
                notify = not first and high and not memory.high
                if reading.state != "undetermined":
                    memory.high = high
                if not high:
                    memory.high_queued = False
                elif quiet is not False:
                    memory.high_queued |= notify
                elif memory.high_queued:
                    pending.append("sanity_high")
                    memory.high_queued = False
                elif notify:
                    events.append(
                        dict(
                            type="sanity.high",
                            source=self.source,
                            plan=plan.number,
                            recent=reading.attributes["recent"],
                            accounts=plan.accounts,
                        )
                    )
                self.views["sanity_notice", key] = View(
                    reading.state, dict(**reading.attributes, quiet=mode, queued=memory.high_queued)
                )
            if pending:
                digest.append(dict(plan=plan.number, reasons=pending))
        self.memory = retained
        if digest:
            digest.sort(key=lambda row: row["plan"])
            events.append(
                dict(
                    type="attention.digest",
                    source=self.source,
                    total=len(digest),
                    items=digest[:MAX_DIGEST_ITEMS],
                )
            )
        return events
