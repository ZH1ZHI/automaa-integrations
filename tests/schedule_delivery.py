"""Exercise the installed Watch, HA and AstrBot plugin on one offline timeline.

Pass --wall for 31 real one-minute polls (about half an hour). The default
advances a synthetic clock. Neither mode connects to a game, QQ or a network.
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
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lab"))
from monitor_preview import (  # noqa: E402
    HOST,
    MAINTENANCE,
    Simulation,
    configure,
    generate,
    offline,
    pair_simulated,
)

# Minute index, occurrence (seconds relative to baseline), expected notification.
ALERTS = {
    3: (30, "unobserved"),
    7: (270, "unobserved"),
    9: (270, "observed"),
    20: (1050, "unobserved"),
    21: (1050, "observed"),
    29: (1590, "unobserved"),
    30: (1590, "observed"),
}
# Delayed history, live run, then a legacy sender without the extension.
STARTS = {9: 515, 21: 1240, 30: 1765}
BOT, INSTANT, HELD = "11000", "11001", "11002"
KEY = "offline-demo"
TARGET = "https://example.invalid/events"


class Slots(Simulation):
    enabled = False
    index = -1

    def at(self, seconds):
        return (self.start + timedelta(seconds=seconds)).isoformat()

    def record(self, start, i=0, other=False):
        return dict(
            self.fixture["history"][1],
            planID=self.fixture["plans"][int(other)]["id"],
            id=f"{start:08x}-ba45-430b-8556-{i:012x}",
            startedAt=self.at(start),
            updatedAt=self.at(start + 1),
        )

    async def exchange(self, hass, method, url, headers, body):
        from custom_components.automaa.automaa_status.remote import Response

        if not self.enabled:
            return await super().exchange(hass, method, url, headers, body)
        assert method == "GET" and url.endswith("/api/v1/status")
        self.index += 1
        i = self.index
        if self.clock is not None:
            self.clock.return_value += timedelta(minutes=1)
            self.now = self.clock.return_value
        else:
            self.now = datetime.now(timezone.utc)
        if not i:
            self.start = self.now
        hass.states.async_set(HOST, "on")
        hass.states.async_set(MAINTENANCE, "off")
        # One invalid read between the alert and the late start.
        if i == 8:
            self.frame = None
            return Response(503, b"")
        doc = deepcopy(self.fixture)
        active = doc.pop("active")
        doc.update(busy=False, generatedAt=self.now.isoformat(), history=[])
        a, b = doc["plans"]
        for plan in (a, b):
            plan.update(sanity=[], needsReview=False)
            plan.pop("nextRunAt", None)
        # Starts fall between ticks. At minute 25 the 25:30 slot moves to 26:30.
        slots = (30, 270, 570, 810, 1050, 1290, 1530 if i < 25 else 1590, 3600)
        a["nextRunAt"] = self.at(next(s for s in slots if s > 60 * i))
        if i >= 9:
            doc["history"].append(self.record(515))
        if i >= 10:
            doc["history"].insert(0, self.record(571))
        if i in (16, 17):
            doc.update(busy=True)
        if i == 21:
            active.update(
                planID=a["id"], startedAt=self.at(1240), updatedAt=self.now.isoformat(), stale=False
            )
            doc.update(busy=True, active=active)
        if i >= 22:
            doc["history"].insert(0, self.record(1240))
        if 22 <= i <= 24:
            # The global 20-run window can hide another start in the same second.
            doc["history"] = [self.record(1290 + n, n, True) for n in reversed(range(20))]
        if i == 30:
            doc["history"].insert(0, self.record(1765))
        self.frame = doc
        return Response(200, json.dumps({"device": {"canControl": False}, "status": doc}).encode())


def expected(sim):
    if sim.index not in ALERTS:
        return []
    due, kind = ALERTS[sim.index]
    return [("schedule." + kind, 1, sim.at(due))]


async def delivery(folder, sim):
    """Reopen the sender and receiver every minute, including between retries."""
    from automaa_status import project

    from astrbot_plugin_automaa.notifications import NotificationQueue
    from astrbot_plugin_automaa.queries import Caller
    from automaa_watch import transport
    from automaa_watch.events import Policy
    from automaa_watch.outbox import checkpoint

    now = sim.now
    stamp = int(now.timestamp())
    i = sim.index
    cfg = dict(bot_id=BOT, users=[INSTANT, HELD], groups=[], source="demo", notify_mode="proxy")
    receiver = NotificationQueue(folder, cfg, KEY)
    statuses = []
    frames = {}

    def receive(url, method, headers, body, *, read):
        assert url.geturl() == TARGET and method == "POST" and not read
        code = receiver.accept(body, headers, now=stamp)
        statuses.append(code)
        if i == 3:
            raise OSError("Simulated loss after commit")
        return transport.Response(code, b"")

    async def acknowledge(platform, bot, user, text):
        assert platform == "offline" and bot == BOT and user in cfg["users"] and user not in frames
        frames[user] = text
        return i != 12

    try:
        if not i:
            for user in (INSTANT, HELD):
                caller = Caller("aiocqhttp", BOT, user, "private")
                assert "已订阅" in receiver.command(caller, "offline", "MAA 订阅 计划", now=stamp)
                if user == HELD:
                    assert "已静默" in receiver.command(
                        caller, "offline", "MAA 静默 12", now=stamp - 15
                    )
        snapshot = None if sim.frame is None else project(sim.frame)
        with (
            checkpoint(folder / "watch", "synthetic", TARGET) as queue,
            patch.object(transport, "_request", receive),
            patch.object(transport, "time", SimpleNamespace(time=lambda: stamp)),
        ):
            hook = transport.Webhook(TARGET, KEY)
            assert queue.flush(now, hook) is None
            queue.capture(snapshot, now, Policy(schedule_grace=120, include_started_at=i < 30))
            observed = [
                (e["type"], e["data"]["plan"], e["data"]["scheduled_at"]) for e in queue.pending
            ]
            assert observed == expected(sim), (i, observed)
            if i in ALERTS:
                detail = queue.pending[0]["data"]
                if i in STARTS and i < 30:
                    assert detail["started_at"] == sim.at(STARTS[i])
                else:
                    assert set(detail) == {"plan", "scheduled_at"}
            assert queue.flush(now, hook) == (0 if i == 3 else None)
            assert len(queue.pending) == int(i == 3)
        assert statuses == ([204] if i == 4 else [202] if i in ALERTS else [])
        assert await receiver.deliver(acknowledge, now=stamp) == len(frames)
        if i in ALERTS:
            assert set(frames) == ({INSTANT} if i < 12 else {INSTANT, HELD})
            word = "尚未观察到" if ALERTS[i][1] == "unobserved" else "已观察到方案启动"
            assert len(set(frames.values())) == 1 and word in frames[INSTANT]
            zone = timezone(timedelta(hours=8))
            planned = sim.start + timedelta(seconds=ALERTS[i][0])
            labels = ["北京时间", f"计划 {planned.astimezone(zone):%m-%d %H:%M}"]
            pattern = "%m-%d %H:%M"
            if i in STARTS:
                assert "触发方式未知" in frames[INSTANT]
                if i < 30:
                    start = sim.start + timedelta(seconds=STARTS[i])
                    if (
                        start.strftime("%F %H:%M") == now.strftime("%F %H:%M")
                        and start.second != now.second
                    ):
                        pattern += ":%S"
                    labels.append("启动 " + start.astimezone(zone).strftime(pattern))
                else:
                    assert "\n启动 " not in frames[INSTANT]
            labels.append("发现 " + now.astimezone(zone).strftime(pattern))
            assert frames[INSTANT].splitlines()[1 : 1 + len(labels)] == labels
        elif i in (12, 13):
            assert set(frames) == {HELD}
            assert "共 3 条" in frames[HELD] and "计划 3 条" in frames[HELD]
            assert "触发方式未知" in frames[HELD] and "\n启动 " in frames[HELD]
            if i == 12:
                sim.digest = frames[HELD]
            else:
                assert frames[HELD] == sim.digest
        else:
            assert not frames
        pending = receiver.db.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
        assert pending == (sum(k <= i for k in ALERTS) if i <= 12 else 0)
        assert receiver.db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not receiver.db.execute("PRAGMA foreign_key_check").fetchall()
        return dict(
            accepted=statuses.count(202),
            duplicate=statuses.count(204),
            confirmed=len(frames) - int(i == 12),
            pending=pending,
        )
    finally:
        receiver.close()


async def run(hass, sim, clock, *, folder):
    sim.clock = clock
    if clock is not None:
        clock.return_value = datetime(2028, 2, 29, 23, 45, tzinfo=timezone.utc)
    entry = await pair_simulated(hass)
    changed = asyncio.Event()

    @callback
    def collect(event):
        data = event.data
        sim.events.append((data["type"], data.get("plan"), data.get("scheduled_at")))

    @callback
    def updated():
        changed.set()

    hass.bus.async_listen("automaa_monitor", collect)
    sim.enabled = True
    await configure(hass, entry, True, grace_minutes=2)
    coordinator = entry.runtime_data
    assert coordinator.update_interval == timedelta(minutes=1)
    off = coordinator.async_add_listener(updated)
    registry = er.async_get(hass)
    assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 31
    plan = sim.fixture["plans"][0]["id"].lower()
    sensor = registry.async_get_entity_id("sensor", "automaa", f"remote:{plan}:schedule_status")
    seen = {"accepted": 0, "duplicate": 0, "confirmed": 0}
    first = previous = time.monotonic()
    intervals = []
    for i in range(31):
        if i:
            changed.clear()
            if clock is not None:
                await coordinator.async_refresh()
            await asyncio.wait_for(changed.wait(), 120)
            await hass.async_block_till_done()
            current = time.monotonic()
            if clock is None:
                assert 58 <= current - previous < 90
                intervals.append(current - previous)
            previous = current
        assert sim.index == i and sim.events == expected(sim), (i, sim.events)
        state = hass.states.get(sensor).state
        if i in ALERTS:
            assert state == ALERTS[i][1]
        if i in STARTS:
            assert hass.states.get(sensor).attributes["observed_at"] == sim.at(STARTS[i])
        if i in (8, 16, 17, 24, 28):
            assert (
                state
                == {8: "paused", 16: "deferred", 17: "deferred", 24: "uncertain", 28: "grace"}[i]
            )
        sim.events.clear()
        row = await delivery(folder, sim)
        for k in seen:
            seen[k] += row[k]
        elapsed = round(previous - first, 3)
        print(
            json.dumps(dict(sample=i + 1, seconds=elapsed, state=state, slot=ALERTS.get(i), **row)),
            flush=True,
        )
    off()
    assert seen == {"accepted": 7, "duplicate": 1, "confirmed": 12}
    assert await hass.config_entries.async_unload(entry.entry_id)
    result = dict(polls=31, seconds=elapsed, **seen)
    if intervals:
        result["intervals"] = [round(f(intervals), 3) for f in (min, statistics.median, max)]
    return result


def main():
    if not __debug__:
        raise SystemExit("Enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wall", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    with TemporaryDirectory(prefix="maa-slot-check-") as tmp:
        os.environ.clear()
        os.environ.update(HOME=tmp, TMPDIR=tmp, LANG="en_US.UTF-8", PATH=os.defpath)
        logging.getLogger("custom_components.automaa.coordinator").setLevel(logging.CRITICAL)
        hashes = {}
        for name in (
            "automaa-homeassistant.zip",
            "astrbot_plugin_automaa.zip",
            "automaa-watch.pyz",
        ):
            path = ROOT / "dist" / name
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            with ZipFile(path) as z:
                assert z.testzip() is None
                if name.endswith(".zip"):
                    z.extractall(tmp)
                else:
                    sys.path.insert(0, str(path))
        sys.path.insert(0, tmp)
        sys.addaudithook(offline)
        root = Path(tmp)
        result = asyncio.run(generate(root, partial(run, folder=root), Slots, wall=args.wall))
        print(
            json.dumps(dict(result, wall=args.wall, archives=hashes, status="passed")), flush=True
        )


if __name__ == "__main__":
    main()
