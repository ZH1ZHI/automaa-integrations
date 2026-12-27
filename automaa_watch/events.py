"""Convert v1 observations into changes. This module performs no I/O."""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from automaa_status import Plan, Run, Snapshot
from automaa_status.ecosystem import SOURCES, Observation


@dataclass(frozen=True)
class Event:
    kind: str
    data: dict[str, int | bool | str | None]


@dataclass(frozen=True)
class Policy:
    failure_threshold: int = 3
    max_age_seconds: int = 300
    schedule_grace: int | None = None  # seconds, optional
    sanity_lead: int | None = None
    include_started_at: bool = False  # leave strict v1 webhook consumers unchanged

    def __post_init__(self):
        if self.max_age_seconds < 1 or self.failure_threshold < 1:
            raise ValueError("Expected positive polling thresholds")
        for seconds in (self.schedule_grace, self.sanity_lead):
            if seconds is not None and seconds < 1:
                raise ValueError("Expected positive optional thresholds")


DEFAULT_POLICY = Policy()


@dataclass
class PlanState:
    last_result: str | None = None
    unconfirmed: bool = False
    review: bool = False
    due: float | None = None
    overdue: bool = False
    near_full: bool = False
    following: float | None = field(default=None, init=False)

    def arm(self, due: float | None) -> None:
        """Replace the tracked occurrence without changing unrelated alerts."""
        self.due = due
        self.following = None
        self.overdue = False


@dataclass
class State:
    last_generated: float | None = None
    failures: int = 0
    incident: str | None = None
    seen: list[str] = field(default_factory=list)
    stale_id: str | None = None
    stale_count: int = 0
    plans: dict[str, PlanState] = field(default_factory=dict)
    task_problem: bool = False
    last_notice: float | None = None
    monitoring_since: float | None = None


def _problem(run: Run) -> str | None:
    if run.outcome == "failed" or run.failed:
        return "run.failed"
    if run.outcome == "interrupted":
        return "run.interrupted"
    if run.outcome == "partial" and not run.unconfirmed:
        return "run.partial"
    return None


def _review_steps(snapshot: Snapshot, key: str, memory: PlanState, seen: set[str]) -> int | None:
    """v1 timestamps have second precision. Ties may reorder between Runner invocations."""
    runs = [run for run in snapshot.history if run.plan_id == key]
    if not runs or not snapshot.history_complete:
        return snapshot.plans[key].unconfirmed
    latest = max((run.started_at, run.updated_at) for run in runs)
    tied = [run for run in runs if (run.started_at, run.updated_at) == latest]
    fresh = [run for run in tied if run.id not in seen]
    previous = [run for run in tied if run.id == memory.last_result]
    # A single new ID at the same time is stronger evidence than the array order.
    # If the first observation is ambiguous, prefer a pending count over an all-clear.
    choices = fresh or previous or tied

    def priority(run: Run) -> tuple[int, str]:
        count = run.unconfirmed
        return (count + 1 if count else int(count is None), run.id)

    selected = max(choices, key=priority)
    memory.last_result = selected.id
    return selected.unconfirmed


