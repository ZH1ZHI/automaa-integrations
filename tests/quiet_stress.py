"""Check a file-backed queue against per-message holds on a synthetic school timetable."""

import argparse
import asyncio
import json
import random
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_notifications as fx  # noqa: E402

# Fixed seed and time. Cross Beijing midnight every evening, including leap day.
BASE = int(datetime(2028, 1, 1, 15, 30, tzinfo=timezone.utc).timestamp())
MINUTES = (0, 1, 5, 15, 25, 29, 30, 31, 39, 44, 45, 46, 59, 60, 61, 75, 89, 90, 119, 120, 150, 180)
TOPICS = ("异常", "恢复", "设备", "理智", "计划", "通知")
BACKOFF = (30, 60, 120, 240, 480, 900)


@dataclass
class Item:
    topic: str
    text: str
    held: bool
    retry: int = 0
    attempts: int = 0


def sample(number, clock, topic):
    plan = 1 + number % 999
    kind, fields = {
        "异常": ("run.failed", dict(plan=plan, failed_steps=1)),
        "恢复": ("run.progress_resumed", dict(plan=plan)),
        "设备": ("source.unavailable", dict(reason="invalid", failures=3)),
        "理智": (
            "sanity.near_full",
            dict(plan=plan, full_at=fx.stamp(clock + 900), total=3, covered=2),
        ),
        "计划": ("schedule.unobserved", dict(plan=plan, scheduled_at=fx.stamp(clock - 900))),
        "通知": ("integration.notice", dict(source="maa-wpf")),
    }[topic]
    return fx.message(kind, fields, time=fx.stamp(clock))


