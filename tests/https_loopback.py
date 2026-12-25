"""Optional HTTPS transport smoke test. Allow only an ephemeral server on 127.0.0.1."""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aiohttp import web
from aiohttp.resolver import ThreadedResolver
from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from tls_fixture import CODE, HOST, TOKEN, contexts, local_only  # noqa: E402

from custom_components.automaa import transport  # noqa: E402
from custom_components.automaa.automaa_status.remote import MAX_BYTES, RemoteError  # noqa: E402


class HTTPS(unittest.IsolatedAsyncioTestCase):
    async def test_transport(self):
        # A rejected test certificate intentionally resets a TLS handshake.
        # Avoid asyncio's server-side debug traceback for that expected disconnect.
        asyncio.get_running_loop().set_debug(False)
        root = Path(self.enterContext(TemporaryDirectory()))
        server, trusted, pem = await asyncio.to_thread(contexts, root)
        fixture = json.loads((ROOT / "custom_components/automaa/demo.json").read_bytes())
        calls = []
        behaviour = "ok"

        async def handler(request):
            calls.append((request.method, request.path))
            self.assertEqual(request.headers["Origin"], origin)
            self.assertEqual(request.headers["X-AutoMAA"], "1")
            self.assertTrue(request.secure)
            if request.path == "/api/v1/pair":
                self.assertEqual(request.content_type, "application/json")
                self.assertEqual(await request.json(), {"name": "Home Assistant", "code": CODE})
                self.assertNotIn("Cookie", request.headers)
                response = web.json_response({})
                response.headers.add(
                    "Set-Cookie",
                    f"__Host-AutoMAA={TOKEN}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=7776000",
                )
                response.headers.add("Set-Cookie", "unrelated=must-not-return; Secure; Path=/")
                return response
            self.assertEqual(request.headers.get("Cookie"), "__Host-AutoMAA=" + TOKEN)
            if request.path == "/api/v1/logout":
                self.assertEqual(await request.json(), {})
                return web.json_response({})
            self.assertEqual(request.path, "/api/v1/status")
            if behaviour == "redirect":
                raise web.HTTPFound("/unexpected")
            if behaviour == "oversized":
                return web.Response(body=b" " * (MAX_BYTES + 1))
            return web.json_response({"status": fixture, "device": {"canControl": False}})

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", handler)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, HOST, 0, ssl_context=server)
        await site.start()
        origin = f"https://{HOST}:{runner.addresses[0][1]}"
        hass = HomeAssistant(str(root))
        self.addAsyncCleanup(hass.async_stop, force=True)
        # Use HA's connector and session. Trust the temporary cert in this test process only.
        # Numeric loopback requires no multicast discovery or HA network integration.
        with (
            patch.object(
                aiohttp_client, "_async_get_or_create_resolver", return_value=ThreadedResolver()
            ),
            patch.object(aiohttp_client.ssl_util, "client_context", return_value=trusted),
        ):
            client = transport.client(hass, origin)
            with self.assertRaisesRegex(RemoteError, "invalid_tls"):
                await client.pair(CODE)
            self.assertFalse(calls)
            trusted.load_verify_locations(cadata=pem)
            token = await client.pair(CODE)
            self.assertEqual(token, TOKEN)
            self.assertEqual((await client.status(token)).progress, 40)
            self.assertEqual(
                calls,
                [("POST", "/api/v1/pair"), ("GET", "/api/v1/status"), ("GET", "/api/v1/status")],
            )
            for behaviour in ["redirect", "oversized"]:
                with (
                    self.subTest(case=behaviour),
                    self.assertRaisesRegex(RemoteError, "invalid_response"),
                ):
                    await client.status(token)
            self.assertNotIn(("GET", "/unexpected"), calls)
            await client.logout(token)
            self.assertEqual(calls[-1], ("POST", "/api/v1/logout"))
            self.assertEqual(len(calls), 6)


if __name__ == "__main__":
    sys.addaudithook(local_only)
    unittest.main()
