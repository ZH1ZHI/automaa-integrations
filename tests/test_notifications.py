"""Exercise the installed plugin's opt-in, signed intake and private delivery queue offline."""

import asyncio
import hashlib
import hmac
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from plugin_fixture import install_plugin

install_plugin()
from astrbot_plugin_automaa.notifications import NotificationQueue, format_notice  # noqa: E402
from astrbot_plugin_automaa.queries import Caller  # noqa: E402

NOW = 1800000000
KEY = "simulated-secret-for-watch-receiver-only"
BOT = "10000"
FRIEND = Caller("aiocqhttp", BOT, "10001", "private")
OTHER = Caller("aiocqhttp", BOT, "10002", "private")
GROUP = Caller("aiocqhttp", BOT, "10001", "group", "10003")
REVIEW = {"plan": 2, "unconfirmed_steps": 1, "needs_review": True}


def stamp(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat()


def message(kind="plan.review_required", data=None, **fields):
    return {
        **{
            "version": 1,
            "id": str(uuid4()),
            "time": stamp(NOW),
            "type": kind,
            "data": REVIEW if data is None else data,
        },
        **fields,
    }


def signed(msg, *, secret=KEY, now=NOW):
    raw = json.dumps(msg, sort_keys=True, separators=(",", ":")).encode()
    digest = hmac.new(secret.encode(), str(now).encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {
        "X-AutoMAA-Timestamp": str(now),
        "X-AutoMAA-Signature": "sha256=" + digest,
        "Idempotency-Key": msg["id"],
    }


class NotificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.config = {
            "bot_id": BOT,
            "users": ["10001", "10002"],
            "groups": ["10003"],
            "notify_mode": "proxy",
        }
        self.queue = NotificationQueue(self.folder, self.config, KEY)
        self.addCleanup(lambda: self.queue.close())
        self.send = AsyncMock(return_value=True)

    def reopen(self):
        self.queue.close()
        self.queue = NotificationQueue(self.folder, self.config, KEY)

    def cmd(self, who=FRIEND, text="MAA 订阅", platform="onebot-lab", now=NOW - 1):
        return self.queue.command(who, platform, text, now=now)

    def post(self, msg, now=NOW):
        return self.queue.accept(*signed(msg, now=now), now=now)

    async def test_private_watch_topics_are_scoped_and_persist(self):
        self.assertIn("理智", self.cmd(text="MAA 订阅 理智 计划"))
        self.assertIn("已订阅", self.cmd(OTHER, text="MAA 订阅 异常"))
        self.assertIn("其他适配器", self.cmd(text="MAA 订阅 全部", platform="other"))
        self.assertIn("私聊", self.cmd(GROUP, text="MAA 订阅 理智"))
        self.assertIsNone(self.cmd(text="MAA 订阅 无关"))
        self.assertIsNone(self.cmd(text="MAA 退订 理智"))
        self.reopen()
        self.assertIn("理智", self.cmd(text="MAA 订阅状态"))
        self.assertNotIn("异常", self.cmd(text="MAA 订阅状态"))
        self.cmd()  # Repeated bare opt-in must preserve the narrower preference.
        self.post(message())
        self.post(
            message("sanity.near_full", dict(plan=1, full_at=stamp(NOW + 360), covered=1, total=2))
        )
        self.post(message("integration.restored", {"source": "maa-core"}))
        await self.queue.deliver(self.send, now=NOW)
        self.assertEqual(self.send.await_count, 2)
        by_user = {call.args[2]: call.args[-1] for call in self.send.await_args_list}
        self.assertIn("回满", by_user[FRIEND.user])
        self.assertIn("未确认", by_user[OTHER.user])
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 5), 0)

    async def test_filter_changes_drop_disabled_pending_and_prevent_backfill(self):
        self.cmd()
        self.post(message())
        self.post(message("source.unavailable", dict(reason="unavailable", failures=3)))
        self.cmd(text="MAA 订阅 设备", now=NOW + 1)
        self.assertIn("待送达 1", self.cmd(text="MAA 订阅状态"))
        self.cmd(text="MAA 订阅 全部", now=NOW + 5)
        self.post(message(), now=NOW + 7)  # Event observed before re-enabling the topic.
        self.assertIn("待送达 1", self.cmd(text="MAA 订阅状态"))
        await self.queue.deliver(self.send, now=NOW + 7)
        self.assertIn("状态源", self.send.await_args.args[-1])
        self.post(message(time=stamp(NOW + 6)), now=NOW + 7)
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 7), 1)
        self.assertIn("未确认", self.send.await_args.args[-1])
        self.cmd(text="MAA 退订")
        self.assertEqual(self.queue.db.execute("SELECT COUNT(*) FROM topics").fetchone()[0], 0)

    async def test_v06_queue_upgrade_keeps_old_subscriptions_and_retries(self):
        self.cmd()
        self.post(message())
        self.send.return_value = False
        await self.queue.deliver(self.send, now=NOW)
        with self.queue.db:
            self.queue.db.execute("DROP TABLE IF EXISTS topics")
            self.queue.db.execute("DROP TABLE IF EXISTS event_topics")
        self.reopen()
        self.assertIn("全部", self.cmd(text="MAA 订阅状态"))
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 29), 0)
        self.send.return_value = True
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 30), 1)
        self.assertIn("未确认", self.send.await_args.args[-1])
        self.post(message("run.stale", dict(plan=1)), now=NOW + 31)
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 31), 1)

    async def test_can_clear_own_pending_when_watch_is_paused(self):
        from astrbot_plugin_automaa.notifications import cancel_saved

        self.cmd()
        self.cmd(OTHER)
        self.post(message())
        self.config["notify_mode"] = "off"
        self.assertIsNone(cancel_saved(self.folder, self.config, GROUP))
        self.assertIn("退订", cancel_saved(self.folder, self.config, FRIEND))
        self.config["notify_mode"] = "proxy"
        self.reopen()
        self.assertIn("未订阅", self.cmd(text="MAA 订阅状态"))
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 5), 1)
        self.assertEqual(self.send.await_args.args[2], OTHER.user)

    def test_every_watch_type_has_exactly_one_known_topic(self):
        from astrbot_plugin_automaa.notifications import FIELDS, TOPICS

        self.assertEqual(set(TOPICS), set(FIELDS))
        self.assertEqual(set(TOPICS.values()), {"异常", "恢复", "理智", "设备", "计划", "通知"})
        self.assertEqual(TOPICS["integration.failed"], "异常")
        self.assertEqual(TOPICS["plan.review_cleared"], "恢复")
        self.assertEqual(TOPICS["integration.notice"], "通知")

    async def test_signed_integration_envelope_only_accepts_known_sources(self):
        self.cmd()
        alert = message("integration.failed", {"source": "mxu"})
        self.assertEqual(self.post(alert), 202)
        self.assertLess(self.post(alert), 300)
        for data in (
            {"source": "anything"},
            {"source": "mxu", "payload": "secret"},
            {"source": False},
        ):
            self.assertEqual(self.post(message("integration.failed", data)), 400)
        self.assertEqual(self.post(message("integration.notice", {"source": "maa-core"})), 400)
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_awaited_once()
        self.assertIn("终末地", self.send.await_args.args[-1])
        self.assertIn("失败", self.send.await_args.args[-1])

    async def test_private_user_opt_in_and_scope(self):
        self.assertEqual(self.post(message()), 202)
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_not_awaited()
        self.assertIn("未订阅", self.cmd(text="/maa 订阅状态"))
        self.assertIn("已订阅", self.cmd())
        self.assertIn("已订阅", self.cmd())
        self.assertIn("已订阅", self.cmd(text="MAA 订阅状态"))
        self.assertEqual(self.post(message()), 202)
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_awaited_once()
        platform, bot, user, text = self.send.await_args.args
        self.assertEqual((platform, bot, user), ("onebot-lab", BOT, FRIEND.user))
        self.assertIn("方案 2", text)
        self.assertIn("1 步", text)
        self.assertIn("北京时间", text)
        self.assertNotIn(KEY, text)
        self.assertIn("已退订", self.cmd(text="MAA 退订"))
        self.post(message())
        await self.queue.deliver(self.send, now=NOW)
        self.assertEqual(self.send.await_count, 1)

    async def test_no_group_visitor_self_wrong_bot_or_message_argument_subscription(self):
        for who in [
            Caller("aiocqhttp", BOT, "10004", "private"),
            Caller("aiocqhttp", BOT, BOT, "private"),
            Caller("aiocqhttp", BOT, "10001", "private", "10003"),
            Caller("aiocqhttp", "10005", "10001", "private"),
            Caller("other", BOT, "10001", "private"),
        ]:
            self.assertIsNone(self.cmd(who))
        self.assertIn("私聊", self.cmd(GROUP))
        for text in ("MAA 订阅 10002", "MAA 订阅\n退订", "MAA 状态", "MAA 订阅 群聊"):
            self.assertIsNone(self.cmd(text=text))
        for platform in ("", None, "test\nother"):
            self.assertIsNone(self.cmd(platform=platform))
        self.post(message())
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_not_awaited()

    async def test_retry_is_per_recipient_and_fifo_across_restarts(self):
        self.cmd()
        self.cmd(OTHER, platform="lab-2")
        first = message()
        second = message("source.recovered", {"reason": "unavailable"})
        self.assertEqual(self.post(first), 202)
        self.assertEqual(self.post(first), 204)
        attempts = []

        async def sender(adapter, bot, user, text):
            attempts.append((user, text))
            if user == FRIEND.user and len([a for a in attempts if a[0] == user]) == 1:
                raise OSError("simulated disconnect")
            return True

        await self.queue.deliver(sender, now=NOW)
        self.reopen()
        self.assertEqual(self.post(first), 204)
        self.post(second)
        await self.queue.deliver(sender, now=NOW + 1)
        self.assertEqual([u for u, _ in attempts].count(OTHER.user), 2)
        self.assertEqual([u for u, _ in attempts].count(FRIEND.user), 1)
        await self.queue.deliver(sender, now=NOW + 30)
        await self.queue.deliver(sender, now=NOW + 31)
        self.assertEqual([u for u, _ in attempts].count(OTHER.user), 2)
        texts = [t for u, t in attempts if u == FRIEND.user]
        self.assertEqual(len(texts), 3)
        self.assertEqual(texts[0], texts[1])
        self.assertIn("恢复", texts[2])
        self.reopen()
        self.assertEqual(self.post(second), 204)
        await self.queue.deliver(self.send, now=NOW + 90)
        self.send.assert_not_awaited()

    async def test_backlog_not_sent_to_new_or_resubscribed_users(self):
        self.cmd()
        msg = message()
        self.post(msg)
        self.assertIn("已退订", self.cmd(text="MAA 取消订阅"))
        self.cmd(now=NOW + 1)
        self.cmd(OTHER, now=NOW + 1)
        self.post(msg, now=NOW + 2)
        self.post(message(time=stamp(NOW - 20)), now=NOW + 2)
        await self.queue.deliver(self.send, now=NOW + 3)
        self.send.assert_not_awaited()
        self.post(message(time=stamp(NOW + 4)), now=NOW + 5)
        await self.queue.deliver(self.send, now=NOW + 6)
        self.assertEqual(self.send.await_count, 2)

    async def test_recheck_allowlist_and_bot_on_each_delivery(self):
        self.cmd()
        self.cmd(OTHER)
        self.post(message())
        self.config["users"] = ["10002"]
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.args[2], "10002")
        self.config["users"].append("10001")
        self.reopen()
        self.assertIn("未订阅", self.cmd(text="MAA 订阅状态"))
        self.post(message())
        self.config["bot_id"] = "99999"
        await self.queue.deliver(self.send, now=NOW)
        self.assertEqual(self.send.await_count, 1)

    async def test_disable_and_cancel_pending_after_negative_ack(self):
        self.cmd()
        self.post(message())
        self.send.return_value = False
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_awaited_once()
        self.config["notify_mode"] = "off"
        await self.queue.deliver(self.send, now=NOW + 60)
        self.assertEqual(self.send.await_count, 1)
        self.assertEqual(self.post(message()), 503)

    async def test_duplicate_calls_are_serialized(self):
        self.cmd()
        self.post(message())
        await asyncio.gather(*(self.queue.deliver(self.send, now=NOW) for _ in range(4)))
        self.send.assert_awaited_once()

    async def test_same_second_events_before_opt_in_are_not_sent(self):
        with patch("time.time", return_value=NOW + 0.8):
            self.queue.command(FRIEND, "onebot-lab", "MAA 订阅")
        self.post(message(time=stamp(NOW + 0.1)), now=NOW + 1)
        await self.queue.deliver(self.send, now=NOW + 1)
        self.send.assert_not_awaited()

    async def test_local_storage_is_private_and_expired_deliveries_are_discarded(self):
        self.cmd()
        self.post(message())
        self.assertEqual(len(list(self.folder.glob("*.sqlite3"))), 1)
        state = next(self.folder.glob("*.sqlite3"))
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(KEY.encode(), state.read_bytes())
        self.assertNotIn(b"X-AutoMAA", state.read_bytes())
        await self.queue.deliver(self.send, now=NOW + 7 * 86400 + 1)
        self.send.assert_not_awaited()
        self.assertIn("待送达 0", self.cmd(text="MAA 订阅状态"))

    async def test_expired_retry_releases_the_next_notice_after_reopen(self):
        self.cmd()
        self.post(message())
        self.post(message(data={**REVIEW, "plan": 3}, time=stamp(NOW + 300)), now=NOW + 300)
        boundary = NOW + 7 * 86400
        self.send.side_effect = [False, True]
        self.assertEqual(await self.queue.deliver(self.send, now=boundary - 2.25), 1)
        self.reopen()
        # Receipts have whole-second resolution, even when the retry deadline is fractional.
        self.assertEqual(await self.queue.deliver(self.send, now=boundary + 0.75), 0)
        self.assertIn("待送达 2", self.cmd(text="MAA 订阅状态"))
        self.assertEqual(await self.queue.deliver(self.send, now=boundary + 1), 1)
        self.assertIn("方案 2", self.send.await_args_list[0].args[-1])
        self.assertIn("方案 3", self.send.await_args_list[1].args[-1])
        self.assertEqual(await self.queue.deliver(self.send, now=boundary + 30), 0)
        self.assertIn("待送达 0", self.cmd(text="MAA 订阅状态"))

    async def test_refuse_shared_or_linked_delivery_database(self):
        folder = self.folder / "another"
        folder.mkdir()
        path = folder / "notifications.sqlite3"
        path.touch(mode=0o644)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            NotificationQueue(folder, self.config, KEY).close()
        path.unlink()
        path.symlink_to(self.folder / "notifications.sqlite3")
        with self.assertRaises(ValueError):
            NotificationQueue(folder, self.config, KEY).close()

    async def test_negative_ack_retries_only_when_due_and_retains_subscription(self):
        self.cmd()
        self.post(message())
        self.send.return_value = False
        # Seven consecutive failures, including two intervals at the 15-minute cap.
        for offset in (0, 30, 90, 210, 450, 930, 1830, 2730):
            self.reopen()
            due = NOW + offset + 0.25
            if offset:
                self.assertEqual(await self.queue.deliver(self.send, now=due - 0.01), 0)
            if offset == 2730:
                self.send.return_value = True
            self.assertEqual(await self.queue.deliver(self.send, now=due), 1)
        self.reopen()
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 4000), 0)
        self.assertEqual(self.send.await_count, 8)
        self.assertEqual(self.send.await_args_list[0].args, self.send.await_args_list[-1].args)
        self.assertIn("待送达 0", self.cmd(text="MAA 订阅状态"))

    async def test_backoff_starts_when_the_failure_is_known_even_after_reopen(self):
        self.cmd()
        self.post(message())
        clock = NOW + 0.75

        async def slow_failure(*_):
            nonlocal clock
            clock += 7
            raise OSError("late rejection")

        with patch("astrbot_plugin_automaa.notifications.time", time=lambda: clock):
            await self.queue.deliver(slow_failure)
        self.reopen()
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 37.74), 0)
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 37.75), 1)
        self.send.assert_awaited_once()

    async def test_only_the_earliest_recipient_head_controls_idle_wait(self):
        self.assertEqual(self.queue.retry_wait(now=NOW), 30)
        self.cmd()
        self.cmd(OTHER)
        self.post(message())

        async def deliver_to_other(_platform, _bot, user, _text):
            return user == OTHER.user

        await self.queue.deliver(deliver_to_other, now=NOW)
        self.post(message("source.recovered", {"reason": "invalid"}), now=NOW + 28)
        self.send.return_value = False
        self.assertEqual(await self.queue.deliver(self.send, now=NOW + 28), 1)
        self.reopen()
        # The friend's second event is queued behind a retry. The other head is due at 58.
        self.assertAlmostEqual(self.queue.retry_wait(now=NOW + 28.25), 1.75)
        await self.queue.deliver(self.send, now=NOW + 30)
        self.assertAlmostEqual(self.queue.retry_wait(now=NOW + 30.25), 27.75)
        await self.queue.deliver(deliver_to_other, now=NOW + 58)
        self.assertEqual(self.queue.retry_wait(now=NOW + 58), 30)
        self.assertAlmostEqual(self.queue.retry_wait(now=NOW + 89.5), 0.5)
        self.assertGreater(self.queue.retry_wait(now=NOW + 90), 0)
        self.config["notify_mode"] = "off"
        self.assertEqual(self.queue.retry_wait(now=NOW + 90), 30)

    async def test_stop_retrying_on_unsubscribe_or_user_removal(self):
        self.cmd()
        self.post(message())
        self.send.return_value = False
        await self.queue.deliver(self.send, now=NOW)
        self.assertIn("待送达 1", self.cmd(text="MAA 订阅状态"))
        self.cmd(text="MAA 退订")
        self.reopen()
        await self.queue.deliver(self.send, now=NOW + 120)
        self.send.assert_awaited_once()

    async def test_signed_body_required_and_id_conflicts_do_not_change_queue(self):
        self.cmd()
        msg = message()
        raw, headers = signed(msg)
        for payload, values in [
            (raw + b" ", headers),
            (raw, {}),
            signed(msg, secret="other"),
            signed(msg, now=NOW - 301),
            signed(msg, now=NOW + 301),
        ]:
            self.assertEqual(self.queue.accept(payload, values, now=NOW), 401)
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_not_awaited()
        self.assertEqual(self.post(msg), 202)
        self.assertEqual(self.post(dict(msg, data={**REVIEW, "plan": 5})), 409)
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_awaited_once()
        self.assertIn("方案 2", self.send.await_args.args[-1])
        self.assertNotIn(msg["id"], self.send.await_args.args[-1])

    async def test_unknown_or_injected_fields_cannot_address_a_user_or_render_markup(self):
        self.cmd()
        for wrong in [
            message(recipient="10002"),
            message(data={**REVIEW, "plan": "[CQ:at,qq=all]"}),
            message(data={**REVIEW, "plan": True}),
            message(data={**REVIEW, "needs_review": 1}),
            message(data={**REVIEW, "unconfirmed_steps": -1}),
            message(data={**REVIEW, "secret": "not for chat"}),
            message(time="yesterday"),
            message(time=stamp(NOW + 1000)),
            message("bad", {}),
            message("source.recovered", {"reason": "custom"}),
            message("run.failed", {"plan": 2, "failed_steps": "unknown"}),
            message("sanity.near_full", {"plan": 2, "full_at": "?", "total": 1, "covered": 2}),
        ]:
            with self.subTest(event=wrong):
                self.assertEqual(self.post(wrong), 400)
        await self.queue.deliver(self.send, now=NOW)
        self.send.assert_not_awaited()

    async def test_all_watch_event_types_have_readable_private_text(self):
        plan = {"plan": 1}
        for kind, data in {
            "run.failed": {**plan, "failed_steps": 1},
            "run.partial": {**plan, "failed_steps": None},
            "run.interrupted": {**plan, "failed_steps": 0},
            "run.stale": plan,
            "run.progress_resumed": plan,
            "plan.review_required": REVIEW,
            "plan.review_cleared": {**plan, "needs_review": False, "unconfirmed_steps": 0},
            "source.unavailable": {"reason": "stale", "failures": 3},
            "source.recovered": {"reason": "auth"},
            "source.auth_required": {},
            "schedule.unobserved": {**plan, "scheduled_at": stamp(NOW - 600)},
            "schedule.observed": {**plan, "scheduled_at": stamp(NOW - 600)},
            "sanity.near_full": {**plan, "full_at": stamp(NOW + 900), "covered": 2, "total": 3},
        }.items():
            with self.subTest(kind=kind):
                evt = message(kind, data)
                text = format_notice(evt)
                self.assertIn("AutoMAA", text)
                self.assertIn("北京时间", text)
                if kind in ("run.failed", "run.interrupted"):
                    self.assertIn("🔴", text)
                if kind in ("plan.review_cleared", "source.recovered"):
                    self.assertIn("🟢", text)
                if kind == "schedule.observed":
                    self.assertIn("🟠", text)
                for line in text.splitlines():
                    self.assertLessEqual(
                        sum(1 if c.isascii() else 2 for c in line), 26, (kind, line)
                    )
                self.assertLess(len(text), 200)
                self.assertNotIn(evt["id"], text)
                self.assertEqual(self.post(evt), 202)


