"""Local aggregate diagnostics for a private, stopped copy of either notification queue.

Python 3.11+, standard library only. No application imports or live connections.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import stat
import sys
import time
from contextlib import closing
from pathlib import Path

MAX_PENDING = 256
LIMIT = 4096
RETENTION = 7 * 86400


def read_copy(path: Path, database: bool) -> bytes:
    """Use one bounded read and reject links, non-private files and active journals."""

    def check_journal():
        if database and any(
            os.path.lexists(str(path) + ext) for ext in ("-wal", "-shm", "-journal")
        ):
            raise ValueError

    check_journal()
    limit = 128 * 1024**2 if database else 8_000_000
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or not 0 < info.st_size <= limit
        ):
            raise ValueError
        with os.fdopen(fd, "rb", closefd=False) as source:
            data = source.read(info.st_size + 1)
        after = path.lstat()
        if (
            len(data) != info.st_size
            or not os.path.samestat(info, after)
            or info.st_mtime_ns != after.st_mtime_ns
            or info.st_ctime_ns != after.st_ctime_ns
        ):
            raise ValueError
        check_journal()
        return data
    finally:
        os.close(fd)


def sender(raw: bytes, now: float) -> dict:
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or type(record.get("version")) is not int
        or record["version"] != 1
    ):
        raise ValueError
    checksum = record.pop("checksum")
    content = json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError
    pending = record["pending"]
    retry = record["retry_at"]
    if (
        not isinstance(pending, list)
        or len(pending) > MAX_PENDING
        or type(retry) not in (int, float)
        or not math.isfinite(retry)
        or retry < 0
    ):
        raise ValueError
    return dict(
        source="watch",
        queued=len(pending),
        capacity=MAX_PENDING,
        retry_seconds=max(0, math.ceil(retry - now)) if pending else 0,
    )


def receiver(raw: bytes, now: float) -> dict:
    if not raw.startswith(b"SQLite format 3\x00") or raw[18:20] != b"\x01\x01":
        raise ValueError
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(raw)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        # Only read aggregates from ordinary app tables. No SELECT of user IDs,
        # route names, message text or event IDs.
        tables = {
            name
            for name, kind in db.execute(
                "SELECT name,type FROM pragma_table_list WHERE schema='main'"
            )
            if kind == "table"
        }
        if not {"pending", "receipts", "watch_quiet"} <= tables:
            raise ValueError
        receipts, retained = db.execute(
            "SELECT COUNT(*),COUNT(*) FILTER(WHERE received>=?) FROM receipts",
            (int(now) - RETENTION,),
        ).fetchone()
        queued, held, retrying = db.execute(
            """SELECT COUNT(*), COUNT(*) FILTER (WHERE q.until>? AND p.seq<=q.through),
                      COUNT(*) FILTER (WHERE p.retry_at>?)
               FROM pending p LEFT JOIN watch_quiet q ON p.subscriber=q.subscriber""",
            (now, now),
        ).fetchone()
    return dict(
        source="receiver",
        capacity=LIMIT,
        receipts=receipts,
        retained=retained,
        queued=queued,
        held=held,
        retrying=retrying,
    )


def describe(row):
    if row["source"] == "watch":
        used = row["queued"]
        wait = row["retry_seconds"]
        lines = [f"Watch 待发　{used} / {MAX_PENDING} 条"]
        if used == MAX_PENDING:
            lines.append("已满。保留状态文件，恢复接收端后用原目录和原目标重启。")
        if wait:
            lines.append(f"下一次允许重试还需 {wait} 秒。实际发送取决于轮询和服务状态。")
        return "\n".join(lines)
    lines = [
        f"接收库去重记录　{row['retained']} / {LIMIT} 条仍在保留期",
        f"原始记录 {row['receipts']} 条，按好友排队 {row['queued']} 项",
        f"静默中 {row['held']} 项，等待重试 {row['retrying']} 项（可能重叠）",
    ]
    if row["retained"] >= LIMIT:
        lines.append("接收库已满。新事件可能收到 503，检查接收端和保留期限。")
    lines.append("已投递事件也占去重名额。过期待清理的记录仍可能出现在排队数中。")
    return "\n".join(lines)


class Options(argparse.ArgumentParser):
    def error(self, message):
        # argparse may include private file names in its default error string.
        self.exit(2, "请使用 --help 查看参数。\n")


def main() -> int:
    args = Options(description="只读检查私有离线副本，仅显示计数与等待时间。", allow_abbrev=False)
    mode = args.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="用两组模拟计数预览，不打开文件")
    mode.add_argument("--watch", type=Path, help="Watch 的 state.json 副本")
    mode.add_argument("--receiver", type=Path, help="AstrBot 插件的 notifications.sqlite3 副本")
    args.add_argument("--json", action="store_true", help="输出结构化统计")
    opt = args.parse_args()
    if opt.demo:
        data = [
            dict(
                source="watch",
                queued=MAX_PENDING,
                capacity=MAX_PENDING,
                retry_seconds=30,
                demo=True,
            ),
            dict(
                source="receiver",
                capacity=LIMIT,
                receipts=LIMIT,
                retained=LIMIT,
                queued=0,
                held=0,
                retrying=0,
                demo=True,
            ),
        ]
    else:
        try:
            if os.name != "posix":
                raise ValueError
            database = opt.receiver is not None
            raw = read_copy(opt.receiver if database else opt.watch, database)
            data = (receiver if database else sender)(raw, time.time())
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            sqlite3.Error,
            AttributeError,
            RecursionError,
            OverflowError,
        ):
            print(
                "无法核对副本。请使用受支持的私有完整备份，检查格式、权限、日志和大小限制。",
                file=sys.stderr,
            )
            return 2
    if opt.json:
        print(json.dumps(data, ensure_ascii=False))
    elif opt.demo:
        print("【模拟】\n" + "\n\n".join(map(describe, data)))
    else:
        print(describe(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
