"""Opt-in AstrBot retry stress test. Synthetic time and friends, real persistent queue."""

import asyncio
import sys
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_notifications as fx  # noqa: E402

FRIENDS = 32
EVENTS = 320
BACKOFF = (30, 60, 120, 240, 480, 900, 900)


def failures(friend, plan):
    """Hold three recipients offline through two capped intervals. Scatter shorter failures."""
    if friend < 3 and plan == 1:
        return 7
    index = friend * EVENTS + plan
    if index % 83 == 0:
        return 2
    return int(index % 17 == 0)


class RetryStress(unittest.TestCase):
    def test_delivery_order_and_deadlines_across_reopens(self):
        with TemporaryDirectory() as tmp:
            asyncio.run(self.exercise(Path(tmp)))

    async def exercise(self, directory):
        users = {str(10100 + i): i for i in range(FRIENDS)}
        config = {"bot_id": fx.BOT, "users": list(users), "groups": [], "notify_mode": "proxy"}
        queue = fx.NotificationQueue(directory, config, fx.KEY)
        next_plan = dict.fromkeys(users, 1)
        due = dict.fromkeys(users, 0)
        retries = Counter()
        faults = Counter()
        batch = []
        now = fx.NOW + 0.375
        accepted = reopens = 0

        async def send(platform, bot, user, text):
            await asyncio.sleep(0)
            plan = next_plan[user]
            ok = retries[user] >= failures(users[user], plan)
            batch.append((platform, bot, user, text, ok))
            if not ok:
                if (retries[user] + 1 + plan) % 2:
                    faults["exception"] += 1
                    raise OSError("synthetic disconnect")
                faults["rejected"] += 1
            return ok

        try:
            for user in users:
                caller = fx.Caller("aiocqhttp", fx.BOT, user, "private")
                queue.command(caller, "lab", "MAA 订阅", now=fx.NOW - 1)
            self.assertEqual(queue.subscribed_count(), FRIENDS)
            for plan in range(1, EVENTS + 1):
                data = {"plan": plan, "failed_steps": 1}
                request = fx.signed(fx.message("run.failed", data))
                self.assertEqual(queue.accept(*request, now=fx.NOW), 202)
                self.assertEqual(queue.accept(*request, now=fx.NOW), 204)

            # Model eligibility independently of SQLite. Check results outside the sender
            # because the real delivery code treats sender exceptions as transient failures.
            for turn in range(1, 18001):
                pending = [u for u in users if next_plan[u] <= EVENTS]
                if not pending:
                    break
                ready = [u for u in pending if due[u] <= now]
                batch.clear()
                count = await queue.deliver(send, now=now)
                self.assertEqual(count, min(16, len(ready)))
                self.assertEqual(count, len(batch))
                self.assertEqual(count, len({item[2] for item in batch}))
                for platform, bot, user, text, ok in batch:
                    self.assertEqual((platform, bot), ("lab", fx.BOT))
                    self.assertIn(user, ready)
                    self.assertEqual(text.splitlines()[0], f"AutoMAA 提醒 · 方案 {next_plan[user]}")
                    self.assertEqual(text.splitlines()[-1], "🔴 1 步失败")
                    if ok:
                        next_plan[user] += 1
                        retries[user] = 0
                        accepted += 1
                    else:
                        due[user] = now + BACKOFF[retries[user]]
                        retries[user] += 1
                if ready:
                    now += 1
                else:
                    expected = min(30, min(due[u] for u in pending) - now)
                    self.assertEqual(queue.retry_wait(now=now), expected)
                    now += expected
                if turn % 53 == 0:
                    queue.close()
                    queue = fx.NotificationQueue(directory, config, fx.KEY)
                    reopens += 1

            self.assertEqual(accepted, FRIENDS * EVENTS)
            self.assertEqual(await queue.deliver(send, now=now + 900), 0)
            self.assertEqual(queue.db.execute("SELECT COUNT(*) FROM pending").fetchone()[0], 0)
            self.assertEqual(queue.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(queue.db.execute("PRAGMA foreign_key_check").fetchall(), [])
            print(
                f"{FRIENDS} 个模拟好友，{accepted} 条按序送达，"
                f"{faults['rejected']} 次拒收，{faults['exception']} 次异常，重开队列 {reopens} 次。"
            )
        finally:
            queue.close()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab/resident"))
    from lab_common import guard

    sys.addaudithook(guard(set()))
    unittest.main()
