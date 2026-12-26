"""Read only aggregate pressure from disposable copies of the two queue formats."""

import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from test_notifications import BOT, FRIEND, KEY, NOW, OTHER, message, signed

from astrbot_plugin_automaa.notifications import LIMIT, RETENTION, NotificationQueue

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "automaa"
sys.path[:0] = [str(ROOT / "tools"), str(PACKAGE), str(ROOT)]
import queue_report as report  # noqa: E402
from automaa_status import project  # noqa: E402

from automaa_watch.outbox import MAX_PENDING, checkpoint  # noqa: E402


class QueueReports(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.watch = self.root / "private" / "state.json"
        self.plugin = self.root / "notifications.sqlite3"

    def cli(self, *args, status=0):
        p = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(ROOT / "tools/queue_report.py"), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(p.returncode, status, p.stderr)
        for secret in (str(self.root), "private-name", "sensitive", "Traceback", KEY):
            self.assertNotIn(secret, p.stdout + p.stderr)
        return p.stdout if not status else p.stderr

    def populate(self):
        config = dict(bot_id=BOT, users=[FRIEND.user, OTHER.user], groups=[], notify_mode="proxy")
        q = NotificationQueue(self.root, config, KEY)
        try:
            for u in (FRIEND, OTHER):
                q.command(u, "lab", "MAA 订阅", now=NOW - 2)
            q.command(OTHER, "lab", "MAA 静默 45", now=NOW - 1)
            for _ in range(3):
                self.assertEqual(q.accept(*signed(message()), now=NOW), 202)
            with q.db:
                q.db.execute(
                    "UPDATE pending SET text='sensitive',retry_at=? WHERE seq=1", (NOW + 30,)
                )
                q.db.execute("UPDATE subscribers SET platform='private-name'")
        finally:
            q.close()

    def test_dashboard_matches_backup_without_reading_message_content_or_modifying_queues(self):
        import sqlite3

        self.populate()
        config = dict(bot_id=BOT, users=[FRIEND.user, OTHER.user], groups=[], notify_mode="proxy")
        queue = NotificationQueue(self.root, config, KEY)
        try:
            with queue.db:
                queue.db.execute(
                    "UPDATE pending SET retry_at=? WHERE subscriber IN (SELECT subscriber FROM watch_quiet)",
                    (NOW + 5,),
                )
            before = self.plugin.read_bytes()
            changes = queue.db.total_changes

            def aggregates_only(op, table, column, db, trigger):
                if op == sqlite3.SQLITE_READ and (
                    table == "subscribers" or column in {"text", "event", "id", "digest"}
                ):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            queue.db.set_authorizer(aggregates_only)
            for dt in (0, 5, 30, 2699, RETENTION, RETENTION + 1):
                live = queue.pressure(now=NOW + dt)
                copy = report.receiver(before, NOW + dt)
                self.assertEqual(set(live), {"capacity", "retained", "queued", "held", "retrying"})
                self.assertEqual(live, {key: copy[key] for key in live})
            self.assertEqual(queue.db.total_changes, changes)
            self.assertEqual(self.plugin.read_bytes(), before)
        finally:
            queue.close()

    def test_receiver_counts_and_strict_retention(self):
        self.populate()
        before = self.plugin.read_bytes()
        paths = set(self.root.iterdir())
        item = report.receiver(before, NOW)
        self.assertEqual((item["capacity"], item["receipts"], item["queued"]), (LIMIT, 3, 6))
        self.assertEqual((item["held"], item["retrying"], item["retained"]), (3, 1, 3))
        self.assertEqual(report.receiver(before, NOW + RETENTION)["retained"], 3)
        past = report.receiver(before, NOW + RETENTION + 1)
        self.assertEqual(
            (past["retained"], past["queued"], past["held"], past["retrying"]), (0, 6, 0, 0)
        )
        result = json.loads(self.cli("--receiver", self.plugin, "--json"))
        self.assertEqual(result["receipts"], 3)
        self.assertEqual(set(self.root.iterdir()), paths)
        self.assertEqual(self.plugin.read_bytes(), before)

    def test_empty_receiver_never_prints_identity(self):
        self.populate()
        import sqlite3

        db = sqlite3.connect(self.plugin)
        try:
            with db:
                db.execute("DELETE FROM pending")
        finally:
            db.close()
        item = json.loads(self.cli("--receiver", self.plugin, "--json"))
        self.assertEqual((item["queued"], item["receipts"]), (0, 3))

    def test_watch_wait_and_invalid_checksum(self):
        raw = json.loads((PACKAGE / "demo.json").read_bytes())
        raw["generatedAt"] = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
        with checkpoint(self.watch.parent, "private-name", "sensitive") as q:
            stamp = datetime.fromtimestamp(NOW, timezone.utc)
            q.capture(project(raw), stamp)
            self.assertEqual(q.flush(stamp, lambda _: 503), 503)
        before = self.watch.read_bytes()
        item = report.sender(before, NOW)
        self.assertEqual(
            (item["queued"], item["capacity"], item["retry_seconds"]), (1, MAX_PENDING, 30)
        )
        self.assertEqual(report.sender(before, NOW + 30)["retry_seconds"], 0)
        self.assertIn("1 / 256", self.cli("--watch", self.watch))
        self.assertEqual(self.watch.read_bytes(), before)
        value = json.loads(before)
        value["pending"] = []
        self.watch.write_text(json.dumps(value))
        self.cli("--watch", self.watch, status=2)

    def test_private_regular_snapshots_only(self):
        self.populate()
        link = self.root / "private-name"
        link.symlink_to(self.plugin)
        self.cli("--receiver", link, status=2)
        link.unlink()
        os.link(self.plugin, link)
        self.cli("--receiver", self.plugin, status=2)
        link.unlink()
        self.plugin.chmod(0o644)
        self.cli("--receiver", self.plugin, status=2)
        self.plugin.chmod(0o600)
        sidecar = self.plugin.with_suffix(".sqlite3-wal")
        sidecar.touch()
        self.cli("--receiver", self.plugin, status=2)
        self.assertTrue(sidecar.exists())

    def test_incomplete_input_and_no_implicit_paths(self):
        self.plugin.write_bytes(b"sensitive")
        self.plugin.chmod(0o600)
        self.cli("--receiver", self.plugin, status=2)
        self.cli("--watch", self.plugin, status=2)
        self.cli("--watch", self.watch, status=2)
        self.assertFalse(self.watch.parent.exists())
        self.assertIn("模拟", self.cli("--demo"))
        self.assertEqual(len(json.loads(self.cli("--json", "--demo"))), 2)
        self.cli("--bad", "sensitive", status=2)
        self.cli(status=2)
