"""Opt-in adapters. Only redacted observations ever reach disk."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import sys
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path

from automaa_status import InvalidStatus
from automaa_status.ecosystem import SOURCES, Observation, TaskObserver
from automaa_status.mxu import LOOPBACK, check_port, read_mxu

from . import wpf
from .outbox import StoreError, private_dir, write_private

Save = Callable[[Observation], None]


def _port(text: str) -> int:
    port = int(text)
    try:
        check_port(port)
    except InvalidStatus:
        raise argparse.ArgumentTypeError("expected a TCP port") from None
    return port


def arguments(parser: argparse.ArgumentParser):
    kinds = parser.add_subparsers(dest="kind", required=True)
    for name in SOURCES:
        cmd = kinds.add_parser(name, allow_abbrev=False)
        cmd.add_argument(
            "--directory", type=Path, required=True, help="仅保存脱敏状态的专用 sources 目录"
        )
        if name == "mxu":
            cmd.add_argument("--port", type=_port, default=12701, help="本机 MXU API 端口")
            cmd.add_argument("--interval", type=int, default=30, help="定期读取间隔秒数，默认 30")
            mode = cmd.add_mutually_exclusive_group()
            mode.add_argument("--once", action="store_true", help="仅取一次")
            mode.add_argument(
                "--events",
                action="store_true",
                help="额外使用本机 WebSocket 触发刷新，需要 aiohttp",
            )
        if name == "maa-wpf":
            cmd.add_argument(
                "--port", type=_port, default=18420, help="Windows 通知接收端口，仅本机"
            )


def consume(kind: str, save: Save) -> int:
    collector = TaskObserver(kind)
    found = False
    stream = sys.stdin.buffer
    while raw := stream.readline(65537):
        if len(raw) > 65536:
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(65537)
            continue
        now = datetime.now(timezone.utc)
        try:
            if kind == "maa-core":
                doc = json.loads(raw)
                if not isinstance(doc, dict):
                    continue
                value = collector.callback(doc.get("msg"), now)
            else:
                value = collector.log(raw.decode("utf-8"), now)
        except (ValueError, RecursionError):
            continue
        if value:
            save(value)
            found = True
    if not found:
        print("没有收到可识别的任务事件，未生成快照。", file=sys.stderr)
    return 0 if found else 1


def invalidates(raw: str) -> bool:
    try:
        doc = json.loads(raw)
        return isinstance(doc, dict) and doc.get("type") in ("state-changed", "maa-callback")
    except (ValueError, RecursionError):
        return False


async def _listen(port: int, refresh: asyncio.Event):
    import aiohttp

    async def reject_redirect(*args):
        raise InvalidStatus("redirect refused")

    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(reject_redirect)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=5),
        trust_env=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        trace_configs=[trace],
    ) as session:
        while True:
            try:
                async with session.ws_connect(
                    f"ws://{LOOPBACK}:{port}/api/ws",
                    heartbeat=30,
                    max_msg_size=65536,
                    autoclose=True,
                ) as socket:
                    refresh.set()
                    async for message in socket:
                        if message.type == aiohttp.WSMsgType.TEXT and invalidates(message.data):
                            refresh.set()
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError, InvalidStatus):
                pass
            print("MXU 事件流断开，继续定期读取。", file=sys.stderr)
            await asyncio.sleep(5)


async def sample(port: int, interval: int, once: bool, events: bool, save: Save) -> int:
    check_port(port)
    if not 1 <= interval <= 86400:
        raise StoreError("expected interval between 1 and 86400")
    refresh = asyncio.Event()
    if events:
        try:
            import aiohttp  # noqa: F401
        except ImportError:
            raise StoreError("--events requires aiohttp; omit it for polling") from None
    listener = asyncio.create_task(_listen(port, refresh)) if events else None
    try:
        while True:
            refresh.clear()
            try:
                obs = await asyncio.to_thread(read_mxu, port)
            except InvalidStatus:
                print("无法读取 MXU 状态，保留原快照时间。", file=sys.stderr)
                if once:
                    return 1
            else:
                save(obs)
                if once:
                    return 0
            try:
                await asyncio.wait_for(refresh.wait(), interval)
            except asyncio.TimeoutError:
                continue
            # Coalesce callback bursts. Never project or persist untrusted socket data.
            await asyncio.sleep(0.4)
    finally:
        if listener:
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener


async def collect(args: argparse.Namespace) -> int:
    directory = args.directory
    if os.name == "nt":
        directory.mkdir(parents=True, exist_ok=True)
        info = directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise StoreError("expected private folder")
    else:
        private_dir(directory)

    def save(value: Observation):
        write_private(directory / f"{args.kind}.json", value.encode())

    if args.kind == "mxu":
        return await sample(args.port, args.interval, args.once, args.events, save)
    if args.kind == "maa-wpf":
        await wpf.serve(args.port, save)
        return 0
    return consume(args.kind, save)
