"""Synthetic IDs are only local test values."""

import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from plugin_fixture import install_plugin

BASE = install_plugin()
ROOT = Path(__file__).resolve().parents[1]
from astrbot_plugin_automaa.automaa_status.remote import RemoteError, Response  # noqa: E402
from build_astrbot import COMPONENT, NAME  # noqa: E402

from astrbot_plugin_automaa.queries import Caller, Queries  # noqa: E402

PRIVATE = Caller("aiocqhttp", "10000", "10001", "private")
GROUP = Caller("aiocqhttp", "10000", "10001", "group", "10002")
CONFIG = {"bot_id": "10000", "users": ["10001"], "groups": ["10002"]}
NOW = datetime(2026, 12, 26, 4, 0, tzinfo=timezone.utc)


def snapshot(seconds=0):
    doc = json.loads((BASE / NAME / "demo.json").read_text())
    doc["generatedAt"] = (NOW - timedelta(seconds=seconds)).isoformat()
    return doc


def status_reply(age=12, control=False):
    body = {"device": {"canControl": control}, "status": snapshot(age)}
    return Response(200, json.dumps(body).encode())


class PackageTests(unittest.TestCase):
    def test_installed_guide_covers_menu_and_plugin_settings(self):
        from astrbot_plugin_automaa.queries import SHORTCUTS

        guide = (BASE / NAME / "README.md").read_text(encoding="utf-8")
        schema = json.loads((BASE / NAME / "_conf_schema.json").read_bytes())
        for number, command in SHORTCUTS.items():
            self.assertIn(f"| `MAA {number}` | `MAA {command}` |", guide)
        for key in schema:
            self.assertIn(f"| `{key}` |", guide)

    def test_official_keyboard_only_prefills_supported_queries(self):
        from astrbot_plugin_automaa.queries import MENU_LABELS, SHORTCUTS

        doc = json.loads((ROOT / "examples/qq-keyboard.json").read_text())
        buttons = [b for row in doc["keyboard"]["content"]["rows"] for b in row["buttons"]]
        self.assertEqual(len({b["id"] for b in buttons}), 16)
        self.assertEqual(
            [len(row["buttons"]) for row in doc["keyboard"]["content"]["rows"]], [4] * 4
        )
        self.assertEqual(
            [b["action"]["data"] for b in buttons], ["MAA " + query for query in SHORTCUTS.values()]
        )
        card = (ROOT / "lab/qq-menu.html").read_text()
        self.assertEqual(card.count("<article>"), len(buttons))
        for index, b in enumerate(buttons, 1):
            label = b["render_data"]["label"]
            self.assertEqual(label, MENU_LABELS[index - 1])
            self.assertIn(f"<code>{index}</code><strong>{label}</strong>", card)
            self.assertEqual(b["action"]["type"], 2)
            self.assertIs(b["action"]["enter"], False)
            self.assertNotIn("anchor", b["action"])
            self.assertTrue(b["render_data"]["label"])

    def test_archive_contents(self):
        with ZipFile(BASE / "plugin.zip") as archive:
            files = {
                "main.py",
                "menu.png",
                "pairing.py",
                "queries.py",
                "reports.py",
                "run_report.py",
                "readiness.py",
                "mobile.py",
                "aliases.py",
                "brief.py",
                "cards.py",
                "daily.py",
                "diagnostics.py",
                "views/diagnostics/index.html",
                "quiet.py",
                "notifications.py",
                "receiver.py",
                "verify_webhook.py",
                "messages.py",
                "metadata.yaml",
                "_conf_schema.json",
                "README.md",
                "demo.json",
                "demo_reports.json",
                "automaa_status/__init__.py",
                "automaa_status/remote.py",
                "automaa_status/report.py",
                "automaa_status/drop_names.py",
                "automaa_status/insights.py",
                "automaa_status/ecosystem.py",
                "automaa_status/mxu.py",
            }
            self.assertCountEqual(archive.namelist(), [f"{NAME}/{file}" for file in files])
            for file, source in (
                ("verify_webhook.py", "examples"),
                ("messages.py", "automaa_watch"),
            ):
                self.assertEqual(
                    archive.read(f"{NAME}/{file}"), (ROOT / source / file).read_bytes()
                )
            for path in (
                "automaa_status/__init__.py",
                "automaa_status/remote.py",
                "automaa_status/report.py",
                "automaa_status/drop_names.py",
                "automaa_status/insights.py",
                "demo.json",
                "demo_reports.json",
                "automaa_status/ecosystem.py",
                "automaa_status/mxu.py",
            ):
                self.assertEqual(archive.read(f"{NAME}/{path}"), (COMPONENT / path).read_bytes())


class QueriesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.path = Path(self.temp) / "status.json"
        self.bot = Queries(CONFIG, self.path)
        self.clock = self.enterContext(patch("astrbot_plugin_automaa.queries.datetime"))
        self.clock.now.return_value = NOW

    async def test_account_aliases_keep_numbers_and_support_direct_lookup(self):
        config = dict(CONFIG, account_aliases=["1.1=日常", "1.2=主号", "2.1=备用"])
        bot = Queries(config, self.path)
        for command in (
            "MAA 1",
            "MAA 2",
            "MAA 7",
            "MAA 11",
            "MAA 13",
            "MAA 方案 1",
            "MAA 账号 1 2",
        ):
            text = await bot.answer(PRIVATE, command)
            self.assertIn("主号", text)
            self.assertIn("账号 2", text)
            for line in text.splitlines():
                self.assertLessEqual(sum(1 if c.isascii() else 2 for c in line), 24)
        detail = await bot.answer(PRIVATE, "MAA 账号 1 2")
        self.assertEqual(await bot.answer(PRIVATE, "MAA 账号 主号"), detail)
        self.assertIn("130/135", detail)
        self.assertNotIn("日常", detail)
        missing = await bot.answer(PRIVATE, "MAA 账号 备用")
        self.assertIn("无读数", missing)
        self.assertIn("备用", missing)
        self.assertNotIn("主号", await self.bot.answer(PRIVATE, "MAA 13"))
        self.assertNotIn("主号", await bot.answer(GROUP, "MAA 状态"))
        with patch("astrbot_plugin_automaa.queries.read_snapshot") as read:
            self.assertIn("私聊", await bot.answer(GROUP, "MAA 账号 主号"))
            outsider = Caller("aiocqhttp", "10000", "10003", "private")
            self.assertIsNone(await bot.answer(outsider, "MAA 账号 主号"))
            config["account_aliases"] = []
            self.assertIn("未找到", await bot.answer(PRIVATE, "MAA 账号 主号"))
            read.assert_not_called()
        await bot.close()

    async def test_aliases_ignore_invalid_or_ambiguous_mappings_without_echoing_input(self):
        from astrbot_plugin_automaa.aliases import Aliases

        entries = [
            "1.1=主号",
            "1.2=主号",
            "2.1=别名",
            "2.1=重复",
            "3.1=12345",
            "4.3=[CQ:at]",
            "4.4=换\n行",
            "4.5=测试号太长超过八个字",
            None,
            "1.0=零",
            "1.1=手机号123456",
            "1.3=链接.com",
            "1.3=abc\u202e",
            " 3.2=小号_A ",
        ]
        aliases = Aliases.parse(entries)
        self.assertEqual(aliases.names, {(3, 2): "小号_A"})
        self.assertEqual(aliases.invalid, len(entries) - 1)
        self.assertEqual(Aliases.parse("1.1=主号").names, {})
        self.assertEqual(Aliases.parse(["1.1=abcd", "1.2=ABCD"]).names, {})
        bot = Queries(dict(CONFIG, account_aliases=entries), self.path)
        self.assertEqual(
            await bot.answer(PRIVATE, "MAA 13"), await self.bot.answer(PRIVATE, "MAA 13")
        )
        self.assertNotIn("主号", await bot.answer(PRIVATE, "MAA 账号 主号"))
        self.assertNotIn("小号", await bot.answer(PRIVATE, "MAA 账号 小号_a"))
        await bot.close()

    async def test_active_alias_requires_a_reliable_plan_and_account(self):
        bot = Queries(
            dict(CONFIG, source="file", account_aliases=["1.2=副号", "1.1=主号"]), self.path
        )
        for patch_row in (
            {"accountNumber": None},
            {"accountNumber": True},
            {"accountNumber": 3},
            {"accountCount": 3},
            {"accountCount": 2.0},
            {"planNumber": 2},
            {"planNumber": True},
        ):
            doc = snapshot()
            doc["active"].update(patch_row)
            self.path.write_text(json.dumps(doc))
            text = await bot.answer(PRIVATE, "MAA 11")
            self.assertIn("40%", text)
            self.assertNotIn("副号", text)
            self.assertNotIn("主号", text)
        await bot.close()

    async def test_duplicate_plan_numbers_hide_aliases_and_keep_numeric_fallback(self):
        bot = Queries(dict(CONFIG, source="file", account_aliases=["1.1=主号"]), self.path)
        doc = snapshot()
        doc["plans"][1]["number"] = 1
        self.path.write_text(json.dumps(doc))
        self.assertNotIn("主号", await bot.answer(PRIVATE, "MAA 13"))
        self.assertIn("重复", await bot.answer(PRIVATE, "MAA 账号 主号"))
        await bot.close()

    async def test_menu_and_numbered_commands_are_private_and_read_only(self):
        for query in ("MAA 菜单", "/maa 卡片"):
            with patch("astrbot_plugin_automaa.queries.read_snapshot") as read:
                answer = await self.bot.answer(PRIVATE, query)
                self.assertIn("MAA 1", answer)
                self.assertIn("MAA 6", answer)
                self.assertIn("MAA 16", answer)
                for help_command in (
                    "MAA 状态图",
                    "MAA 理智图",
                    "MAA 日报图",
                    "MAA 出门图",
                    "MAA 提醒设置",
                ):
                    self.assertIn(help_command, answer)
                self.assertNotIn("订阅", answer)
                self.assertIn("私聊", await self.bot.answer(GROUP, query))
                outsider = Caller("aiocqhttp", "10000", "10007", "private")
                self.assertIsNone(await self.bot.answer(outsider, query))
                read.assert_not_called()
        for number, command in enumerate(
            (
                "状态",
                "理智",
                "上次",
                "计划",
                "官方 状态",
                "AutoMAA 状态",
                "回满",
                "异常",
                "今日",
                "历史",
                "进度",
                "来源",
                "账号",
                "方案",
                "官方 上次",
                "提醒",
            ),
            1,
        ):
            self.assertEqual(
                await self.bot.answer(PRIVATE, f"MAA {number}"),
                await self.bot.answer(PRIVATE, f"MAA {command}"),
            )
            self.assertIn("私聊", await self.bot.answer(GROUP, f"MAA {number}"))
        self.assertIsNone(await self.bot.answer(PRIVATE, "1"))
        self.assertIn("只读", await self.bot.answer(PRIVATE, "MAA 1\n启动"))
        self.assertIn("只读", await self.bot.answer(PRIVATE, "MAA 17"))
        await self.bot.close()
        self.assertIsNone(await self.bot.answer(PRIVATE, "MAA 卡片"))

    async def test_sanity_ranking_and_account_drill_down(self):
        full = await self.bot.answer(PRIVATE, "MAA 7")
        self.assertLess(full.index("账号 2"), full.index("账号 1"))
        self.assertIn("30 分钟", full)
        self.assertIn("早于定时", full)
        self.assertIn("1 个账号", full)
        account = await self.bot.answer(PRIVATE, "MAA 13")
        for word in ("账号 1", "120/135", "130/135", "无读数"):
            self.assertIn(word, account)
        result = await self.bot.answer(PRIVATE, "/maa 账号 1 2")
        self.assertIn("实测 100", result)
        self.assertIn("预计 130/135", result)
        self.assertNotIn("120/135", result)
        self.assertNotIn("方案 2", await self.bot.answer(PRIVATE, "MAA 账号 1"))
        self.assertIn("无读数", await self.bot.answer(PRIVATE, "MAA 账号 2 1"))
        self.assertIn("未找到", await self.bot.answer(PRIVATE, "MAA 账号 2 3"))
        self.assertIn("未找到", await self.bot.answer(PRIVATE, "MAA 方案 3"))
        self.assertIn("需核对", await self.bot.answer(PRIVATE, "MAA 方案 2"))
        self.assertNotIn("方案 1", await self.bot.answer(PRIVATE, "MAA 方案 2"))

    async def test_plan_progress_and_recent_runs(self):
        problems = await self.bot.answer(PRIVATE, "MAA 8")
        self.assertIn("方案 2", problems)
        self.assertIn("未确认 1", problems)
        self.assertNotIn("方案 1", problems)
        counts = await self.bot.answer(PRIVATE, "MAA 9")
        for word in ("05-29", "2 次", "完成 1", "部分完成 1"):
            self.assertIn(word, counts)
        history = await self.bot.answer(PRIVATE, "MAA 10")
        self.assertLess(history.index("部分完成"), history.index("方案 1"))
        progress = await self.bot.answer(PRIVATE, "MAA 11")
        for word in ("40%", "已运行 30 秒", "更新"):
            self.assertIn(word, progress)
        self.assertIn("模拟", await self.bot.answer(PRIVATE, "MAA 12"))
        self.assertIn("尚未开启", await self.bot.answer(PRIVATE, "MAA 16"))

    async def test_no_leaks_or_reads_for_untrusted_parameters(self):
        outsider = Caller("aiocqhttp", "10000", "10007", "private")
        with patch("astrbot_plugin_automaa.queries.read_snapshot") as read:
            for cmd in (
                "账号 1 2",
                "方案 1",
                "7",
                "8",
                "9",
                "10",
                "11",
                "12",
                "13",
                "14",
                "15",
                "16",
                "提醒",
            ):
                self.assertIsNone(await self.bot.answer(outsider, "MAA " + cmd))
                self.assertIn("私聊", await self.bot.answer(GROUP, "MAA " + cmd))
            for cmd in (
                "账号 0",
                "账号 -1",
                "方案 02",
                "账号 2 1 1",
                "方案 1 2",
                "账号 1\n2",
                "7 启动",
                "进度 1",
                "方案 12345678901",
                "账号 １",
            ):
                self.assertIn("只读", await self.bot.answer(PRIVATE, "MAA " + cmd))
            read.assert_not_called()

    async def test_sparse_history_deduplication_and_beijing_midnight(self):
        doc = snapshot()
        doc["history"][0].update(startedAt="2026-12-25T16:00:00Z", updatedAt="2026-12-25T16:00:01Z")
        doc["history"][1].update(startedAt="2026-12-25T15:59:59Z", updatedAt="2026-12-25T16:00:29Z")
        doc["history"] = [
            doc["history"][1],
            doc["history"][0],
            doc["history"][0],
            dict(planID=doc["plans"][0]["id"], outcome="failed"),
        ]
        self.path.write_text(json.dumps(doc))
        bot = Queries(dict(CONFIG, source="file"), self.path)
        today = await bot.answer(PRIVATE, "MAA 今日")
        self.assertIn("1 次", today)
        self.assertIn("部分完成 1", today)
        self.assertIn("不完整", today)
        rows = await bot.answer(PRIVATE, "MAA 历史")
        self.assertLess(rows.index("部分完成"), rows.index("方案 1"))
        self.assertEqual(rows.count("部分完成"), 1)
        self.assertNotIn(doc["history"][0]["id"][:6].lower(), rows.lower())
        await bot.close()

    async def test_sparse_data_stale_progress_and_missing_eta(self):
        doc = snapshot()
        doc["active"].update(stale=True, task="secret-text")
        doc["plans"][0]["sanity"][0].pop("fullAt")
        doc["plans"][0]["sanity"][1].pop("estimatedCurrent")
        doc["plans"][0]["accountCount"] = 100000
        self.path.write_text(json.dumps(doc))
        bot = Queries(dict(CONFIG, source="file"), self.path)
        self.assertIn("预计已回满", await bot.answer(PRIVATE, "MAA 回满"))
        self.assertIn("长时间未更新", await bot.answer(PRIVATE, "MAA 异常"))
        self.assertNotIn("secret-text", await bot.answer(PRIVATE, "MAA 进度"))
        self.assertIn("99998", await bot.answer(PRIVATE, "MAA 账号"))
        self.assertIn("实测 100/135", await bot.answer(PRIVATE, "MAA 账号 1 2"))
        doc.pop("active")
        doc.update(busy=False, history=[])
        self.path.write_text(json.dumps(doc))
        self.assertIn("空闲", await bot.answer(PRIVATE, "MAA 进度"))
        self.assertIn("暂无", await bot.answer(PRIVATE, "MAA 历史"))
        self.assertIn("暂无", await bot.answer(PRIVATE, "MAA 今日"))
        await bot.close()

    async def test_health_reports_respect_source_age_and_semantics(self):
        from astrbot_plugin_automaa.automaa_status.ecosystem import Observation

        cfg = dict(CONFIG, source="file", extra_sources=["maa-core", "maa-cli", "maa-wpf"])
        bot = Queries(cfg, self.path)
        self.path.write_text(json.dumps(snapshot(302)))
        directory = self.path.parent / "sources"
        directory.mkdir()
        for obs in (
            Observation(
                "maa-core", NOW - timedelta(seconds=305), "idle", "completed", completed=1, failed=0
            ),
            Observation("maa-cli", NOW, "idle", "failed", completed=2, failed=1),
            Observation("maa-wpf", NOW, "polling"),
        ):
            (directory / (obs.kind + ".json")).write_bytes(obs.encode())
        health = await bot.answer(PRIVATE, "MAA 来源")
        self.assertEqual(health.count("过期"), 2)
        self.assertIn("300 秒", health)
        self.assertNotIn("40%", health)
        errors = await bot.answer(PRIVATE, "MAA 异常")
        self.assertIn("失败", errors)
        self.assertIn("未知", errors)
        self.assertNotIn("完成 1", errors)
        self.assertIn("暂无可确认", await bot.answer(PRIVATE, "MAA 15"))
        for cmd in ("7", "9", "10", "11", "13", "14"):
            text = await bot.answer(PRIVATE, "MAA " + cmd)
            self.assertIn("过期", text)
            self.assertNotIn("账号", text)
        await bot.close()

    async def test_bounded_outputs_and_conflicting_plan_numbers(self):
        from uuid import UUID

        doc = snapshot()
        doc["plans"][0]["sanity"] = [
            dict(doc["plans"][0]["sanity"][0], accountNumber=i + 1) for i in range(15)
        ]
        doc["plans"][0]["accountCount"] = 15
        doc["history"] = [dict(doc["history"][i % 2], id=str(UUID(int=i))) for i in range(8)]
        self.path.write_text(json.dumps(doc))
        bot = Queries(dict(CONFIG, source="file"), self.path)
        for name in ("账号", "回满"):
            text = await bot.answer(PRIVATE, "MAA " + name)
            self.assertIn("其余", text)
            self.assertNotIn("账号 12", text)
        self.assertIn("账号 12", await bot.answer(PRIVATE, "MAA 账号 1 12"))
        self.assertEqual((await bot.answer(PRIVATE, "MAA 历史")).count("方案 "), 5)
        doc["plans"][1]["number"] = 1
        self.path.write_text(json.dumps(doc))
        self.assertIn("重复", await bot.answer(PRIVATE, "MAA 方案 1"))
        self.assertIn("重复", await bot.answer(PRIVATE, "MAA 账号 1 1"))
        await bot.close()

    async def test_no_estimate_without_times_or_selection_hint_for_missing_account(self):
        doc = snapshot()
        doc["plans"] = doc["plans"][1:]
        doc["history"] = []
        doc["plans"][0].update(number=7)
        doc["active"]["startedAt"] = "2026-12-27T00:00:00Z"
        self.path.write_text(json.dumps(doc))
        bot = Queries(dict(CONFIG, source="file"), self.path)
        self.assertIn("暂无可靠回满时间", await bot.answer(PRIVATE, "MAA 回满"))
        self.assertIn("运行时间未知", await bot.answer(PRIVATE, "MAA 进度"))
        self.assertIn("MAA 方案 7", await bot.answer(PRIVATE, "MAA 方案"))
        self.assertNotIn("MAA 账号 1 2", await bot.answer(PRIVATE, "MAA 账号"))
        self.assertIn("不足", await bot.answer(PRIVATE, "MAA 异常"))
        await bot.close()

    async def test_phone_summary_keeps_source_time_and_state_on_separate_lines(self):
        from astrbot_plugin_automaa.automaa_status.ecosystem import Observation

        cfg = dict(CONFIG, source="file", extra_sources=["maa-cli", "maa-core", "maa-wpf"])
        bot = Queries(cfg, self.path)
        self.path.write_text(json.dumps(snapshot()))
        directory = self.path.parent / "sources"
        directory.mkdir()
        for obs in (
            Observation("maa-cli", NOW - timedelta(minutes=1), "running", completed=2, failed=0),
            Observation(
                "maa-core", NOW - timedelta(minutes=2), "idle", "completed", completed=3, failed=0
            ),
            Observation("maa-wpf", NOW, "polling"),
        ):
            (directory / (obs.kind + ".json")).write_bytes(obs.encode())
        text = await bot.answer(PRIVATE, "MAA 1")
        sections = text.split("\n\n")
        self.assertEqual(len(sections), 4)
        for section, title, time, state in zip(
            sections,
            ("AutoMAA · 方案 1", "MAA CLI", "MaaCore", "MAA Windows"),
            ("12:00", "11:59", "11:58", "12:00"),
            ("🟠 运行中", "🟠 运行中", "🟢 完成", "⚪ 状态未知"),
            strict=True,
        ):
            lines = section.splitlines()
            self.assertEqual(lines[0], title)
            self.assertEqual(lines[1], "12-26 " + time)
            self.assertTrue(lines[2].startswith(state), lines)
        self.assertIn("40%", sections[0])
        self.assertIn("🟩" * 4 + "🟥" * 6, sections[0].splitlines())
        self.assertIn("完成 2 项", sections[1])
        self.assertEqual(sections[2].count("完成"), 1)
        self.assertIn("完成 3 项", sections[2])
        self.assertNotIn("失败 0", text)
        self.assertIn("轮询", sections[3])
        self.assertNotIn("完成", sections[3])
        self.assertNotIn("🟢", sections[3])
        group = await bot.answer(GROUP, "MAA 状态")
        for private in ("12-26", "方案", "完成 2", "完成 3", "11:58", "🟢"):
            self.assertNotIn(private, group)
        await bot.close()

    async def test_progress_bar_defaults_to_ten_cells_and_keeps_the_reported_state(self):
        bot = Queries(dict(CONFIG, source="file"), self.path)
        for fraction, filled, marker in (
            (0, 0, "0%"),
            (0.099, 0, "9.9%"),
            (0.1, 1, "10%"),
            (0.2, 2, "20%"),
            (0.57, 5, "57%"),
            (0.999, 9, "99.9%"),
            (1, 10, "100%"),
        ):
            doc = snapshot()
            doc["active"].update(progress=fraction)
            self.path.write_text(json.dumps(doc))
            for cmd in ("MAA 状态", "MAA 6", "MAA 11"):
                result = await bot.answer(PRIVATE, cmd)
                self.assertIn("🟩" * filled + "🟥" * (10 - filled), result.splitlines())
                self.assertIn(marker, result)
                self.assertIn("🟠 运行中", result)
                self.assertNotIn("🟢", result)
        self.path.write_text(json.dumps(dict(snapshot(), active=None, busy=False)))
        idle = await bot.answer(PRIVATE, "MAA 1")
        self.assertIn("⚪ 空闲", idle)
        self.assertNotIn("🟩", idle)
        stale = snapshot(400)
        self.path.write_text(json.dumps(stale))
        expired = await bot.answer(PRIVATE, "MAA 1")
        self.assertIn("过期", expired)
        self.assertNotIn("🟩", expired)
        self.assertNotIn("40%", expired)
        await bot.close()

    async def test_compact_progress_only_changes_bar_width(self):
        schema = json.loads((BASE / NAME / "_conf_schema.json").read_text())
        self.assertEqual(schema["compact_progress"]["type"], "bool")
        self.assertIs(schema["compact_progress"]["default"], False)
        bot = Queries(dict(CONFIG, source="file"), self.path)
        for fraction, greens in ((0, 0), (0.1, 1), (0.4, 4), (0.57, 5), (0.999, 9), (1, 10)):
            doc = snapshot()
            doc["active"]["progress"] = fraction
            self.path.write_text(json.dumps(doc))
            wide = "🟩" * greens + "🟥" * (10 - greens)
            narrow = "🟩" * (greens // 2) + "🟥" * (5 - greens // 2)
            for who, cmd in ((PRIVATE, "MAA 1"), (PRIVATE, "MAA 11"), (GROUP, "MAA 状态")):
                bot.config["compact_progress"] = False
                default = await bot.answer(who, cmd)
                self.assertIn(wide, default.splitlines())
                bot.config["compact_progress"] = True
                compact = await bot.answer(who, cmd)
                self.assertIn(narrow, compact.splitlines())
                self.assertEqual(compact, default.replace(wide, narrow))
        await bot.close()

    async def test_idle_summary_labels_previous_result_without_exposing_it_to_groups(self):
        bot = Queries(dict(CONFIG, source="file"), self.path)
        doc = snapshot()
        doc.update(active=None, busy=False)
        doc["history"] = doc["history"][1:]
        self.path.write_text(json.dumps(doc))
        result = await bot.answer(PRIVATE, "MAA 状态")
        self.assertIn("⚪ 空闲", result)
        self.assertIn("上次", result)
        self.assertIn("🟢 完成", result)
        doc["history"][0].update(outcome="partial", failedSteps=1)
        self.path.write_text(json.dumps(doc))
        result = await bot.answer(PRIVATE, "MAA 状态")
        self.assertIn("🔴 部分完成", result)
        self.assertIn("失败 1", result)
        group = await bot.answer(GROUP, "MAA 状态")
        for term in ("上次", "方案", "部分完成", "失败"):
            self.assertNotIn(term, group)
        doc["history"][0].update(updatedAt="2026-12-30T00:00:00Z")
        self.path.write_text(json.dumps(doc))
        self.assertNotIn("上次", await bot.answer(PRIVATE, "MAA 状态"))
        await bot.close()

    async def test_client_outcomes_do_not_promote_a_notice_to_a_completed_run(self):
        from astrbot_plugin_automaa.automaa_status.ecosystem import Observation

        cfg = dict(CONFIG, source="off", extra_sources=["maa-cli", "maa-wpf"])
        bot = Queries(cfg, self.path)
        directory = self.path.parent / "sources"
        directory.mkdir()
        (directory / "maa-cli.json").write_bytes(
            Observation("maa-cli", NOW, "idle", "failed", completed=2, failed=1).encode()
        )
        (directory / "maa-wpf.json").write_bytes(
            Observation("maa-wpf", NOW, "unknown", "acknowledged").encode()
        )
        for cmd in ("MAA 1", "MAA 5", "MAA 8", "MAA 15"):
            result = await bot.answer(PRIVATE, cmd)
            self.assertIn("🔴 失败", result)
            self.assertIn("命令回执成功", result)
            self.assertNotIn("🟢", result)
        stopped = Observation("maa-cli", NOW, "idle", "stopped", completed=0, failed=0)
        (directory / "maa-cli.json").write_bytes(stopped.encode())
        self.assertIn("已停止", await bot.answer(PRIVATE, "MAA 5"))
        self.assertNotIn("🟢", await bot.answer(PRIVATE, "MAA 5"))
        await bot.close()

    async def test_phone_query_breaks_and_numeric_labels(self):
        for command in (
            "菜单",
            "卡片",
            *(str(i) for i in range(1, 17)),
            "方案 1",
            "方案 2",
            "账号 1",
            "账号 1 2",
        ):
            answer = await self.bot.answer(PRIVATE, "MAA " + command)
            for line in answer.splitlines():
                self.assertLessEqual(
                    sum(1 if ch.isascii() else 2 for ch in line), 24, (command, line)
                )
                self.assertNotRegex(line, r"^(项|分钟|秒|，|。|、|·|%|/)")
        self.assertIn("🟢", await self.bot.answer(PRIVATE, "MAA 上次"))
        self.assertIn("🟡", await self.bot.answer(PRIVATE, "MAA 历史"))
        self.assertIn("🟩", await self.bot.answer(PRIVATE, "MAA 进度"))

    async def test_aggregate_partial_failure_and_specific_queries(self):
        from astrbot_plugin_automaa.automaa_status.ecosystem import Observation

        cfg = dict(CONFIG, source="file", extra_sources=["mxu", "maa-core", "maa-cli", "maa-wpf"])
        bot = Queries(cfg, self.path)
        self.path.write_text(json.dumps(snapshot()))
        directory = self.path.parent / "sources"
        directory.mkdir()
        mxu = Observation("mxu", NOW, "running", None, 1, 1, 1, 3, 1, 0, 2)
        (directory / "mxu.json").write_bytes(mxu.encode())
        (directory / "maa-cli.json").write_bytes(
            Observation("maa-cli", NOW, "idle", "failed", completed=2, failed=1).encode()
        )
        (directory / "maa-wpf.json").write_bytes(Observation("maa-wpf", NOW, "polling").encode())
        text = await bot.answer(PRIVATE, "MAA 状态")
        for word in (
            "40%",
            "终末地",
            "第 2/3",
            "完成 1",
            "CLI",
            "失败",
            "Core",
            "不可用",
            "Windows",
            "轮询",
        ):
            self.assertIn(word, text)
        self.assertNotIn("方案", await bot.answer(GROUP, "MAA 状态"))
        self.assertNotIn("第 2/3", await bot.answer(GROUP, "MAA 终末地 状态"))
        self.assertIn("130/135", await bot.answer(PRIVATE, "MAA 方舟 理智"))
        self.assertIn("失败", await bot.answer(PRIVATE, "/maa cli 上次"))
        self.assertIn("私聊", await bot.answer(GROUP, "MAA CLI 上次"))
        self.assertIn("不提供", await bot.answer(PRIVATE, "MAA 终末地 理智"))
        self.assertNotIn("40%", await bot.answer(PRIVATE, "MAA 终末地 状态"))
        self.assertNotIn("终末地", await bot.answer(PRIVATE, "MAA 方舟 状态"))
        self.assertNotIn("40%", await bot.answer(PRIVATE, "MAA 官方 状态"))
        self.assertNotIn("CLI", await bot.answer(PRIVATE, "MAA AutoMAA 状态"))
        self.assertNotIn("40%", await bot.answer(PRIVATE, "MAA ../../ 状态"))
        with patch("astrbot_plugin_automaa.queries.read_observation") as reader:
            self.assertIsNone(
                await bot.answer(Caller("aiocqhttp", "10000", "11111", "private"), "MAA 状态")
            )
            reader.assert_not_called()
        self.clock.now.return_value = NOW + timedelta(seconds=301)
        text = await bot.answer(PRIVATE, "MAA 终末地 状态")
        self.assertIn("过期", text)
        self.assertNotIn("运行中", text)

    async def test_opt_in_isolation_coalescing_and_revocation(self):
        from astrbot_plugin_automaa.automaa_status.ecosystem import from_mxu

        cfg = dict(CONFIG, source="demo", extra_sources=["mxu"], mxu_port=22222)
        with patch(
            "astrbot_plugin_automaa.queries.read_mxu", return_value=from_mxu({"instances": {}}, NOW)
        ) as read:
            demo = Queries(cfg, self.path)
            self.assertIn("模拟", await demo.answer(PRIVATE, "MAA 状态"))
            self.assertNotIn("模拟", await demo.answer(PRIVATE, "MAA 终末地 状态"))
            read.assert_not_called()
            cfg["source"] = "off"
            bot = Queries(cfg, self.path)
            texts = await asyncio.gather(
                *(bot.answer(PRIVATE, "MAA 终末地 状态") for _ in range(8))
            )
            self.assertTrue(all("无实例" in text and "模拟" not in text for text in texts))
            read.assert_called_once_with(22222)
            self.assertIn("未启用", await bot.answer(PRIVATE, "MAA 理智"))

            def revoke(port):
                cfg["extra_sources"] = []
                return from_mxu({"instances": {}}, NOW)

            read.side_effect = revoke
            self.assertIsNone(await bot.answer(PRIVATE, "MAA 状态"))
            await bot.close()

    async def test_denied_never_reads_a_file(self):
        bot = Queries(dict(CONFIG, source="file"), self.path)
        for who in (
            Caller("aiocqhttp", "10000", "10003", "private"),
            Caller("aiocqhttp", "10000", "10001", "group", "10003"),
            Caller("aiocqhttp", "10000", "10003", "group", "10002"),
            Caller("aiocqhttp", "10000", "10001", "private", "10002"),
            Caller("aiocqhttp", "10000", "10001", "group"),
            Caller("aiocqhttp", "10000", "10001", "other"),
            Caller("aiocqhttp", "10004", "10001", "private"),
            Caller("aiocqhttp", "10000", "10000", "private"),
            Caller("discord", "10000", "10001", "private"),
        ):
            with self.subTest(who=who):
                self.assertIsNone(await bot.answer(who, "MAA 状态"))
        for bad in (
            {},
            {"users": ["10001"]},
            dict(CONFIG, users="10001"),
            dict(CONFIG, users=["*"]),
        ):
            self.assertIsNone(await Queries(bad, self.path).answer(PRIVATE, "MAA 状态"))

    async def test_private(self):
        for q, want in [
            ("状态", "40%"),
            ("计划", "07:30"),
            ("理智", "130/135"),
            ("上次", "未确认 1"),
        ]:
            answer = await self.bot.answer(PRIVATE, "MAA " + q)
            self.assertIn("模拟", answer)
            self.assertIn(want, answer)
        text = await self.bot.answer(PRIVATE, "/maa 理智")
        self.assertIn("账号 2", text)
        self.assertIn("04:56", text)
        self.assertIn("2/2", text)
        self.assertIn("无可靠", text)
        self.assertNotIn("120/135", text)

    async def test_group_only_gets_global_state(self):
        state = await self.bot.answer(GROUP, "MAA 状态")
        self.assertIn("40%", state)
        for private in ("方案", "账号", "计划", "上次", "理智", "未确认"):
            self.assertNotIn(private, state)
        for command in ("理智", "计划", "上次"):
            answer = await self.bot.answer(GROUP, "MAA " + command)
            self.assertIn("私聊", answer)
            self.assertNotIn("方案", answer)

    async def test_mobile_error_hints_are_short_and_never_signal_success(self):
        from astrbot_plugin_automaa.queries import ERRORS

        for reason in ERRORS:
            result = self.bot._unavailable(reason, "状态", False)
            self.assertNotIn("🟢", result)
            self.assertNotIn("🟩", result)
            self.assertEqual(result.splitlines()[0], "AutoMAA")
            for line in result.splitlines():
                self.assertLessEqual(sum(1 if c.isascii() else 2 for c in line), 24, (reason, line))

    async def test_strict_commands(self):
        for text in ("你好", "查询 MAA 状态", "Maas", "aMAA 理智"):
            self.assertIsNone(await self.bot.answer(PRIVATE, text))
        for text in (
            "MAA 启动",
            "MAA 状态\n停止",
            "MAA 执行",
            "MAA 删除",
            "MAA 计划 ../status.json",
        ):
            answer = await self.bot.answer(PRIVATE, text)
            self.assertIn("只读", answer)
            self.assertNotIn("40%", answer)

    async def test_file_errors_and_sanitization(self):
        bot = Queries(dict(CONFIG, source="file"), self.path)
        for raw in ["not JSON", '{"schemaVersion":2}']:
            self.path.write_text(raw)
            answer = await bot.answer(PRIVATE, "MAA 状态")
            self.assertIn("不可用", answer)
            for leak in ("模拟", "空闲", str(self.path), "40%"):
                self.assertNotIn(leak, answer)
        data = snapshot()
        data["history"][0].update(stepSummary="PRIVATE", reason="PRIVATE")
        del data["history"][0]["unconfirmedSteps"]
        self.path.write_text(json.dumps({"status": data, "device": {"name": "PRIVATE"}}))
        answer = await bot.answer(PRIVATE, "MAA 上次")
        self.assertIn("未确认 未知", answer)
        self.assertNotIn("PRIVATE", answer)
        self.assertNotIn("模拟", answer)
        self.assertIn("12-26 12:00", answer)
        self.assertNotIn(data["plans"][0]["id"], answer)

    async def test_file_ages_even_if_active_progress_looks_fresh(self):
        bot = Queries(dict(CONFIG, source="file"), self.path)
        self.path.write_text(json.dumps(snapshot(300)))
        self.assertIn("40%", await bot.answer(PRIVATE, "MAA 状态"))
        self.clock.now.return_value = NOW + timedelta(seconds=1)
        for who, command in (
            (PRIVATE, "状态"),
            (PRIVATE, "计划"),
            (PRIVATE, "理智"),
            (PRIVATE, "上次"),
            (GROUP, "状态"),
        ):
            answer = await bot.answer(who, "MAA " + command)
            self.assertIn("过期", answer)
            for leak in ("40%", "运行中", "空闲", "方案", "130/135", "07:30", "未确认"):
                self.assertNotIn(leak, answer)
            if who == GROUP:
                self.assertNotIn("分钟", answer)
        data = snapshot(-1)
        data["active"]["stale"] = True
        self.path.write_text(json.dumps(data))
        answer = await bot.answer(PRIVATE, "MAA 状态")
        self.assertIn("进度长时间未更新", answer)
        self.assertNotIn("过期", answer)

    async def test_custom_limit_clock_skew_and_rollback(self):
        bot = Queries(dict(CONFIG, source="file", max_age=30), self.path)
        for age, want in [
            (31, "过期"),
            (30, "40%"),
            (0, "40%"),
            (1, "倒退"),
            (-61, "时钟"),
            (-60, "40%"),
        ]:
            self.path.write_text(json.dumps(snapshot(age)))
            self.assertIn(want, await bot.answer(PRIVATE, "MAA 状态"), age)

    async def test_stale_idle_never_reported_as_current_even_with_bad_config(self):
        idle = snapshot(1800)
        idle.pop("active")
        idle["busy"] = False
        self.path.write_text(json.dumps(idle))
        for limit in (None, True, "60", 0, 86401):
            bot = Queries(dict(CONFIG, source="file", max_age=limit), self.path)
            answer = await bot.answer(PRIVATE, "MAA 状态")
            self.assertIn("过期", answer)
            self.assertIn("30 分钟", answer)
            self.assertNotIn("空闲", answer)


class DashboardChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from astrbot_plugin_automaa.diagnostics import inspect_connections

        self.inspect = inspect_connections
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / "status.json"
        self.client = SimpleNamespace(
            get_login_info=AsyncMock(return_value={"user_id": 10000, "nickname": "private-value"}),
            get_status=AsyncMock(return_value={"online": True, "good": True}),
        )
        self.adapter = SimpleNamespace(
            meta=lambda: SimpleNamespace(name="aiocqhttp"), get_client=lambda: self.client
        )
        self.adapters = [self.adapter]

    async def check(self, config=None, receiver=None):
        q = Queries(config if config is not None else dict(CONFIG), self.path)
        try:
            result = await self.inspect(q, self.adapters, receiver)
            self.assertIsNone(q.last)
            text = json.dumps(result, ensure_ascii=False)
            for private in (
                "10000",
                "10001",
                "10002",
                "private-value",
                "测试别名",
                str(self.folder),
                "https:",
                "130/135",
                "demo.json",
                "16942",
            ):
                self.assertNotIn(private, text)
            checks = {r["key"]: r for r in result["checks"]}
            self.assertEqual(len(checks), len(result["checks"]))
            return checks
        finally:
            await q.close()

    async def test_dashboard_distinguishes_full_receipts_from_pending_and_unknown_sender(self):
        from astrbot_plugin_automaa.notifications import LIMIT, RETENTION, NotificationQueue

        cfg = dict(CONFIG, notify_mode="proxy")
        q = NotificationQueue(self.folder, cfg, "private-value")
        self.addCleanup(q.close)
        receiver = SimpleNamespace(
            closing=False, worker=SimpleNamespace(done=lambda: False), queue=q
        )
        with q.db:
            q.db.executemany(
                "INSERT INTO receipts VALUES(?,?,?)",
                ((f"private-value-{i}", b"private-value", 1800000000) for i in range(LIMIT)),
            )
        changes = q.db.total_changes
        with patch("astrbot_plugin_automaa.notifications.time.time", return_value=1800000000):
            rows = await self.check(cfg, receiver)
        self.assertEqual(rows["watch_receipts"]["level"], "error")
        self.assertIn(f"{LIMIT} / {LIMIT}", rows["watch_receipts"]["detail"])
        self.assertIn("最早到期", rows["watch_receipts"]["action"])
        expires = datetime.fromtimestamp(1800000001 + RETENTION, timezone(timedelta(hours=8)))
        self.assertIn(expires.strftime("%m-%d %H:%M:%S"), rows["watch_receipts"]["action"])
        self.assertEqual(rows["watch_pending"]["level"], "ok")
        self.assertIn("0 项", rows["watch_pending"]["detail"])
        self.assertIn("发送端未知", rows["watch_sender"]["detail"])
        self.assertEqual(rows["watch_sender"]["level"], "info")
        with patch(
            "astrbot_plugin_automaa.notifications.time.time", return_value=1800000000 + RETENTION
        ):
            rows = await self.check(cfg, receiver)
        self.assertEqual(rows["watch_receipts"]["level"], "error")
        with patch(
            "astrbot_plugin_automaa.notifications.time.time", return_value=1800000001 + RETENTION
        ):
            rows = await self.check(cfg, receiver)
        self.assertEqual(rows["watch_receipts"]["level"], "ok")
        self.assertIn(f"0 / {LIMIT}", rows["watch_receipts"]["detail"])
        self.assertEqual(changes, q.db.total_changes)

    async def test_diagnostics_only_count_active_receiver_and_tolerate_locked_database(self):
        import sqlite3
        from unittest.mock import Mock

        pressure = Mock(side_effect=sqlite3.OperationalError("private-value"))
        receiver = SimpleNamespace(
            closing=False,
            worker=SimpleNamespace(done=lambda: False),
            queue=SimpleNamespace(pressure=pressure),
        )
        self.assertNotIn("watch_pending", await self.check(dict(CONFIG), receiver))
        receiver.closing = True
        cfg = dict(CONFIG, notify_mode="https")
        self.assertNotIn("watch_pending", await self.check(cfg, receiver))
        pressure.assert_not_called()
        receiver.closing = False
        rows = await self.check(cfg, receiver)
        pressure.assert_called_once()
        self.assertEqual(rows["watch_receipts"]["level"], "warn")
        self.assertNotIn("watch_pending", rows)
        self.assertIn("发送端未知", rows["watch_sender"]["detail"])
        self.assertEqual(rows["connection"]["level"], "ok")

    async def test_read_only_self_check_scopes_onebot_and_marks_demo(self):
        rows = await self.check(dict(CONFIG, account_aliases=["1.2=测试别名"]))
        self.client.get_login_info.assert_awaited_once_with(self_id=10000)
        self.client.get_status.assert_awaited_once_with(self_id=10000)
        for key in ("bot", "connection", "users", "aliases"):
            self.assertEqual(rows[key]["level"], "ok")
        self.assertEqual(rows["automaa"]["level"], "info")
        self.assertIn("演示", rows["automaa"]["detail"])
        self.assertEqual(rows["watch"]["level"], "info")

    async def test_setup_errors_never_probe_unconfigured_or_wrong_qq(self):
        rows = await self.check({})
        self.assertEqual(rows["bot"]["level"], "error")
        self.assertEqual(rows["users"]["level"], "error")
        self.client.get_login_info.assert_not_awaited()
        self.client.get_login_info.return_value = {"user_id": 16942}
        rows = await self.check(dict(CONFIG, users=["10000", "invalid"], notify_mode="proxy"))
        self.assertEqual(rows["connection"]["level"], "error")
        self.assertEqual(rows["users"]["level"], "error")
        self.assertEqual(rows["watch"]["level"], "error")
        self.client.get_status.assert_not_awaited()
        self.client.get_login_info.side_effect = OSError("private-value")
        self.assertEqual((await self.check())["connection"]["level"], "error")
        self.adapters.clear()
        rows = await self.check(dict(CONFIG, source="off"))
        self.assertEqual(rows["connection"]["level"], "error")
        self.assertEqual(rows["sources"]["level"], "error")

    async def test_live_status_checks_are_bounded_and_handle_mixed_sources(self):
        from astrbot_plugin_automaa.automaa_status.ecosystem import Observation

        now = datetime.now(timezone.utc)
        self.path.write_text(json.dumps(dict(snapshot(), generatedAt=now.isoformat())))
        (self.folder / "sources").mkdir()
        (self.folder / "sources/maa-cli.json").write_bytes(
            Observation("maa-cli", now, "idle", completed=0, failed=0).encode()
        )
        cfg = dict(
            CONFIG,
            source="file",
            extra_sources=["maa-cli", "maa-core"],
            account_aliases=["1.2=测试别名", "4.5=槽位", "oops"],
            notify_mode="https",
        )
        self.client.get_status.return_value = {"online": False}
        receiver = SimpleNamespace(closing=False, worker=SimpleNamespace(done=lambda: False))
        rows = await self.check(cfg, receiver)
        self.assertEqual(rows["connection"]["level"], "error")
        for item in ("automaa", "maa-cli", "watch"):
            self.assertEqual(rows[item]["level"], "ok")
        self.assertEqual(rows["maa-core"]["level"], "error")
        self.assertEqual(rows["aliases"]["level"], "warn")
        for offset in (-301, 80):
            stamp = now + timedelta(seconds=offset)
            self.path.write_text(json.dumps(dict(snapshot(), generatedAt=stamp.isoformat())))
            self.assertEqual((await self.check(cfg))["automaa"]["level"], "error")

    async def test_inactive_extra_sources_are_visible_without_reading_or_echoing_them(self):
        with patch.object(Queries, "observation") as observe:
            rows = await self.check(dict(CONFIG, source="demo", extra_sources=["maa-cli"]))
            self.assertEqual(rows["extra_settings"]["level"], "warn")
            self.assertIn("演示", rows["extra_settings"]["action"])
            rows = await self.check(dict(CONFIG, source="off", extra_sources=["private-value"]))
            self.assertEqual(rows["extra_settings"]["level"], "warn")
            self.assertEqual(rows["sources"]["level"], "error")
            observe.assert_not_called()
        self.assertNotIn("extra_settings", await self.check())

    async def test_no_false_success_on_missing_pairing_or_remote_errors(self):
        cfg = dict(CONFIG, source="https")
        with patch("astrbot_plugin_automaa.pairing.exchange") as call:
            rows = await self.check(cfg)
            call.assert_not_called()
            self.assertIn("配对", rows["automaa"]["detail"])
        with patch.object(Queries, "_remote", return_value="control_granted"):
            self.assertIn("控制", (await self.check(cfg))["automaa"]["detail"])
        with patch.object(Queries, "native_snapshot", side_effect=TimeoutError("private-value")):
            self.assertEqual((await self.check(cfg))["automaa"]["level"], "error")


class RemoteQueries(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = dict(CONFIG, source="https")
        self.bot = Queries(self.cfg, self.home / "status.json")
        self.clock = self.enterContext(patch("astrbot_plugin_automaa.queries.datetime"))
        self.clock.now.return_value = NOW
        self.session = self.home / "query.session.json"
        self.data = {
            "format": "automaa-astrbot-v1",
            "origin": "https://mac.invalid",
            "token": "a" * 43 + "=",
        }
        self.save()
        self.send = self.enterContext(patch("astrbot_plugin_automaa.pairing.exchange"))
        self.send.return_value = status_reply()

    def save(self):
        self.session.write_text(json.dumps(self.data))
        self.session.chmod(0o600)

    async def ask(self, query="状态", who=PRIVATE):
        text = await self.bot.answer(who, "MAA " + query)
        if text:
            for secret in (
                self.data["token"],
                self.data["origin"],
                "private-response",
                str(self.home),
            ):
                self.assertNotIn(secret, text)
        return text

    async def test_only_authorized_queries_request_status(self):
        stranger = Caller("aiocqhttp", "10000", "10003", "private")
        self.assertIsNone(await self.ask(who=stranger))
        self.assertIn("私聊", await self.ask("上次", GROUP))
        self.assertIn("只读", await self.ask("启动"))
        self.assertIn("只读", await self.ask("配对"))
        self.assertEqual(self.send.await_count, 0)
        for query, word in (
            ("状态", "40%"),
            ("上次", "未确认 1"),
            ("理智", "130/135"),
            ("计划", "07:30"),
        ):
            answer = await self.ask(query)
            self.assertIn(word, answer)
            self.assertIn("在线", answer)
            self.assertIn("12 秒前", answer)
        public = await self.ask(who=GROUP)
        self.assertIn("40%", public)
        self.assertNotIn("方案", public)
        self.assertNotIn("秒前", public)
        self.assertEqual(self.send.await_count, 5)
        for args, _ in self.send.await_args_list:
            self.assertEqual(args[:2], ("GET", "https://mac.invalid/api/v1/status"))
            self.assertIsNone(args[3])

    async def test_offline_history_is_private_status_only_and_recovery_is_live(self):
        self.send.return_value = Response(503, b"private-response")
        self.assertNotIn("上次", await self.ask())
        self.send.return_value = status_reply()
        self.assertIn("40%", await self.ask())
        self.clock.now.return_value = NOW + timedelta(minutes=32)
        self.send.side_effect = RemoteError("cannot_connect")
        text = await self.ask()
        for expected in ("无法", "32 分钟前", "上次记录", "40%"):
            self.assertIn(expected, text)
        self.assertNotIn("在线", text)
        for who, query in (
            (GROUP, "状态"),
            (PRIVATE, "上次"),
            (PRIVATE, "计划"),
            (PRIVATE, "理智"),
        ):
            text = await self.ask(query, who)
            for leak in ("40%", "方案", "32 分钟前", "运行中", "空闲", "130/135", "07:30"):
                self.assertNotIn(leak, text)
        self.send.side_effect = None
        self.send.return_value = status_reply(-1920)
        self.assertIn("在线", await self.ask())
        self.clock.now.return_value += timedelta(days=2)
        self.send.return_value = Response(502, b"")
        self.assertNotIn("40%", await self.ask())

    async def test_untrusted_replies_erase_cached_summary(self):
        for response, word in (
            (Response(401, b""), "配对"),
            (Response(403, b""), "授权"),
            (status_reply(control=True), "只读"),
            (status_reply(control=None), "无效"),
            (Response(302, b""), "无效"),
            (Response(200, b"private-response"), "无效"),
        ):
            self.send.return_value = status_reply()
            self.assertIn("40%", await self.ask())
            self.send.return_value = response
            message = await self.ask()
            self.assertIn(word, message)
            self.assertNotIn("40%", message)
            self.send.return_value = Response(503, b"")
            self.assertNotIn("40%", await self.ask())

    async def test_new_pairing_never_inherits_old_summary_or_timestamp(self):
        self.assertIn("40%", await self.ask())
        self.data["token"] = "b" * 43 + "="
        self.save()
        self.send.return_value = Response(503, b"")
        self.assertNotIn("40%", await self.ask())
        self.send.return_value = status_reply(25)
        self.assertIn("在线", await self.ask())
        self.send.return_value = status_reply(301)
        self.assertIn("过期", await self.ask())
        self.send.return_value = status_reply(26)
        self.assertIn("倒退", await self.ask())

    async def test_recheck_both_permissions_and_session_while_waiting(self):
        async def revoke(*args):
            self.cfg["users"] = []
            return status_reply()

        async def replace(*args):
            self.data["token"] = "c" * 43 + "="
            self.save()
            return status_reply()

        self.send.side_effect = revoke
        self.assertIsNone(await self.ask())
        self.cfg["users"] = ["10001"]
        self.send.side_effect = replace
        answer = await self.ask()
        self.assertIn("配对", answer)
        self.assertNotIn("40%", answer)
        self.send.side_effect = None
        self.send.return_value = Response(503, b"")
        self.assertNotIn("40%", await self.ask())

    async def test_disabled_source_never_contacts_the_previous_device(self):
        self.cfg["source"] = "demo"
        self.assertIsNone(await self.ask())
        self.assertEqual(self.send.await_count, 0)

    async def test_bad_time_in_a_plan_never_breaks_the_reply(self):
        doc = snapshot()
        doc["plans"][0]["nextRunAt"] = "9999-12-31T23:30:00Z"
        body = {"status": doc, "device": {"canControl": False}}
        self.send.return_value = Response(200, json.dumps(body).encode())
        self.assertIn("无效", await self.ask("计划"))

    async def test_overlapping_queries_share_one_request_and_format_separately(self):
        async def slow(*args):
            await asyncio.sleep(0.03)
            return status_reply()

        self.send.side_effect = slow
        replies = await asyncio.gather(*[self.ask("理智") for _ in range(12)], self.ask(who=GROUP))
        self.assertTrue(all("130/135" in message for message in replies[:-1]))
        self.assertNotIn("方案", replies[-1])
        self.assertIn("40%", replies[-1])
        self.assertEqual(self.send.await_count, 1)

    async def test_termination_cancels_slow_request_and_discards_answer(self):
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def slow(*args):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        self.send.side_effect = slow
        answer = asyncio.create_task(self.ask())
        await asyncio.wait_for(started.wait(), timeout=1)
        await self.bot.close()
        self.assertIsNone(await answer)
        self.assertTrue(stopped.is_set())
        self.assertIsNone(await self.ask())

    async def test_bad_sessions_do_not_contact_mac_or_use_other_sources(self):
        (self.home / "status.json").write_text(json.dumps(snapshot()))
        self.session.unlink()
        self.assertIn("配对", await self.ask())
        self.session.symlink_to(self.home / "status.json")
        self.assertNotIn("40%", await self.ask())
        self.session.unlink()
        self.save()
        self.session.chmod(0o644)
        self.assertNotIn("40%", await self.ask())
        for change in (
            {"format": "automaa-watch-v1"},
            {"origin": "http://mac.invalid"},
            {"token": "bad"},
        ):
            self.session.write_text(json.dumps({**self.data, **change}))
            self.session.chmod(0o600)
            self.assertNotIn("40%", await self.ask())
        self.assertEqual(self.send.await_count, 0)
