"""Synthetic IDs are only local test values."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_astrbot import COMPONENT, NAME, build  # noqa: E402

# Test exactly the files the user installs, without importing HA or the AstrBot SDK.
DIST = TemporaryDirectory()
unittest.addModuleCleanup(DIST.cleanup)
BASE = Path(DIST.name)
with ZipFile(build(BASE / "plugin.zip")) as archive:
    archive.extractall(BASE)
sys.path.insert(0, str(BASE))
unittest.addModuleCleanup(sys.path.remove, str(BASE))
from astrbot_plugin_automaa.queries import Caller, Queries  # noqa: E402

PRIVATE = Caller("aiocqhttp", "10000", "10001", "private")
GROUP = Caller("aiocqhttp", "10000", "10001", "group", "10002")
CONFIG = {"bot_id": "10000", "users": ["10001"], "groups": ["10002"]}


class PackageTests(unittest.TestCase):
    def test_archive_contents(self):
        with ZipFile(BASE / "plugin.zip") as archive:
            files = {
                "main.py",
                "queries.py",
                "notifications.py",
                "receiver.py",
                "verify_webhook.py",
                "messages.py",
                "metadata.yaml",
                "_conf_schema.json",
                "README.md",
                "demo.json",
                "automaa_status/__init__.py",
            }
            self.assertCountEqual(archive.namelist(), [f"{NAME}/{file}" for file in files])
            for file, source in (
                ("verify_webhook.py", "examples"),
                ("messages.py", "automaa_watch"),
            ):
                self.assertEqual(
                    archive.read(f"{NAME}/{file}"), (ROOT / source / file).read_bytes()
                )
            for path in ("automaa_status/__init__.py", "demo.json"):
                self.assertEqual(archive.read(f"{NAME}/{path}"), (COMPONENT / path).read_bytes())


class QueriesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.path = Path(self.temp) / "status.json"
        self.bot = Queries(CONFIG, self.path)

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
        data = json.loads((BASE / NAME / "demo.json").read_text())
        data["history"][0].update(stepSummary="PRIVATE", reason="PRIVATE")
        del data["history"][0]["unconfirmedSteps"]
        self.path.write_text(json.dumps({"status": data, "device": {"name": "PRIVATE"}}))
        answer = await bot.answer(PRIVATE, "MAA 上次")
        self.assertIn("未确认 未知", answer)
        self.assertNotIn("PRIVATE", answer)
        self.assertNotIn("模拟", answer)
        self.assertIn("05-29", answer)
        self.assertNotIn(data["plans"][0]["id"], answer)
