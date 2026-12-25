"""Keep the copyable receiver example compatible with the sender."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "custom_components/automaa")]
from automaa_status.remote import Response  # noqa: E402

from automaa_watch.transport import Webhook  # noqa: E402
from examples.verify_webhook import verify_event  # noqa: E402

NOW = 1800000000


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.event = {
            "version": 1,
            "id": str(uuid4()),
            "type": "source.auth_required",
            "time": "2026-05-28T20:26:40+00:00",
            "data": {},
        }
        self.secret = "test-shared-key"
        with (
            patch("automaa_watch.transport._request", return_value=Response(204, b"")) as send,
            patch("automaa_watch.transport.time.time", return_value=NOW),
        ):
            Webhook("https://inbox.invalid", self.secret)(self.event)
            self.headers, self.body = send.call_args.args[2:4]

    def test_receiver_authenticates_exact_wire_bytes_and_matching_id(self):
        self.assertEqual(verify_event(self.body, self.headers, self.secret, now=NOW), self.event)
        self.assertNotEqual(json.dumps(self.event).encode(), self.body)
        self.assertEqual(
            verify_event(self.body, self.headers, self.secret, now=NOW + 300), self.event
        )

    def test_reject_changed_bytes_ambiguous_headers_or_expired_attempt(self):
        for body, header, secret, now in [
            (json.dumps(self.event).encode(), self.headers, self.secret, NOW),
            (self.body, {}, self.secret, NOW),
            (self.body, {**self.headers, "Idempotency-Key": "other"}, self.secret, NOW),
            (self.body, {**self.headers, "X-AutoMAA-Timestamp": "١٢٣"}, self.secret, NOW),
            (self.body, {**self.headers, "X-AutoMAA-Signature": "假"}, self.secret, NOW),
            (self.body, self.headers, "wrong", NOW),
            (self.body, self.headers, self.secret, NOW + 301),
            (self.body, self.headers, self.secret, NOW - 301),
        ]:
            with self.subTest(time=now), self.assertRaisesRegex(ValueError, "invalid webhook"):
                verify_event(body, header, secret, now=now)
