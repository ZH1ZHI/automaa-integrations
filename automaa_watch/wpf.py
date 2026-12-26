"""Passive Windows GUI endpoints. No command queue or arbitrary content forwarding."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from collections.abc import Callable
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer

from automaa_status.ecosystem import Observation
from automaa_status.mxu import LOOPBACK

from .outbox import StoreError

MAX_BODY = 65536


class Ingress:
    def __init__(self, user: str, device: str, token: str):
        if bool(user) != bool(device) or (not user and not token):
            raise StoreError("set AUTOMAA_WPF_USER and AUTOMAA_WPF_DEVICE, or AUTOMAA_WPF_TOKEN")
        if token and (
            len(token) < 16
            or not token.isascii()
            or not token.isprintable()
            or token.strip() != token
        ):
            raise StoreError("AUTOMAA_WPF_TOKEN needs at least 16 printable ASCII characters")
        self.user = user
        self.device = device
        self.token = token
        self.notice_at = None

    @classmethod
    def environment(cls):
        return cls(
            *(os.environ.get("AUTOMAA_WPF_" + name, "") for name in ("USER", "DEVICE", "TOKEN"))
        )

    def receive(
        self, path: str, body: dict, authorization: str | None, now: datetime
    ) -> Observation:
        if not isinstance(body, dict):
            raise ValueError
        outcome = None
        state = "unknown"
        if path == "/maa/webhook":
            if (
                not self.token
                or not authorization
                or not hmac.compare_digest(authorization, "Bearer " + self.token)
            ):
                raise ValueError
            if body != {"event": "notice"} and not (
                set(body) == {"title", "content"} and all(isinstance(v, str) for v in body.values())
            ):
                raise ValueError
            self.notice_at = now
            outcome = "notice"
        elif path in ("/maa/getTask", "/maa/reportStatus"):
            if not self.user or (body.get("user"), body.get("device")) != (self.user, self.device):
                raise ValueError
            if path == "/maa/getTask":
                state = "polling"
            else:
                if (
                    not isinstance(body.get("task"), str)
                    or not body["task"]
                    or not isinstance(body.get("payload"), str)
                    or body.get("status") not in ("SUCCESS", "FAILED")
                ):
                    raise ValueError
                outcome = "acknowledged" if body["status"] == "SUCCESS" else "rejected"
        else:
            raise ValueError
        if self.notice_at and self.notice_at > now:
            self.notice_at = None
        return Observation("maa-wpf", now, state, outcome, notice_at=self.notice_at)


class Listener(HTTPServer):
    """One bounded local request at a time. Don't perform hostname lookups."""

    server_bind = TCPServer.server_bind

    def __init__(self, port: int, ingress: Ingress, save: Callable[[Observation], None]):
        self.ingress = ingress
        self.save = save
        super().__init__((LOOPBACK, port), Handler)
        self.timeout = 0.5

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(3)
        return sock, addr


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status: int, raw: bytes = b"{}"):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        fields = self.headers
        expected = f"{LOOPBACK}:{self.server.server_address[1]}"
        if (
            fields.get_all("Host") != [expected]
            or fields.get("Origin")
            or "Transfer-Encoding" in fields
            or fields.get_content_type() != "application/json"
            or len(fields.get_all("Authorization", [])) > 1
            or len(fields.get_all("Content-Length", [])) != 1
        ):
            return self.reply(400)
        try:
            length = int(fields["Content-Length"])
            if not 0 < length <= MAX_BODY:
                return self.reply(413)
            raw = self.rfile.read(length)
            if len(raw) != length:
                return self.reply(400)
            value = self.server.ingress.receive(
                self.path, json.loads(raw), fields.get("Authorization"), datetime.now(timezone.utc)
            )
        except (ValueError, TypeError, RecursionError):
            return self.reply(400)
        try:
            self.server.save(value)
        except (OSError, StoreError):
            return self.reply(503)
        self.reply(200, b'{"tasks":[]}' if self.path == "/maa/getTask" else b"{}")


async def serve(port: int, save: Callable[[Observation], None]):
    with Listener(port, Ingress.environment(), save) as server:
        print(f"MAA Windows · http://{LOOPBACK}:{port} · 只读", flush=True)
        while True:
            await asyncio.to_thread(server.handle_request)
