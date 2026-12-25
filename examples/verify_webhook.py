"""Receiver-side example. Verify the raw body before parsing or dispatching an event."""

import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from uuid import UUID


def verify_event(
    raw: bytes, headers: Mapping[str, str], secret: str, *, now: int | None = None
) -> dict:
    """Pass the three named HTTP headers once each. Persist the returned ID to deduplicate retries."""
    try:
        stamp = headers["X-AutoMAA-Timestamp"]
        signature = headers["X-AutoMAA-Signature"]
        clock = int(time.time()) if now is None else now
        if not secret.strip() or len(raw) > 65536 or not stamp.isascii() or not stamp.isdecimal():
            raise ValueError
        if abs(clock - int(stamp)) > 300:
            raise ValueError
        digest = hmac.new(
            secret.encode(), stamp.encode("ascii") + b"." + raw, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest("sha256=" + digest, signature):
            raise ValueError
        event = json.loads(raw)
        key = event["id"]
        if (
            type(event["version"]) is not int
            or event["version"] != 1
            or str(UUID(key)) != key
            or key != headers["Idempotency-Key"]
            or not isinstance(event["type"], str)
            or not isinstance(event["data"], dict)
        ):
            raise ValueError
        return event
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        raise ValueError("invalid webhook") from None