class Monitor:
    """One instance per status source. Identity is never based on display order."""

    def __init__(self, policy: Policy = DEFAULT_POLICY, state: State | None = None):
        self.policy = policy
        self.state = state or State()

    def integration(self, kind: str, obs: Observation | None, now: datetime) -> list[Event]:
        """No plan data, commands or inferred game outcomes. First reading is a baseline."""
        if kind not in SOURCES or (obs is not None and obs.kind != kind):
            raise ValueError("inconsistent source")
        state = self.state
        data = {"source": kind}
        previous = (
            datetime.fromtimestamp(state.last_generated, timezone.utc)
            if state.last_generated is not None
            else None
        )
        if obs is None or obs.problem(now, self.policy.max_age_seconds, previous):
            if state.monitoring_since is None:
                state.monitoring_since = now.timestamp()
            if self._failure("invalid" if obs is None else "stale"):
                return [Event("integration.unavailable", data)]
            return []
        events = []
        if state.incident:
            events.append(Event("integration.restored", data))
        state.incident = None
        state.failures = 0
        if obs.outcome in ("failed", "interrupted"):
            new_after_start = (
                state.monitoring_since is not None
                and obs.generated.timestamp() > state.monitoring_since
            )
            if (previous or new_after_start) and not state.task_problem:
                events.append(Event("integration.failed", data))
            state.task_problem = True
        elif obs.outcome == "completed":
            if state.task_problem:
                events.append(Event("integration.recovered", data))
            state.task_problem = False
        if obs.notice_at:
            stamp = obs.notice_at.timestamp()
            if (
                (
                    (previous is not None and obs.notice_at >= previous)
                    or (
                        previous is None
                        and state.monitoring_since is not None
                        and stamp > state.monitoring_since
                    )
                )
                and (state.last_notice is None or stamp > state.last_notice)
                and (now - obs.notice_at).total_seconds() <= self.policy.max_age_seconds
            ):
                events.append(Event("integration.notice", data))
            state.last_notice = max(stamp, state.last_notice or stamp)
        state.last_generated = obs.generated.timestamp()
        return events

    def observe(
        self, snapshot: Snapshot | None, now: datetime, *, error: str = "unavailable"
    ) -> list[Event]:
        if snapshot is None:
            return self._failure(error)
        state = self.state
        stamp = snapshot.generated.timestamp()
        age = (now - snapshot.generated).total_seconds()
        if not -60 <= age <= self.policy.max_age_seconds or (
            state.last_generated is not None and stamp < state.last_generated
        ):
            return self._failure("stale")

        events = []
        gap = bool(state.failures) or (
            state.last_generated is not None
            and stamp - state.last_generated > self.policy.max_age_seconds
        )
        if state.incident:
            events.append(Event("source.recovered", {"reason": state.incident}))
        state.incident = None
        state.failures = 0
        seen = set(state.seen)
        results = self._results(snapshot)
        events.extend(results)
        notices = {e.data["plan"] for e in results if e.kind == "plan.review_required"}
        if (gap or snapshot.active is None) and state.stale_count == 1:
            state.stale_count = 0
            state.stale_id = None
        events.extend(self._progress(snapshot))
        current = {}
        for key, plan in snapshot.plans.items():
            memory = state.plans.get(key, PlanState())
            steps = _review_steps(snapshot, key, memory, seen)
            if steps is not None:
                memory.unconfirmed = steps > 0
            review = memory.unconfirmed or plan.needs_review
            if review != memory.review and (review or plan.number not in notices):
                kind = "plan.review_required" if review else "plan.review_cleared"
                events.append(
                    Event(
                        kind,
                        {
                            "plan": plan.number,
                            "needs_review": plan.needs_review,
                            "unconfirmed_steps": steps,
                        },
                    )
                )
            memory.review = review
            if self.policy.schedule_grace is not None:
                events.extend(self._schedule(snapshot, key, memory, gap, now))
            else:
                memory.arm(None)
            if self.policy.sanity_lead is None:
                memory.near_full = False
            elif snapshot.active_plan != key:
                events.extend(self._sanity(snapshot.generated, plan, memory))
            current[key] = memory
        state.plans = current
        state.last_generated = stamp
        return events

    def _failure(self, reason: str) -> list[Event]:
        state = self.state
        state.failures = min(self.policy.failure_threshold, state.failures + 1)
        if reason == "auth" and state.incident != "auth":
            state.incident = "auth"
            return [Event("source.auth_required", {})]
        if state.incident or state.failures < self.policy.failure_threshold:
            return []
        state.incident = reason if reason in ("stale", "invalid") else "unavailable"
        return [Event("source.unavailable", {"reason": state.incident, "failures": state.failures})]

    def _results(self, snapshot: Snapshot) -> list[Event]:
        # v1 publishes the most recent 20 runs, newest first. Establish a baseline
        # before announcing any completions. Never replay old results on start.
        events = []
        state = self.state
        for run in reversed(snapshot.history):
            if run.id in state.seen:
                continue
            state.seen.append(run.id)
            if state.last_generated is None or run.plan_id not in snapshot.plans:
                continue
            if run.updated_at.timestamp() < state.last_generated:
                continue
            plan = snapshot.plans[run.plan_id]
            if kind := _problem(run):
                events.append(Event(kind, {"plan": plan.number, "failed_steps": run.failed}))
            elif (
                run.completed_notice
                and not run.unconfirmed
                and not plan.needs_review
                and run.started_at <= run.updated_at <= snapshot.generated
            ):
                # One-shot result, not a persistent change to the plan's needsReview.
                # Preserve the v1 event shape for existing receivers.
                events.append(
                    Event(
                        "plan.review_required",
                        {
                            "plan": plan.number,
                            "needs_review": False,
                            "unconfirmed_steps": run.unconfirmed,
                        },
                    )
                )
        state.seen = state.seen[-40:]
        return events

    def _progress(self, snapshot: Snapshot) -> list[Event]:
        state = self.state
        run = snapshot.active
        if run is None and snapshot.state != "idle":
            return []  # An occupied lock without details is not a recovery.
        if run is None or run.id != state.stale_id:
            state.stale_count = 0
            state.stale_id = None
        if run is None or run.plan_id not in snapshot.plans:
            return []
        number = snapshot.plans[run.plan_id].number
        if snapshot.stale:
            if state.last_generated == snapshot.generated.timestamp():
                return []
            state.stale_id = run.id
            state.stale_count += 1
            if state.stale_count == 2:
                return [Event("run.stale", {"plan": number})]
        else:
            alerted = state.stale_count >= 2
            state.stale_count = 0
            state.stale_id = None
            if alerted:
                return [Event("run.progress_resumed", {"plan": number})]
        return []

    def _schedule(
        self, snapshot: Snapshot, key: str, memory: PlanState, gap: bool, clock: datetime
    ) -> list[Event]:
        """Watch one occurrence until the next known slot. v1 has no trigger IDs."""
        source_time = snapshot.generated
        now = min(source_time, clock)
        plan = snapshot.plans[key]
        # The source has already advanced nextRunAt even when this poll
        # reaches us a few seconds before the local due time.
        future = (
            plan.next_run.timestamp() if plan.next_run and plan.next_run > source_time else None
        )
        if memory.following is not None and memory.following <= source_time.timestamp():
            # A new slot owns any start from its due time onward, even if the
            # previous slot was never observed or the source was busy.
            memory.arm(memory.following)
        if memory.due is None or source_time.timestamp() < memory.due:
            memory.arm(future)
            return []

        due = datetime.fromtimestamp(memory.due, timezone.utc)
        if now < due and plan.next_run is not None and not gap:
            memory.following = future
            return []
        data = {"plan": plan.number, "scheduled_at": due.isoformat()}
        evidence = snapshot.schedule_evidence(key, due, now)
        if evidence.started_at:
            alerted = memory.overdue
            memory.arm(future)
            if self.policy.include_started_at:
                data["started_at"] = evidence.started_at.isoformat()
            return [Event("schedule.observed", data)] if alerted else []

        if plan.next_run is None or ((gap or evidence.incomplete) and not memory.overdue):
            # Insufficient evidence cannot create an alert. A confirmed late
            # start may still resolve a previously announced incident.
            memory.arm(future)
            return []
        memory.following = future
        if (
            not memory.overdue
            and snapshot.state == "idle"
            and (now - due).total_seconds() >= self.policy.schedule_grace
        ):
            memory.overdue = True
            return [Event("schedule.unobserved", data)]
        return []

    def _sanity(self, now: datetime, plan: Plan, memory: PlanState) -> list[Event]:
        reading = plan.reading
        if (
            not reading
            or not reading.full_at
            or not 0 <= (now - reading.observed_at).total_seconds() < 86400
        ):
            return []
        risk = (reading.full_at - now).total_seconds() <= self.policy.sanity_lead and (
            plan.next_run is None or reading.full_at < plan.next_run
        )
        notify = risk and not memory.near_full
        memory.near_full = risk
        if not notify:
            return []
        return [
            Event(
                "sanity.near_full",
                {
                    "plan": plan.number,
                    "full_at": reading.full_at.isoformat(),
                    "covered": plan.covered,
                    "total": plan.accounts,
                },
            )
        ]
