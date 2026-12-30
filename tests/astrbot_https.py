"""Run the installed AstrBot pairing command and query client against loopback only."""

import asyncio
import inspect
import json
import os
import stat
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from tls_fixture import CODE, HOST, TOKEN, contexts, local_only  # noqa: E402

PACKAGE = "astrbot_plugin_automaa"
COOKIE = f"__Host-AutoMAA={TOKEN}"
GUARD = f"""
import runpy, sys
HOST={HOST!r}
{inspect.getsource(local_only)}
sys.addaudithook(local_only)
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class Pairing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        with ZipFile(ROOT / "dist" / f"{PACKAGE}.zip") as archive:
            archive.extractall(self.root / "data/plugins")
        self.plugin = self.root / "data/plugins" / PACKAGE
        self.home = self.root / "data/plugin_data" / PACKAGE
        self.session = self.home / "query.session.json"
        self.assertTrue((self.plugin / "pairing.py").is_file(), "ZIP lacks the pairing command")
        self.ca = self.root / "ca.pem"
        server, _, pem = await asyncio.to_thread(contexts, self.root)
        self.ca.write_text(pem)
        self.status = json.loads((self.plugin / "demo.json").read_bytes())
        self.calls = []
        self.mode = "ok"
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self.mac)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, HOST, 0, ssl_context=server).start()
        self.origin = f"https://{HOST}:{runner.addresses[0][1]}"
        self.pair = ("pair", "--origin", self.origin, "--code-stdin")

    async def mac(self, request):
        self.calls.append((request.method, request.path))
        self.assertTrue(request.secure)
        self.assertEqual(request.headers["Origin"], self.origin)
        self.assertEqual(request.headers["X-AutoMAA"], "1")
        if request.path == "/api/v1/pair":
            self.assertNotIn("Cookie", request.headers)
            self.assertEqual(await request.json(), {"name": "AutoMAA AstrBot", "code": CODE})
            response = web.json_response({})
            response.headers.add(
                "Set-Cookie", COOKIE + "; Secure; HttpOnly; Path=/; SameSite=Strict"
            )
            response.headers.add("Set-Cookie", "other=never-return; Secure; Path=/")
            return response
        self.assertEqual(request.headers.get("Cookie"), COOKIE)
        if self.mode == "revoked":
            return web.Response(status=401, text="private-response")
        if self.mode == "down":
            return web.Response(status=503, text="private-response")
        if request.path == "/api/v1/logout":
            self.assertEqual(await request.json(), {})
            return web.json_response({})
        if request.path.startswith("/api/v1/reports/"):
            self.assertEqual(request.method, "GET")
            self.assertEqual(
                request.path, "/api/v1/reports/" + self.status["history"][0]["id"].lower()
            )
            if self.mode == "report-gone":
                return web.Response(status=404, text="private-response")
            if self.mode == "report-redirect":
                raise web.HTTPFound("/unexpected")
            if self.mode == "report-revoked":
                return web.Response(status=401, text="private-response")
            if self.mode == "report-oversized":
                return web.Response(body=b" " * 2_000_001)
            return web.json_response(self.report)
        self.assertEqual(request.path, "/api/v1/status")
        if self.mode == "redirect":
            raise web.HTTPFound("/unexpected")
        if self.mode == "oversized":
            return web.Response(body=b" " * 2_000_001)
        if self.mode == "slow":
            await asyncio.sleep(7)
        self.status["generatedAt"] = datetime.now(timezone.utc).isoformat()
        return web.json_response(
            {"status": self.status, "device": {"canControl": self.mode == "control"}}
        )

    async def invoke(self, *args, trust=True, expected=0, code=CODE):
        env = {"HOME": str(self.root), "PATH": os.defpath}
        if trust:
            env["SSL_CERT_FILE"] = str(self.ca)
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-I", "-B", "-c", GUARD, self.plugin / "pairing.py", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            env=env,
            input=code + "\n",
            timeout=15,
        )
        output = result.stdout + result.stderr
        for secret in (TOKEN, CODE, self.origin, "private-response", "Traceback", str(self.home)):
            self.assertNotIn(secret, output)
        self.assertEqual(result.returncode, expected, output)
        return output

    async def test_pair_revoke_and_repair(self):
        await self.invoke(*self.pair, trust=False, expected=2)
        await self.invoke(*self.pair, code="bad", expected=2)
        await self.invoke("pair", "--origin", "http://127.0.0.1", "--code-stdin", expected=2)
        await self.invoke("pair", "--origin", self.origin, expected=2)
        self.assertEqual(self.calls, [])
        await self.invoke(*self.pair)
        self.assertEqual(stat.S_IMODE(self.session.stat().st_mode), 0o600)
        self.assertNotIn(CODE, self.session.read_text())
        await self.invoke(*self.pair, expected=2)
        self.assertEqual(self.calls, [("POST", "/api/v1/pair"), ("GET", "/api/v1/status")])
        self.mode = "down"
        await self.invoke("logout", expected=2)
        self.assertTrue(self.session.exists())
        self.mode = "revoked"
        await self.invoke("logout")
        self.assertFalse(self.session.exists())
        self.mode = "ok"
        await self.invoke(*self.pair)
        await self.invoke("logout")
        self.assertFalse(self.session.exists())
        self.assertEqual(self.calls[-1], ("POST", "/api/v1/logout"))

    async def test_malformed_token_is_not_a_confirmed_revocation(self):
        await self.invoke(*self.pair)
        doc = json.loads(self.session.read_text())
        doc["token"] = "truncated"
        self.session.write_text(json.dumps(doc))
        await self.invoke("logout", expected=2)
        self.assertTrue(self.session.exists())
        self.assertEqual(len(self.calls), 2)

    async def test_failed_validation_revokes_only_the_new_pairing(self):
        for mode in ("control", "redirect", "oversized"):
            self.mode = mode
            self.calls.clear()
            with self.subTest(mode=mode):
                await self.invoke(*self.pair, expected=2)
                self.assertFalse(self.session.exists())
                self.assertEqual(
                    self.calls,
                    [
                        ("POST", "/api/v1/pair"),
                        ("GET", "/api/v1/status"),
                        ("POST", "/api/v1/logout"),
                    ],
                )

    async def test_only_private_report_can_read_beta8_details(self):
        sys.path.insert(0, str(self.plugin.parent))
        self.addCleanup(sys.path.remove, str(self.plugin.parent))
        from astrbot_plugin_automaa.queries import Caller, Queries

        who = Caller("aiocqhttp", "10000", "10001", "private")
        group = Caller("aiocqhttp", "10000", "10001", "group", "10002")
        config = {
            "source": "https",
            "bot_id": who.bot,
            "users": [who.user],
            "groups": [group.group],
        }
        bot = Queries(config, self.home / "status.json")
        self.addAsyncCleanup(bot.close)
        self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(self.ca)))
        pair = json.loads((ROOT / "tests/fixtures/automaa-v1-report.json").read_bytes())
        self.status, self.report = pair["status"], pair["report"]
        row = self.status["history"][0]
        row["startedAt"] = row["updatedAt"] = (
            datetime.now(timezone.utc) - timedelta(seconds=20)
        ).isoformat()
        await self.invoke(*self.pair)
        self.calls.clear()
        self.assertIn("私聊", await bot.answer(group, "MAA 报告图"))
        self.assertFalse(self.calls)
        self.assertIn("有提醒", await bot.answer(who, "MAA 异常"))
        status = ("GET", "/api/v1/status")
        report = ("GET", "/api/v1/reports/" + row["id"].lower())
        self.assertEqual(self.calls, [status])
        for mode, word in (
            ("ok", "MaaTools"),
            ("report-gone", "不可用"),
            ("report-redirect", "格式异常"),
            ("report-oversized", "格式异常"),
            ("report-revoked", "失效"),
            ("control", "控制权限"),
        ):
            self.calls.clear()
            self.mode = mode
            text = await bot.answer(who, "MAA 报告")
            self.assertEqual(self.calls, [status] if mode == "control" else [status, report])
            self.assertIn(word, text)
            self.assertEqual("MaaTools" in text, mode == "ok")
            for private in (
                self.origin,
                TOKEN,
                "private-response",
                row["id"].lower(),
                row["reason"],
            ):
                self.assertNotIn(private, text)

    async def test_beta8_reports_in_installed_private_query_client(self):
        sys.path.insert(0, str(self.plugin.parent))
        self.addCleanup(sys.path.remove, str(self.plugin.parent))
        from astrbot_plugin_automaa.queries import Caller, Queries

        who = Caller("aiocqhttp", "10000", "10001", "private")
        stranger = Caller("aiocqhttp", "10000", "10003", "private")
        config = {"source": "https", "bot_id": who.bot, "users": [who.user]}
        bot = Queries(config, self.home / "status.json")
        self.addAsyncCleanup(bot.close)
        self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(self.ca)))
        samples = json.loads((ROOT / "tests/fixtures/automaa-v1-reports-beta8.json").read_bytes())
        self.status = samples["complete"]["envelope"]["status"]
        await self.invoke(*self.pair)
        expected = {
            "complete": "固源岩 × 4",
            "partial": "作战待确认",
            "warning": "已完成，有提醒",
            "carried": "沿用上次 1 个账号",
            "missing": "本次没有报告详情",
            "evicted": "本次报告已不可用",
            "revoked": "失效",
        }
        self.assertEqual(samples.keys(), expected.keys())
        for case, marker in expected.items():
            with self.subTest(case=case):
                self.calls.clear()
                sample = samples[case]
                self.status = sample["envelope"]["status"]
                self.report = sample.get("report")
                self.mode = {401: "report-revoked", 404: "report-gone"}.get(sample["code"], "ok")
                self.assertIsNone(await bot.answer(stranger, "MAA 报告 1"))
                self.assertFalse(self.calls)
                text = await bot.answer(who, "MAA 报告 1")
                row = self.status["history"][0]
                reads = [("GET", "/api/v1/status")]
                if row["hasReport"]:
                    reads.append(("GET", "/api/v1/reports/" + row["id"].lower()))
                self.assertEqual(self.calls, reads)
                self.assertIn(marker, text)
                for field in ("未知活动票", TOKEN, self.origin, row["id"], row["planID"]):
                    self.assertNotIn(field.lower(), text.lower())

    async def test_private_advice_one_read_no_stale_advice_after_disconnect(self):
        sys.path.insert(0, str(self.plugin.parent))
        self.addCleanup(sys.path.remove, str(self.plugin.parent))
        from astrbot_plugin_automaa.queries import Caller, Queries

        who = Caller("aiocqhttp", "10000", "10001", "private")
        other = Caller("aiocqhttp", "10000", "10003", "private")
        config = {"source": "https", "bot_id": who.bot, "users": [who.user]}
        bot = Queries(config, self.home / "status.json")
        self.addAsyncCleanup(bot.close)
        self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(self.ca)))
        await self.invoke(*self.pair)
        now = datetime.now(timezone.utc)
        self.status.update(active=None, busy=False)
        first, second = self.status["plans"]
        first.update(nextRunAt=(now + timedelta(hours=3)).isoformat())
        first["sanity"][0].update(current=123, observedAt=now.isoformat())
        second.update(nextRunAt=(now + timedelta(minutes=9)).isoformat())
        self.assertIsNone(await bot.answer(other, "MAA 上号"))
        for mode, expected in (
            ("ok", ("10 分钟内有计划", "实测 123/135")),
            ("down", ("无法获取", "无法获取")),
            ("revoked", ("配对已失效", "配对已失效")),
            ("control", ("控制权限", "控制权限")),
            ("ok", ("10 分钟内有计划", "理智偏高")),
        ):
            self.mode = mode
            previous = len(self.calls)
            replies = await asyncio.gather(
                *(bot.answer(who, cmd) for cmd in ("MAA 上号", "MAA 出门 1"))
            )
            self.assertEqual(self.calls[previous:], [("GET", "/api/v1/status")])
            for text, key in zip(replies, expected, strict=True):
                self.assertIn(key, text)
                for value in ("上次记录", "private-response", self.origin, TOKEN):
                    self.assertNotIn(value, text)
                if mode != "ok":
                    self.assertNotIn("理智偏高", text)
                    self.assertNotIn("10 分钟内有计划", text)
        self.assertEqual(len(self.calls), 7)

    async def test_queries_timeout_recovery_and_live_revocation(self):
        sys.path.insert(0, str(self.plugin.parent))
        self.addCleanup(sys.path.remove, str(self.plugin.parent))
        from astrbot_plugin_automaa.queries import Caller, Queries

        who = Caller("aiocqhttp", "10000", "10001", "private")
        config = {"source": "https", "bot_id": who.bot, "users": [who.user]}
        bot = Queries(config, self.home / "status.json")
        self.addAsyncCleanup(bot.close)
        await self.invoke(*self.pair)
        self.assertIn("证书", await bot.answer(who, "MAA 状态"))
        self.assertEqual(len(self.calls), 2)
        self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(self.ca)))
        self.assertIn("在线", await bot.answer(who, "MAA 状态"))
        self.mode = "slow"
        start = asyncio.get_running_loop().time()
        answer = await asyncio.wait_for(bot.answer(who, "MAA 状态"), timeout=6.5)
        self.assertGreaterEqual(asyncio.get_running_loop().time() - start, 4.9)
        self.assertIn("上次记录", answer)
        self.assertNotIn("在线", answer)
        self.mode = "ok"
        self.status["active"]["progress"] = 0.57
        self.assertIn("57%", await bot.answer(who, "MAA 状态"))
        for mode, marker in (
            ("redirect", "无效"),
            ("oversized", "无效"),
            ("control", "只读"),
            ("revoked", "配对"),
        ):
            self.mode = mode
            text = await bot.answer(who, "MAA 状态")
            self.assertIn(marker, text)
            self.assertNotIn("57%", text)
            self.assertNotIn("private-response", text)
        self.assertEqual(self.calls[2:], [("GET", "/api/v1/status")] * 7)
        await self.invoke("logout")
        self.assertIn("配对", await bot.answer(who, "MAA 状态"))
        self.mode = "ok"
        await self.invoke(*self.pair)
        self.assertIn("在线", await bot.answer(who, "MAA 状态"))


if __name__ == "__main__":
    sys.addaudithook(local_only)
    unittest.main()
