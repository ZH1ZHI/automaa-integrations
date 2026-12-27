"""AutoMAA PR #12 HTTPS contract. Consumers provide a TLS-verifying, non-redirecting transport."""

import json
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie

from . import Snapshot, project
from .report import ReportView, project_report, select_run, summary

MAX_BYTES = 2_000_000
_COOKIE = "__Host-AutoMAA"
_TOKEN = re.compile(r"[a-zA-Z0-9+/]{43}=")
_ORIGIN = re.compile(r"https://([a-z0-9][a-z0-9.-]{0,252})(?::([1-9][0-9]{0,4}))?/?")


class RemoteError(Exception):
    """Only a fixed translation key, never response bodies or request credentials."""


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes = field(repr=False)
    cookies: tuple[str, ...] = field(default=(), repr=False)


Transport = Callable[[str, str, dict[str, str], dict[str, str] | None], Awaitable[Response]]


def normalize_origin(value: str) -> str:
    match = _ORIGIN.fullmatch(value.strip(" ").lower())
    if not match:
        raise RemoteError("invalid_origin")
    host, port = match.groups()
    if ".." in host or host.endswith(".") or (port and int(port) > 65535):
        raise RemoteError("invalid_origin")
    return "https://" + host + (":" + port if port and port != "443" else "")


def _session(cookies: tuple[str, ...]) -> str:
    values = [s for s in cookies if s.startswith(_COOKIE + "=")]
    if len(values) == 1:
        cookie = SimpleCookie()
        try:
            cookie.load(values[0])
        except CookieError:
            raise RemoteError("invalid_response") from None
        item = cookie.get(_COOKIE)
        if (
            item
            and item["secure"]
            and item["httponly"]
            and item["path"] == "/"
            and not item["domain"]
            and item["samesite"].lower() == "strict"
            and _TOKEN.fullmatch(item.value)
        ):
            return item.value
    raise RemoteError("invalid_response")


class Client:
    """Pair, read status or a requested report and revoke this session. No controls."""

    def __init__(self, origin: str, send: Transport):
        self.origin = normalize_origin(origin)
        self._send = send

    async def _request(
        self, route: str, token: str | None, body: dict[str, str] | None
    ) -> Response:
        headers = {"Origin": self.origin, "X-AutoMAA": "1", "Accept": "application/json"}
        if token is not None:
            if not _TOKEN.fullmatch(token):
                raise RemoteError("invalid_auth")
            headers["Cookie"] = f"{_COOKIE}={token}"
        response = await self._send(
            "POST" if body is not None else "GET", f"{self.origin}/api/v1/{route}", headers, body
        )
        if response.status == 401:
            raise RemoteError("invalid_auth")
        if response.status == 403:
            raise RemoteError("invalid_code" if route == "pair" else "forbidden")
        if response.status == 404 and route.startswith("reports/"):
            raise RemoteError("report_gone")
        if response.status == 429:
            raise RemoteError("rate_limited")
        if response.status >= 500:
            raise RemoteError("cannot_connect")
        if response.status != 200 or len(response.body) > MAX_BYTES:
            raise RemoteError("invalid_response")
        return response

    async def pair(self, code: str, *, name: str = "Home Assistant") -> str:
        if not re.fullmatch(r"[0-9]{12}", code):
            raise RemoteError("invalid_code")
        response = await self._request("pair", None, {"name": name, "code": code})
        token = _session(response.cookies)
        try:
            await self.status(token)
        except RemoteError:
            # The one-time code has already been consumed. Clean up the new pairing only.
            with suppress(RemoteError):
                await self.logout(token)
            raise
        return token

    async def status(self, token: str, previous: Snapshot | None = None) -> Snapshot:
        response = await self._request("status", token, None)
        try:
            data = json.loads(response.body)
            control = data["device"]["canControl"]
            if control is True:
                raise RemoteError("control_granted")
            if control is not False or not isinstance(data["status"], dict):
                raise RemoteError("invalid_response")
            return project(data["status"], previous)
        except (KeyError, TypeError, ValueError, RecursionError):
            raise RemoteError("invalid_response") from None

    async def latest_report(
        self,
        token: str,
        *,
        plan_number: int | None = None,
        validate: Callable[[Snapshot], Awaitable[None]],
    ) -> ReportView:
        """User-requested only. Validate freshness, recipient and pairing around the GET."""
        snapshot = await self.status(token)
        await validate(snapshot)
        run = select_run(snapshot, plan_number)
        if not run.has_report:
            return summary(snapshot, run, problem="no_report")
        try:
            # The route can only contain the canonical UUID from the freshly parsed status.
            response = await self._request("reports/" + run.id, token, None)
            detail = project_report(json.loads(response.body))
            view = summary(snapshot, run, detail=detail)
        except RemoteError as error:
            code = str(error)
            # HA monitoring distinguishes server failures from a lost network.
            # Here both leave the already validated run summary usable.
            if code == "service_error":
                code = "cannot_connect"
            if code not in {"report_gone", "cannot_connect", "rate_limited", "invalid_response"}:
                raise
            view = summary(
                snapshot, run, problem="invalid_report" if code == "invalid_response" else code
            )
        except (ValueError, RecursionError):
            view = summary(snapshot, run, problem="invalid_report")
        await validate(snapshot)
        return view

    async def logout(self, token: str) -> None:
        await self._request("logout", token, {})
