"""Use the zipapp's HTTP bytes and the plugin's actual aiohttp parser. TLS stays in memory."""

import asyncio
import http.client
import logging
import os
import ssl
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / "tests"),
    str(ROOT / "dist/automaa-watch.pyz"),
    str(ROOT / "dist/astrbot_plugin_automaa.zip"),
]


def prohibit_network(event, args):
    if event in (
        "socket.bind",
        "socket.connect",
        "socket.getaddrinfo",
        "socket.sendto",
        "subprocess.Popen",
    ):
        raise AssertionError("Unexpected external operation")


sys.addaudithook(prohibit_network)
from aiohttp import web  # noqa: E402
from tls_fixture import contexts  # noqa: E402

from astrbot_plugin_automaa.queries import Caller  # noqa: E402
from astrbot_plugin_automaa.receiver import Receiver  # noqa: E402
from automaa_watch.transport import Webhook  # noqa: E402

SECRET = "a-test-secret-shared-with-the-zipapp"
URL = "https://127.0.0.1:18419/automaa/events"


def request_bytes(event):
    """Capture serialization from the real HTTP client without connecting."""
    chunks = []

    class CaptureConnection(http.client.HTTPSConnection):
        def connect(self):
            self.sock = SimpleNamespace(sendall=chunks.append, close=lambda: None)

        def getresponse(self):
            return SimpleNamespace(status=202)

    with patch("automaa_watch.transport.HTTPSConnection", CaptureConnection):
        Webhook(URL, SECRET)(event)
    return b"".join(chunks)


def handshake(client, server):
    to_server = ssl.MemoryBIO()
    to_client = ssl.MemoryBIO()
    sender = client.wrap_bio(to_client, to_server, server_hostname="127.0.0.1")
    target = server.wrap_bio(to_server, to_client, server_side=True)
    for _ in range(10):
        for peer in (sender, target):
            try:
                peer.do_handshake()
            except ssl.SSLWantReadError:
                pass
        if sender.version() and target.version():
            return sender, target
    raise AssertionError("TLS handshake did not complete")


class MemoryTransport(asyncio.Transport):
    def __init__(self, peer):
        self.peer = peer
        self.written = asyncio.Event()
        self.closed = False

    def get_extra_info(self, name, default=None):
        return {"sslcontext": self.peer.context, "ssl_object": self.peer}.get(name, default)

    def write(self, chunk):
        self.peer.write(chunk)
        self.written.set()

    def close(self):
        self.closed = True

    def is_closing(self):
        return self.closed


async def exchange(receiver, client, request):
    sender, peer = handshake(client, receiver.tls)
    connection = receiver.runner.server()
    pipe = MemoryTransport(peer)
    connection.connection_made(pipe)
    try:
        sender.write(request)
        connection.data_received(peer.read(len(request)))
        await asyncio.wait_for(pipe.written.wait(), timeout=2)
        status = sender.read().split(b"\r\n", 1)[0].split()[1]
        return int(status)
    finally:
        connection.connection_lost(None)


class PrivateReceiver(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        _, self.client, pem = contexts(folder)
        (folder / "watch.crt").write_text(pem)
        for name, data in (
            ("watch.key", (folder / "loopback.pem").read_bytes()),
            ("watch.secret", SECRET.encode()),
        ):
            (folder / name).write_bytes(data)
            (folder / name).chmod(0o600)
        self.config = {"bot_id": "10000", "users": ["10001"], "notify_mode": "https"}
        self.sender = AsyncMock(return_value=True)
        self.receiver = Receiver(folder, self.config, self.sender, logging.getLogger("test"))
        with patch.object(web.TCPSite, "start", new_callable=AsyncMock) as no_bind:
            await self.receiver.start()
            no_bind.assert_awaited_once()
        self.addAsyncCleanup(self.receiver.stop)
        self.receiver.queue.command(
            Caller("aiocqhttp", "10000", "10001", "private"), "lab", "MAA 订阅"
        )
        self.event = {
            "version": 1,
            "id": str(uuid4()),
            "time": datetime.now(timezone.utc).isoformat(),
            "type": "run.failed",
            "data": {"plan": 3, "failed_steps": 2},
        }
        self.body = request_bytes(self.event)
        self.pem = pem

    async def test_new_webhook_during_backoff_does_not_postpone_the_head(self):
        self.client.load_verify_locations(cadata=self.pem)
        rejected, drained = asyncio.Event(), asyncio.Event()
        attempts = []
        offset = 0

        async def send(_platform, _bot, _user, text):
            attempts.append(text)
            if len(attempts) == 1:
                rejected.set()
                return False
            if len(attempts) == 3:
                drained.set()
            return True

        self.sender.side_effect = send
        next_body = request_bytes(
            dict(self.event, id=str(uuid4()), data={"plan": 4, "failed_steps": 1})
        )
        # Advance only the queue's wall clock. The real worker, wake event, and timers run normally.
        with patch("astrbot_plugin_automaa.notifications.time", time=lambda: time.time() + offset):
            self.assertEqual(await exchange(self.receiver, self.client, self.body), 202)
            await asyncio.wait_for(rejected.wait(), timeout=1)
            async with self.receiver.queue.lock:
                offset = 28
            self.assertEqual(await exchange(self.receiver, self.client, next_body), 202)
            await asyncio.wait_for(drained.wait(), timeout=5)
            async with self.receiver.queue.lock:
                status = self.receiver.queue.command(
                    Caller("aiocqhttp", "10000", "10001", "private"), "lab", "MAA 订阅状态"
                )
                self.assertIn("待送达 0", status)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(attempts[0], attempts[1])
        self.assertIn("方案 3", attempts[1])
        self.assertIn("方案 4", attempts[2])

    async def test_stop_allows_an_in_flight_ack_before_closing(self):
        self.client.load_verify_locations(cadata=self.pem)
        started = asyncio.Event()
        acknowledged = asyncio.Event()

        async def slow_ack(*_):
            started.set()
            await asyncio.sleep(0.025)
            acknowledged.set()
            return True

        self.sender.side_effect = slow_ack
        self.assertEqual(await exchange(self.receiver, self.client, self.body), 202)
        await asyncio.wait_for(started.wait(), timeout=1)
        await self.receiver.stop()
        self.assertTrue(acknowledged.is_set())

    async def test_trust_signature_and_accepted_receipt(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            handshake(self.client, self.receiver.tls)
        self.client.load_verify_locations(cadata=self.pem)
        self.assertIn(b"POST /automaa/events HTTP/1.1", self.body)
        tampered = self.body.replace(b'"plan":3', b'"plan":5')
        self.assertNotEqual(tampered, self.body)
        self.assertEqual(await exchange(self.receiver, self.client, tampered), 401)
        self.sender.assert_not_awaited()
        self.assertEqual(await exchange(self.receiver, self.client, self.body), 202)
        self.assertEqual(await exchange(self.receiver, self.client, self.body), 204)
        async with self.receiver.queue.lock:
            self.sender.assert_awaited_once()
        platform, bot, user, text = self.sender.await_args.args
        self.assertEqual((platform, bot, user), ("lab", "10000", "10001"))
        self.assertIn("方案 3", text)
        self.assertIn("2 步失败", text)


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main()
