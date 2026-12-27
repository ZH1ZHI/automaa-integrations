"""Exercise coordinator timing against the HA ZIP. No internet, real sessions or games.

Default: advance a synthetic clock for four 30-sample cycles. Use --wall to wait
for the same production 60-second polling loop, without patching the system clock.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import statistics
import sys
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lab"))
from monitor_preview import (  # noqa: E402
    HOST,
    MAINTENANCE,
    QUIET,
    Simulation,
    configure,
    generate,
    offline,
    pair_simulated,
)

FAILURES = ("service_error", "host_unreachable", "source_error", "stale")
PERIOD = 30


class Sequence(Simulation):
    enabled = False
    index = -1
    latest_input = None
    clock = None

    def now(self):
        if self.clock is None:
            return datetime.now(timezone.utc)
        return self.clock.return_value

    def at(self, seconds):
        return (self.epoch + timedelta(seconds=seconds)).isoformat()

    async def exchange(self, hass, method, url, headers, body):
        from custom_components.automaa.automaa_status.remote import RemoteError, Response

        if not self.enabled:
            return await super().exchange(hass, method, url, headers, body)
        assert method == "GET" and url.endswith("/api/v1/status")
        self.index += 1
        self.latest_input = None
        cycle, n = divmod(self.index, PERIOD)
        if self.clock is not None:
            self.clock.return_value += timedelta(minutes=1)
        now = self.now()
        if n == 0:
            self.epoch = now
        # A received HTTP error must override an incompatible host sensor.
        host = "unavailable" if cycle == 2 else "off"
        hass.states.async_set(HOST, host if 20 <= n <= 23 else "on")
        hass.states.async_set(QUIET, "on" if 1 <= n <= 8 else "off")
        hass.states.async_set(MAINTENANCE, "on" if 25 <= n <= 27 else "off")
        if 20 <= n <= 23:
            if cycle == 0:
                return Response(503, b"")
            if cycle in (1, 2):
                raise RemoteError("cannot_connect")
            now -= timedelta(minutes=8)
        if 25 <= n <= 27:
            raise RemoteError("cannot_connect")
        doc = deepcopy(self.fixture)
        active = doc.pop("active")
        doc.update(busy=False, generatedAt=now.isoformat(), history=[])
        a, b = doc["plans"]
        a.update(nextRunAt=self.at(25 if not n else 86400), sanity=[], needsReview=2 <= n <= 6)
        b.update(nextRunAt=self.at(10800), sanity=[], needsReview=False)
        if n >= 3:
            b["sanity"] = [
                dict(
                    accountNumber=1,
                    current=124 if n <= 9 else 70,
                    maximum=135,
                    observedAt=self.at(150 if n <= 9 else 570),
                )
            ]
        if n >= 4:
            row = dict(self.fixture["history"][0], startedAt=self.at(120), updatedAt=self.at(135))
            doc["history"].append(row)
        if n >= 11:
            row = dict(
                self.fixture["history"][0],
                id="00000000-0000-4200-8000-000000000001",
                outcome="completed",
                needsAttention=False,
                unconfirmedSteps=0,
                startedAt=self.at(540),
                updatedAt=self.at(570),
            )
            doc["history"].insert(0, row)
        if n == 16:
            active.update(
                planID=b["id"],
                planNumber=2,
                accountNumber=1,
                accountCount=1,
                startedAt=self.at(902),
                updatedAt=now.isoformat(),
            )
            doc.update(active=active, busy=True)
        if n >= 19:
            row = dict(self.fixture["history"][1], startedAt=self.at(1090), updatedAt=self.at(1100))
            doc["history"].insert(0, row)
        if n == 29:
            del a["nextRunAt"]
        self.latest_input = doc
        return Response(200, json.dumps({"device": {"canControl": False}, "status": doc}).encode())


def expected(n, cycle, scheduled):
    base = dict(source="remote")
    if n == 9:
        return [
            dict(
                **base,
                type="attention.digest",
                total=1,
                items=[dict(plan=2, reasons=["unconfirmed", "sanity_high"])],
            )
        ]
    if n in {17, 19}:
        event = dict(**base, plan=1, scheduled_at=scheduled(25))
        if n == 19:
            return [dict(**event, type="schedule.observed", observed_at=scheduled(1090))]
        return [dict(**event, type="schedule.unobserved")]
    if n in {22, 24}:
        return [
            dict(
                **base,
                type="source.recovered" if n == 24 else "source.unavailable",
                reason=FAILURES[cycle],
            )
        ]
    return []


async def run(hass, sim, clock, *, cycles, report=None):
    sim.clock = clock
    if clock is not None:
        clock.return_value = datetime(2028, 1, 1, tzinfo=timezone.utc)
    entry = await pair_simulated(hass)
    keys = [row["id"].lower() for row in sim.fixture["plans"]]
    registry = er.async_get(hass)
    signal = asyncio.Event()

    def sensor(key, plan="hub"):
        uid = f"remote:{plan}:{key}"
        entity = registry.async_get_entity_id("sensor", "automaa", uid)
        return hass.states.get(entity)

    @callback
    def collect(event):
        sim.events.append(dict(event.data))

    @callback
    def updated():
        signal.set()

    hass.bus.async_listen("automaa_monitor", collect)
    sim.enabled = True
    await configure(hass, entry, True, True)
    coordinator = entry.runtime_data
    unsubscribe = coordinator.async_add_listener(updated)
    count = len(er.async_entries_for_config_entry(registry, entry.entry_id))
    assert count == 36 and coordinator.update_interval == timedelta(minutes=1)
    first = previous = time.monotonic()
    intervals = []
    total = 0
    for i in range(cycles * PERIOD):
        if i:
            signal.clear()
            if clock is not None:
                await coordinator.async_refresh()
            await asyncio.wait_for(signal.wait(), 120)
            await hass.async_block_till_done()
            current = time.monotonic()
            if clock is None:
                interval = current - previous
                assert 58 <= interval < 90, (i, interval)
                intervals.append(interval)
            previous = current
        assert i == sim.index, ("extra or missing read", i, sim.index)
        cycle, n = divmod(i, PERIOD)
        assert sim.events == expected(n, cycle, sim.at), (i, sim.events)
        health = sensor("source_health").state
        state = sensor("schedule_status", keys[0]).state
        if n in {20, 21}:
            assert health == "checking"
        elif n in {22, 23}:
            assert health == FAILURES[cycle]
        elif 25 <= n <= 27:
            assert health == "maintenance"
        else:
            assert health == "healthy"
        if health != "healthy":
            assert state == "paused" and sensor("login_hint").state == "unavailable"
        if n == 0:
            assert sensor("login_hint").state == "soon"
        if n == 8:
            assert sensor("attention", keys[1]).attributes["queued"]
            assert not sensor("attention", keys[0]).attributes["queued"]
        if n == 16:
            assert state == "deferred" and sensor("login_hint").state == "running"
        if n in {17, 18}:
            assert state == "unobserved"
        if n in {19, 24}:
            assert state == "observed"
        if n == 29:
            assert state == "unscheduled"
        total += len(sim.events)
        sample = dict(
            sample=i + 1,
            seconds=round(previous - first, 3),
            health=health,
            plan=state,
            events=[e["type"] for e in sim.events],
        )
        if report is None:
            print(json.dumps(sample), flush=True)
        else:
            report(sample, sim)
        sim.events.clear()
    unsubscribe()
    assert await hass.config_entries.async_unload(entry.entry_id)
    result = dict(
        polls=sim.index + 1, events=total, entities=count, seconds=round(previous - first, 3)
    )
    if intervals:
        result["intervals"] = [round(f(intervals), 3) for f in (min, statistics.median, max)]
    assert total == cycles * 5
    return result


def main(*, report=None):
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wall", action="store_true", help="Use the actual one-minute HA refresh interval"
    )
    parser.add_argument("--cycles", type=int, choices=(1, 2, 3, 4), default=4)
    args = parser.parse_args()
    os.umask(0o077)
    archive = ROOT / "dist/automaa-homeassistant.zip"
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    with TemporaryDirectory(prefix="automaa-cadence-") as tmp:
        os.environ.clear()
        os.environ.update(HOME=tmp, TMPDIR=tmp, LANG="en_US.UTF-8", PATH=os.defpath)
        logging.getLogger("custom_components.automaa.coordinator").setLevel(logging.CRITICAL)
        with ZipFile(archive) as package:
            assert package.testzip() is None
            package.extractall(tmp)
        sys.path.insert(0, tmp)
        sys.addaudithook(offline)
        result = asyncio.run(
            generate(
                Path(tmp), partial(run, cycles=args.cycles, report=report), Sequence, wall=args.wall
            )
        )
        print(json.dumps(dict(result, wall=args.wall, status="passed", sha256=sha)), flush=True)


if __name__ == "__main__":
    main()
