"""Watch opt-in quiet windows, verified against an installed offline plugin."""

import asyncio
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from test_notifications import FRIEND, GROUP, KEY, OTHER, message, signed, stamp

from astrbot_plugin_automaa.daily import DailyReports
from astrbot_plugin_automaa.notifications import NotificationQueue, cancel_saved
from astrbot_plugin_automaa.queries import Caller, Queries

# Leap day, 23:59 Beijing time. An interval may cover midnight.
NOW = int(datetime(2028, 2, 29, 15, 59, tzinfo=timezone.utc).timestamp())
VISITOR = Caller("aiocqhttp", FRIEND.bot, "10999", "private")


class QuietWindowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.config = dict(
            users=[FRIEND.user, OTHER.user],
            bot_id=FRIEND.bot,
            groups=[GROUP.group],
            source="demo",
            notify_mode="proxy",
            daily_enabled=True,
        )
        self.queue = NotificationQueue(self.folder, self.config, KEY)
        self.addCleanup(lambda: self.queue.close())
        self.send = AsyncMock(return_value=True)

    def reopen(self):
        self.queue.close()
        self.queue = NotificationQueue(self.folder, self.config, KEY)

    def cmd(self, words, t=0, who=FRIEND, platform="lab"):
        return self.queue.command(who, platform, "MAA " + words, now=NOW + t)

    def add(self, dt=0, plan=2, *, kind="run.failed", data=None):
        when = NOW + dt
        sample = message(
            kind, data if data is not None else dict(plan=plan, failed_steps=1), time=stamp(when)
        )
        wire = signed(sample, now=when)
        self.assertEqual(self.queue.accept(*wire, now=when), 202)
        self.assertEqual(self.queue.accept(*wire, now=when), 204)
        return sample

    async def flush(self, dt, count):
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + dt), count)

    async def test_schedule_digest_distinguishes_two_slots_over_midnight_after_reopen(self):
        self.cmd("订阅 计划", -1)
        self.cmd("静默 90")
        for dt in (0, 3600):
            self.add(
                dt,
                kind="schedule.unobserved",
                data=dict(plan=2, scheduled_at=stamp(NOW + dt - 900)),
            )
        self.reopen()
        text = self.cmd("静默预览", 3601)
        first = "北京时间\n计划 02-29 23:44\n发现 02-29 23:59"
        second = "北京时间\n计划 03-01 00:44\n发现 03-01 00:59"
        self.assertIn("计划 2 条", text)
        self.assertIn(first, text)
        self.assertIn(second, text)
        self.assertLess(text.index(second), text.index(first))
        self.assertEqual(text.count("尚未观察到"), 2)
        self.assertNotIn("失败", text)
        self.assertTrue(
            all(sum(1 if c.isascii() else 2 for c in s) <= 24 for s in text.splitlines())
        )
        await self.flush(5399, 0)
        await self.flush(5400, 1)
        self.assertEqual(self.send.await_args.args[-1], text)

    async def test_schedule_observation_does_not_display_delivery_as_discovery(self):
        self.cmd("订阅 计划", -1)
        event = message(
            "schedule.observed",
            dict(plan=2, scheduled_at=stamp(NOW - 900)),
            time=stamp(NOW + 120),
        )
        retry = NOW + 7200
        self.assertEqual(self.queue.accept(*signed(event, now=retry), now=retry), 202)
        self.reopen()
        await self.flush(7260, 1)
        note = self.send.await_args.args[-1]
        self.assertIn("北京时间\n计划 02-29 23:44\n发现 03-01 00:01", note)
        self.assertIn("触发方式未知", note)
        self.assertNotIn("\n启动 ", note)
        self.assertNotIn("定时恢复", note)

    async def test_start_evidence_survives_signed_retry_and_quiet_digest(self):
        self.cmd("订阅 计划", -1)
        self.cmd("静默 15")
        self.add(
            180,
            kind="schedule.observed",
            data=dict(plan=1, scheduled_at=stamp(NOW - 900), started_at=stamp(NOW + 60)),
        )
        self.reopen()
        preview = self.cmd("静默预览", 240)
        self.assertIn("计划 02-29 23:44\n启动 03-01 00:00\n发现 03-01 00:02", preview)
        self.assertIn("触发方式未知", preview)
        self.assertNotIn("🟢", preview)
        self.assertNotIn("定时恢复", preview)
        self.assertTrue(
            all(sum(1 if c.isascii() else 2 for c in s) <= 24 for s in preview.splitlines())
        )
        await self.flush(900, 1)
        self.assertEqual(self.send.await_args.args[-1], preview)

    async def test_schedule_extension_is_strictly_scoped_and_chronological(self):
        self.cmd("订阅 计划", -1)
        data = dict(plan=1, scheduled_at=stamp(NOW - 600), started_at=stamp(NOW - 100))
        for kind, change in (
            ("schedule.unobserved", {}),
            ("schedule.observed", {"started_at": stamp(NOW - 601)}),
            ("schedule.observed", {"started_at": stamp(NOW + 1)}),
            ("schedule.observed", {"started_at": None}),
            ("schedule.observed", {"started_at": "2028-02-29T23:59:00"}),
            ("schedule.observed", {"started_at": "2028-02-29T23:59:00+08:00"}),
            ("schedule.observed", {"trigger": "scheduled"}),
            ("schedule.observed", {"run_id": "private"}),
        ):
            with self.subTest(kind=kind, change=change):
                evt = message(kind, {**data, **change}, time=stamp(NOW))
                self.assertEqual(self.queue.accept(*signed(evt, now=NOW), now=NOW), 400)
        await self.flush(1, 0)
        self.send.assert_not_awaited()

    async def test_seconds_disambiguate_a_start_and_discovery_inside_the_same_minute(self):
        self.cmd("订阅 计划", -1)
        self.add(
            70,
            kind="schedule.observed",
            data=dict(plan=1, scheduled_at=stamp(NOW - 900), started_at=stamp(NOW + 60)),
        )
        await self.flush(200, 1)
        note = self.send.await_args.args[-1]
        self.assertIn("启动 03-01 00:00:00\n发现 03-01 00:00:10", note)
        self.assertTrue(
            all(sum(1 if c.isascii() else 2 for c in s) <= 24 for s in note.splitlines())
        )

    async def test_missing_or_ambiguous_schedule_stamp_is_never_invented(self):
        self.cmd("订阅 计划", -1)
        for data in (dict(plan=1), dict(plan=1, scheduled_at="2028-02-29T23:44:00")):
            evt = message("schedule.unobserved", data, time=stamp(NOW))
            self.assertEqual(self.queue.accept(*signed(evt, now=NOW), now=NOW), 400)
        await self.flush(1, 0)
        self.send.assert_not_awaited()

    async def test_watch_labels_fit_small_qq_replies_including_digest(self):
        from astrbot_plugin_automaa.notifications import format_notice

        cases = [
            self.cmd("订阅 异常 理智 恢复 计划 设备", -1),
            self.cmd("静默 45"),
            self.cmd("订阅状态", 1),
        ]
        high = 2_147_483_647
        for kind, data in [
            ("run.stale", dict(plan=1)),
            ("schedule.observed", dict(plan=1, scheduled_at=stamp(NOW))),
            ("source.auth_required", {}),
            ("source.unavailable", dict(failures=high, reason="invalid")),
            ("run.failed", dict(plan=high, failed_steps=high)),
            (
                "sanity.near_full",
                dict(plan=high, full_at=stamp(NOW + 99999999), covered=high, total=high),
            ),
        ]:
            event = self.add(2, kind=kind, data=data)
            cases.append(format_notice(event))
        cases.append(self.cmd("静默预览", 5))
        wide = [
            (line, width)
            for block in cases
            for line in block.splitlines()
            if (width := sum(1 if c.isascii() else 2 for c in line)) > 24
        ]
        self.assertEqual(wide, [])

    def test_only_existing_subscriber_of_same_adapter_can_change_window(self):
        for text in ("静默 45", "结束静默", "静默预览"):
            self.assertIsNone(self.cmd(text, who=VISITOR))
            self.assertIn("私聊", self.cmd(text, who=GROUP))
            self.assertIn("未订阅", self.cmd(text))
        self.assertEqual(self.queue.subscribed_count(), 0)
        self.cmd("订阅", -1)
        for text in ("静默 45", "结束静默", "静默预览"):
            self.assertIn("其他适配器", self.cmd(text, platform="other"))
        self.assertNotIn("静默至", self.cmd("订阅状态"))
        self.config["notify_mode"] = "off"
        self.assertIn("未开启", self.cmd("静默 30"))
        self.config["notify_mode"] = "proxy"
        self.assertEqual(self.queue.subscribed_count(), 1)

    def test_invalid_time_or_command_does_not_change_active_window(self):
        self.cmd("订阅", -1)
        self.assertIn("03-01 02:59", self.cmd("静默 180"))
        before = self.cmd("订阅状态")
        for text in (
            "静默",
            "静默 0",
            "静默 01",
            "静默 181",
            "静默 ９",
            "静默 20 30",
            "静默 -1",
            "静默 1.5",
            "静默 09:00",
            "静默 9\n退订",
            "静默 " + "7" * 5200,
        ):
            self.cmd(text)
            self.assertEqual(self.cmd("订阅状态"), before)
        self.assertIn("03-01 00:01", self.cmd("静默 1", 60))
        self.assertIn("日报不受影响", self.cmd("静默 1", 60))

    async def test_silent_window_no_events_no_empty_summary_end_or_restart(self):
        self.cmd("订阅", -1)
        self.cmd("静默 1")
        self.assertIn("暂无", self.cmd("静默预览", 1))
        await self.flush(59, 0)
        self.reopen()
        await self.flush(60, 0)
        self.assertIn("未静默", self.cmd("结束静默", 61))
        self.assertNotIn("静默至", self.cmd("订阅状态", 61))
        self.add(62)
        await self.flush(62, 1)
        self.assertNotIn("静默摘要", self.send.await_args.args[-1])

    async def test_one_friend_sleeps_other_continues_crosses_midnight_reopens(self):
        self.cmd("订阅", -2)
        self.cmd("订阅", -2, OTHER)
        self.add(-1)
        text = self.cmd("静默 2")
        self.assertIn("03-01 00:01", text)
        await self.flush(0, 1)
        self.assertEqual(self.send.await_args.args[2], OTHER.user)
        self.add(50, kind="source.unavailable", data={"reason": "unavailable", "failures": 3})
        await self.flush(50, 1)
        self.reopen()
        self.add(95, kind="source.recovered", data={"reason": "unavailable"})
        await self.flush(95, 1)
        self.assertEqual([x.args[2] for x in self.send.await_args_list], [OTHER.user] * 3)
        self.assertEqual(self.queue.retry_wait(now=NOW + 110), 10)
        self.assertIn("静默至", self.cmd("订阅状态", 110))
        preview = self.cmd("静默预览", 110)
        for label in ("静默摘要", "共 3 条", "异常 1", "设备 1", "恢复 1", "MAA 8"):
            self.assertIn(label, preview)
        await self.flush(119.999, 0)
        self.add(120, plan=14)  # Arrives before drain, but outside the interval.
        await self.flush(120, 2)
        pair = {c.args[2]: c.args for c in self.send.await_args_list[-2:]}
        self.assertEqual(pair[FRIEND.user], ("lab", FRIEND.bot, FRIEND.user, preview))
        self.assertIn("方案 14", pair[OTHER.user][-1])
        self.assertNotIn("方案 14", preview)
        self.assertNotIn("静默至", self.cmd("订阅状态", 120))
        await self.flush(121, 1)
        self.assertIn("方案 14", self.send.await_args.args[-1])
        self.assertEqual(self.send.await_args.args[2], FRIEND.user)
        await self.flush(123, 0)
        self.assertIn("暂无", self.cmd("静默预览", 125))

    async def test_end_narrow_and_resubscribe_no_disabled_history(self):
        self.cmd("订阅", -1)
        self.cmd("静默 45")
        self.add(1, plan=11)
        self.add(3, kind="source.unavailable", data={"reason": "invalid", "failures": 3})
        self.cmd("订阅 设备", 10)
        self.cmd("订阅 全部", 12)
        self.assertIn("静默至", self.cmd("订阅状态", 13))
        self.assertIn("共 1 条", self.cmd("静默预览", 14))
        self.assertIn("恢复", self.cmd("结束静默", 15))
        self.add(15, plan=19)
        await self.flush(15, 1)
        text = self.send.await_args.args[-1]
        self.assertIn("设备 1", text)
        self.assertNotIn("方案 11", text)
        self.assertNotIn("方案 19", text)
        await self.flush(16, 1)
        self.assertIn("方案 19", self.send.await_args.args[-1])

    async def test_cancel_revocation_and_disabled_listener_clear_everything(self):
        for i, method in enumerate(["退订", "取消提醒", "off", "revoke"]):
            t = 30 * i
            self.cmd("订阅", t)
            self.cmd("静默 180", t)
            self.add(t + 1, plan=9)
            if method == "off":
                self.config["notify_mode"] = "off"
                cancel_saved(self.folder, self.config, FRIEND)
                self.config["notify_mode"] = "proxy"
            elif method == "revoke":
                self.config["users"].remove(FRIEND.user)
                self.reopen()
                self.config["users"].append(FRIEND.user)
            else:
                self.cmd(method, t + 2)
            self.assertEqual(self.queue.subscribed_count(), 0)
            self.cmd("订阅", t + 3)
            self.assertNotIn("静默至", self.cmd("订阅状态", t + 4))
            self.assertIn("暂无", self.cmd("静默预览", t + 5))
            self.cmd("退订", t + 6)
        await self.flush(12_000, 0)
        self.send.assert_not_awaited()
        self.assertFalse(self.queue.db.execute("PRAGMA foreign_key_check").fetchall())

    async def test_reject_and_ambiguous_delivery_keep_one_batch_and_order(self):
        self.cmd("订阅", -1)
        self.cmd("静默 1")
        self.add(10, 2)
        self.add(20, 3)
        self.add(60, 4)
        self.send.side_effect = [False, TimeoutError("SECRET"), True, True]
        await self.flush(60, 1)
        self.reopen()
        self.assertEqual(self.queue.retry_wait(now=NOW + 61), 29)
        await self.flush(89.9, 0)
        await self.flush(90, 1)
        self.assertEqual(self.queue.retry_wait(now=NOW + 140), 10)
        await self.flush(149, 0)
        await self.flush(150, 1)
        await self.flush(151, 1)
        await self.flush(200, 0)
        a, b, c, last = [call.args[-1] for call in self.send.await_args_list]
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        self.assertIn("共 2 条", a)
        self.assertNotIn("SECRET", a)
        self.assertIn("方案 4", last)
        self.assertNotIn("静默", last)

    async def test_existing_retry_deadline_survives_manual_early_end(self):
        self.cmd("订阅", -1)
        self.add()
        self.send.return_value = False
        await self.flush(0, 1)
        self.cmd("静默 30", 1)
        self.add(2)
        self.cmd("结束静默", 3)
        self.send.return_value = True
        await self.flush(29, 0)
        await self.flush(30, 1)
        self.assertIn("共 2 条", self.send.await_args.args[-1])
        await self.flush(31, 0)

    async def test_inflight_receipt_is_bounded_by_original_batch_when_resnoozing(self):
        self.cmd("订阅", -1)
        self.cmd("静默 1")
        self.add(1, plan=8)
        self.add(2, plan=9)

        async def during(*args):
            self.assertIn("共 2 条", args[-1])
            self.cmd("静默 5", 61)
            self.add(62, plan=10)
            return True

        self.send.side_effect = during
        await self.flush(60, 1)
        self.send.side_effect = None
        self.assertIn("共 1 条", self.cmd("静默预览", 65))
        await self.flush(360, 0)
        await self.flush(361, 1)
        self.assertIn("方案 10", self.send.await_args.args[-1])
        self.assertNotIn("方案 9", self.send.await_args.args[-1])

    async def test_one_digest_after_concurrent_drains_and_explicit_cancel(self):
        self.cmd("订阅", -1)
        self.cmd("静默 180")
        for i in range(150):
            self.add(i, plan=i + 1)
        msg = self.cmd("静默预览", 151)
        self.assertIn("异常 150", msg)
        self.assertIn("方案 150", msg)
        self.assertNotIn("方案 1\n", msg)
        self.assertLess(len(msg), 500)
        self.assertNotIn(FRIEND.user, msg)
        self.assertNotIn(FRIEND.bot, msg)
        for line in msg.splitlines():
            self.assertLessEqual(sum(1 if ch.isascii() else 2 for ch in line), 24, line)
        self.cmd("结束静默", 152)
        await asyncio.gather(*(self.queue.deliver(self.send, now=NOW + 153) for _ in range(6)))
        self.assertEqual(self.send.await_count, 1)
        self.assertEqual(msg, self.send.await_args.args[-1])

    async def test_listener_clock_uses_same_deadline_and_does_not_spin(self):
        with patch("time.time", return_value=NOW):
            self.queue.command(FRIEND, "lab", "MAA 订阅")
            self.queue.command(FRIEND, "lab", "MAA 静默 1")
            self.add(1)
            self.assertEqual(self.queue.retry_wait(), 30)
        with patch("time.time", return_value=NOW + 55):
            self.assertEqual(self.queue.retry_wait(), 5)
            self.assertEqual(await self.queue.deliver(self.send), 0)
        with patch("time.time", return_value=NOW + 60):
            self.assertEqual(await self.queue.deliver(self.send), 1)
            self.assertEqual(self.queue.retry_wait(), 30)

    async def test_already_opted_daily_sends_normally_and_cancel_is_independent(self):
        q = Queries(self.config, self.folder / "status.json")
        self.addAsyncCleanup(q.close)
        daily = DailyReports(self.folder, q, self.send)
        self.addAsyncCleanup(daily.stop)
        self.cmd("订阅", -1)
        daily.command(FRIEND, "lab", "MAA 日报 00:00", now=NOW)
        self.cmd("静默 45")
        self.add(1)
        await self.flush(59, 0)
        self.assertEqual(await daily.tick(now=NOW + 60), 1)
        self.assertIn("日报", self.send.await_args.args[-1])
        self.cmd("取消提醒", 61)
        await self.flush(3600, 0)
        self.assertIn("00:00", daily.command(FRIEND, "lab", "MAA 日报状态", now=NOW + 62))
