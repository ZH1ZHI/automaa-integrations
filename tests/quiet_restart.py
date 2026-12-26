"""Kill a disposable worker at SQLite transaction boundaries, then check the recovered queue."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_notifications as fx  # noqa: E402

EXIT = 73
BASE = fx.NOW
WEEK = 7 * 86400
CASES = (
    "subscribe",
    "hold",
    "accept",
    "extend",
    "resume",
    "narrow",
    "cancel",
    "revoke",
    "expire",
    "ack",
    "refuse",
    "tail",
    "newhold",
)


def open_queue(folder, revoked=False):
    users = [] if revoked else [fx.FRIEND.user]
    config = dict(bot_id=fx.BOT, users=users, groups=[], notify_mode="proxy")
    return fx.NotificationQueue(folder, config, fx.KEY)


def command(queue, words, dt):
    return queue.command(fx.FRIEND, "lab", "MAA " + words, now=BASE + dt)


def post(queue, index):
    when = BASE + (61 if index == 3 else index)
    kind, data = (
        ("source.recovered", dict(reason="unavailable"))
        if index == 2
        else ("run.failed", dict(plan=index, failed_steps=1))
    )
    event = fx.message(kind, data, id=str(UUID(int=index, version=4)), time=fx.stamp(when))
    return queue.accept(*fx.signed(event, now=when), now=when)


def prepare(folder, case):
    queue = open_queue(folder)
    try:
        if case == "subscribe":
            return
        assert "已订阅" in command(queue, "订阅", -1)
        if case != "hold":
            assert "已静默" in command(queue, "静默 1", 0)
        assert post(queue, 1) == 202
        if case != "accept":
            assert post(queue, 2) == 202
    finally:
        queue.close()


def interrupt(case, committed):
    # This branch is only used in a private temporary working directory.
    if not Path(".test-queue").is_file():
        raise ValueError("missing test marker")
    queue = open_queue(Path.cwd())

    def on_statement(sql):
        if sql.strip().upper() == "COMMIT":
            os._exit(EXIT)

    def arm():
        if not committed:
            queue.db.set_trace_callback(on_statement)

    called = []

    async def send(_platform, _bot, _user, text):
        called.append(text)
        if "共 2 条" not in text:
            return False
        if case == "lost":
            os._exit(EXIT)
        if case == "newhold":
            command(queue, "静默 1", 60)
        if case in ("tail", "newhold"):
            if post(queue, 3) != 202:
                return False
        # Only interrupt the acknowledgement. The new arrival is already durable.
        arm()
        return case != "refuse"

    words = {
        "subscribe": "订阅",
        "hold": "静默 1",
        "extend": "静默 2",
        "resume": "结束静默",
        "narrow": "订阅 异常",
        "cancel": "退订",
    }
    if case in words:
        arm()
        assert command(queue, words[case], 3)
    elif case == "accept":
        arm()
        assert post(queue, 2) == 202
    elif case in ("expire", "revoke"):
        if case == "revoke":
            queue.config["users"] = []
        arm()
        offset = WEEK + 3 if case == "expire" else 3
        assert asyncio.run(queue.deliver(send, now=BASE + offset)) == 0
        assert not called
    else:
        assert asyncio.run(queue.deliver(send, now=BASE + 60)) == 1
        assert len(called) == 1 and "共 2 条" in called[0]
    if not committed or queue.db.in_transaction:
        raise AssertionError("did not reach intended commit")
    os._exit(EXIT)


async def check(folder, case, committed):
    # On revocation the new configuration also survives a crash. Reopening
    # must finish pruning subscribers even when the first attempt rolled back.
    queue = open_queue(folder, revoked=case == "revoke")
    db = queue.db
    messages = []

    async def send(platform, bot, user, text):
        messages.append((platform, bot, user, text))
        return True

    async def flush(dt):
        before = len(messages)
        result = await queue.deliver(send, now=BASE + dt)
        assert result == len(messages) - before
        if not result:
            return ""
        assert result == 1 and messages[-1][:3] == ("lab", fx.BOT, fx.FRIEND.user)
        return messages[-1][-1]

    try:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        pending = db.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
        windows = db.execute("SELECT COUNT(*) FROM watch_quiet").fetchone()[0]
        if case == "subscribe":
            assert queue.subscribed_count() == int(committed)
            assert db.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 6 * int(committed)
            return
        if case == "revoke" or (case == "cancel" and committed):
            assert (queue.subscribed_count(), pending, windows) == (0, 0, 0)
            assert not await flush(300)
            return
        assert queue.subscribed_count() == 1
        if case == "expire":
            assert pending == (0 if committed else 2)
            assert not await flush(WEEK + 3)
            assert not db.execute("SELECT 1 FROM receipts").fetchone()
            return
        if case == "accept":
            assert pending == 1 + int(committed)
            assert post(queue, 2) == (204 if committed else 202)
        assert post(queue, 1) == post(queue, 2) == 204
        if case == "hold" and not committed:
            assert not windows
            assert "方案 1" in await flush(4)
            assert "🟢" in await flush(5)
        elif case == "ack" and committed:
            assert not pending and not await flush(61)
        elif case in ("tail", "newhold"):
            assert pending == (1 if committed else 3)
            if case == "newhold":
                assert not await flush(119)
                text = await flush(120)
                assert f"共 {pending} 条" in text and "方案 3" in text
            else:
                if not committed:
                    text = await flush(61)
                    assert "共 2 条" in text and "方案 3" not in text
                text = await flush(62)
                assert "方案 3" in text and "摘要" not in text
        else:
            deadline = 60
            if committed:
                deadline = {"hold": 63, "extend": 123, "resume": 3, "refuse": 90}.get(case, 60)
            # A committed manual resume has already removed the deadline.
            if not (case == "resume" and committed):
                assert not await flush(deadline - 0.01)
            digest = await flush(deadline)
            assert "静默摘要" in digest and "方案 1" in digest
            if case == "narrow" and committed:
                assert "共 1 条" in digest and "恢复" not in digest
            else:
                assert "共 2 条" in digest and "恢复 1 条" in digest
        assert not await flush(900)
        assert not db.execute("SELECT 1 FROM pending").fetchone()
        assert not db.execute("SELECT 1 FROM watch_quiet").fetchone()
    finally:
        queue.close()


def main():
    for case in (*CASES, "lost"):
        for committed in (False,) if case == "lost" else (False, True):
            with TemporaryDirectory() as name:
                folder = Path(name)
                prepare(folder, case)
                (folder / ".test-queue").touch()
                # Fixture extraction in the abruptly terminated worker must be
                # collected by the parent, including on platforms without fork().
                env = dict(os.environ, TMPDIR=name, TEMP=name, TMP=name)
                result = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        str(Path(__file__).resolve()),
                        "--interrupt",
                        case,
                        str(int(committed)),
                    ],
                    cwd=folder,
                    env=env,
                    timeout=30,
                )
                assert result.returncode == EXIT, (case, committed, result.returncode)
                try:
                    asyncio.run(check(folder, case, committed))
                except Exception as error:
                    raise AssertionError((case, committed)) from error
    print(
        json.dumps(
            dict(status="passed", commits=len(CASES), exits=2 * len(CASES) + 1, lost_ack_replayed=1)
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    if len(sys.argv) == 1:
        main()
    elif len(sys.argv) == 4 and sys.argv[1] == "--interrupt":
        interrupt(sys.argv[2], bool(int(sys.argv[3])))
    else:
        raise SystemExit("Run without arguments")
