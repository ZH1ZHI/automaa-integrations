"""Feed the same disposable snapshots to the HA ZIP, AstrBot ZIP and Watch zipapp."""

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(TESTS))
SOURCES = ("maa-cli", "maa-core", "maa-wpf")
SCENES = ("运行中", "等待核对", "续跑中", "已完成", "作战失败", "客户端断线", "快照损坏", "已完成")


def ha_worker():
    # Only the HA interpreter imports HA. The sidecar cannot connect or listen.
    import unittest

    import ha_offline as ha

    sys.addaudithook(ha.block_network)
    sys.path[:0] = [str(ROOT / "lab"), str(ROOT / "lab/automaa_lab")]
    from prepare import setup_sources
    from scenes import write_scene

    ha.USE_ARCHIVE = True

    class Sidecar(ha.CoreTest):
        def change(self, scene):
            invalid = scene in ("客户端断线", "快照损坏")
            write_scene(self.dir, "运行中" if invalid else scene)
            sources = self.path.parent / "sources"
            if scene in ("作战失败", "已完成"):
                # Derive the shared observation from the packaged parser, not a final-state stub.
                from custom_components.automaa.automaa_status.ecosystem import TaskObserver

                observer = TaskObserver("maa-cli")
                action = "Error" if scene == "作战失败" else "Completed"
                now = datetime.now(timezone.utc)
                for line in (
                    "Fight Start",
                    "Fight Completed",
                    "StrongholdProtocol Start",
                    f"StrongholdProtocol {action}",
                    "AllTasksCompleted",
                ):
                    value = observer.log(line, now)
                    self.assertIsNotNone(value, line)
                self.assertEqual(value.completed, 1 if scene == "作战失败" else 2)
                (sources / "maa-cli.json").write_bytes(value.encode())
            if invalid:
                path = self.path if scene == "快照损坏" else sources / "maa-cli.json"
                path.write_text('{"private":"fixture-only-value"}', encoding="utf-8")
            return {k: json.loads((sources / f"{k}.json").read_bytes()) for k in SOURCES} | {
                "automaa": json.loads(self.path.read_bytes())
            }

        async def runTest(self):
            ids = None
            while line := await asyncio.to_thread(sys.stdin.readline):
                scene = json.loads(line)
                self.assertIn(scene, SCENES)
                data = await self.hass.async_add_executor_job(self.change, scene)
                entries = self.manager.async_entries("automaa")
                if ids is None:
                    self.assertFalse(entries)
                    self.assertEqual(await setup_sources(self.hass), 44)
                    ids = set(self.registry.entities)
                else:
                    for entry in entries:
                        await entry.runtime_data.async_refresh()
                self.assertEqual(set(self.registry.entities), ids)
                running = scene in ("运行中", "续跑中", "客户端断线", "快照损坏")
                expected = "running" if running else "idle"
                native = "unavailable" if scene == "快照损坏" else expected
                self.assertEqual(self.entity("state").state, native)
                if native == "running":
                    self.assertEqual(
                        float(self.entity("progress").state), 80 if scene == "续跑中" else 40
                    )
                if native == "idle":
                    self.assertEqual(
                        self.entity("failed", ha.A).state, str(int(scene == "作战失败"))
                    )
                    self.assertEqual(
                        self.entity("unconfirmed", ha.A).state, str(int(scene == "等待核对"))
                    )
                for key in SOURCES:
                    state = self.entity("integration_state", mode=key).state
                    if key == "maa-wpf":
                        self.assertEqual(state, "polling" if running else "undetermined")
                    elif key == "maa-cli" and scene == "客户端断线":
                        self.assertEqual(state, "unavailable")
                    else:
                        self.assertEqual(state, expected)
                        self.assertEqual(
                            self.entity("failed", mode=key).state, str(int(scene == "作战失败"))
                        )
                for entity in self.hass.states.async_all():
                    self.assertNotIn("fixture-only-value", str(entity))
                print(json.dumps(data), flush=True)

    result = unittest.TextTestRunner().run(Sidecar())
    if not result.wasSuccessful():
        raise SystemExit(1)


