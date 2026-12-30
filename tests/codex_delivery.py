"""Opt-in App Server → isolated Home Assistant Core and AstrBot + mock OneBot test."""

import asyncio
import json
import shutil
import sys
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent / "lab")]
from astrbot_delivery_loopback import ask, read, receipt, require_local  # noqa: E402
from astrbot_menu_loopback import lab, open_mock, run_core  # noqa: E402
from codex_notices import Bridge  # noqa: E402
from codex_turns import collect  # noqa: E402


def setup(root):
    """Load the probe next to the unchanged AutoMAA plugin, inside the guarded worker."""
    folder = root / "astrbot/data/plugins/astrbot_plugin_codex_fixture"
    folder.mkdir()
    (root / "codex-synthetic").touch()
    (folder / "metadata.yaml").write_text(
        "name: astrbot_plugin_codex_fixture\nauthor: AutoMAA\ndesc: Synthetic test only\nversion: v0.1.0\n"
    )
    shutil.copyfile(TESTS / "codex_lab_star.py", folder / "main.py")


@asynccontextmanager
async def home_assistant(root, binary):
    proc = await asyncio.create_subprocess_exec(
        binary,
        "-I",
        "-B",
        str(TESTS / "codex_ha.py"),
        cwd=root,
        env={
            "HOME": str(root / "home"),
            "TMPDIR": str(root / "tmp"),
            "LANG": "en_US.UTF-8",
            "PATH": "/usr/bin:/bin",
        },
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )

    async def fire(kind, data):
        proc.stdin.write(json.dumps([kind, data]).encode() + b"\n")
        await proc.stdin.drain()
        return json.loads(await proc.stdout.readline()) == [kind, data]

    try:
        yield fire
    finally:
        proc.stdin.close()
        try:
            assert await asyncio.wait_for(proc.wait(), 8) == 0
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise


async def exercise(root, settings, process, *, turns, binary):
    require_local({settings["ws"], settings["https"]})
    assert lab.HOST == "127.0.0.1"
    thread = turns[0]["params"]["threadId"]
    observed = []

    async def private(text):
        assert thread not in text and "PRIVATE_MARKER" not in text
        result = root / "codex-receipt.json"
        assert not result.exists()
        lab.write_json(root / "codex-pending.json", text)
        while not result.exists():
            await asyncio.sleep(0.02)
        confirmed = json.loads(result.read_bytes())
        result.unlink()
        return confirmed

    async def blocked(message):
        bridge = Bridge(thread, private=private)
        assert await bridge.consume(message) == {"private": "rejected"}

    async with (
        await open_mock(root, settings, process) as ws,
        home_assistant(root, binary) as fire,
    ):
        await blocked(turns[0])
        await ask(ws, lab.FRIEND, "订阅 全部", "类别 · 全部")
        bridge = Bridge(thread, private=private, ha=fire, timeout=12)
        for message, expected in zip(
            turns, ("🟢 本轮结束", "🔴 本轮失败", "🟠 本轮中断"), strict=True
        ):

            async def check_frame(label=expected):
                echo, target, text = await read(ws)
                assert target == lab.FRIEND
                assert text.splitlines()[:2] == ["【模拟】Codex", label]
                observed.append(label)
                await receipt(ws, echo)

            results, _ = await asyncio.gather(bridge.consume(message), check_frame())
            assert results == {"ha": "accepted", "private": "accepted"}
            assert await bridge.consume(message) == {}
        await ask(ws, lab.FRIEND, "取消提醒", "已退订")
        await blocked(turns[-1])
        assert len(observed) == 3
        try:
            await asyncio.wait_for(ws.recv(), 0.3)
        except asyncio.TimeoutError:
            pass
        else:
            raise AssertionError("Unexpected extra frame")
    print("App Server + loopback model: completed, failed, interrupted")
    print("Home Assistant: 3 events observed. AstrBot: 3 mock private receipts, 0 extra frames.")
    print("Blocked before subscription and after cancellation. No account connected.")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Usage: codex_delivery.py <HA Python>")
    turns = asyncio.run(collect())
    run_core(partial(exercise, turns=turns, binary=str(Path(sys.argv[1]).absolute())), setup=setup)
