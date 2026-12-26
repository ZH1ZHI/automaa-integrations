"""Signed Watch input. Only create a listener when explicitly configured."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import ssl
import stat
from ipaddress import IPv4Address
from logging import Logger
from pathlib import Path

from .notifications import IDLE_POLL, MODES, NotificationQueue, Sender
from .queries import ID, ids

HEADERS = ("X-AutoMAA-Timestamp", "X-AutoMAA-Signature", "Idempotency-Key")
MAX_BODY = 65536


def _private_file(file: Path):
    info = file.lstat()
    if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o077):
        raise ValueError("expected a private regular file")


def settings(folder: Path, config: dict) -> tuple[str, int, ssl.SSLContext | None, str]:
    mode = config.get("notify_mode")
    host = config.get("notify_host", "127.0.0.1")
    port = config.get("notify_port", 18419)
    bot = config.get("bot_id")
    if (
        mode not in MODES
        or not isinstance(bot, str)
        or not ID.fullmatch(bot)
        or not ids(config.get("users")) - {bot}
        or type(port) is not int
        or not 1 <= port <= 65535
        or not isinstance(host, str)
        or str(IPv4Address(host)) != host
        or (mode == "proxy" and host != "127.0.0.1")
    ):
        raise ValueError("invalid Watch configuration")
    file = folder / "watch.secret"
    _private_file(file)
    with file.open("rb") as stream:
        raw = stream.read(1025)
    secret = raw.decode().rstrip("\r\n")
    if (
        len(raw) > 1024
        or len(secret.encode()) < 32
        or secret.strip() != secret
        or not secret.isprintable()
    ):
        raise ValueError("invalid Watch secret")
    context = None
    if mode == "https":
        private_key = folder / "watch.key"
        _private_file(private_key)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "watch.crt", private_key, password="")
    return host, port, context, secret


class Receiver:
    def __init__(self, folder: Path, config: dict, send: Sender, logger: Logger):
        from aiohttp import web

        self.host, self.port, self.tls, key = settings(folder, config)
        self.send = send
        self.logger = logger
        self.wake = asyncio.Event()
        self.worker = None
        self.closing = False
        self.app = web.Application(client_max_size=MAX_BODY + 1)
        self.app.router.add_post("/automaa/events", self.receive)
        self.runner = web.AppRunner(
            self.app, access_log=None, shutdown_timeout=5, auto_decompress=False
        )
        self.queue = NotificationQueue(folder, config, key)

    async def start(self):
        from aiohttp import web

        try:
            await self.runner.setup()
            site = web.TCPSite(self.runner, self.host, self.port, ssl_context=self.tls)
            await site.start()
            self.worker = asyncio.create_task(self._drain(), name="automaa-private-alerts")
        except BaseException:
            await self.stop()
            raise

    async def stop(self):
        if self.closing:
            return
        self.closing = True
        self.wake.set()
        try:
            await self.runner.cleanup()
        finally:
            try:
                # Let any outstanding, time-bounded OneBot request record its receipt.
                if self.worker is not None:
                    await self.worker
            finally:
                self.queue.close()

    async def receive(self, request):
        from aiohttp import web

        if request.content_type != "application/json" or request.headers.get("Content-Encoding"):
            return web.Response(status=415)
        if any(len(request.headers.getall(name, [])) != 1 for name in HEADERS):
            return web.Response(status=401)
        if request.content_length is not None and request.content_length > MAX_BODY:
            return web.Response(status=413)
        try:
            body = await asyncio.wait_for(request.read(), timeout=5)
        except asyncio.TimeoutError:
            return web.Response(status=408)
        if self.closing:
            return web.Response(status=503)
        if len(body) > MAX_BODY:
            return web.Response(status=413)
        try:
            status = self.queue.accept(body, request.headers)
        except sqlite3.Error:
            self.logger.warning("AutoMAA 提醒暂时无法保存，请检查数据目录。")
            return web.Response(status=503)
        if status == 202:
            self.wake.set()
        return web.Response(status=status)

    async def _drain(self):
        while not self.closing:
            self.wake.clear()
            try:
                attempted = await self.queue.deliver(self.send)
                delay = 1 if attempted else self.queue.retry_wait()
            except sqlite3.Error:
                self.logger.warning("AutoMAA 提醒队列暂时不可用。")
                delay = IDLE_POLL
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
