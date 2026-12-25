"""End-to-end test of the built zipapp against two temporary HTTPS servers."""

import asyncio
import hashlib
import hmac
import inspect
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from tls_fixture import CODE, HOST, TOKEN, contexts, local_only  # noqa: E402

APP = ROOT / "dist/automaa-watch.pyz"
GUARD = f"""
import runpy, sys
HOST={HOST!r}
{inspect.getsource(local_only)}
sys.addaudithook(local_only)
sys.argv.pop(0)
runpy.run_path(sys.argv[0],run_name="__main__")
"""
SECRET = "dummy-shared-key"
HOOK_PATH = "/hook?key=dummy-route"
COOKIE = f"__Host-AutoMAA={TOKEN}"


class WebhookTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ca = self.root / "ca.pem"
        self.server, _, pem = await asyncio.to_thread(contexts, self.root)
        self.ca.write_text(pem)
        self.status = json.loads((ROOT / "custom_components/automaa/demo.json").read_bytes())
        self.status["plans"][1]["name"] = "private-name"
        self.status["active"]["task"] = "private-task"
        self.session = self.root / "private" / "watch.session.json"
        self.mode = "ok"
        self.http = 204
        self.mac_requests = []
        self.hooks = []
        self.origin = await self.serve(self.mac)
        self.receiver = await self.serve(self.receive)
        self.pair = ("pair", "--origin", self.origin, "--session", self.session, "--code-stdin")
        self.watch = (
            "watch",
            "--once",
            "--session",
            self.session,
            "--send",
            "--state-dir",
            "queue",
        )
        self.logout = ("logout", "--session", self.session)

    async def serve(self, handler):
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", handler)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, HOST, 0, ssl_context=self.server).start()
        return f"https://{HOST}:{runner.addresses[0][1]}"

    async def mac(self, request):
        self.mac_requests.append(
            (request.method, request.path, request.headers, await request.read())
        )
        if request.path == "/api/v1/pair":
            return web.json_response(
                {}, headers={"Set-Cookie": COOKIE + "; Secure; HttpOnly; Path=/; SameSite=Strict"}
            )
        if request.path == "/api/v1/logout":
            return web.json_response({})
        if request.path != "/api/v1/status":
            return web.Response(status=404)
        if self.mode == "revoked":
            return web.Response(status=401, text="private-response")
        if self.mode == "redirect":
            raise web.HTTPTemporaryRedirect(self.receiver + "/trap")
        self.status["generatedAt"] = datetime.now(UTC).isoformat()
        return web.json_response(
            {"device": {"canControl": self.mode == "control"}, "status": self.status}
        )

    async def receive(self, request):
        self.hooks.append((request.method, request.raw_path, request.headers, await request.read()))
        if self.http == 307:
            raise web.HTTPTemporaryRedirect(self.origin + "/trap")
        return web.Response(status=self.http)

    async def invoke(self, *args, expected=0, trust=True, signed=True):
        env = {
            "HOME": str(self.root),
            "PATH": os.defpath,
            "AUTOMAA_WEBHOOK_URL": self.receiver + HOOK_PATH,
            "AUTOMAA_WEBHOOK_SECRET": SECRET,
        }
        if not signed:
            env.pop("AUTOMAA_WEBHOOK_SECRET")
        if trust:
            env["SSL_CERT_FILE"] = str(self.ca)
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-I", "-S", "-B", "-c", GUARD, APP, *args],
            input=CODE + "\n",
            env=env,
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=12,
        )
        self.assertEqual(result.returncode, expected, result.stderr[:250])
        for secret in (TOKEN, SECRET, CODE, "dummy-route", "private-response", "Traceback"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def check_hook(self, index):
        method, path, headers, raw = self.hooks[index]
        self.assertEqual((method, path), ("POST", HOOK_PATH))
        for header in ("Cookie", "Origin", "Authorization", "X-AutoMAA"):
            self.assertNotIn(header, headers)
        for secret in (
            TOKEN,
            SECRET,
            "dummy-route",
            "private-name",
            "private-task",
            self.status["plans"][1]["id"].lower(),
        ):
            self.assertNotIn(secret, raw.decode().lower())
        msg = json.loads(raw)
        self.assertEqual(headers["Idempotency-Key"], msg["id"])
        stamp = headers["X-AutoMAA-Timestamp"]
        self.assertLess(abs(time.time() - int(stamp)), 60)
        expected = hmac.new(
            SECRET.encode(), stamp.encode() + b"." + raw, hashlib.sha256
        ).hexdigest()
        self.assertTrue(hmac.compare_digest(headers["X-AutoMAA-Signature"], "sha256=" + expected))
        return msg

    async def test_read_only_roundtrip_recovery_and_revocation(self):
        await self.invoke(*self.pair, trust=False, expected=2)
        self.assertFalse(self.mac_requests)
        await self.invoke(*self.pair)
        self.assertEqual(stat.S_IMODE(self.session.stat().st_mode), 0o600)
        self.assertEqual(
            json.loads(self.mac_requests[0][3]), {"name": "AutoMAA Webhook", "code": CODE}
        )
        self.assertNotIn("Cookie", self.mac_requests[0][2])
        await self.invoke(*self.watch)
        await self.invoke(*self.watch)
        self.assertEqual(len(self.hooks), 1)
        self.assertEqual(self.check_hook(0)["type"], "plan.review_required")
        self.mode = "revoked"
        await self.invoke(*self.watch, expected=1)
        await self.invoke(*self.watch, expected=1)
        self.assertEqual(len(self.hooks), 2)
        self.assertEqual(self.check_hook(1)["type"], "source.auth_required")
        self.mode = "ok"
        await self.invoke(*self.watch)
        self.assertEqual(self.check_hook(2)["type"], "source.recovered")
        await self.invoke(*self.logout)
        self.assertFalse(self.session.exists())
        self.assertEqual(len(self.hooks), 3)
        calls = [(method, path) for method, path, _, _ in self.mac_requests]
        self.assertEqual(
            calls,
            [("POST", "/api/v1/pair")]
            + [("GET", "/api/v1/status")] * 6
            + [("POST", "/api/v1/logout")],
        )
        for _, _, headers, _ in self.mac_requests[1:]:
            self.assertEqual(headers["Cookie"], COOKIE)
            self.assertEqual(headers["Origin"], self.origin)
            self.assertNotIn("X-AutoMAA-Signature", headers)
        content = (self.root / "queue" / "state.json").read_text()
        for secret in (TOKEN, SECRET, CODE, "dummy-route", "private-name", "private-task"):
            self.assertNotIn(secret, content)

    async def test_unexpected_control_is_revoked_without_leaving_a_session(self):
        self.mode = "control"
        result = await self.invoke(*self.pair, expected=2)
        self.assertIn("control_granted", result.stderr)
        self.assertEqual(self.mac_requests[-1][:2], ("POST", "/api/v1/logout"))
        self.assertFalse(self.session.exists())
        self.assertFalse(self.hooks)

    async def test_redirects_never_forward_credentials_and_replay_has_same_id(self):
        await self.invoke(*self.pair)
        self.mode = "redirect"
        await self.invoke(*self.watch, expected=1)
        self.assertFalse(self.hooks)
        self.mode = "ok"
        self.http = 307
        await self.invoke(*self.watch, expected=2)
        self.assertEqual(len(self.hooks), 1)
        self.assertNotIn("/trap", [r[1] for r in self.mac_requests])
        self.http = 200
        await self.invoke(*self.watch)
        self.assertEqual(self.check_hook(0), self.check_hook(1))
        self.assertEqual(len(self.hooks), 2)

    async def test_secret_removal_cannot_downgrade_a_signed_outbox(self):
        await self.invoke(*self.pair)
        await self.invoke(*self.watch)
        error = await self.invoke(*self.watch, expected=2, signed=False)
        self.assertIn("mismatch", error.stderr)
        self.assertEqual(len(self.hooks), 1)

    async def test_temporary_error_does_not_hammer_receiver_after_restart(self):
        await self.invoke(*self.pair)
        self.http = 503
        await self.invoke(*self.watch, expected=1)
        self.http = 204
        await self.invoke(*self.watch, expected=1)
        self.assertEqual(len(self.hooks), 1)
        content = json.loads((self.root / "queue" / "state.json").read_bytes())
        self.assertEqual(content["pending"], [self.check_hook(0)])
        self.assertGreater(content["retry_at"], time.time())


if __name__ == "__main__":
    sys.addaudithook(local_only)
    unittest.main()
