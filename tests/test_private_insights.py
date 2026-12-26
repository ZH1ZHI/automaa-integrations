"""Private read-only decisions from the installed ZIP. Synthetic identities only."""

import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
from uuid import UUID

from plugin_fixture import install_plugin

BASE = install_plugin()
from astrbot_plugin_automaa.queries import Caller, Queries  # noqa: E402

NOW = datetime(2028, 2, 29, 15, 54, tzinfo=timezone.utc)
PRIVATE = Caller("aiocqhttp", "10000", "10001", "private")
STRANGER = Caller("aiocqhttp", "10000", "10003", "private")
GROUP = Caller("aiocqhttp", "10000", "10001", "group", "10002")
CONFIG = dict(bot_id="10000", users=["10001"], groups=["10002"])


def stamp(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


class PrivateInsights(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.file = home / "status.json"
        self.data = json.loads((BASE / "astrbot_plugin_automaa/demo.json").read_bytes())
        self.active = self.data.pop("active")
        self.data.update(generatedAt=stamp(0), busy=False, private="NEVER_FORWARD")
        self.a, self.b = self.data["plans"]
        self.a.update(nextRunAt=stamp(7200), name="NEVER_FORWARD")
        self.b.update(nextRunAt=stamp(10800), name="NEVER_FORWARD")
        first, second = self.a["sanity"]
        first.update(
            observedAt=stamp(-150), current=90, maximum=100, estimatedCurrent=93, fullAt=stamp(3650)
        )
        second.update(
            observedAt=stamp(-10800),
            current=100,
            maximum=135,
            estimatedCurrent=130,
            fullAt=stamp(600),
        )
        self.bot = self.make_bot(source="file", account_aliases=["1.1=日常", "1.2=副号"])
        clock = self.enterContext(patch("astrbot_plugin_automaa.queries.datetime"))
        clock.now.return_value = NOW

    def make_bot(self, **options):
        bot = Queries(dict(CONFIG, **options), self.file)
        self.addAsyncCleanup(bot.close)
        return bot

    async def answer(self, command, bot=None):
        self.file.write_text(json.dumps(self.data))
        text = await (bot or self.bot).answer(PRIVATE, command)
        self.assertTrue(text)
        for token in [
            "NEVER_FORWARD",
            "[CQ:",
            "https://",
            self.a["id"],
            self.active["id"],
            "安全上号",
        ]:
            self.assertNotIn(token, text)
        for line in text.splitlines():
            self.assertLessEqual(sum(1 if c.isascii() else 2 for c in line), 24, line)
        return text

    async def test_private_only_and_rejected_commands_do_not_open_any_source(self):
        with (
            patch("astrbot_plugin_automaa.queries.read_snapshot") as read,
            patch("astrbot_plugin_automaa.queries.read_observation") as obs,
        ):
            bot = self.make_bot(source="file", extra_sources=["maa-cli"])
            menu = await bot.answer(PRIVATE, "MAA 菜单")
            for command in ("MAA 上号", "MAA 出门", "MAA 出门 1"):
                self.assertIn(command, menu)
                self.assertIn("私聊", await bot.answer(GROUP, command))
                self.assertIsNone(await bot.answer(STRANGER, command))
                self.assertIn(
                    "不提供", await bot.answer(PRIVATE, command.replace("MAA ", "MAA 官方 "))
                )
                self.assertIn("未启用", await self.make_bot(source="off").answer(PRIVATE, command))
            for invalid in (
                "MAA 出门 0",
                "MAA 上号 1",
                "MAA 出门 1 2",
                "MAA 出门 -1",
                "MAA 出门 1000000",
                "MAA 上号\n启动",
                "MAA 出门 01",
            ):
                self.assertIn("只读", await bot.answer(PRIVATE, invalid))
            read.assert_not_called()
            obs.assert_not_called()

    async def test_busy_active_stale_stopping_and_missing_account(self):
        self.data.update(busy=True)
        busy = await self.answer("MAA 上号")
        self.assertIn("🟠 忙碌", busy)
        self.assertNotIn("账号", busy)
        self.assertNotIn("当前未见占用", busy)
        self.data.update(active=self.active)
        self.active.update(stale=True, startedAt=stamp(-35), updatedAt=stamp(-20))
        text = await self.answer("/maa AutoMAA 上号")
        for expected in (
            "AutoMAA · 上号",
            "02-29 23:54",
            "🟠 运行中 · 40%",
            "方案 1",
            "账号 2",
            "副号",
            "🟩" * 4 + "🟥" * 6,
            "进度长时间未更新",
            "03-01 01:54",
            "无法检测手机登录",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("日常", text)
        self.active.update(stopping=True, accountCount=3)
        self.bot.config["compact_progress"] = True
        text = await self.answer("MAA 上号")
        self.assertIn("🟠 停止中", text)
        self.assertIn("🟩" * 2 + "🟥" * 3, text)
        self.assertNotIn("副号", text)
        self.assertNotIn("账号 2", text)
        self.a["number"] = 9
        self.active["planID"] = str(UUID(int=999))
        self.assertNotIn("账号 2", await self.answer("MAA 上号"))

    async def test_upcoming_boundary_calendar_and_overdue_plan(self):
        self.assertIn("当前未见占用", await self.answer("MAA 上号"))
        self.b.update(nextRunAt=stamp(601))
        self.assertIn("当前未见占用", await self.answer("MAA 上号"))
        self.b.update(nextRunAt=stamp(600))
        text = await self.answer("MAA 上号")
        for expected in ("🟡 10 分钟内有计划", "方案 2", "03-01 00:04"):
            self.assertIn(expected, text)
        self.assertNotIn("当前未见占用", text)
        self.b.update(nextRunAt=stamp(0))
        self.assertIn("🟡 10 分钟内有计划", await self.answer("MAA 上号"))
        self.b.update(nextRunAt=stamp(-1))
        text = await self.answer("MAA 上号")
        self.assertIn("计划待核对", text)
        self.assertIn("方案 1", text)
        self.assertNotIn("未见占用", text)
        for plan in (self.a, self.b):
            plan.pop("nextRunAt")
        self.assertIn("暂无定时", await self.answer("MAA 上号"))

    async def test_high_measured_account_cannot_borrow_another_eta_or_estimate(self):
        text = await self.answer("MAA 出门 1")
        for expected in (
            "AutoMAA · 出门",
            "🟡 理智偏高",
            "方案 1",
            "账号 1",
            "日常",
            "实测 90/100",
            "02-29 23:51",
            "03-01 01:54",
            "近期读数 1/2",
        ):
            self.assertIn(expected, text)
        for forbidden in ("方案 2", "账号 2", "副号", "130/135", "03-01 00:04", "93/100"):
            self.assertNotIn(forbidden, text)
        self.assertIn("130/135", await self.answer("MAA 理智"))
        self.assertIn("暂无近期实测", await self.answer("MAA 出门 2"))
        self.assertIn("未找到该方案", await self.answer("MAA 出门 3"))
        self.assertEqual(text, await self.answer("/MaA 方舟 出门\t1"))

    async def test_thresholds_are_inclusive_and_use_ratio_not_raw_value(self):
        a, b = self.a["sanity"]
        a.update(observedAt=stamp(-3600))
        b.update(observedAt=stamp(-11), current=119, maximum=135)
        text = await self.answer("MAA 出门 1")
        self.assertIn("实测 90/100", text)
        self.assertIn("🟡 理智偏高", text)
        self.assertIn("近期读数 2/2", text)
        a.update(observedAt=stamp(-3601))
        text = await self.answer("MAA 出门 1")
        self.assertIn("实测 119/135", text)
        self.assertIn("副号", text)
        self.assertNotIn("理智偏高", text)
        self.assertIn("近期读数 1/2", text)
        a.update(observedAt=stamp(1))
        b.update(observedAt=stamp(2))
        text = await self.answer("MAA 出门 1")
        self.assertIn("暂无近期实测", text)
        self.assertNotIn("副号", text)
        self.assertIn("近期读数 0/2", text)
        self.data.update(generatedAt=stamp(-10))
        self.bot = self.make_bot(source="file")
        a.update(observedAt=stamp(-5))
        self.assertIn("暂无近期实测", await self.answer("MAA 出门 1"))

    async def test_high_is_suppressed_when_schedule_unknown_soon_or_active(self):
        for s, expected in [(7199, "2 小时内有计划"), (-1, "计划待核对"), (None, "暂无定时")]:
            if s is None:
                self.a.pop("nextRunAt")
            else:
                self.a.update(nextRunAt=stamp(s))
            text = await self.answer("MAA 出门 1")
            self.assertNotIn("理智偏高", text)
            self.assertIn(expected, text)
            self.assertIn("实测 90/100", text)
        self.a.update(nextRunAt=stamp(12000))
        self.data.update(busy=True, active=self.active)
        text = await self.answer("MAA 出门 1")
        self.assertIn("正在执行", text)
        self.assertNotIn("理智偏高", text)
        self.active["planID"] = self.b["id"]
        self.assertIn("🟡 理智偏高", await self.answer("MAA 出门 1"))

    async def test_opaque_busy_and_past_due_stay_uncertain(self):
        self.data.update(busy=True)
        text = await self.answer("MAA 出门 1")
        self.assertIn("占用方案未知", text)
        self.assertNotIn("理智偏高", text)
        self.assertIn("实测 90/100", text)
        for plan in (self.a, self.b):
            plan.update(nextRunAt=stamp(-10))
        text = await self.answer("MAA 上号")
        self.assertIn("计划待核对", text)
        self.assertNotIn("暂无定时", text)
        self.assertIn("忙碌", text)

    async def test_freshness_cannot_be_extended_for_these_decisions(self):
        bot = self.make_bot(source="file", max_age=3600)
        self.data.update(generatedAt=stamp(-301))
        self.assertIn("空闲", await self.answer("MAA 状态", bot))
        for command in ("MAA 上号", "MAA 出门 1"):
            text = await self.answer(command, bot)
            self.assertIn("快照已过期", text)
            self.assertNotIn("未见占用", text)
            self.assertNotIn("理智偏高", text)
        self.data.update(generatedAt=stamp(-300))
        self.assertIn("未见占用", await self.answer("MAA 上号", bot))
        self.data.update(generatedAt=stamp(-301))
        self.assertIn("倒退", await self.answer("MAA 上号", bot))
        self.data.update(generatedAt=stamp(61))
        self.assertIn("时间异常", await self.answer("MAA 出门", bot))
        self.data.update(generatedAt=stamp(-21))
        self.assertIn(
            "已过期", await self.answer("MAA 上号", self.make_bot(source="file", max_age=20))
        )

    async def test_demo_uses_fixture_time_and_never_observes_unrelated_sources(self):
        demo = self.make_bot()
        with patch("astrbot_plugin_automaa.queries.read_observation") as read:
            for command, value in [("MAA 上号", "运行中"), ("MAA 出门", "实测 120/135")]:
                reply = await self.answer(command, demo)
                self.assertIn("【模拟】", reply)
                self.assertIn(value, reply)
            bot = self.make_bot(source="file", extra_sources=["maa-cli", "maa-core", "maa-wpf"])
            self.assertIn("实测 90/100", await self.answer("MAA 出门", bot))
            read.assert_not_called()

    async def test_no_historical_fallback_when_remote_unavailable_or_access_revoked(self):
        from astrbot_plugin_automaa.automaa_status import project

        bot = self.make_bot(source="https")
        with patch.object(
            bot,
            "native_snapshot",
            new=AsyncMock(side_effect=[project(self.data), "cannot_connect", "cannot_connect"]),
        ):
            self.assertIn("未见占用", await bot.answer(PRIVATE, "MAA 上号"))
            for command in ("MAA 出门", "MAA 上号"):
                text = await bot.answer(PRIVATE, command)
                self.assertIn("无法获取", text)
                self.assertNotIn("上次记录", text)
                self.assertNotIn("实测", text)
                self.assertNotIn("未见占用", text)
        started, finish = asyncio.Event(), asyncio.Event()

        async def wait_for_snapshot():
            started.set()
            await finish.wait()
            return project(self.data)

        with patch.object(bot, "native_snapshot", new=wait_for_snapshot):
            task = asyncio.create_task(bot.answer(PRIVATE, "MAA 出门 1"))
            await asyncio.wait_for(started.wait(), 2)
            bot.config["users"] = []
            finish.set()
            self.assertIsNone(await task)

    async def test_departure_card_limits_sources_and_does_not_change_history(self):
        from astrbot_plugin_automaa.brief import collect
        from astrbot_plugin_automaa.cards import build_card

        bot = self.make_bot(source="file", extra_sources=["maa-cli"], max_age=7200)
        self.file.write_text(json.dumps(self.data))
        with patch.object(bot, "observation", new=AsyncMock()) as extra:
            view = await collect(bot, now=NOW, private_check=True)
            self.assertFalse(view.clients)
            extra.assert_not_awaited()
        card = build_card(view, "出门图", bot.aliases())
        text = card.text()
        for expected in (
            "出门检查",
            "当前未见占用",
            "03-01 01:54",
            "实测",
            "90/100",
            "理智偏高",
            "1/2",
            "暂无近期实测",
            "无法检测手机登录",
        ):
            self.assertIn(expected, text)
        for item in ("130/135", "93/100", "副号", "NEVER_FORWARD", self.a["id"]):
            self.assertNotIn(item, text)
        self.assertEqual(card.rows[0].ratio, 0.9)
        self.assertIsNone(bot.last)
        # A successful image is a time watermark, not a historical fallback.
        self.data.update(generatedAt=stamp(-10))
        self.assertIn("倒退", await self.answer("MAA 上号", bot))
        self.data.update(generatedAt=stamp(0))
        self.file.write_text(json.dumps(self.data))
        stale = await collect(bot, now=NOW + timedelta(minutes=6), private_check=True)
        self.assertIsNone(stale.status)
        self.assertIn("快照已过期", stale.problem)
        unavailable = build_card(stale, "出门图", bot.aliases())
        self.assertIn("快照已过期", unavailable.text())
        self.assertNotIn("占用", unavailable.text())
        self.assertNotIn("90/100", unavailable.text())

    async def test_departure_card_current_progress_and_upcoming_time(self):
        from astrbot_plugin_automaa.brief import collect
        from astrbot_plugin_automaa.cards import build_card

        self.data.update(active=self.active, busy=True)
        self.file.write_text(json.dumps(self.data))
        card = build_card(
            await collect(self.bot, now=NOW, private_check=True), "出门图", self.bot.aliases()
        )
        self.assertEqual(card.progress, 40)
        self.assertIn("运行中", card.top.value)
        self.assertIn("方案 1", card.top.title)
        self.assertIn("账号 2", card.top.title)
        self.assertIn("03-01 01:54", card.top.note)
        self.assertIn("正在执行", card.rows[0].note)
        self.assertNotIn("理智偏高", card.text())
        self.active.update(stale=True, accountNumber=8)
        self.file.write_text(json.dumps(self.data))
        other = build_card(
            await collect(self.bot, now=NOW, private_check=True), "出门图", self.bot.aliases()
        )
        self.assertNotIn("账号 2", other.top.title)
        self.assertIn("进度久未更新", other.text())
        for line in other.text().splitlines():
            self.assertLessEqual(sum(1 if ch.isascii() else 2 for ch in line), 24, line)
        self.data.update(active=None, busy=False)
        self.b.update(nextRunAt=stamp(600))
        self.file.write_text(json.dumps(self.data))
        soon = build_card(
            await collect(self.bot, now=NOW, private_check=True), "出门图", self.bot.aliases()
        )
        self.assertEqual(soon.top.sign, "🟡")
        self.assertIn("10 分钟内有计划", soon.top.value)
        self.assertIn("03-01 00:04", soon.top.note)
        self.assertIn("方案 2", soon.top.note)
        self.assertIn("理智偏高", soon.text())

    async def test_departure_card_errors_unknown_ids_and_limits(self):
        from astrbot_plugin_automaa.brief import collect
        from astrbot_plugin_automaa.cards import build_card

        async def build():
            self.file.write_text(json.dumps(self.data))
            card = build_card(
                await collect(self.bot, now=NOW, private_check=True), "出门图", self.bot.aliases()
            )
            self.assertLessEqual(len(card.rows), 6)
            for line in card.text().splitlines():
                self.assertLessEqual(sum(1 if ch.isascii() else 2 for ch in line), 24, line)
            return card

        self.data["plans"].append(dict(self.b, number=1, id=str(UUID(int=73))))
        self.assertIn("编号重复", (await build()).text())
        self.a.update(number=99)
        self.data["plans"] = [dict(self.b, number=i, id=str(UUID(int=i))) for i in range(1, 16)] + [
            self.a
        ]
        many = await build()
        self.assertEqual(len(many.rows), 6)
        self.assertIn("前 6", many.section)
        self.assertIn("方案 99", many.rows[0].title)
        self.data.update(plans=[self.a])
        self.a["sanity"][0]["current"] = 10**380
        self.assertIn("数值超出", (await build()).text())
        self.data.update(plans=[])
        self.assertIn("暂无方案", (await build()).text())

    async def test_many_plans_prioritize_high_and_keep_numeric_output_bounded(self):
        self.a.update(number=99)
        self.data["plans"] = [dict(self.b, number=i, id=str(UUID(int=i))) for i in range(1, 26)] + [
            self.a
        ]
        reply = await self.answer("MAA 出门")
        self.assertLess(reply.index("方案 99"), reply.index("方案 1"))
        self.assertIn("其余", reply)
        self.assertLess(len(reply), 700)
        self.assertIn("方案 25", await self.answer("MAA 出门 25"))
        self.a.update(number=1)
        self.assertIn("编号重复", await self.answer("MAA 出门 1"))
        self.assertNotIn("日常", await self.answer("MAA 出门"))
        self.data["plans"] = [self.a]
        self.a.update(number=10**100, accountCount=10**100)
        self.a["sanity"][0].update(current=10**100, maximum=10**100)
        self.data.update(active=self.active, busy=True)
        for command in ("MAA 上号", "MAA 出门"):
            self.assertLess(len(await self.answer(command)), 400)
        self.data.update(plans=[], busy=False, active=None)
        self.assertIn("暂无方案", await self.answer("MAA 出门"))
