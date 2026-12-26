"""Run opt-in reports against the installed plugin and a controlled Beijing clock."""

import asyncio
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from plugin_fixture import install_plugin

BASE = install_plugin()
from astrbot_plugin_automaa.brief import collect, digest  # noqa: E402
from astrbot_plugin_automaa.daily import DailyReports  # noqa: E402
from astrbot_plugin_automaa.queries import Caller, Queries  # noqa: E402

NOW = int(datetime(2026, 12, 26, 12, 30, tzinfo=timezone.utc).timestamp())  # 20:30 in Beijing
ME = Caller("aiocqhttp", "10000", "10001", "private")
OTHER = Caller("aiocqhttp", "10000", "10002", "private")
VISITOR = Caller("aiocqhttp", "10000", "10009", "private")
GROUP = Caller("aiocqhttp", "10000", "10001", "group", "10003")


class DailyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.config = {
            "bot_id": ME.bot,
            "users": [ME.user, OTHER.user],
            "groups": [GROUP.group],
            "source": "demo",
            "daily_enabled": True,
            "notify_mode": "off",
            "account_aliases": ["1.2=不转发"],
        }
        self.q = Queries(self.config, self.folder / "status.json")
        self.send = AsyncMock(return_value=True)
        self.daily = DailyReports(self.folder, self.q, self.send)
        self.addAsyncCleanup(self.q.close)
        self.addAsyncCleanup(self.shutdown)

    async def shutdown(self):
        await self.daily.stop()

    async def reopen(self):
        await self.daily.stop()
        self.daily = DailyReports(self.folder, self.q, self.send)

    def cmd(self, msg="MAA 日报 20:30", who=ME, now=NOW - 60, platform="trial"):
        return self.daily.command(who, platform, msg, now=now)

    async def test_requires_owner_enable_and_explicit_friend_time(self):
        self.assertEqual(await self.daily.tick(now=NOW), 0)
        self.assertIn("未开启", self.cmd("MAA 日报状态"))
        for bad in (
            "MAA 日报 24:00",
            "MAA 日报 08:61",
            "MAA 日报 1:00",
            "MAA 日报 20:30 10002",
            "MAA 日报 20:30\n取消",
            "MAA 日报 -1:00",
        ):
            self.cmd(bad)
        self.assertIsNone(self.cmd(who=VISITOR))
        self.assertIn("私聊", self.cmd(who=GROUP))
        self.assertIsNone(self.cmd(platform=""))
        self.assertEqual(await self.daily.tick(now=NOW), 0)
        self.config["daily_enabled"] = False
        self.assertIn("未开启", self.cmd())
        self.send.assert_not_awaited()

    async def test_same_time_fans_out_once_and_recovers_across_reopen(self):
        self.assertIn("20:30", self.cmd())
        self.assertIn("20:30", self.cmd(who=OTHER, platform="other"))
        self.assertIn("其他适配器", self.cmd("MAA 日报 21:30", platform="wrong"))
        self.assertEqual(await self.daily.tick(now=NOW - 1), 0)
        with patch.object(self.q, "native_snapshot", wraps=self.q.native_snapshot) as read:
            await asyncio.gather(*(self.daily.tick(now=NOW) for _ in range(4)))
            read.assert_awaited_once()
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(
            {x.args[:3] for x in self.send.await_args_list},
            {("trial", ME.bot, ME.user), ("other", ME.bot, OTHER.user)},
        )
        for call in self.send.await_args_list:
            text = call.args[-1]
            for label in ("【模拟】", "日报", "快照", "回满", "核对"):
                self.assertIn(label, text)
            for label in ("不转发", "https:", ME.user, "planID", "AE6B707E"):
                self.assertNotIn(label, text)
        await self.reopen()
        self.assertIn("20:30", self.cmd("MAA 日报状态", now=NOW + 60))
        self.assertEqual(await self.daily.tick(now=NOW + 60), 0)
        self.cmd("MAA 日报 20:45", now=NOW + 60)
        self.assertEqual(await self.daily.tick(now=NOW + 900), 0)
        self.assertEqual(await self.daily.tick(now=NOW + 86400 + 900), 2)
        self.assertNotIn(b"\xe3\x80\x90", (self.folder / "daily.sqlite3").read_bytes())
        self.assertEqual((self.folder / "daily.sqlite3").stat().st_mode & 0o777, 0o600)

    async def test_late_opt_in_no_backfill_bounded_catchup_and_midnight(self):
        self.cmd(now=NOW + 1)
        self.assertEqual(await self.daily.tick(now=NOW + 30), 0)
        self.assertEqual(await self.daily.tick(now=NOW + 86400 + 1800), 0)
        self.assertEqual(await self.daily.tick(now=NOW + 86400 * 2 + 60), 1)
        self.cmd("MAA 日报 23:59", who=OTHER)
        midnight = NOW + 3 * 3600 + 30 * 60
        self.assertEqual(await self.daily.tick(now=midnight + 86400 * 2), 0)
        self.assertEqual(await self.daily.tick(now=midnight + 86400 * 3 - 59), 1)

    async def test_retry_after_rejection_and_explicit_cancel(self):
        self.cmd()
        self.send.return_value = False
        self.assertEqual(await self.daily.tick(now=NOW), 1)
        await self.reopen()
        self.assertEqual(await self.daily.tick(now=NOW + 59), 0)
        self.assertEqual(await self.daily.tick(now=NOW + 60), 1)
        self.assertEqual(await self.daily.tick(now=NOW + 359), 0)
        self.send.return_value = True
        self.assertEqual(await self.daily.tick(now=NOW + 360), 1)
        self.assertEqual(await self.daily.tick(now=NOW + 600), 0)
        self.assertIn("已关闭", self.cmd("MAA 取消日报", now=NOW + 601))
        self.assertEqual(await self.daily.tick(now=NOW + 86400), 0)

    async def test_ambiguous_timeout_is_not_replayed_after_restart(self):
        self.cmd()
        self.send.side_effect = TimeoutError("private value")
        await self.daily.tick(now=NOW)
        await self.reopen()
        await self.daily.tick(now=NOW + 360)
        self.send.assert_awaited_once()

    async def test_cancel_change_and_revoke_during_read_discard_output(self):
        original = self.q.native_snapshot
        for action in ("revoke", "cancel", "edit", "disable"):
            self.config["users"] = [ME.user]
            self.config["daily_enabled"] = True
            self.cmd()

            async def change(act=action):
                if act == "revoke":
                    self.config["users"] = []
                if act == "cancel":
                    self.cmd("MAA 取消日报")
                if act == "edit":
                    self.cmd("MAA 日报 22:00")
                if act == "disable":
                    self.config["daily_enabled"] = False
                return await original()

            with patch.object(self.q, "native_snapshot", side_effect=change):
                await self.daily.tick(now=NOW)
            self.send.assert_not_awaited()

    async def test_multiple_instances_cannot_claim_one_slot_twice(self):
        self.cmd()
        other = DailyReports(self.folder, self.q, self.send)
        try:
            await asyncio.gather(other.tick(now=NOW), self.daily.tick(now=NOW))
        finally:
            await other.stop()
        self.send.assert_awaited_once()

    async def test_digest_uses_only_valid_current_snapshots(self):
        self.config["source"] = "file"
        other = Queries(self.config, self.q.file)
        self.addAsyncCleanup(other.close)
        raw = json.loads((BASE / "astrbot_plugin_automaa/demo.json").read_bytes())
        self.q.file.write_text(json.dumps(raw))
        stale = digest(await collect(other, now=datetime.fromtimestamp(NOW, timezone.utc)))
        self.assertIn("过期", stale)
        self.assertNotIn("130/135", stale)
        self.assertNotIn("40%", stale)
        self.q.file.write_text("PRIVATE-INVALID")
        error = digest(await collect(other))
        self.assertNotIn("PRIVATE", error)
        self.assertIn("不可用", error)

    async def test_daily_stop_and_invalid_storage(self):
        self.daily.start()
        await self.daily.stop()
        self.assertTrue(self.daily.worker.done())
        link = self.folder / "unsafe"
        link.mkdir()
        (link / "daily.sqlite3").symlink_to(self.folder / "daily.sqlite3")
        with self.assertRaises(ValueError):
            DailyReports(link, self.q, self.send)

    async def test_private_cards_use_one_snapshot_and_omit_raw_identifiers(self):
        from astrbot_plugin_automaa.cards import build_card

        view = await collect(self.q)
        aliases = self.q.aliases()
        state = build_card(view, "状态图", aliases)
        sanity = build_card(view, "理智图", aliases)
        day = build_card(view, "日报图", aliases)
        self.assertEqual(state.progress, 40)
        self.assertIn("40%", state.text())
        self.assertIn("不转发", state.text())  # Only requested private cards show valid aliases.
        self.assertIn("130/135", sanity.text())
        self.assertIn("不转发", sanity.rows[0].title)
        self.assertIn("120/135", sanity.rows[1].value)
        self.assertIn("无读数", sanity.text())
        self.assertIn("2 次", day.text())
        for card in (state, sanity, day):
            for line in card.text().splitlines():
                self.assertLessEqual(sum(1 if c.isascii() else 2 for c in line), 24, line)
            self.assertIn("模拟", card.text())
            self.assertNotIn("AE6B707E", card.text())
            self.assertNotIn("https:", card.text())
            self.assertNotIn("planID", card.text())
            self.assertLessEqual(len(card.rows), 6)

    async def test_unavailable_and_yesterday_cannot_look_like_current_success(self):
        from dataclasses import replace
        from datetime import timedelta

        from astrbot_plugin_automaa.cards import build_card

        view = await collect(self.q)
        old = replace(view, demo=False, now=view.status.generated + timedelta(days=1))
        day = build_card(old, "日报图", self.q.aliases())
        self.assertIn("跨日", day.text())
        self.assertNotIn("2 次", day.text())
        empty = replace(old, status=None, problem="快照已过期")
        for query in ("状态图", "理智图", "日报图", "出门图"):
            card = build_card(empty, query, self.q.aliases())
            self.assertIn("快照已过期", card.text())
            self.assertNotIn("40%", card.text())
            self.assertIsNone(card.progress)
            self.assertNotIn("130/135", card.text())

    async def test_cards_work_without_optional_font_or_image_stack(self):
        from astrbot_plugin_automaa.cards import build_card, render

        card = build_card(await collect(self.q), "状态图", self.q.aliases())
        with patch.dict(sys.modules, {"PIL": None}):
            self.assertIsNone(render(card))
            self.assertIn("40%", card.text())
