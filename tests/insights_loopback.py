"""Compare synthetic HA readings to installed private replies from a real AstrBot Core.

With no flags, check one accelerated cycle and nine selected snapshots. With
--wall, use the normal HA timer and check every tick. Both applications use
disposable storage and synthetic data. No QQ session or game is involved.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(TESTS))
SELECTED = (0, 5, 9, 16, 17, 19, 22, 24, 27)
COMMANDS = ("上号", "出门 2", "出门图")


def ha_worker():
    # The child runs with HA's interpreter and denies every network request.
    import monitor_cadence

    def output(row, sim):
        value = dict(row, snapshot=sim.latest_input)
        print(json.dumps(value), flush=True)

    sys.argv.remove("--ha-worker")
    monitor_cadence.main(report=output)


def shift_snapshot(value, delta):
    """Move an accelerated synthetic clock to the local clock without changing ages."""
    if isinstance(value, list):
        return [shift_snapshot(row, delta) for row in value]
    if not isinstance(value, dict):
        return value
    return {
        key: (datetime.fromisoformat(v.replace("Z", "+00:00")) + delta).isoformat()
        if key in ("generatedAt", "observedAt", "fullAt", "startedAt", "updatedAt", "nextRunAt")
        else shift_snapshot(v, delta)
        for key, v in value.items()
    }


async def exercise(root, settings, proc, *, interpreter, wall, cycles):
    from astrbot_delivery_loopback import receipt, require_local
    from astrbot_menu_loopback import lab, open_mock

    require_local(set(settings.values()))
    arguments = ["--cycles", str(cycles)]
    if wall:
        arguments.append("--wall")
    folder = root / lab.DATA
    checks = pictures = ignored = reconnects = 0
    widths = []
    ha = None
    ws = None

    async def probe(suffix, expected, *, image=False):
        nonlocal checks, pictures
        event = lab.payload("MAA " + suffix)
        before = time.monotonic()
        await ws.send(json.dumps(event))
        result = json.loads(await asyncio.wait_for(ws.recv(), 10))
        elapsed = time.monotonic() - before
        params = result["params"]
        assert result["action"] == "send_private_msg" and "group_id" not in params
        assert (
            int(params.get("self_id", lab.BOT)) == lab.BOT and int(params["user_id"]) == lab.FRIEND
        )
        parts = params["message"]
        actual = [p["type"] for p in parts]
        if image and actual == ["image", "text"]:
            raw = parts[0]["data"]["file"]
            assert raw.startswith("base64://")
            png = base64.b64decode(raw[9:], validate=True)
            assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) <= 512_000
            assert int.from_bytes(png[16:20], "big") == 864
            pictures += 1
        else:
            assert actual == ["text"]
            if image:
                assert "文字版" in parts[-1]["data"]["text"]
        text = parts[-1]["data"]["text"]
        assert expected in text, (suffix, expected)
        assert all(
            k not in text
            for k in ("fixture-only", "http:", "https:", "planID", "activeID", "上次记录")
        )
        for line in text.splitlines():
            assert sum(1 if c.isascii() else 2 for c in line) <= 24, (suffix, "long output")
        await receipt(ws, result["echo"])
        checks += 1
        widths.append(elapsed)
        return text

    try:
        ws = await open_mock(root, settings, proc)
        ha = await asyncio.create_subprocess_exec(
            interpreter,
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "--ha-worker",
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            cwd=root,
            env={
                "PATH": os.defpath,
                "HOME": str(root / "home"),
                "TMPDIR": str(root / "tmp"),
                "LANG": "en_US.UTF-8",
            },
        )
        for i in range(30 * cycles):
            raw = await asyncio.wait_for(ha.stdout.readline(), 130)
            row = json.loads(raw)
            assert row["sample"] == i + 1
            doc = row.pop("snapshot")
            n = i % 30
            if not wall and n not in SELECTED:
                continue
            if n == 0 and i:
                await ws.close()
                ws = await open_mock(root, settings, proc)
                reconnects += 1
            broken = row["health"] != "healthy"
            if doc is not None and not wall:
                delta = datetime.now(timezone.utc) - datetime.fromisoformat(doc["generatedAt"])
                doc = shift_snapshot(doc, delta)
            lab.write_json(folder / "status.json", doc or {"private": "fixture-only"})
            if n in (0, 16, 22):
                blocked = lab.payload("MAA 出门图")
                blocked["user_id"] = blocked["sender"]["user_id"] = 10003
                await ws.send(json.dumps(blocked))
                try:
                    await asyncio.wait_for(ws.recv(), 0.5)
                except TimeoutError:
                    ignored += 1
                else:
                    raise AssertionError("Activity for unapproved caller")
            if broken:
                msg = "快照已过期" if doc else "状态不可用"
                for command in COMMANDS[:2]:
                    reply = await probe(command, msg)
                    assert not any(k in reply for k in ("未见占用", "实测", "理智偏高", "🟩"))
            else:
                key = {0: "10 分钟内有计划", 16: "运行中"}.get(n, "当前未见占用")
                login = await probe(COMMANDS[0], key)
                assert "无法检测手机登录" in login
                if n == 16:
                    assert "账号 1" in login and "当前方案 2" in login
                    assert "🟩" * 4 + "🟥" * 6 in login
                reading = "暂无近期实测" if n < 3 else "124/135" if n <= 9 else "70/135"
                energy = await probe(COMMANDS[1], reading)
                assert ("理智偏高" in energy) == (3 <= n <= 9)
                assert "方案 1" not in energy
            await probe(COMMANDS[2], "出门检查", image=True)
            print(
                json.dumps(
                    dict(
                        row,
                        checks=checks,
                        pictures=pictures,
                        ignored=ignored,
                        reconnects=reconnects,
                        slowest_ms=round(max(widths[-3:]) * 1000, 2),
                    )
                ),
                flush=True,
            )
        final = json.loads(await asyncio.wait_for(ha.stdout.readline(), 35))
        assert final["status"] == "passed" and final["polls"] == 30 * cycles
        assert final["events"] == 5 * cycles and final["wall"] == wall
        assert await asyncio.wait_for(ha.wait(), 20) == 0
        assert checks == 3 * (30 * cycles if wall else len(SELECTED)) and ignored == cycles * 3
        assert reconnects == cycles - 1
        assert (
            final["sha256"]
            == hashlib.sha256((ROOT / "dist/automaa-homeassistant.zip").read_bytes()).hexdigest()
        )
        print(
            json.dumps(
                dict(
                    final,
                    checks=checks,
                    pictures=pictures,
                    ignored=ignored,
                    reconnects=reconnects,
                    median_ms=round(statistics.median(widths) * 1000, 2),
                    longest_ms=round(max(widths) * 1000, 2),
                    plugin=hashlib.sha256(
                        (ROOT / "dist/astrbot_plugin_automaa.zip").read_bytes()
                    ).hexdigest(),
                )
            ),
            flush=True,
        )
    finally:
        if ws is not None:
            await ws.close()
        if ha is not None and ha.returncode is None:
            ha.terminate()
            try:
                await asyncio.wait_for(ha.wait(), 8)
            except TimeoutError:
                ha.kill()
                await ha.wait()


def main():
    from functools import partial

    from astrbot_menu_loopback import run_core

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "interpreter", type=os.path.abspath, help="Python with Home Assistant Core installed"
    )
    parser.add_argument("--cycles", type=int, choices=(1, 2, 3, 4), default=1)
    parser.add_argument("--wall", action="store_true")
    args = parser.parse_args()
    if args.cycles > 1 and not args.wall:
        parser.error("Multiple cycles require --wall")
    # A deliberately absent CLI file must never be needed by these commands.
    run_core(partial(exercise, **vars(args)), file_sources=("maa-cli",))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    if "--ha-worker" in sys.argv[1:]:
        ha_worker()
    else:
        main()