class ListenerTests(unittest.TestCase):
    def test_receiver_is_off_by_default_and_plain_http_is_loopback_only(self):
        from astrbot_plugin_automaa.receiver import settings

        folder = Path(self.enterContext(TemporaryDirectory()))
        config = {"bot_id": BOT, "users": ["10001"], "notify_mode": "proxy"}
        with self.assertRaises(OSError):
            settings(folder, config)
        key = folder / "watch.secret"
        key.write_text(KEY + "\n")
        key.chmod(0o600)
        self.assertEqual(settings(folder, config), ("127.0.0.1", 18419, None, KEY))
        for change in (
            {"notify_host": "0.0.0.0"},
            {"notify_host": "localhost"},
            {"notify_mode": "off"},
            {"notify_port": True},
            {"notify_port": 0},
            {"notify_port": 70000},
            {"notify_mode": "https"},
            {"notify_mode": "http"},
            {"bot_id": ""},
            {"users": []},
        ):
            with self.subTest(change=change), self.assertRaises((OSError, ValueError)):
                settings(folder, {**config, **change})
        key.chmod(0o644)
        with self.assertRaises(ValueError):
            settings(folder, config)
        key.chmod(0o600)
        key.write_text("short")
        with self.assertRaises(ValueError):
            settings(folder, config)
