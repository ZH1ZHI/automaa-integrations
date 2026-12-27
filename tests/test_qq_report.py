"""Exercise the installed plugin's private report boundary."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from plugin_fixture import install_plugin

BASE = install_plugin() / "astrbot_plugin_automaa"
from astrbot_plugin_automaa.automaa_status.remote import Response  # noqa: E402

from astrbot_plugin_automaa import pairing  # noqa: E402
from astrbot_plugin_automaa.queries import Caller, Queries  # noqa: E402

USER = Caller("aiocqhttp", "10000", "10001", "private")
OTHER = Caller("aiocqhttp", "10000", "10003", "private")
GROUP = Caller("aiocqhttp", "10000", "10001", "group", "10002")
CONFIG = dict(bot_id="10000", users=["10001"], groups=["10002"])
SESSION = pairing.Session("https://example.invalid", "A" * 43 + "=")


def snapshot(age=0):
    doc = json.loads((BASE / "demo.json").read_bytes())
    doc["generatedAt"] = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()
    doc["history"][0].update(
        outcome="completed",
        hasReport=True,
        needsAttention=True,
        failedSteps=0,
        unconfirmedSteps=0,
        reason="private-reason",
        stepSummary="private-reason",
    )
    return doc


def wire(doc):
    return Response(200, json.dumps({"device": {"canControl": False}, "status": doc}).encode())


def payload():
    row = dict(
        number=1,
        server="简中服 · 官服",
        total=2,
        resolved=2,
        tasks=["理智作战"],
        alerts=["连接异常，请检查网络和 MaaTools"],
        battles=["1-7 × 3"],
        drops=[dict(name="固源岩", quantity=3)],
        sanity=dict(current=18, maximum=135, fullAt="2026-05-29T06:13:00Z"),
    )
    return Response(200, json.dumps(dict(carried=0, commonTasks=[], accounts=[row])).encode())


class QQReport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "status.json"
        self.device = self.enterContext(patch.object(pairing, "read_session", return_value=SESSION))
        self.exchange = self.enterContext(patch.object(pairing, "exchange", new_callable=AsyncMock))

    def queries(self, mode):
        q = Queries(dict(CONFIG, source=mode, account_aliases=["2 1 private-alias"]), self.path)
        self.addAsyncCleanup(q.close)
        return q

    async def test_demo_names_are_distinct_and_do_not_use_current_aliases(self):
        q = self.queries("demo")
        for command in ("MAA 报告", "/maa 报告图", "MAA 报告 2", "MAA AutoMAA 报告 方案 2"):
            text = await q.answer(USER, command)
            self.assertIn("【模拟】", text)
            self.assertIn("MAA 报告 · 方案 2", text)
            self.assertIn("未确认", text)
            self.assertIn("已处理 0/1 步", text)
            self.assertNotIn("private", text)
        second = await q.answer(USER, "MAA 报告图 1")
        self.assertIn("方案 1", second)
        self.assertIn("固源岩", second)
        self.assertIn("结束理智", second)
        self.assertNotIn("MAA 报告 ·", await q.answer(USER, "MAA 上次"))
        self.assertIn("报告", await q.answer(USER, "MAA 菜单"))
        self.device.assert_not_called()
        self.exchange.assert_not_called()

    async def test_image_preserves_account_alerts_and_historical_sanity(self):
        from astrbot_plugin_automaa import run_report
        from astrbot_plugin_automaa.cards import report_card

        q = self.queries("demo")
        data = await run_report.read(q, USER, None)
        image = report_card(data)
        self.assertEqual(image.title, "MAA 报告")
        self.assertTrue(image.demo)
        self.assertIn("待确认", image.text())
        self.assertEqual(image.rows[0].sign, "🟡")
        self.assertEqual(image.top.sign, "🟡")
        finished = report_card(await run_report.read(q, USER, 1))
        self.assertIn("固源岩", finished.text())
        self.assertIn("结束理智", finished.text())
        self.assertEqual(finished.top.sign, "🟢")
        self.assertNotIn("private", finished.text())

    async def test_allowlist_group_and_input_before_io(self):
        q = self.queries("https")
        self.assertIsNone(await q.answer(OTHER, "MAA 报告"))
        self.assertIn("私聊", await q.answer(GROUP, "MAA 报告图 1"))
        for suffix in (
            "0",
            "001",
            "9/../../command",
            "https://bad.invalid",
            "1000000",
            "12345678-1234-1234-1234-123456789abc",
            "1\nMAA 订阅",
            "-1",
            "1 2",
        ):
            self.assertNotIn("MAA 报告 ·", await q.answer(USER, "MAA 报告 " + suffix))
        self.device.assert_not_called()
        self.exchange.assert_not_called()

    async def test_summary_only_for_file_and_stale_snapshot(self):
        q = self.queries("file")
        self.path.write_text(json.dumps(snapshot()))
        reply = await q.answer(USER, "MAA 报告")
        self.assertIn("本地", reply)
        self.assertIn("有提醒", reply)
        self.assertNotIn("固源岩", reply)
        self.path.write_text(json.dumps(snapshot(610)))
        self.assertIn("过期", await q.answer(USER, "MAA 报告"))
        self.device.assert_not_called()
        self.exchange.assert_not_called()

    async def test_status_and_digest_never_download_report(self):
        from astrbot_plugin_automaa.brief import collect, digest

        q = self.queries("https")
        self.exchange.return_value = wire(snapshot())
        for msg in ("MAA 1", "MAA 异常", "MAA 上次", "MAA 9", "MAA 历史"):
            self.assertIsNotNone(await q.answer(USER, msg))
        self.assertIn("日报", digest(await collect(q)))
        self.assertTrue(all(c.args[1].endswith("/status") for c in self.exchange.await_args_list))

    async def test_verified_request_and_no_cache_on_404(self):
        q = self.queries("https")
        doc = snapshot()
        self.exchange.side_effect = [
            wire(doc),
            payload(),
            wire(doc),
            Response(404, b"private server info"),
        ]
        text = await q.answer(USER, "MAA 报告")
        for part in (
            "MAA 报告 · 方案 2",
            "账号 1 · 官服",
            "已处理 2/2 步",
            "连接异常",
            "MaaTools",
            "固源岩 × 3",
            "1-7 × 3",
            "18/135",
            "有提醒",
        ):
            self.assertIn(part, text)
        self.assertNotIn("private", text)
        self.assertNotIn("【模拟】", text)
        self.assertNotIn("成功", text)
        self.assertIn("连接异常\n请检查网络和 MaaTools", text)
        self.assertNotIn("\nMaaTools", text)
        self.assertNotIn(doc["history"][0]["id"].lower(), text)
        missing = await q.answer(USER, "MAA 报告")
        self.assertIn("不可用", missing)
        self.assertIn("有提醒", missing)
        self.assertNotIn("固源岩", missing)
        self.assertNotIn("private", missing)
        self.assertEqual(self.exchange.await_count, 4)
        self.assertIsNone(q.last)

    async def test_report_checks_its_own_age_limit_and_never_rewinds(self):
        q = self.queries("https")
        q.max_age = 86400
        self.exchange.side_effect = [
            wire(snapshot(301)),
            wire(snapshot(-90)),
            wire(snapshot()),
            payload(),
            wire(snapshot(5)),
        ]
        self.assertIn("过期", await q.answer(USER, "MAA 报告"))
        self.assertIn("时钟", await q.answer(USER, "MAA 报告"))
        self.assertIn("固源岩", await q.answer(USER, "MAA 报告"))
        self.assertIn("时钟", await q.answer(USER, "MAA 报告"))
        self.assertEqual(self.exchange.await_count, 5)

    async def test_never_send_expired_data_after_validation_or_rendering(self):
        from astrbot_plugin_automaa import run_report

        q = self.queries("https")
        q.max_age = 1
        doc = snapshot()
        stamp = datetime.fromisoformat(doc["generatedAt"])
        self.exchange.side_effect = [wire(doc), payload()]
        with patch.object(run_report, "datetime") as clock:
            clock.now.side_effect = [stamp, stamp, stamp + timedelta(seconds=2)]
            text = await q.answer(USER, "MAA 报告")
        self.assertIn("过期", text)
        self.assertNotIn("固源岩", text)
        self.assertNotIn("方案 2", text)

    async def test_newer_status_during_image_render_invalidates_delayed_reply(self):
        from astrbot_plugin_automaa import run_report

        q = self.queries("https")
        self.exchange.side_effect = [wire(snapshot(15)), payload()]
        reply = await run_report.read(q, USER, None)
        self.assertIsInstance(reply, run_report.Reply)
        q.latest = datetime.now(timezone.utc)
        blocked = await reply.for_delivery(q, USER)
        self.assertIsInstance(blocked, str)
        self.assertIn("已有更新的状态", blocked)
        self.assertNotIn("固源岩", blocked)
        q.config["users"] = []
        self.assertIsNone(await reply.for_delivery(q, USER))

    async def test_hidden_names_do_not_hide_known_drops_or_leak_into_cards(self):
        from astrbot_plugin_automaa import run_report
        from astrbot_plugin_automaa.cards import report_card

        q = self.queries("https")
        body = json.loads(payload().body)
        account = body["accounts"][0]
        account.update(alerts=[], tasks=[], battles=[], sanity=None)
        account["drops"].extend(
            [dict(name="账号：测试小号", quantity=3), dict(name="龙门币", quantity=48)]
        )
        self.exchange.side_effect = [wire(snapshot()), Response(200, json.dumps(body).encode())]
        reply = await run_report.read(q, USER, None)
        for text in (reply.text(), report_card(reply).text()):
            self.assertNotIn("测试小号", text)
            self.assertIn("固源岩 × 3", text)
            self.assertIn("龙门币 × 48", text)
            self.assertIn("其他掉落", text)

    async def test_stale_source_and_session_change_fail_closed(self):
        q = self.queries("https")
        self.exchange.side_effect = [wire(snapshot(601)), wire(snapshot()), payload()]
        self.assertIn("过期", await q.answer(USER, "MAA 报告"))
        self.assertEqual(self.exchange.await_count, 1)
        self.device.side_effect = [
            SESSION,
            SESSION,
            pairing.Session(SESSION.origin, "B" * 43 + "="),
        ]
        text = await q.answer(USER, "MAA 报告")
        self.assertNotIn("固源岩", text or "")
        self.assertNotIn("已处理", text or "")
        self.assertEqual(self.exchange.await_count, 3)

    async def test_revoke_recipient_during_either_request(self):
        for stage in ("status", "report"):
            q = self.queries("https")

            async def send(method, url, *args, stage=stage, q=q):
                first = url.endswith("/status")
                if (stage == "status") == first:
                    q.config["users"] = []
                return wire(snapshot()) if first else payload()

            self.exchange.reset_mock()
            self.exchange.side_effect = send
            self.assertIsNone(await q.answer(USER, "MAA 报告"))
            self.assertEqual(self.exchange.await_count, 1 if stage == "status" else 2)
