"""Exercise the installed AstrBot ZIP over an isolated reverse OneBot connection."""

import asyncio
import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from websockets.asyncio.client import connect

REPO = Path(__file__).resolve().parents[1]
LAB = REPO / "lab/resident"
sys.path.insert(0, str(LAB))
import lab_common as lab  # noqa: E402
from resident import issue_certificate  # noqa: E402


def prepare(root, users=(lab.FRIEND,), file_sources=()):
    with socket.socket() as ws, socket.socket() as https:
        for sock in (ws, https):
            sock.bind((lab.HOST, 0))
        settings = {"ws": ws.getsockname()[1], "https": https.getsockname()[1]}
    for folder in ("home", "tmp", lab.DATA, "astrbot/data/config"):
        (root / folder).mkdir(parents=True)
    for name in ("lab_common.py", "worker.py"):
        shutil.copyfile(LAB / name, root / name)
    with ZipFile(REPO / "dist" / (lab.PLUGIN + ".zip")) as arc:
        assert all(
            Path(f).parts[0] == lab.PLUGIN and ".." not in Path(f).parts for f in arc.namelist()
        )
        arc.extractall(root / "astrbot/data/plugins")
    lab.write_json(root / "lab.json", settings)
    (root / "ws.token").write_text(secrets.token_urlsafe(32))
    (root / lab.DATA / "watch.secret").write_text(secrets.token_urlsafe(36))
    issue_certificate(root / lab.DATA)
    lab.write_json(
        root / "astrbot/data/config" / (lab.PLUGIN + "_config.json"),
        {
            "bot_id": str(lab.BOT),
            "users": [str(user) for user in users],
            "groups": [],
            "account_aliases": ["1.1=主号", "1.2=副号"],
            "daily_enabled": True,
            "source": "file" if file_sources else "demo",
            "extra_sources": list(file_sources),
            "notify_mode": "https",
            "notify_host": lab.HOST,
            "notify_port": settings["https"],
        },
    )
    return settings


async def open_mock(root, settings, process):
    headers = {
        "X-Self-ID": str(lab.BOT),
        "X-Client-Role": "Universal",
        "Authorization": "Bearer " + (root / "ws.token").read_text(),
    }
    url = f"ws://{lab.HOST}:{settings['ws']}/ws"
    async with asyncio.timeout(55):
        while process.poll() is None:
            try:
                ws = await connect(
                    url, additional_headers=headers, proxy=None, open_timeout=3, close_timeout=1
                )
                break
            except OSError:
                await asyncio.sleep(0.25)
        else:
            raise RuntimeError("AstrBot exited during startup")

    return ws