async def exercise(path: Path, days: int, seed: int):
    rng = random.Random(seed)
    users = [str(10200 + i) for i in range(16)]
    config = dict(users=users.copy(), bot_id=fx.BOT, groups=[], notify_mode="proxy")
    queue = fx.NotificationQueue(path, config, fx.KEY)
    topics = {u: set() for u in users}
    deadlines = dict.fromkeys(users, 0)
    pending = {u: [] for u in users}
    stats = Counter()

    def cmd(u, text):
        caller = fx.Caller("aiocqhttp", fx.BOT, u, "private")
        return queue.command(caller, "lab", "MAA " + text, now=clock)

    def set_topics(u, chosen):
        answer = cmd(
            u, "订阅 " + " ".join(t for t in TOPICS if t in chosen) if chosen else "取消提醒"
        )
        assert ("已订阅" if chosen else "退订") in answer
        previous = pending[u]
        pending[u] = [item for item in previous if item.topic in chosen]
        stats["withdrawn"] += len(previous) - len(pending[u])
        topics[u] = chosen
        if not chosen:
            deadlines[u] = 0

    def hold(u, duration):
        if not duration:
            assert "恢复" in cmd(u, "结束静默")
            stats["earlyEnds"] += 1
        else:
            assert "静默至" in cmd(u, f"静默 {duration}")
            stats["holds"] += 1
            for item in pending[u]:
                item.held = True
        deadlines[u] = clock + duration * 60

    def reopen(revoked=None):
        nonlocal queue
        queue.close()
        if revoked:
            config["users"].remove(revoked)
            stats["withdrawn"] += len(pending[revoked])
            stats["revoked"] += 1
            topics[revoked].clear()
            pending[revoked].clear()
            deadlines[revoked] = 0
        queue = fx.NotificationQueue(path, config, fx.KEY)
        if revoked:
            config["users"].append(revoked)
        stats["reopens"] += 1

    def enqueue(topic):
        stats["events"] += 1
        msg = sample(stats["events"], clock, topic)
        raw, headers = fx.signed(msg, now=clock)
        assert queue.accept(raw, headers, now=clock) == 202
        assert queue.accept(raw, headers, now=clock) == 204
        for u in users:
            if topic in topics[u]:
                pending[u].append(Item(topic, fx.format_notice(msg), clock < deadlines[u]))
                stats["routed"] += 1

    async def drain(faults=True):
        expected = {
            u for u in users if pending[u] and max(deadlines[u], pending[u][0].retry) <= clock
        }
        actual = []

        async def send(adapter, bot, recipient, text):
            # Validate outside the callback. A callback exception is treated as a sender failure.
            outcome = rng.randrange(20) if faults else 2
            actual.append((adapter, bot, recipient, text, outcome))
            if outcome == 0:
                raise TimeoutError("synthetic disconnect")
            return outcome != 1

        attempts = await queue.deliver(send, now=clock)
        assert attempts == len(actual) == len(expected), (clock, attempts, len(expected))
        assert {r[2] for r in actual} == expected
        for adapter, bot, u, text, outcome in actual:
            assert (adapter, bot) == ("lab", fx.BOT)
            items = pending[u]
            batch = items[:1]
            if items[0].held:
                batch = [x for x in items if x.held]
                assert items[: len(batch)] == batch
                counts = Counter(x.topic for x in batch)
                assert text.startswith(f"Watch 静默摘要\n共 {len(batch)} 条\n")
                for topic in TOPICS:
                    assert (f"{topic} {counts[topic]} 条" in text) == bool(counts[topic])
                history = "\n\n".join(x.text for x in reversed(batch[-2:]))
                assert f"当时状态\n{history}\n\nMAA 8" in text
            else:
                assert text == items[0].text
            if outcome > 1:
                stats["summaries" if items[0].held else "individual"] += 1
                stats["acknowledgedItems"] += len(batch)
                del items[: len(batch)]
            else:
                stats["timeouts" if not outcome else "rejections"] += 1
                delay = BACKOFF[min(items[0].attempts, len(BACKOFF) - 1)]
                for item in batch:
                    item.retry = clock + delay
                    item.attempts += 1
        deadline = min(
            [clock + 30] + [max(deadlines[u], pending[u][0].retry) for u in users if pending[u]]
        )
        assert queue.retry_wait(now=clock) == max(0.05, deadline - clock)
        assert queue.db.execute("SELECT COUNT(*) FROM pending").fetchone()[0] == sum(
            map(len, pending.values())
        )

    try:
        for day in range(days):
            clock = BASE + day * 86400
            for u in users:
                set_topics(u, set(rng.sample(TOPICS, rng.randint(1, 6))))
                if rng.randrange(4):
                    hold(u, rng.choice([15, 30, 45, 60, 90, 120, 180]))
            for minute in MINUTES:
                clock = BASE + day * 86400 + minute * 60
                if rng.randrange(6) == 0:
                    reopen()
                u = rng.choice(users)
                action = rng.randrange(9)
                if action == 0 and topics[u]:
                    reopen(u)
                elif action == 1:
                    set_topics(u, set())
                elif action == 2:
                    set_topics(u, set(rng.sample(TOPICS, rng.randint(1, 6))))
                elif action == 3 and topics[u]:
                    hold(u, rng.randint(1, 180))
                elif action == 4 and deadlines[u] > clock:
                    hold(u, 0)
                enqueue(rng.choice(TOPICS))
                if minute in (15, 30, 45, 60, 90):
                    enqueue(rng.choice(TOPICS))
                await drain()
                if rng.randrange(3) == 0:
                    clock += 30
                    await drain()
            # Finish the day's remaining FIFO tails after every window and retry deadline.
            clock += 21600
            for _ in range(40):
                await drain(faults=False)
                if not any(pending.values()):
                    break
                clock += 1
            assert not any(pending.values())
            if day % 30 == 29:
                print(json.dumps(dict(days=day + 1, **stats)), flush=True)
        assert stats["routed"] == stats["acknowledgedItems"] + stats["withdrawn"]
        assert queue.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not queue.db.execute("PRAGMA foreign_key_check").fetchall()
        print(
            json.dumps(dict(status="passed", days=days, seed=seed, friends=len(users), **stats)),
            flush=True,
        )
    finally:
        queue.close()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--days", type=int, choices=range(1, 367), default=7, metavar="1..366")
    args.add_argument("--seed", type=int, default=20281227)
    options = args.parse_args()
    with TemporaryDirectory(prefix="synthetic-watch-") as folder:
        asyncio.run(exercise(Path(folder), options.days, options.seed))
