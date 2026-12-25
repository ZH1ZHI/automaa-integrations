"""Independent HTTPS connections. No redirects, cookie jar or ambient proxy settings."""

import hashlib
import hmac
import time
from http.client import HTTPException, HTTPSConnection
from urllib.parse import SplitResult, urlsplit

from automaa_status.remote import MAX_BYTES, RemoteError, Response, normalize_origin

from .outbox import encode


def _endpoint(value: str) -> SplitResult:
    try:
        if not value.isascii() or not value.isprintable() or any(s in value for s in " #\\"):
            raise ValueError
        url = urlsplit(value)
        normalize_origin(f"{url.scheme}://{url.netloc}")
        if url.path.startswith("//"):
            raise ValueError
        return url
    except (RemoteError, ValueError):
        raise ValueError("invalid webhook URL") from None


def _request(
    url: SplitResult, method: str, headers: dict[str, str], body: bytes | None, *, read: bool
) -> Response:
    # HTTPSConnection defaults to certificate and hostname verification.
    connection = HTTPSConnection(url.hostname, url.port, timeout=10)
    path = url.path or "/"
    if url.query:
        path += "?" + url.query
    try:
        connection.request(method, path, body=body, headers=headers)
        with_response = connection.getresponse()
        if not read:
            return Response(with_response.status, b"")
        cookies = tuple(
            value for key, value in with_response.getheaders() if key.lower() == "set-cookie"
        )
        return Response(with_response.status, with_response.read(MAX_BYTES + 1), cookies)
    finally:
        connection.close()


async def remote_send(
    method: str, url: str, headers: dict[str, str], body: dict[str, str] | None
) -> Response:
    """Adapter for the single foreground watcher, without a background worker."""
    if body is not None:
        headers = {**headers, "Content-Type": "application/json"}
    try:
        return _request(
            _endpoint(url), method, headers, encode(body) if body is not None else None, read=True
        )
    except (HTTPException, OSError, ValueError):
        raise RemoteError("cannot_connect") from None


class Webhook:
    def __init__(self, url: str, secret: str | None = None):
        self._url = _endpoint(url)
        if secret is not None and not secret.strip():
            raise ValueError("empty webhook secret")
        self._secret = secret.encode() if secret is not None else None

    def __call__(self, envelope: dict) -> int:
        raw = encode(envelope)
        headers = {"Content-Type": "application/json", "Idempotency-Key": envelope["id"]}
        if self._secret is not None:
            stamp = str(int(time.time()))
            digest = hmac.new(self._secret, stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
            headers.update(
                {"X-AutoMAA-Timestamp": stamp, "X-AutoMAA-Signature": "sha256=" + digest}
            )
        try:
            return _request(self._url, "POST", headers, raw, read=False).status
        except (HTTPException, OSError, ValueError):
            return 0
