"""Single-writer checkpoint with an ordered, bounded at-least-once outbox (macOS/Linux)."""

import hashlib
import json
import os
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from automaa_status import Snapshot
from automaa_status.ecosystem import Observation

from .events import DEFAULT_POLICY, Monitor, PlanState, Policy, State

MAX_PENDING = 256
MAX_BYTES = 8_000_000
MAX_TIMESTAMP = datetime.max.replace(tzinfo=timezone.utc).timestamp()


class StoreError(Exception):
    """Actionable messages must not contain a path, URL or response body."""


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


def private_dir(directory: Path) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise StoreError("expected a private directory (0700)")


def read_private(path: Path, limit: int = MAX_BYTES) -> bytes:
    if path.is_symlink():
        raise StoreError("refusing a symlink")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise StoreError("expected a private file (0600)")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise StoreError("oversize file")
        return data


def write_private(path: Path, data: bytes, *, exclusive: bool = False) -> None:
    if len(data) > MAX_BYTES:
        raise StoreError("checkpoint too large")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".watch-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(name, path)
        else:
            os.replace(name, path)
        if os.name == "nt":
            return  # Windows collect uses the private directory's inherited ACL.
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    finally:
        Path(name).unlink(missing_ok=True)


class Outbox:
    def __init__(self, path: Path | None, binding: str):
        self.path = path
        self.binding = binding
        self.state = State()
        self.pending: list[dict] = []
        self.attempts = 0
        self.retry_at = 0.0
        if path is not None and (path.exists() or path.is_symlink()):
            self._load(read_private(path))

    def _load(self, raw: bytes) -> None:
        try:
            record = json.loads(raw)
            # Detect truncated or accidentally edited state before sending anything.
            checksum = record.pop("checksum")
            if record["version"] != 1 or checksum != _digest(record):
                raise ValueError
            if record["binding"] != self.binding:
                raise StoreError("source or destination mismatch, use a separate state directory")
            data = record["state"]
            data["plans"] = {key: PlanState(**value) for key, value in data["plans"].items()}
            # Store the optional second slot outside State so older v1 readers
            # can still load the original outbox and retry metadata.
            for key, following in record.get("following", {}).items():
                plan = data["plans"][key]
                if (
                    type(following) not in (int, float)
                    or plan.due is None
                    or not plan.due < following < MAX_TIMESTAMP
                ):
                    raise ValueError
                plan.following = following
            self.state = State(**data)
            self.pending = record["pending"]
            self.attempts = record["attempts"]
            self.retry_at = record["retry_at"]
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
            raise StoreError("invalid checkpoint, original file kept") from None

    def _save(self) -> None:
        if self.path is None:
            return
        record = {
            "version": 1,
            "binding": self.binding,
            "state": asdict(self.state),
            "pending": self.pending,
            "attempts": self.attempts,
            "retry_at": self.retry_at,
        }
        following = {}
        for key, plan in record["state"]["plans"].items():
            next_slot = plan.pop("following")
            if next_slot is not None:
                following[key] = next_slot
        if following:
            record["following"] = following
        record["checksum"] = _digest(record)
        write_private(self.path, encode(record))

    def capture(
        self,
        snapshot: Snapshot | Observation | None,
        now: datetime,
        policy: Policy = DEFAULT_POLICY,
        *,
        error: str = "unavailable",
        kind: str | None = None,
    ) -> None:
        monitor = Monitor(policy, deepcopy(self.state))
        events = (
            monitor.integration(kind, snapshot, now)
            if kind
            else monitor.observe(snapshot, now, error=error)
        )
        if len(self.pending) + len(events) > MAX_PENDING:
            raise StoreError("outbox full, restore delivery and restart")
        if not events and monitor.state == self.state:
            return
        self.state = monitor.state
        for event in events:
            self.pending.append(
                {
                    "version": 1,
                    "id": str(uuid4()),
                    "type": event.kind,
                    "time": now.astimezone(timezone.utc).isoformat(),
                    "data": event.data,
                }
            )
        self._save()

    def flush(self, now: datetime, send: Callable[[dict], int]) -> int | None:
        """Zero denotes transport failure. Keep the same ID even after an ambiguous POST."""
        if now.timestamp() < self.retry_at:
            return None
        while self.pending:
            status = send(self.pending[0])
            if 200 <= status < 300:
                self.pending.pop(0)
                self.retry_at = 0.0
                self.attempts = 0
                self._save()
                continue
            if status not in (0, 408, 425, 429) and not 500 <= status <= 599:
                raise StoreError(f"webhook rejected delivery (HTTP {status}), queue retained")
            self.attempts = min(self.attempts + 1, 6)
            self.retry_at = now.timestamp() + min(30 * 2 ** (self.attempts - 1), 900)
            self._save()
            return status
        return None


@contextmanager
def checkpoint(directory: Path | None, source: str, destination: str) -> Iterator[Outbox]:
    import fcntl

    binding = _digest([source, destination])
    if directory is None:
        yield Outbox(None, binding)
        return
    private_dir(directory)
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(directory / ".watch.lock", flags, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StoreError("state directory busy") from None
        yield Outbox(directory / "state.json", binding)
    finally:
        os.close(fd)
