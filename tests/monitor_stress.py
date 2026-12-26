"""Deterministic calendar regression for HA schedules and quiet reminders, with no I/O."""

import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "automaa"
sys.path.insert(0, str(COMPONENT))
from advice import ALL, Advice  # noqa: E402
from automaa_status import Plan, Reading, Run, Snapshot  # noqa: E402
from monitor import Monitor  # noqa: E402

NAMES = ("late", "early", "cancelled", "moved", "review", "energy")
IDS = {name: str(UUID(int=n)) for n, name in enumerate(NAMES, 1)}


def sample(day, minute, due, following):
    clock = due + timedelta(minutes=minute)
    plans = {}
    numbers = {}
    runs = []
    for position, name in enumerate(NAMES):
        # Exercise simultaneous changes to plan order and presentation numbers.
        n = 1 + (position + day + minute) % len(NAMES)
        numbers[name] = n
        start = due if minute < 0 else following
        if name == "cancelled" and minute >= -1:
            start = None
        if name == "moved" and minute >= -1:
            start = due + timedelta(hours=3)
        if name == "review":
            start = None
        rows = ()
        if name == "energy":
            start = due + timedelta(hours=4)
            high = minute >= 4 and (day % 3 != 0 or minute < 10)
            rows = (Reading(1, 122 if high else 73, 135, clock, None, None),)
        review = name == "review" and minute >= 3 and (day % 2 == 1 or minute < 9)
        ended = (name == "early" and minute >= 4) or (name == "late" and minute >= 18)
        if ended:
            when = due + timedelta(minutes=3 if name == "early" else 17)
            runs.append(
                Run(
                    str(UUID(int=1000 + day * 10 + position)),
                    IDS[name],
                    when,
                    when + timedelta(seconds=20),
                    "completed",
                    0,
                    0,
                )
            )
        plans[IDS[name]] = Plan(
            n,
            1,
            len(rows),
            rows[0] if rows else None,
            start,
            review,
            "completed" if ended else None,
            0 if ended else None,
            0 if ended else None,
            False,
            rows,
        )
    state = "busy" if minute == 15 and day % 5 == 0 else "idle"
    if (day + minute) % 2:
        plans = dict(reversed(list(plans.items())))
    return Snapshot(clock, state, None, None, None, plans, history=tuple(runs)), numbers


def run(region):
    local = datetime(2028, 1, 1, 8, tzinfo=ZoneInfo(region))
    monitor = Monitor("remote")
    advice = Advice("remote", ALL)
    counts = Counter()
    intervals = Counter()
    for day in range(366):
        due = (local + timedelta(days=day)).astimezone(timezone.utc)
        following = (local + timedelta(days=day + 1)).astimezone(timezone.utc)
        intervals[int((following - due).total_seconds() // 3600)] += 1
        outage = day % 7 == 0
        for minute in range(-2, 20):
            doc, numbers = sample(day, minute, due, following)
            bad = outage and 11 <= minute <= 13
            events = monitor.observe(
                None if bad else doc,
                doc.generated,
                error="cannot_connect" if bad else None,
                host=False,
            )
            if bad:
                advice.pause(maintenance=False)
            else:
                events += advice.observe(doc, doc.generated, monitor.plans, quiet=1 <= minute < 13)
            expected = []
            if outage and minute in (13, 14):
                expected.append(
                    dict(
                        type="source.unavailable" if minute == 13 else "source.recovered",
                        source="remote",
                        reason="host_unreachable",
                    )
                )
            if minute == (14 if outage else 13):
                items = []
                if day % 2:
                    items.append(dict(plan=numbers["review"], reasons=["review"]))
                if day % 3:
                    items.append(dict(plan=numbers["energy"], reasons=["sanity_high"]))
                if items:
                    expected.append(
                        dict(
                            type="attention.digest",
                            source="remote",
                            total=len(items),
                            items=sorted(items, key=lambda i: i["plan"]),
                        )
                    )
            if not outage:
                info = dict(source="remote", plan=numbers["late"], scheduled_at=due.isoformat())
                if minute == (16 if day % 5 == 0 else 15):
                    expected.append(dict(type="schedule.unobserved", **info))
                if minute == 18:
                    expected.append(
                        dict(
                            type="schedule.observed",
                            **info,
                            observed_at=(due + timedelta(minutes=17)).isoformat(),
                        )
                    )
            assert events == expected, (region, day, minute, events, expected)
            counts.update(e["type"] for e in events)
            counts["samples"] += 1
            if minute in (0, 6, 12, 15, 17):
                state = json.loads(json.dumps((monitor.checkpoint(), advice.checkpoint())))
                monitor = Monitor("remote")
                advice = Advice("remote", ALL)
                monitor.restore(state[0])
                advice.restore(state[1])
                counts["restarts"] += 1
    assert counts["schedule.unobserved"] == counts["schedule.observed"] == 313
    assert counts["source.unavailable"] == counts["source.recovered"] == 53
    assert counts["attention.digest"] == 305
    if region != "Asia/Shanghai":
        assert intervals[23] == intervals[25] == 1
    print(region, dict(intervals), dict(counts))
    return counts


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    total = Counter()
    for locale in ("Asia/Shanghai", "Australia/Sydney", "America/Los_Angeles"):
        total.update(run(locale))
    print("Verified three leap-year replays", dict(total))