WATCH = """
import runpy, sys
sys.path.insert(0, sys.argv[1])
from lab_common import guard
sys.addaudithook(guard({int(sys.argv[2])}))
sys.argv = sys.argv[3:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


async def exercise(root, settings, core):
    from astrbot_delivery_loopback import lab, open_mock, read, receipt, require_local

    require_local({settings["ws"], settings["https"]})
    assert lab.HOST == "127.0.0.1"
    folder = root / lab.DATA
    (folder / "sources").mkdir(exist_ok=True)
    env = {
        "PATH": os.defpath,
        "HOME": str(root / "home"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "en_US.UTF-8",
    }
    ha = await asyncio.create_subprocess_exec(
        sys.argv[1],
        "-I",
        "-B",
        str(Path(__file__).resolve()),
        "--ha-worker",
        cwd=root,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    calls = pushes = 0

    async def change(scene):
        ha.stdin.write((json.dumps(scene) + "\n").encode())
        await ha.stdin.drain()
        row = await asyncio.wait_for(ha.stdout.readline(), 40)
        assert row, "HA stopped before the simulated scene was verified"
        data = json.loads(row)
        assert set(data) == {*SOURCES, "automaa"}
        for source in SOURCES:
            lab.write_json(folder / "sources" / f"{source}.json", data[source])
        lab.write_json(folder / "status.json", data["automaa"])

    async def observe(source, *, invalid=False):
        nonlocal calls
        assert source in ("automaa", "maa-cli")
        input_args = (
            ("--file", folder / "status.json")
            if source == "automaa"
            else ("--observation", folder / "sources/maa-cli.json")
        )
        port = settings["https"]
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-B",
            "-S",
            "-c",
            WATCH,
            str(root),
            str(port),
            ROOT / "dist/automaa-watch.pyz",
            "watch",
            *input_args,
            "--once",
            "--send",
            "--state-dir",
            root / ("queue-" + source),
            "--failure-threshold",
            "2",
            cwd=root,
            env=dict(
                env,
                AUTOMAA_WEBHOOK_URL=f"https://{lab.HOST}:{port}/automaa/events",
                AUTOMAA_WEBHOOK_SECRET=(folder / "watch.secret").read_text(),
                SSL_CERT_FILE=str(folder / "watch.crt"),
            ),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(child.communicate(), 15)
            assert child.returncode == int(invalid) and b"deferred" not in err and not out, (
                source,
                child.returncode,
            )
            assert b"fixture-only-value" not in err
            calls += 1
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()

    async def take(ws, expected):
        echo, who, text = await read(ws)
        assert who == lab.FRIEND and "fixture-only-value" not in text
        assert "StrongholdProtocol" not in text
        assert expected in text, (expected, text)
        await receipt(ws, echo)
        return text

    async def ask(ws, suffix, expected):
        await ws.send(json.dumps(lab.payload("MAA " + suffix)))
        return await take(ws, expected)

    async def alert(ws, expected):
        nonlocal pushes
        assert (await take(ws, expected)).startswith("AutoMAA 提醒")
        pushes += 1

    try:
        async with await open_mock(root, settings, core) as ws:
            await ask(ws, "订阅 异常 恢复 设备", "已订阅")
            for index, scene in enumerate(SCENES):
                await change(scene)
                native, cli, maacore, wpf = (await ask(ws, "状态", "AutoMAA")).split("\n\n")
                assert (
                    cli.startswith("MAA CLI")
                    and maacore.startswith("MaaCore")
                    and wpf.startswith("MAA Windows")
                )
                expected = {
                    "运行中": "40%",
                    "等待核对": "未确认 1 步",
                    "续跑中": "80%",
                    "已完成": "🟢 完成",
                    "作战失败": "失败 1 步",
                    "客户端断线": "40%",
                    "快照损坏": "状态不可用",
                }[scene]
                assert expected in native, (scene, native)
                if scene == "快照损坏":
                    for command in ("上号", "出门 1"):
                        text = await ask(ws, command, "状态不可用")
                        assert all(k not in text for k in ("上次记录", "实测", "占用", "🟩"))
                else:
                    login = await ask(ws, "上号", "无法检测手机登录")
                    assert ("当前未见占用" if "%" not in expected else expected) in login
                    measured = await ask(ws, "出门 1", "实测 120/135")
                    assert "主号" in measured and "130/135" not in measured
                    assert "近期读数 1/2" in measured
                if "%" in expected:
                    greens = int(expected[:-1]) // 10
                    assert "🟩" * greens + "🟥" * (10 - greens) in native
                else:
                    assert "🟩" not in native and "🟥" not in native
                if scene in ("运行中", "续跑中", "客户端断线", "快照损坏"):
                    assert "运行中" in maacore and "仅收到轮询" in wpf
                    assert ("状态暂不可用" if scene == "客户端断线" else "运行中") in cli
                if scene in ("已完成", "作战失败"):
                    label = "🟢 完成" if scene == "已完成" else "🔴 失败"
                    assert label in cli and label in maacore and "收到通知" in wpf
                if index == 0:
                    await observe("automaa")
                    await observe("maa-cli")
                elif scene == "作战失败":
                    await observe("maa-cli")
                    await alert(ws, "观察到任务失败或中断")
                    await observe("maa-cli")
                elif scene in ("客户端断线", "快照损坏"):
                    source = "maa-cli" if scene == "客户端断线" else "automaa"
                    for _ in range(3):
                        await observe(source, invalid=True)
                    await alert(ws, "暂时没有有效的新状态" if source == "maa-cli" else "连续 2 次")
                elif index == len(SCENES) - 1:
                    await observe("maa-cli")
                    await alert(ws, "已重新收到有效状态")
                    await alert(ws, "已观察到新的完成结果")
                    await observe("automaa")
                    await alert(ws, "已恢复读取状态")
                    await observe("maa-cli")
                    await observe("automaa")
            await ask(ws, "退订", "已退订")
            await ask(ws, "16", "尚未订阅")
            assert calls == 14 and pushes == 6
            print(
                f"Packaged HA, AstrBot and Watch verified: {len(SCENES)} snapshots, 44 HA entities, {calls} Watch reads, {pushes} alerts",
                flush=True,
            )
    finally:
        ha.stdin.close()
        try:
            await asyncio.wait_for(ha.wait(), 15)
        finally:
            if ha.returncode is None:
                ha.kill()
                await ha.wait()
    assert ha.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    if sys.argv[1:] == ["--ha-worker"]:
        ha_worker()
    else:
        from astrbot_menu_loopback import run_core

        if len(sys.argv) != 2:
            raise SystemExit("Supply the path to the Python interpreter with HA installed.")
        sys.argv[1] = os.path.abspath(sys.argv[1])
        run_core(exercise, file_sources=SOURCES)
