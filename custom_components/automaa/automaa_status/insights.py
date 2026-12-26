"""Decisions from one already validated snapshot, independent of HA or chat.

Callers supply an aware clock, check transport and freshness, and decide who
can see the result. No account names, identifiers, storage or I/O are needed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

from . import Reading, Snapshot

RECENT = timedelta(hours=1)
LONG_WAIT = timedelta(hours=2)
IMMINENT = timedelta(minutes=10)


@dataclass(frozen=True)
class SanityInsight:
    state: str
    recent: int
    accounts: int
    peak: Reading | None


@dataclass(frozen=True)
class LoginHint:
    state: str
    active_plan: int | None
    active_account: int | None
    next_plan: int | None
    next_at: datetime | None


def measured_sanity(snapshot: Snapshot, plan_id: str, now: datetime) -> SanityInsight:
    """Use the greatest recent observed ratio, never the earliest projected ETA."""
    plan = snapshot.plans[plan_id]
    rows = [
        r
        for r in plan.readings
        if r.observed_at <= snapshot.generated and timedelta(0) <= now - r.observed_at <= RECENT
    ]
    if not rows:
        return SanityInsight("undetermined", 0, plan.accounts, None)
    best = max(rows, key=lambda r: (Fraction(r.observed, r.maximum), r.observed_at, -r.number))
    if best.observed * 10 < best.maximum * 9:
        state = "normal" if len(rows) == plan.accounts else "partial"
    elif snapshot.active_plan == plan_id:
        state = "active"
    elif snapshot.state != "idle" and snapshot.active_plan not in snapshot.plans:
        # A busy source without a matching plan may already be consuming
        # this account's sanity. Keep the reading but withhold the alert.
        state = "busy_unknown"
    elif plan.next_run is None or plan.next_run < now:
        state = "no_schedule"
    elif plan.next_run - now < LONG_WAIT:
        state = "scheduled"
    else:
        state = "high"
    return SanityInsight(state, len(rows), plan.accounts, best)


def login_hint(snapshot: Snapshot, now: datetime, *, pending: bool = False) -> LoginHint:
    """Report visible AutoMAA activity, never assume anything about another device.

    A monitor may have evidence about a previous schedule that is absent from
    a single poll. It can pass pending=True to prevent an idle indication.
    """
    active = snapshot.plans.get(snapshot.active_plan)
    scheduled = min(
        (p for p in snapshot.plans.values() if p.next_run and p.next_run >= now),
        key=lambda p: (p.next_run, p.number),
        default=None,
    )
    state = snapshot.state
    if state == "idle":
        if scheduled and scheduled.next_run - now <= IMMINENT:
            state = "soon"
        elif pending or any(p.next_run and p.next_run < now for p in snapshot.plans.values()):
            state = "pending"
    return LoginHint(
        state=state,
        active_plan=active.number if active else None,
        active_account=snapshot.active_account if active else None,
        next_plan=scheduled.number if scheduled else None,
        next_at=scheduled.next_run if scheduled else None,
    )