async def exercise(root, settings, process):
    ws = await open_mock(root, settings, process)
    replies = ignored = pngs = 0
    friend_inputs = 0
    longest_wait = 0.0

    async def ask(command, expected=None, image=False, sender=lab.FRIEND):
        nonlocal replies, ignored, pngs, friend_inputs, longest_wait
        event = lab.payload(command)
        event["user_id"] = event["sender"]["user_id"] = sender
        friend_inputs += int(sender == lab.FRIEND)
        started = asyncio.get_running_loop().time()
        await ws.send(json.dumps(event))
        if expected is None:
            try:
                await asyncio.wait_for(ws.recv(), 0.9)
            except TimeoutError:
                ignored += 1
                return
            raise AssertionError("Unexpected activity for unrelated input")
        # AstrBot 4.29.4 queues the 31st message from a session until the
        # 60-second window rolls over. Keep the default Core policy in the lab.
        timeout = 70 if friend_inputs > 30 else 10
        frame = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        longest_wait = max(longest_wait, asyncio.get_running_loop().time() - started)
        assert frame["action"] == "send_private_msg", frame["action"]
        params = frame["params"]
        assert int(params["user_id"]) == lab.FRIEND and "group_id" not in params
        assert int(params.get("self_id", lab.BOT)) == lab.BOT
        parts = params["message"]
        if image == "dynamic" and "文字版" in parts[-1]["data"]["text"]:
            image = False
        assert [p["type"] for p in parts] == (["image", "text"] if image else ["text"]), [
            p["type"] for p in parts
        ]
        if image:
            data = parts[0]["data"]["file"]
            assert data.startswith("base64://")
            decoded = base64.b64decode(data[9:], validate=True)
            if image == "dynamic":
                assert decoded.startswith(b"\x89PNG") and len(decoded) <= 512_000
                assert decoded != (REPO / lab.PLUGIN / "menu.png").read_bytes()
            else:
                assert decoded == (REPO / lab.PLUGIN / "menu.png").read_bytes()
            pngs += 1
        assert expected in parts[-1]["data"]["text"], command
        replies += 1
        await ws.send(
            json.dumps(
                dict(
                    echo=frame["echo"],
                    status="ok",
                    retcode=0,
                    data={"message_id": event["message_id"]},
                )
            )
        )

    async with ws:
        await ask("1")
        await ask("MAA 卡片", "120 秒", image=True)
        await ask("2", sender=10003)
        await ask("2", "130/135")
        await ask("6")
        await ask("MAA 菜单", "MAA 6")
        await ask("6", "🟩" * 4 + "🟥" * 6)
        await ask("MAA 3", "未确认 1")
        await ask("MAA 卡片", "MAA 16", image=True)
        await ask("13", sender=10003)
        await ask("17")
        await ask("13", "120/135")
        await ask("13")
        await ask("MAA 方案 2", "需核对")
        await ask("MAA 账号 1 2", "实测 100")
        await ask("MAA 账号 副号", "副号")
        await ask("MAA 账号 主号", "120/135")
        await ask("MAA 账号 副号", sender=10003)
        await ask("MAA 上号", "账号 2 · 副号")
        await ask("MAA 出门", "实测 120/135")
        await ask("MAA 出门 2", "暂无近期实测")
        await ask("MAA 上号", sender=10003)
        await ask("MAA 出门 1", sender=10003)
        await ask("MAA 7", "早于定时")
        await ask("MAA 16", "尚未订阅")
        await ask("MAA 订阅状态", "尚未订阅")
        await ask("MAA 订阅", "已订阅")
        await ask("MAA 提醒", "待送达 0 条")
        await ask("MAA 订阅 理智 异常", "异常、理智")
        await ask("MAA 日报 20:30", "20:30")
        await ask("MAA 16", "20:30")
        await ask("MAA 日报", "快照内已结束")
        await ask("MAA 报告", "作战待确认")
        await ask("MAA 报告图 1", "MAA 报告", image="dynamic")
        await ask("MAA 报告图", sender=10003)
        await ask("MAA 日报图", "每日汇总", image="dynamic")
        await ask("MAA 理智图", "理智看板", image="dynamic")
        await ask("MAA 状态图", "运行状态", image="dynamic")
        await ask("MAA 出门图", "出门检查", image="dynamic")
        await ask("MAA 出门图", sender=10003)
        await ask("MAA 状态图", sender=10003)
        await ask("MAA 日报 20:40", sender=10003)
        await ask("MAA 退订", "已退订")
        await ask("MAA 日报状态", "未开启")
        await ask("MAA 16", "尚未订阅")
        await ask("MAA 卡片", sender=10003)
    print(
        f"AstrBot Core + OneBot loopback verified: {replies} private replies including {pngs} PNGs, {ignored} ignored inputs"
    )
    print(f"Core session: {friend_inputs} simulated inputs, longest reply wait {longest_wait:.2f}s")


def run_core(exercise, *, setup=None, **options):
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    os.umask(0o077)
    with TemporaryDirectory(prefix="automaa-menu-") as directory:
        root = Path(directory).resolve() / "AutoMAA-Local-Lab"
        settings = prepare(root, **options)
        if setup is not None:
            setup(root)
        env = {
            "HOME": str(root / "home"),
            "LANG": "en_US.UTF-8",
            "PATH": "/usr/bin:/bin",
            "TMPDIR": str(root / "tmp"),
        }
        with (root / "core.log").open("w") as log:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-B", str(root / "worker.py"), "core"],
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                asyncio.run(exercise(root, settings, proc))
            except BaseException:
                print((root / "core.log").read_text()[-2100:])
                raise
            finally:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def main():
    run_core(exercise)


if __name__ == "__main__":
    main()
