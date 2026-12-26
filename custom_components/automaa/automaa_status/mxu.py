"""Only the local, read-only MXU state route. No credentials, redirects or proxies."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException

from . import InvalidStatus, _require
from .ecosystem import Observation, from_mxu

LIMIT = 2 * 1024 * 1024
LOOPBACK = "127.0.0.1"


def check_port(port: int) -> None:
    _require(type(port) is int and 1 <= port <= 65535)


def read_mxu(port: int) -> Observation:
    """Blocking, for an executor thread. No endpoint or headers supplied by a caller."""
    check_port(port)
    conn = HTTPConnection(LOOPBACK, port, timeout=4)
    try:
        conn.request(
            "GET", "/api/maa/state", headers={"Accept": "application/json", "Connection": "close"}
        )
        response = conn.getresponse()
        _require(response.status == 200)
        raw = response.read(LIMIT + 1)
        _require(len(raw) <= LIMIT)
        return from_mxu(json.loads(raw), datetime.now(timezone.utc))
    except (HTTPException, OSError, ValueError, RecursionError, OverflowError):
        raise InvalidStatus("MXU state unavailable") from None
    finally:
        conn.close()
