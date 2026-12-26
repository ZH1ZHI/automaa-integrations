"""Replay a leap year with a synthetic clock and the installed plugin. No SDK or network."""

import asyncio
import sys
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plugin_fixture import install_plugin  # noqa: E402

install_plugin()
from astrbot_plugin_automaa.daily import DailyReports  # noqa: E402
from astrbot_plugin_automaa.queries import Caller, Queries  # noqa: E402

DAY = 86400
BEIJING = timezone(timedelta(hours=8))
START = int(datetime(2028, 1, 1, 20, 30, tzinfo=BEIJING).timestamp())


class DailyStress(unittest.TestCase):
    def test_daily_boundaries_and_reload(self):
        with TemporaryDirectory() as folder:
            asyncio.run(self.exercise(Path(folder)))

    async def exercise(self, folder: Path):
        # Twice the 16-recipient dispatch batch. Concurrent ticks must claim separate slots.
        users = [str(n) for n in range(10001, 10033)]
        cfg = dict(
            bot_id="10000",
            users=users,
            source="demo",
            daily_enabled=True,
            account_aliases=["1.2=仅限手查"],
        )
        queries = Queries(cfg, folder / "missing")
        attempts = Counter()
        due, confirmed, uncertain = set(), set(), set()
        duplicates = []
        retries = reopens = 0
        day = 0

        async def deliver(adapter, bot, user, text):
            nonlocal retries
            self.assertEqual((adapter, bot), ("lab", cfg["bot_id"]))
            self.assertIn(user, users)
            self.assertIn("MAA 日报", text)
            self.assertIn("【模拟】", text)
            self.assertNotIn("仅限手查", text)
            key = day, user
            if key in confirmed or key in uncertain:
                duplicates.append(key)
            attempts[key] += 1
            if (day + int(user)) % 61 == 0:
                uncertain.add(key)
                raise TimeoutError("simulated missing reply")
            if (day + int(user)) % 11 == 0 and attempts[key] == 1:
                retries += 1
                return False
            confirmed.add(key)
            return True

        service = DailyReports(folder, queries, deliver)
        try:
            for user in users:
                reply = service.command(
                    Caller("aiocqhttp", cfg["bot_id"], user, "private"),
                    "lab",
                    "MAA 日报 20:30",
                    now=START - 120,
                )
                self.assertIn("20:30", reply)
            for day in range(366):
                nominal = START + day * DAY
                self.assertEqual(await service.tick(now=nominal - 1), 0)
                if day % 47 == 0:
                    self.assertEqual(await service.tick(now=nominal + 1800), 0)
                    continue
                due.update((day, u) for u in users)
                clock = nominal + (123 if day % 13 == 0 else 0)
                cfg["daily_enabled"] = False
                self.assertEqual(await service.tick(now=clock), 0)
                cfg["daily_enabled"] = True
                results = await asyncio.gather(*(service.tick(now=clock) for _ in range(3)))
                self.assertEqual(sum(results), len(users))
                if day % 7 == 0:
                    await service.stop()
                    service = DailyReports(folder, queries, deliver)
                    reopens += 1
                self.assertEqual(await service.tick(now=clock + 59), 0)
                await service.tick(now=clock + 60)
                self.assertEqual(await service.tick(now=clock + 420), 0)
                self.assertEqual(await service.tick(now=clock + 1800), 0)
            self.assertEqual(duplicates, [])
            self.assertEqual(due, set(attempts))
            self.assertEqual(confirmed | uncertain, due)
            self.assertTrue(confirmed.isdisjoint(uncertain))
            self.assertEqual(sum(attempts.values()), len(due) + retries)
            self.assertTrue(all(attempts[k] == 1 for k in uncertain))
            self.assertEqual(max(attempts.values()), 2)
            print(
                f"模拟 366 天，重载 {reopens} 次。应投递 {len(due)} 份，确认 {len(confirmed)} 份，"
                f"回执不明 {len(uncertain)} 份，明确拒收后重试 {retries} 次。"
            )
        finally:
            await service.stop()
            await queries.close()


if __name__ == "__main__":
    unittest.main()
