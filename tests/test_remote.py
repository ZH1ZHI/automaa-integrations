"""Exercise the wire contract without an HA install, a socket, or a real device."""

import base64
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "automaa"
sys.path.insert(0, str(COMPONENT))
from automaa_status.remote import Client, RemoteError, Response, normalize_origin  # noqa: E402

HOST = "https://example.invalid:62480"
TOKEN = base64.b64encode(b"\xfb\xff" * 16).decode()
COOKIE = f"__Host-AutoMAA={TOKEN}"
PAIR = Response(
    200, b"{}", (COOKIE + "; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=7776000",)
)
FIXTURE = json.loads((COMPONENT / "demo.json").read_bytes())


def status(control=False, data=FIXTURE):
    return Response(
        200, json.dumps({"status": data, "device": {"name": "HA", "canControl": control}}).encode()
    )


class Contract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.send = AsyncMock()
        self.client = Client(HOST, self.send)

    def test_https_origin(self):
        self.assertEqual(
            normalize_origin(" HTTPS://Example.INVALID:443/ "), "https://example.invalid"
        )
        self.assertEqual(normalize_origin(HOST), HOST)
        for bad in [
            "",
            "http://127.0.0.1",
            "https://x:0",
            "https://x:65536",
            "https://x/a",
            "https://user@x",
            "https://x#secret",
            "https://x?",
            "https://a..b",
            "https://x:\n443",
            "https://x\\@other",
            "https://x:00080",
        ]:
            with self.subTest(bad=bad), self.assertRaises(RemoteError):
                normalize_origin(bad)

    async def test_single_pair_and_status(self):
        self.send.side_effect = [PAIR, status(), status()]
        token = await self.client.pair("012345678901")
        self.assertEqual(token, TOKEN)
        snapshot = await self.client.status(token)
        self.assertEqual(snapshot.progress, 40)
        self.assertEqual(len(snapshot.plans), 2)
        pair, check, poll = [c.args for c in self.send.await_args_list]
        self.assertEqual(pair[:2], ("POST", HOST + "/api/v1/pair"))
        self.assertEqual(pair[3], {"code": "012345678901", "name": "Home Assistant"})
        self.assertNotIn("Cookie", pair[2])
        for request in (pair, check, poll):
            self.assertEqual(request[2]["X-AutoMAA"], "1")
            self.assertEqual(request[2]["Origin"], HOST)
        self.assertEqual(check, poll)
        self.assertEqual(poll[:2], ("GET", HOST + "/api/v1/status"))
        self.assertEqual(poll[2]["Cookie"], COOKIE)
        self.assertIsNone(poll[3])

    async def test_standalone_pairing_has_a_distinct_device_name(self):
        self.send.side_effect = [PAIR, status()]
        await self.client.pair("012345678901", name="AutoMAA Webhook")
        self.assertEqual(self.send.await_args_list[0].args[3]["name"], "AutoMAA Webhook")

    async def test_invalid_input_or_cookie(self):
        for bad in ["123", "abcdefghijkl", "１２３４５６７８９０１２", "012345678 901"]:
            with self.assertRaisesRegex(RemoteError, "invalid_code"):
                await self.client.pair(bad)
        with self.assertRaisesRegex(RemoteError, "invalid_auth"):
            await self.client.status(TOKEN + "\r\nextra: header")
        self.send.assert_not_awaited()
        for cookies in [
            (),
            (COOKIE,),
            (PAIR.cookies[0] + "; Domain=example.invalid",),
            PAIR.cookies * 2,
        ]:
            self.send.return_value = Response(200, b"{}", cookies)
            with self.assertRaisesRegex(RemoteError, "invalid_response"):
                await self.client.pair("123456789012")

    async def test_no_control_or_ambiguous_access(self):
        for value in [True, None, 0, "false"]:
            self.send.reset_mock()
            self.send.side_effect = [PAIR, status(value), Response(200, b"{}")]
            with self.assertRaises(RemoteError) as cm:
                await self.client.pair("012345678901")
            self.assertEqual(
                str(cm.exception), "control_granted" if value is True else "invalid_response"
            )
            self.assertEqual(self.send.await_count, 3)
            method, url, headers, body = self.send.await_args.args
            self.assertEqual(
                (method, url, headers["Cookie"], body),
                ("POST", HOST + "/api/v1/logout", COOKIE, {}),
            )

    async def test_bad_responses_never_become_idle_or_echo_secrets(self):
        for response, error in [
            (Response(401, TOKEN.encode()), "invalid_auth"),
            (Response(403, b""), "forbidden"),
            (Response(429, b""), "rate_limited"),
            (Response(503, b""), "cannot_connect"),
            (Response(302, b""), "invalid_response"),
            (Response(200, b"{"), "invalid_response"),
            (Response(200, b"{}"), "invalid_response"),
            (status(data={"schemaVersion": 2}), "invalid_response"),
            (status(True), "control_granted"),
        ]:
            self.send.return_value = response
            with self.assertRaises(RemoteError) as cm:
                await self.client.status(TOKEN)
            self.assertEqual(str(cm.exception), error)
        self.send.reset_mock()
        self.send.return_value = Response(403, b"")
        with self.assertRaisesRegex(RemoteError, "invalid_code"):
            await self.client.pair("012345678901")
        self.assertEqual(self.send.await_count, 1)
