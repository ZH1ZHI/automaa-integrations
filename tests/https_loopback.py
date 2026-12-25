"""Optional HTTPS transport smoke test. Allow only an ephemeral server on 127.0.0.1."""

import asyncio
import base64
import ipaddress
import json
import ssl
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aiohttp import web
from aiohttp.resolver import ThreadedResolver
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from custom_components.automaa import transport  # noqa: E402
from custom_components.automaa.automaa_status.remote import MAX_BYTES, RemoteError  # noqa: E402

HOST = "127.0.0.1"
TOKEN = base64.b64encode(b"\xff\xfb" * 16).decode()
CODE = "012345678912"


def local_only(event, args):
    if event in {"socket.connect", "socket.bind"} and args[1][0] != HOST:
        raise AssertionError("Non-loopback network operation")
    if event == "socket.getaddrinfo" and args[0] != HOST:
        raise AssertionError("No DNS queries in this test")


def contexts(root):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "AutoMAA local test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=10))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(HOST))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM)
    bundle = root / "loopback.pem"
    bundle.write_bytes(
        pem
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(bundle)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return server, client, pem.decode()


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
