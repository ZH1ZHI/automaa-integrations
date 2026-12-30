"""Read-only App Server event projection and explicit fan-out, without a live session."""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))
from codex_notices import EVENT, Bridge, samples  # noqa: E402


def event(status="completed", turn_id="secret-turn", **extra):
    return {
        "method": "turn/completed",
        "params": {
            "threadId": "secret-thread",
            "turn": {
                "id": turn_id,
                "status": status,
                "durationMs": 65_990,
                "error": {"message": "secret-error"},
                "items": [{"text": "secret-prompt"}],
                **extra,
            },
        },
    }


class TestTurnBridge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ha = AsyncMock(return_value=True)
        self.chat = AsyncMock(return_value=True)
        self.bridge = Bridge("secret-thread", ha=self.ha, private=self.chat)

    async def test_preview_is_only_the_sanitized_outbound_pair(self):
        rows = await samples()
        self.assertEqual(
            [r["data"]["status"] for r in rows], ["completed", "failed", "interrupted"]
        )
        for row in rows:
            self.assertEqual(set(row), {"event_type", "data", "private_preview"})
            self.assertEqual(row["event_type"], EVENT)
            self.assertIs(row["data"]["simulation"], True)
            self.assertTrue(row["private_preview"].startswith("【模拟】Codex\n"))

    async def test_no_targets_or_missing_binding(self):
        for bad in ("", " ", None, {}, 1, "x" * 129):
            with self.assertRaises(ValueError):
                Bridge(bad, private=self.chat)
        for bad in (None, 0, True, -1, 61, float("nan")):
            with self.assertRaises(ValueError):
                Bridge("thread", private=self.chat, timeout=bad)
        self.assertEqual(await Bridge("secret-thread").consume(event()), {})
        self.chat.assert_not_called()

    async def test_ignores_non_terminal_requests_and_wrong_thread(self):
        wrong = event()
        wrong["params"]["threadId"] = "another"
        for unsafe in [
            None,
            [],
            1,
            {},
            wrong,
            {**event(), "id": 42},
            {**event(), "method": "item/completed"},
            {**event(), "method": "Stop"},
            {**event(), "params": []},
            {**event(), "params": {"threadId": "secret-thread", "turn": None}},
            event("inProgress"),
            event("cancelled"),
            event(["failed"]),
            event(None),
            event(turn_id=""),
            event(turn_id=True),
            event(turn_id="x" * 129),
            event(rootTurnId="other-turn"),
        ]:
            self.assertEqual(await self.bridge.consume(unsafe), {})
        self.chat.assert_not_called()
        self.ha.assert_not_called()

    async def test_exact_output_allowlist(self):
        for status, label in [
            ("completed", "🟢 本轮结束"),
            ("failed", "🔴 本轮失败"),
            ("interrupted", "🟠 本轮中断"),
        ]:
            raw = event(status, "secret-" + status, cwd="secret-project", target="secret-qq")
            receipt = await self.bridge.consume(raw)
            self.assertEqual(receipt, {"ha": "accepted", "private": "accepted"})
            self.ha.assert_awaited_with(
                EVENT, {"status": status, "duration_ms": 65990, "simulation": True}
            )
            self.chat.assert_awaited_with(f"【模拟】Codex\n{label}\n用时 1 分 5 秒")
            self.assertNotIn(
                "secret", str(self.chat.await_args) + str(self.ha.await_args) + json.dumps(receipt)
            )

    async def test_optional_duration_no_raw_fallback(self):
        for index, value in enumerate((None, -1, True, float("inf"), 10**70, "secret")):
            await self.bridge.consume(event(turn_id=str(index), durationMs=value))
            self.ha.assert_awaited_with(EVENT, {"status": "completed", "simulation": True})
            self.chat.assert_awaited_with("【模拟】Codex\n🟢 本轮结束")
        await self.bridge.consume(event(durationMs=85))
        self.chat.assert_awaited_with("【模拟】Codex\n🟢 本轮结束\n用时不足 1 秒")

    async def test_concurrent_replays_conflicts_and_distinct_turns(self):
        replies = await asyncio.gather(*(self.bridge.consume(event()) for _ in range(50)))
        self.assertEqual(sum(bool(result) for result in replies), 1)
        self.assertEqual(await self.bridge.consume(event("failed")), {})
        self.assertEqual(await self.bridge.consume(event(durationMs=10)), {})
        self.assertEqual(self.chat.await_count, 1)
        self.assertEqual(self.ha.await_count, 1)
        await self.bridge.consume(event(turn_id="second"))
        self.assertEqual(self.ha.await_count, 2)

    async def test_only_explicit_rejection_can_be_retried_once(self):
        self.chat.return_value = False
        self.assertEqual(
            await self.bridge.consume(event()), {"ha": "accepted", "private": "rejected"}
        )
        self.assertEqual(await self.bridge.consume(event()), {})
        self.assertEqual(await self.bridge.consume(event("failed"), retry_rejected=True), {})
        self.assertEqual(
            await self.bridge.consume(event(), retry_rejected=True), {"private": "rejected"}
        )
        self.assertEqual(await self.bridge.consume(event(), retry_rejected=True), {})
        self.assertEqual(self.chat.await_count, 2)
        self.ha.assert_awaited_once()

    async def test_recovery_never_resends_accepted_target(self):
        self.ha.side_effect = [False, True]
        await self.bridge.consume(event())
        self.assertEqual(
            await self.bridge.consume(event(), retry_rejected=True), {"ha": "accepted"}
        )
        self.assertEqual(await self.bridge.consume(event(), retry_rejected=True), {})
        self.chat.assert_awaited_once()

    async def test_exceptions_unconfirmed_and_timeout_are_not_replayed(self):
        async def stall(_):
            await asyncio.Event().wait()

        self.ha.side_effect = RuntimeError("secret-credential")
        for send in (stall, AsyncMock(return_value=None), AsyncMock(return_value=1)):
            bridge = Bridge("secret-thread", ha=self.ha, private=send, timeout=0.05)
            self.assertEqual(await bridge.consume(event()), {"ha": "unknown", "private": "unknown"})
            self.assertEqual(await bridge.consume(event(), retry_rejected=True), {})

    async def test_cancellation_suppresses_possible_duplicates(self):
        started = asyncio.Event()

        async def uncertain(_):
            started.set()
            await asyncio.Event().wait()

        bridge = Bridge("secret-thread", private=uncertain)
        task = asyncio.create_task(bridge.consume(event()))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(await bridge.consume(event(), retry_rejected=True), {})

    async def test_deduplication_is_bounded(self):
        bridge = Bridge("secret-thread", private=self.chat)
        for i in range(257):
            await bridge.consume(event(turn_id=str(i)))
        self.assertEqual(await bridge.consume(event(turn_id="1")), {})
        self.assertEqual(await bridge.consume(event(turn_id="0")), {"private": "accepted"})
