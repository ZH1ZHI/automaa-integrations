"""Exercise only random loopback ports, packaged plugins and synthetic client protocols."""

import asyncio
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from aiohttp import ClientSession, web

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dist/automaa-watch.pyz"), str(ROOT / "tests")]
from tls_fixture import HOST, local_only  # noqa: E402

sys.addaudithook(local_only)
from automaa_status import InvalidStatus  # noqa: E402
from automaa_status.ecosystem import Observation  # noqa: E402
from automaa_status.mxu import read_mxu  # noqa: E402

from automaa_watch.collect import sample  # noqa: E402
from automaa_watch.wpf import Ingress, Listener  # noqa: E402

os.environ.update(
    HTTP_PROXY="http://reject.invalid", HTTPS_PROXY="http://reject.invalid", NO_PROXY=""
)


class Loopback(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        with ZipFile(ROOT / "dist/astrbot_plugin_automaa.zip") as z:
            z.extractall(self.root)
        sys.path.insert(0, str(self.root))
        self.addCleanup(sys.path.remove, str(self.root))
        self.hits = []
        self.payload = {"instances": {}, "cached_adb_devices": [{"address": "private"}]}
        self.ws = None
        self.ws_open = asyncio.Event()
        self.redirect = set()
        self.reject = False
        self.app = web.Application()
        self.app.router.add_route("*", "/{tail:.*}", self.request)
        runner = web.AppRunner(self.app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, HOST, 0)
        await site.start()
        self.port = runner.addresses[0][1]

    async def request(self, request):
        self.hits.append(
            (
                request.method,
                request.path,
                request.headers.get("Authorization"),
                request.headers.get("Cookie"),
            )
        )
        if request.path in self.redirect:
            return web.Response(
                status=302, headers={"Location": f"http://{HOST}:{self.port}/forbidden"}
            )
        if request.path == "/api/maa/state":
            if self.reject:
                return web.Response(status=503)
            return web.json_response(self.payload)
        if request.path == "/api/ws":
            self.ws = web.WebSocketResponse()
            await self.ws.prepare(request)
            self.ws_open.set()
            async for _ in self.ws:
                raise AssertionError("client sent data")
            return self.ws
        return web.Response(status=400)

    async def asyncTearDown(self):
        for method, path, authorization, cookie in self.hits:
            self.assertIn(path, ("/api/maa/state", "/api/ws"))
            self.assertEqual((method, authorization, cookie), ("GET", None, None))

    async def test_packaged_plugin_direct_mxu_and_failure(self):
        from astrbot_plugin_automaa.queries import Caller, Queries

        cfg = {
            "bot_id": "10000",
            "users": ["10001"],
            "extra_sources": ["mxu"],
            "mxu_port": self.port,
            "source": "off",
        }
        bot = Queries(cfg, self.root / "status.json")
        self.addAsyncCleanup(bot.close)
        who = Caller("aiocqhttp", "10000", "10001", "private")
        texts = await asyncio.gather(*(bot.answer(who, "MAA 终末地 状态") for _ in range(30)))
        self.assertTrue(all("无实例" in s and "private" not in s for s in texts))
        self.assertEqual(len(self.hits), 1)
        self.reject = True
        self.assertIn("不可用", await bot.answer(who, "MAA 状态"))
        self.reject = False
        self.redirect = {"/api/maa/state"}
        with self.assertRaises(InvalidStatus):
            await asyncio.to_thread(read_mxu, self.port)
        self.assertEqual(len(self.hits), 3)

    async def test_websocket_coalesces_refreshes_and_does_not_supply_status(self):
        snapshots = asyncio.Queue()
        task = asyncio.create_task(sample(self.port, 30, False, True, snapshots.put_nowait))
        try:
            await asyncio.wait_for(self.ws_open.wait(), 3)
            self.assertEqual((await asyncio.wait_for(snapshots.get(), 3)).state, "no_instance")
            await asyncio.sleep(0.6)
            while not snapshots.empty():
                snapshots.get_nowait()
            n = len(self.hits)
            await self.ws.send_str("not json")
            await self.ws.send_json({"type": "log", "payload": "private"})
            await asyncio.sleep(0.5)
            self.assertEqual(len(self.hits), n)
            self.payload = {
                "instances": {
                    "private": {
                        "is_running": True,
                        "connected": True,
                        "task_run_state": {
                            "statuses": {"t": "running"},
                            "overall_status": "Running",
                            "pending_task_ids": [3],
                            "current_task_index": 0,
                            "mappings": {"3": "t"},
                        },
                    }
                }
            }
            for _ in range(50):
                await self.ws.send_json(
                    {
                        "type": "state-changed",
                        "payload": {"instance_id": "private", "state": "idle"},
                    }
                )
            obs = await asyncio.wait_for(snapshots.get(), 3)
            self.assertEqual((obs.state, obs.position), ("running", 1))
            self.assertNotIn(b"private", obs.encode())
            await asyncio.sleep(0.5)
            self.assertEqual(len(self.hits), n + 1)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_websocket_redirect_blocked_and_polling_continues(self):
        self.redirect = {"/api/ws"}
        snapshots = asyncio.Queue()
        task = asyncio.create_task(sample(self.port, 1, False, True, snapshots.put_nowait))
        try:
            for _ in range(2):
                await asyncio.wait_for(snapshots.get(), 3)
            self.assertIn("/api/ws", [path for _, path, _, _ in self.hits])
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_wpf_receipt_not_task_success(self):
        user = "synthetic-user"
        device = "synthetic-device"
        body = {"user": user, "device": device}
        token = "synthetic-private-test-token"
        key = {"Authorization": f"Bearer {token}"}
        observations = []
        server = self.enterContext(Listener(0, Ingress(user, device, token), observations.append))
        url = f"http://{HOST}:{server.server_address[1]}/maa/"
        async with ClientSession(trust_env=False) as client:

            async def post(path, data, headers=None, status=200):
                task = asyncio.create_task(asyncio.to_thread(server.handle_request))
                async with client.post(
                    url + path, json=data, headers=headers, allow_redirects=False
                ) as response:
                    self.assertEqual(response.status, status)
                    result = await response.json()
                await asyncio.wait_for(task, 2)
                return result

            for path, data, headers in (
                ("getTask", {}, None),
                ("getTask", body, {"Host": "evil.invalid"}),
                ("getTask", body, {"Origin": "http://example.invalid"}),
                ("reportStatus", body, None),
                ("webhook", {"event": "notice"}, None),
                ("webhook", {"event": "start"}, key),
                ("start", body, key),
            ):
                self.assertEqual(await post(path, data, headers, 400), {})
            await post("webhook", {"title": "x", "content": "x" * 65536}, key, 413)
            self.assertEqual(observations, [])
            self.assertEqual(
                await post("getTask", dict(body, tasks=[{"type": "CaptureImage"}])), {"tasks": []}
            )
            self.assertEqual(observations[-1].state, "polling")
            await post(
                "reportStatus", dict(body, task="private", status="SUCCESS", payload="private")
            )
            self.assertEqual(observations[-1].outcome, "acknowledged")
            await post("webhook", {"title": "private", "content": "private"}, key)
            self.assertEqual(observations[-1].outcome, "notice")
            await post("getTask", body)
            self.assertIsNotNone(observations[-1].notice_at)
            for value in observations:
                self.assertNotIn(b"private", value.encode())
                self.assertNotIn(b"synthetic", value.encode())
                self.assertNotIn(value.outcome, ("failed", "completed"))
                self.assertEqual(Observation.decode(value.encode(), "maa-wpf"), value)
                self.assertIsNone(value.problem(datetime.now(timezone.utc)))


if __name__ == "__main__":
    unittest.main()
