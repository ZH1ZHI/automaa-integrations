"""Durability, privacy and delivery order in a local temporary directory."""

import json
import stat
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "automaa"
sys.path[:0] = [str(COMPONENT), str(ROOT)]
from automaa_status import project  # noqa: E402

from automaa_watch.events import Policy  # noqa: E402
from automaa_watch.outbox import MAX_PENDING, StoreError, checkpoint  # noqa: E402

NOW = datetime(2026, 5, 28, 20, 26, 40, tzinfo=timezone.utc)


class OutboxTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "watch"
        self.state = self.directory / "state.json"
        self.raw = json.loads((COMPONENT / "demo.json").read_bytes())
        self.raw["plans"][1]["name"] = "private-alias"
        self.raw["active"]["task"] = "private-task"
        self.snapshot = project(self.raw)
        self.sent = []

    def open(self, source="private-source", target="private-hook"):
        return checkpoint(self.directory, source, target)

    def send(self, envelope, status=204):
        self.sent.append(envelope)
        return status

    def test_durable_before_delivery_and_deduplicated_after_restart(self):
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            self.assertEqual(len(queue.pending), 1)
            content = self.state.read_text()
            self.assertIn(queue.pending[0]["id"], content)
            for secret in ("private-task", "private-alias", "private-source", "private-hook"):
                self.assertNotIn(secret, content)
            self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            queue.flush(NOW, self.send)
            self.assertFalse(queue.pending)
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            queue.flush(NOW, self.send)
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0]
        self.assertEqual(set(msg), {"version", "id", "time", "type", "data"})
        self.assertEqual(UUID(msg["id"]).version, 4)
        self.assertEqual(msg["version"], 1)
        self.assertEqual(msg["type"], "plan.review_required")
        self.assertEqual(msg["data"], {"needs_review": True, "plan": 2, "unconfirmed_steps": 1})
        self.assertEqual(datetime.fromisoformat(msg["time"]), NOW)
        self.assertNotIn(self.snapshot.active_plan, json.dumps(msg))

    def test_persisted_backoff_keeps_fifo_and_stable_id(self):
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            self.assertEqual(queue.flush(NOW, lambda msg: self.send(msg, 503)), 503)
            queue.capture(None, NOW, error="auth")
            self.assertEqual(len(queue.pending), 2)
        with self.open() as queue:
            queue.flush(NOW + timedelta(seconds=29), self.send)
            self.assertEqual(len(self.sent), 1)
            queue.flush(NOW + timedelta(seconds=30), lambda msg: self.send(msg, 0))
            queue.flush(NOW + timedelta(seconds=89), self.send)
            self.assertEqual(len(self.sent), 2)
            queue.flush(NOW + timedelta(seconds=90), self.send)
            self.assertEqual(len(self.sent), 4)
            self.assertEqual(self.sent[0], self.sent[1])
            self.assertEqual(self.sent[1], self.sent[2])
            self.assertEqual(self.sent[-1]["type"], "source.auth_required")
            self.assertNotEqual(self.sent[-1]["id"], self.sent[0]["id"])
            self.assertFalse(queue.pending)

    def test_crash_after_post_before_ack_replays_same_id_only(self):
        def crash(msg):
            self.sent.append(msg)
            raise KeyboardInterrupt

        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            queue.capture(None, NOW, error="auth")
            with self.assertRaises(KeyboardInterrupt):
                queue.flush(NOW, lambda msg: self.send(msg) if not self.sent else crash(msg))
        with self.open() as queue:
            queue.flush(NOW, self.send)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.sent[1], self.sent[2])

    def test_redirect_and_bad_request_are_retained_for_manual_correction(self):
        for status in (301, 401, 404):
            with self.subTest(status=status), self.open() as queue:
                queue.capture(self.snapshot, NOW)
                with self.assertRaisesRegex(StoreError, "rejected"):
                    queue.flush(NOW, lambda msg, code=status: self.send(msg, code))
                self.assertEqual(len(queue.pending), 1)
        with self.open() as queue:
            queue.flush(NOW, self.send)
        self.assertEqual(len({msg["id"] for msg in self.sent}), 1)

    def test_no_cross_source_or_cross_destination_replay(self):
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
        content = self.state.read_bytes()
        for source, target in (("other", "private-hook"), ("private-source", "stdout")):
            with (
                self.subTest(source=source),
                self.assertRaisesRegex(StoreError, "mismatch"),
                self.open(source, target),
            ):
                self.fail()
            self.assertEqual(self.state.read_bytes(), content)

    def test_rejects_malformed_unsafe_or_busy_storage(self):
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            with self.assertRaisesRegex(StoreError, "busy"), self.open():
                self.fail()
        valid = self.state.read_bytes()
        for invalid in (
            b"{",
            b"{}",
            valid.replace(b'"failures":0', b'"failures":"bad"'),
            valid.replace(b"plan.review_required", b"user.secret"),
        ):
            self.assertNotEqual(invalid, valid)
            self.state.write_bytes(invalid)
            with self.assertRaises(StoreError), self.open():
                self.fail()
            self.assertEqual(self.state.read_bytes(), invalid)
        self.state.write_bytes(valid)
        self.directory.chmod(0o755)
        with self.assertRaises(StoreError), self.open():
            self.fail()
        self.directory.chmod(0o700)
        self.state.rename(self.directory / "real")
        self.state.symlink_to(self.directory / "real")
        with self.assertRaises(StoreError), self.open():
            self.fail()

    def test_outage_counter_and_review_survive_restart(self):
        for _ in range(3):
            with self.open() as queue:
                queue.capture(None, NOW)
                queue.flush(NOW, self.send)
        with self.open() as queue:
            queue.capture(self.snapshot, NOW)
            queue.flush(NOW, self.send)
        self.assertEqual(
            [m["type"] for m in self.sent],
            ["source.unavailable", "source.recovered", "plan.review_required"],
        )

    def test_queue_limit_fails_without_advancing_checkpoint(self):
        policy = Policy(failure_threshold=1)
        with self.open() as queue:
            for _ in range(MAX_PENDING // 2):
                queue.capture(None, NOW, policy)
                queue.capture(project(dict(self.raw, plans=[])), NOW, policy)
            original = self.state.read_bytes()
            with self.assertRaisesRegex(StoreError, "full"):
                queue.capture(None, NOW, policy)
            self.assertEqual(self.state.read_bytes(), original)
        with self.open() as queue:
            self.assertEqual(len(queue.pending), MAX_PENDING)

    def test_in_memory_preview_has_no_files(self):
        with checkpoint(None, "test", "stdout") as queue:
            queue.capture(self.snapshot, NOW)
            queue.flush(NOW, self.send)
        self.assertFalse(self.directory.exists())
        self.assertEqual(len(self.sent), 1)
