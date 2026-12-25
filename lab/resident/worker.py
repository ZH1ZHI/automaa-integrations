"""LaunchAgent entry points, installed only inside the synthetic lab."""

import asyncio
import json
import os
import runpy
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import lab_common as lab  # noqa: E402

DATA = ROOT / lab.DATA
ASTR = ROOT / "astrbot"
CONTROL = ROOT / "control.json"


def watch(settings):
    os.environ.update(
        AUTOMAA_WEBHOOK_URL=f"https://{lab.HOST}:{settings['https']}/automaa/events",
        AUTOMAA_WEBHOOK_SECRET=(DATA / "watch.secret").read_text(),
        SSL_CERT_FILE=str(DATA / "watch.crt"),
    )
    sys.argv = [
        str(ROOT / "automaa-watch.pyz"),
        "watch",
        "--file",
        str(DATA / "status.json"),
        "--interval",
        "2",
        "--state-dir",
        str(ROOT / "watch"),
        "--send",
    ]
    runpy.run_path(sys.argv[0], run_name="__main__")


async def core(settings):
    os.chdir(ASTR)
    sys.path.insert(0, str(ASTR))
    from astrbot.core import LogBroker, astrbot_config, core_lifecycle, db_helper

    async def no_online_metadata():
        return None

    class LabPlugins(core_lifecycle.PluginManager):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.reserved_plugin_path = str(ASTR / "no-builtins")

    # Retain the real lifecycle, event bus, plugin manager, pipeline and OneBot adapter.
    core_lifecycle.PluginManager = LabPlugins
    core_lifecycle.update_llm_metadata = no_online_metadata
    core_lifecycle.html_renderer.initialize = no_online_metadata
    astrbot_config.update(
        platform=[
            {
                "id": "lab-onebot",
                "type": "aiocqhttp",
                "enable": True,
                "ws_reverse_host": lab.HOST,
                "ws_reverse_port": settings["ws"],
                "ws_reverse_token": (ROOT / "ws.token").read_text(),
            }
        ],
        provider=[],
        provider_sources=[],
        disable_metrics=True,
        disable_builtin_commands=True,
        log_level="WARNING",
        log_file_enable=False,
        trace_enable=False,
        http_proxy="",
    )
    for key in ("provider_settings", "dashboard", "provider_tts_settings", "provider_stt_settings"):
        astrbot_config[key]["enable"] = False
    astrbot_config.save_config()
    lifecycle = core_lifecycle.AstrBotCoreLifecycle(LogBroker(), db_helper)
    await lifecycle.initialize()
    plugins = lifecycle.plugin_manager.context.get_all_stars()
    if not any(s.name == lab.PLUGIN and getattr(s.star_cls, "receiver", None) for s in plugins):
        raise RuntimeError("AutoMAA plugin or HTTPS listener not ready")
    done = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, done.set)
    task = asyncio.create_task(lifecycle.start())
    task.add_done_callback(lambda _: done.set())
    try:
        await done.wait()
    finally:
        await lifecycle.stop()
        await task


def record(kind, **details):
    path = ROOT / "frames.jsonl"
    if path.exists() and path.stat().st_size > 4_000_000 and not lab.control(CONTROL, time.time()):
        path.replace(ROOT / "frames.previous.jsonl")
    with path.open("a") as log:
        print(json.dumps(dict(at=time.time(), kind=kind, **details)), file=log)


async def simulator(settings):
    from websockets.asyncio.client import connect
    from websockets.exceptions import WebSocketException

    demo = json.loads((ASTR / "data/plugins" / lab.PLUGIN / "demo.json").read_bytes())
    headers = {
        "X-Self-ID": str(lab.BOT),
        "X-Client-Role": "Universal",
        "Authorization": "Bearer " + (ROOT / "ws.token").read_text(),
    }
    uri = f"ws://{lab.HOST}:{settings['ws']}/ws"
    link = None
    idle_at = heartbeat = 0
    query = None
    while True:
        now = time.time()
        opts = lab.control(CONTROL, now)
        if opts:
            idle_at = 0
        elif now >= idle_at:
            lab.write_json(
                DATA / "status.json", lab.snapshot(demo, datetime.now(timezone.utc), "idle", [])
            )
            idle_at = now + 45
        if now >= heartbeat:
            lab.write_json(
                ROOT / "heartbeat.json", dict(at=now, connected=link is not None, active=bool(opts))
            )
            heartbeat = now + (2 if opts else 10)
        try:
            if opts.get("disconnect"):
                if link is not None:
                    await link.close()
                    record("disconnect")
                    link = None
                    heartbeat = 0
                await asyncio.sleep(0.5)
                continue
            if link is None:
                link = await connect(
                    uri,
                    additional_headers=headers,
                    proxy=None,
                    open_timeout=3,
                    close_timeout=2,
                    max_size=32768,
                )
                record("connected")
                heartbeat = 0
                await link.send(json.dumps(lab.payload("MAA 订阅")))
            if opts.get("query") and query != opts["query"]:
                query = opts["query"]
                await link.send(json.dumps(lab.payload("MAA 状态")))
                record("asked", request=query)
            try:
                raw = await asyncio.wait_for(link.recv(), timeout=0.5 if opts else 2)
            except asyncio.TimeoutError:
                continue
            frame = json.loads(raw)
            label = lab.classify(frame)
            reject = label == "unexpected" or (opts.get("reject") and label.startswith("run:"))
            message_id = int(time.time_ns() // 1_000_000 % 2**31)
            reply = {
                "echo": frame.get("echo"),
                "status": "failed" if reject else "ok",
                "retcode": 1200 if reject else 0,
                "data": {} if reject else {"message_id": message_id},
            }
            await link.send(json.dumps(reply))
            record("nack" if reject else "ack", label=label, message_id=message_id)
        except (OSError, WebSocketException, asyncio.TimeoutError) as exc:
            if link is not None:
                record("link_down", error=type(exc).__name__)
                await link.close()
            link = None
            heartbeat = 0
            await asyncio.sleep(1)


def main():
    os.umask(0o077)
    (role,) = sys.argv[1:]
    if role not in lab.JOBS or ROOT != Path.cwd() or ROOT.name != "AutoMAA-Local-Lab":
        raise SystemExit("Run via the local lab only")
    log = ROOT / f"{role}.log"
    if log.exists() and not log.is_symlink():
        log.chmod(0o600)
        if log.stat().st_size > 2_000_000:
            log.write_bytes(b"")
    settings = json.loads((ROOT / "lab.json").read_bytes())
    os.environ.clear()
    os.environ.update(
        PATH="/usr/bin:/bin",
        LANG="en_US.UTF-8",
        HOME=str(ROOT / "home"),
        TMPDIR=str(ROOT / "tmp"),
        ASTRBOT_ROOT=str(ASTR),
    )
    ports = {settings["ws"], settings["https"]}
    if len(ports) != 2 or not all(type(p) is int and 1024 < p < 65536 for p in ports):
        raise SystemExit("Invalid local ports")
    allowed = {"core": ports, "sim": {settings["ws"]}, "watch": {settings["https"]}}
    sys.addaudithook(lab.guard(allowed[role]))
    if role == "watch":
        watch(settings)
    else:
        asyncio.run(core(settings) if role == "core" else simulator(settings))


if __name__ == "__main__":
    main()
