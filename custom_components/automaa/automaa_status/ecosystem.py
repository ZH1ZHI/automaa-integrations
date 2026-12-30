"""Small, redacted observations from clients without AutoMAA's plan/roster model."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import InvalidStatus, _require, _utc

SOURCES = ("mxu", "maa-cli", "maa-core", "maa-wpf")
STATES = ("idle", "running", "unknown", "no_instance", "polling")
OUTCOMES = ("completed", "failed", "stopped", "interrupted", "acknowledged", "rejected", "notice")
FORMAT = "maa-observation-v1"
MAX_FILE = 65536


@dataclass(frozen=True)
class Observation:
    kind: str
    generated: datetime
    state: str
    outcome: str | None = None
    instances: int | None = None
    connected: int | None = None
    running: int | None = None
    total: int | None = None
    completed: int | None = None
    failed: int | None = None
    position: int | None = None
    notice_at: datetime | None = None

    def __post_init__(self):
        _require(self.kind in SOURCES and self.state in STATES)
        _require(self.outcome is None or self.outcome in OUTCOMES)
        _require(self.generated.utcoffset() == timezone.utc.utcoffset(None))
        if self.notice_at is not None:
            _require(
                self.kind == "maa-wpf"
                and self.notice_at.utcoffset() == timezone.utc.utcoffset(None)
                and self.notice_at <= self.generated
            )
        for count in (
            self.instances,
            self.connected,
            self.running,
            self.total,
            self.completed,
            self.failed,
            self.position,
        ):
            _require(count is None or (type(count) is int and 0 <= count <= 1_000_000))
        if self.kind == "mxu":
            _require(self.outcome in (None, "completed", "stopped", "failed"))
            _require(None not in (self.instances, self.connected, self.running, self.total))
            _require(self.connected <= self.instances and self.running <= self.instances)
            _require(self.instances or (self.total == 0 and self.outcome is None))
            if self.completed is None or self.failed is None:
                _require(self.total > 0 and self.completed is None and self.failed is None)
            else:
                _require(self.completed + self.failed <= self.total)
                _require(self.outcome != "completed" or self.completed == self.total)
            _require(
                self.position is None
                or (self.running == 1 and self.instances == 1 and 1 <= self.position <= self.total)
            )
            _require(
                self.state
                == ("running" if self.running else "idle" if self.instances else "no_instance")
            )
        else:
            _require(
                all(
                    v is None
                    for v in (
                        self.instances,
                        self.connected,
                        self.running,
                        self.total,
                        self.position,
                    )
                )
            )
            _require(self.state != "no_instance")
        if self.kind == "maa-wpf":
            _require(
                self.state in ("polling", "unknown")
                and self.outcome in (None, "acknowledged", "rejected", "notice")
            )
            _require(self.completed is None and self.failed is None)
            _require(self.outcome != "notice" or self.notice_at == self.generated)
            _require(self.state != "polling" or self.outcome is None)
        else:
            _require(
                self.state != "polling"
                and self.outcome not in ("acknowledged", "rejected", "notice")
            )
            if self.kind != "mxu":
                _require(self.completed is not None and self.failed is not None)
                _require(self.outcome != "completed" or self.completed > 0)
            _require(not self.failed or self.outcome == "failed")
            _require(self.outcome != "completed" or self.state == "idle")

    def problem(
        self, now: datetime, max_age: int = 300, previous: datetime | None = None
    ) -> str | None:
        age = (now - self.generated).total_seconds()
        if age < -60:
            return "future"
        if age > max_age:
            return "stale"
        if previous and self.generated < previous:
            return "rollback"
        return None

    def encode(self) -> bytes:
        fields = {**asdict(self), "format": FORMAT, "generated": self.generated.isoformat()}
        if self.notice_at is not None:
            fields["notice_at"] = self.notice_at.isoformat()
        return json.dumps(fields, separators=(",", ":")).encode()

    @classmethod
    def decode(cls, raw: bytes, expected: str) -> Observation:
        try:
            _require(len(raw) <= MAX_FILE)
            data = json.loads(raw)
            _require(
                isinstance(data, dict) and data.pop("format") == FORMAT and data["kind"] == expected
            )
            data["generated"] = _utc(data["generated"])
            if data.get("notice_at") is not None:
                data["notice_at"] = _utc(data["notice_at"])
            return cls(**data)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            raise InvalidStatus("Invalid MAA observation") from None


def read_observation(path: Path, expected: str) -> Observation:
    """Never block a query on a FIFO, or follow a link to another file."""
    try:
        info = path.lstat()
        _require(stat.S_ISREG(info.st_mode))
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            _require(os.path.samestat(info, os.fstat(stream.fileno())))
            return Observation.decode(stream.read(MAX_FILE + 1), expected)
    except OSError:
        raise InvalidStatus("MAA observation unavailable") from None


def from_mxu(payload: dict, now: datetime) -> Observation:
    """MXU 2.13 /api/maa/state. Never copy device lists, tab IDs, task names or logs."""
    try:
        instances = payload["instances"]
        _require(isinstance(instances, dict) and len(instances) <= 128)
        running = connected = completed = total = failed = 0
        counts_known = True
        outcomes = []
        position = None
        for item in instances.values():
            _require(type(item["connected"]) is bool and type(item["is_running"]) is bool)
            connected += item["connected"]
            running += item["is_running"]
            run = item["task_run_state"]
            values = run["statuses"]
            _require(isinstance(values, dict) and len(values) <= 4096)
            _require(
                all(
                    s in ("idle", "pending", "running", "succeeded", "failed", "cancelled")
                    for s in values.values()
                )
            )
            overall = run["overall_status"]
            _require(overall in (None, "Running", "Succeeded", "Failed"))
            queue = run["pending_task_ids"]
            index = run["current_task_index"]
            mapping = run["mappings"]
            _require(
                isinstance(queue, list)
                and len(queue) <= 4096
                and all(type(i) is int for i in queue)
            )
            _require(len(set(queue)) == len(queue) and type(index) is int and index >= 0)
            _require(
                isinstance(mapping, dict) and all(isinstance(key, str) for key in mapping.values())
            )
            # MXU allows submitted jobs with no selected UI task. The queue still
            # counts them, but aggregate result counts would then be incomplete.
            statuses = [s for s in values.values() if s != "idle"]
            mapped = [mapping.get(str(i)) for i in queue]
            counts_known &= len(set(mapped)) == len(mapped) and all(
                values.get(i, "idle") != "idle" for i in mapped
            )
            total += max(len(queue), len(statuses))
            completed += statuses.count("succeeded")
            failed += statuses.count("failed")
            if overall == "Failed" and "cancelled" in statuses and "failed" not in statuses:
                outcomes.append("stopped")
            elif overall == "Failed" or "failed" in statuses:
                outcomes.append("failed")
            elif overall == "Succeeded" and all(s == "succeeded" for s in statuses):
                outcomes.append("completed")
            if len(instances) == 1 and item["is_running"]:
                if counts_known and len(queue) == total and index < total:
                    if values.get(mapped[index]) == "running":
                        position = index + 1
        outcome = None
        if "failed" in outcomes:
            outcome = "failed"
        elif "stopped" in outcomes:
            outcome = "stopped"
        elif outcomes and len(outcomes) == len(instances) and not running:
            outcome = "completed"
        state = "running" if running else "idle" if instances else "no_instance"
        return Observation(
            "mxu",
            now,
            state,
            outcome,
            len(instances),
            connected,
            running,
            total,
            completed if counts_known else None,
            failed if counts_known else None,
            position,
        )
    except (KeyError, AttributeError, TypeError, ValueError):
        raise InvalidStatus("Invalid MXU state") from None


# The task names are explicit through maa-cli 0.7.9. Ignore unrelated log messages.
_LOG = re.compile(
    r"(?:\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (?:INFO |WARN |ERROR)\] )?"
    r"(?:AllTasksCompleted|(?:StartUp|CloseDown|Fight|Recruit|Infrast|Mall|Award|Roguelike|"
    r"Copilot|SSSCopilot|ParadoxCopilot|Depot|OperBox|Reclamation|Custom|SingleStep|"
    r"VideoRecognition|SwitchTheme|OperProgress|StrongholdProtocol) (Start|Completed|Error|Stopped))"
)


class TaskObserver:
    """Feed one MaaCore instance or one live CLI run. No connections or workflow control."""

    def __init__(self, kind: str):
        _require(kind in ("maa-core", "maa-cli"))
        self.kind = kind
        self._latest = None
        self._reset()

    def _reset(self):
        self.completed = self.failed = 0
        self.active = self.stopped = self.finished = self.interrupted = False

    def callback(self, msg: int, now: datetime) -> Observation | None:
        if type(msg) is not int or msg not in (3, 10000, 10001, 10002, 10004):
            return None
        if self._latest and now < self._latest:
            return None
        self._latest = now
        if msg == 10001 and self.finished:
            self._reset()
        self.interrupted |= self.active and msg in (3, 10001)
        self.active = msg == 10001
        if msg == 10000:
            self.failed += 1
        if msg == 10002:
            self.completed += 1
        self.stopped |= msg == 10004
        self.finished |= msg == 3 or msg == 10004
        result = None
        if self.failed:
            result = "failed"
        elif self.stopped:
            result = "stopped"
        elif msg == 3 and self.interrupted:
            result = "interrupted"
        elif msg == 3 and self.completed:
            result = "completed"
        state = "idle" if self.finished else "running" if self.active else "unknown"
        return Observation(
            self.kind, now, state, result, completed=self.completed, failed=self.failed
        )

    def log(self, line: str, now: datetime) -> Observation | None:
        match = _LOG.fullmatch(line.rstrip("\r\n"))
        if not match:
            return None
        if stamp := match.group(1):
            try:
                observed = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").astimezone(timezone.utc)
                if (observed - now).total_seconds() > 60:
                    return None
                now = observed
            except (ValueError, OverflowError, OSError):
                return None
        msg = {None: 3, "Error": 10000, "Start": 10001, "Completed": 10002, "Stopped": 10004}[
            match.group(2)
        ]
        return self.callback(msg, now)
