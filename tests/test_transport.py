"""Offline request shape, TLS constraints and signed retry behavior."""

import hashlib
import hmac
import json
import sys
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "custom_components/automaa"), str(ROOT)]
from automaa_status.remote import MAX_BYTES, RemoteError  # noqa: E402

from automaa_watch.transport import Webhook, remote_send  # noqa: E402

URL = "https://receiver.invalid:3141/inbox/token?key=private"
MSG = {"version": 1, "id": "event-id", "type": "source.auth_required", "data": {}}
SECRET = "fake-signing-secret"


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mock = patch("automaa_watch.transport.HTTPSConnection")
        self.addCleanup(mock.stop)
        self.constructor = mock.start()
        self.conn = self.constructor.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 204
        self.response.getheaders.return_value = [("Set-Cookie", "private")]

    def test_invalid_destination_is_never_called_or_echoed(self):
        for bad in [
            "",
            "http://localhost",
            "file:///tmp",
            "https://",
            "https://a:0",
            "https://x:65536",
            "https://x/#token",
            "https://x/ private",
            "https://x/\nprivate",
            "https://x/@\x00",
            "https://user:private@x",
            "https://x\\other/a",
            "https://x//other",
            "https://[oops",
            "https://x/未编码",
            "https://x:",
        ]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^invalid webhook URL$"):
                Webhook(bad)
        self.constructor.assert_not_called()

    def test_signed_retry_preserves_bytes_and_id_but_refreshes_timestamp(self):
        hook = Webhook(URL, SECRET)
        with patch("automaa_watch.transport.time.time", side_effect=[12345, 67890]):
            self.assertEqual(hook(MSG), 204)
            self.assertEqual(hook(dict(reversed(list(MSG.items())))), 204)
        requests = self.conn.request.call_args_list
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].kwargs["body"], requests[1].kwargs["body"])
        self.assertEqual(self.constructor.call_args.args, ("receiver.invalid", 3141))
        for call, timestamp in zip(requests, ("12345", "67890"), strict=True):
            self.assertEqual(call.args, ("POST", "/inbox/token?key=private"))
            raw = call.kwargs["body"]
            self.assertEqual(json.loads(raw), MSG)
            headers = call.kwargs["headers"]
            self.assertEqual(headers["Idempotency-Key"], "event-id")
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(headers["X-AutoMAA-Timestamp"], timestamp)
            mac = hmac.new(SECRET.encode(), timestamp.encode() + b"." + raw, hashlib.sha256)
            self.assertEqual(headers["X-AutoMAA-Signature"], "sha256=" + mac.hexdigest())
            self.assertNotIn("Cookie", headers)
            self.assertNotIn("Origin", headers)
            self.assertNotIn(SECRET, repr(headers))
        self.response.read.assert_not_called()
        self.assertEqual(self.conn.close.call_count, 2)

    def test_unsigned_by_explicit_omission_and_no_redirect(self):
        self.response.status = 307
        self.assertEqual(Webhook("https://example.invalid")(MSG), 307)
        self.conn.request.assert_called_once()
        call = self.conn.request.call_args
        self.assertEqual(call.args, ("POST", "/"))
        self.assertNotIn("X-AutoMAA-Signature", call.kwargs["headers"])
        with self.assertRaises(ValueError):
            Webhook(URL, "")

    def test_post_timeout_is_sanitized(self):
        self.conn.request.side_effect = TimeoutError(URL)
        self.assertEqual(Webhook(URL)(MSG), 0)
        self.conn.close.assert_called_once()

    async def test_remote_bound_and_sanitized(self):
        self.response.status = 200
        self.response.read.return_value = b"ok"
        res = await remote_send(
            "POST", "https://mac.invalid/api/v1/pair", {"Origin": "x"}, {"code": "123"}
        )
        self.assertEqual(res.cookies, ("private",))
        self.assertEqual(res.body, b"ok")
        self.response.read.assert_called_once_with(MAX_BYTES + 1)
        self.assertEqual(
            self.conn.request.call_args.kwargs["headers"]["Content-Type"], "application/json"
        )
        self.response.read.side_effect = IncompleteRead(b"secret")
        with self.assertRaisesRegex(RemoteError, "^cannot_connect$"):
            await remote_send("GET", "https://mac.invalid/api/v1/status", {}, None)
        self.assertEqual(self.conn.close.call_count, 2)
