"""Signed Watch messages to explicitly subscribed OneBot friends. No network or SDK imports."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import sqlite3
import stat
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from math import ceil
from pathlib import Path

from . import quiet
from .messages import INTEGRATION_MESSAGES, SOURCE_NAMES, summary
from .mobile import local
from .queries import Caller, authorized
from .verify_webhook import verify_event

TOPICS = {
    "run.failed": "异常",
    "run.interrupted": "异常",
    "run.partial": "异常",
    "run.stale": "异常",
    "plan.review_required": "异常",
    "integration.failed": "异常",
    "run.progress_resumed": "恢复",
    "plan.review_cleared": "恢复",
    "source.recovered": "恢复",
    "integration.recovered": "恢复",
    "integration.restored": "恢复",
    "sanity.near_full": "理智",
    "source.auth_required": "设备",
    "source.unavailable": "设备",
    "integration.unavailable": "设备",
    "schedule.unobserved": "计划",
    "schedule.observed": "计划",
    "integration.notice": "通知",
}
CATEGORIES = tuple(dict.fromkeys(TOPICS.values()))
_TOPIC = "(?:" + "|".join(CATEGORIES) + ")"
COMMAND = re.compile(
    rf"(?i)/?maa[ \t]+(订阅(?:[ \t]+(全部|{_TOPIC}(?:[ \t]+{_TOPIC}){{0,5}}))?|退订|取消订阅|取消提醒|订阅状态)"
)
MODES = ("proxy", "https")
RETENTION = 7 * 86400
LIMIT = 4096
IDLE_POLL = 30.0
HEADS = "SELECT MIN(seq) FROM pending GROUP BY subscriber"
Sender = Callable[[str, str, str, str], Awaitable[bool]]
FIELDS = {
    **dict.fromkeys(INTEGRATION_MESSAGES, "source"),
    "run.failed": "plan failed_steps",
    "run.interrupted": "plan failed_steps",
    "run.partial": "plan failed_steps",
    "run.stale": "plan",
    "run.progress_resumed": "plan",
    "plan.review_required": "plan needs_review unconfirmed_steps",
    "plan.review_cleared": "plan needs_review unconfirmed_steps",
    "source.auth_required": "",
    "source.unavailable": "reason failures",
    "source.recovered": "reason",
    "schedule.unobserved": "plan scheduled_at",
    "schedule.observed": "plan scheduled_at",
    "sanity.near_full": "plan full_at covered total",
}


def _stamp(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() != timedelta(0):
        raise ValueError
    return dt


def format_notice(event: dict) -> str:
    """Only format recognized Watch data. Never interpolate arbitrary webhook text."""
    data = event["data"]
    kind = event["type"]
    fields = set(FIELDS[kind].split())
    if kind == "schedule.observed" and "started_at" in data:
        fields.add("started_at")
    if set(event) != {"version", "id", "time", "type", "data"} or set(data) != fields:
        raise ValueError
    times = {}
    for name, value in data.items():
        if name == "source":
            valid = value in SOURCE_NAMES
            if kind == "integration.notice":
                valid = value == "maa-wpf"
            elif kind in ("integration.failed", "integration.recovered"):
                valid = valid and value != "maa-wpf"
        elif name == "needs_review":
            valid = type(value) is bool
        elif name == "reason":
            valid = value in ("auth", "unavailable", "invalid", "stale") and (
                value != "auth" or kind == "source.recovered"
            )
        elif name in ("scheduled_at", "started_at", "full_at"):
            times[name] = _stamp(value)
            continue
        elif value is None:
            valid = name in ("failed_steps", "unconfirmed_steps")
        else:
            minimum = 1 if name in ("plan", "failures", "total", "covered") else 0
            valid = type(value) is int and minimum <= value <= 2_147_483_647
        if not valid:
            raise ValueError
    if "covered" in data and data["covered"] > data["total"]:
        raise ValueError
    detected = _stamp(event["time"])
    title = "AutoMAA 提醒"
    if "plan" in data:
        joiner = " · " if data["plan"] <= 999 else "\n"
        title += f"{joiner}方案 {data['plan']}"
    if kind in ("schedule.unobserved", "schedule.observed"):
        # Event time stays fixed across retries and quiet windows. It is not a start time.
        planned = times["scheduled_at"]
        lines = [title, "北京时间", f"计划 {local(planned)}"]
        seconds = False
        if started := times.get("started_at"):
            if not planned <= started <= detected:
                raise ValueError
            seconds = started.second != detected.second and started.replace(
                second=0, microsecond=0
            ) == detected.replace(second=0, microsecond=0)
            lines.append(f"启动 {local(started, seconds=seconds)}")
        lines.append(f"发现 {local(detected, seconds=seconds)}")
    else:
        lines = [title, f"北京时间 {local(detected)}"]
    if kind in ("run.failed", "run.interrupted", "integration.failed"):
        icon = "🔴"
    elif kind in (
        "plan.review_cleared",
        "run.progress_resumed",
        "source.recovered",
        "integration.recovered",
        "integration.restored",
    ):
        icon = "🟢"
    elif kind == "schedule.observed":
        icon = "🟠"
    elif kind in ("source.unavailable", "integration.unavailable", "integration.notice"):
        icon = "⚪"
    else:
        icon = "🟡"
    if kind in INTEGRATION_MESSAGES:
        lines.append(SOURCE_NAMES[data["source"]])
        body = INTEGRATION_MESSAGES[kind]
    elif kind == "run.failed" and data["failed_steps"]:
        body = f"{data['failed_steps']} 步失败"
    elif kind == "source.unavailable":
        body = summary(event).replace("次", "次\n", 1)
    elif kind == "source.auth_required":
        body = "只读授权失效\n或权限不符\n请检查配对"
    elif kind == "run.stale":
        body = "连续两次进度停滞"
    elif kind == "plan.review_required" and data["unconfirmed_steps"]:
        body = f"{data['unconfirmed_steps']} 步未确认\n请在 Mac 上核对"
    elif kind == "sanity.near_full":
        delta = times["full_at"] - detected
        minutes = ceil(delta.total_seconds() / 60)
        estimate = f"预计 {minutes} 分钟后回满" if minutes > 0 else "理智预计已满"
        if minutes >= 1440:
            estimate = f"预计回满\n{local(times['full_at'])}"
        coverage = f"{data['covered']}/{data['total']}"
        if len(coverage) > 15:
            coverage = f"{data['covered']}\n共 {data['total']} 个账号"
        body = f"{estimate}\n有效读数 {coverage}"
    else:
        body = summary(event)
    lines.append(f"{icon} {body}".replace("，", "\n"))
    return "\n".join(lines)


def _now(now: int | None) -> int:
    return int(time.time()) if now is None else now


def private_database(path: Path) -> sqlite3.Connection:
    if path.is_symlink():
        raise ValueError("refusing symlink")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or (os.name == "posix" and info.st_mode & 0o077)
        ):
            raise ValueError("expected a private database")
    finally:
        os.close(fd)
    return sqlite3.connect(path, timeout=0.25)


def cancel_saved(folder: Path, config: dict, who: Caller) -> str | None:
    """Let an authorized friend opt out even if the Watch listener is currently off."""
    if who.kind != "private" or not authorized(config, who):
        return None
    path = folder / "notifications.sqlite3"
    if not path.exists():
        return "当前没有 Watch 订阅"
    db = private_database(path)
    try:
        with db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("DELETE FROM subscribers WHERE bot=? AND user=?", (who.bot, who.user))
    finally:
        db.close()
    return "已退订 Watch 提醒\n待发消息已清除"


class NotificationQueue:
    """Single plugin instance. Receipts, subscribers and deliveries share atomic transactions."""

    def __init__(self, folder: Path, config: dict, secret: str):
        if not secret.strip():
            raise ValueError("missing signing key")
        self.config = config
        self._secret = secret
        self.lock = asyncio.Lock()
        self.db = private_database(folder / "notifications.sqlite3")
        try:
            self._initialize()
        except sqlite3.Error:
            self.db.close()
            raise

    def _initialize(self):
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT, bot TEXT, user TEXT, platform TEXT,
                since REAL, UNIQUE(bot,user)
            );
            CREATE TABLE IF NOT EXISTS receipts (
                id TEXT PRIMARY KEY, digest BLOB, received INTEGER
            );
            CREATE TABLE IF NOT EXISTS pending (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                subscriber INTEGER REFERENCES subscribers(id) ON DELETE CASCADE,
                event TEXT REFERENCES receipts(id) ON DELETE CASCADE,
                text TEXT, retry_at REAL DEFAULT 0, attempts INTEGER DEFAULT 0,
                UNIQUE(subscriber,event)
            );
            CREATE INDEX IF NOT EXISTS by_user ON pending(subscriber,seq);
            CREATE INDEX IF NOT EXISTS by_event ON pending(event);
            CREATE TABLE IF NOT EXISTS topics (
                subscriber INTEGER REFERENCES subscribers(id) ON DELETE CASCADE,
                topic TEXT NOT NULL, since REAL NOT NULL, PRIMARY KEY(subscriber,topic)
            );
            CREATE TABLE IF NOT EXISTS event_topics (
                event TEXT PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE,
                topic TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS watch_quiet (
                subscriber INTEGER PRIMARY KEY REFERENCES subscribers(id) ON DELETE CASCADE,
                until REAL NOT NULL, through INTEGER NOT NULL
            );
        """)
        with self.db:
            self._prune_users()
            # Pre-filter subscriptions received every event. Keep their original cut-off.
            for sid, since in self.db.execute(
                "SELECT id,since FROM subscribers WHERE id NOT IN (SELECT subscriber FROM topics)"
            ).fetchall():
                self._set_topics(sid, set(CATEGORIES), since)

    def _selected(self, sid: int) -> tuple[str, ...]:
        selected = {
            row[0] for row in self.db.execute("SELECT topic FROM topics WHERE subscriber=?", (sid,))
        }
        return tuple(t for t in CATEGORIES if t in selected)

    def _set_topics(self, sid: int, requested: set[str], now: float):
        current = set(self._selected(sid))
        if current == requested:
            return
        self.db.executemany(
            "DELETE FROM topics WHERE subscriber=? AND topic=?",
            [(sid, t) for t in current - requested],
        )
        self.db.executemany(
            "INSERT INTO topics(subscriber,topic,since) VALUES(?,?,?)",
            [(sid, t, now) for t in requested - current],
        )
        if current - requested:
            # Unclassified legacy messages cannot safely be kept after narrowing the scope.
            self.db.execute(
                """DELETE FROM pending WHERE subscriber=? AND event NOT IN (
                   SELECT e.event FROM event_topics e JOIN topics t ON t.topic=e.topic
                   WHERE t.subscriber=?)""",
                (sid, sid),
            )

    def _topic_label(self, sid: int) -> str:
        selected = self._selected(sid)
        if selected == CATEGORIES:
            return "全部"
        return "\n".join("、".join(selected[i : i + 3]) for i in range(0, len(selected), 3))

    def close(self):
        self.db.close()

    def pressure(self, *, now: float | None = None) -> dict[str, int]:
        """One read-only snapshot. Count per-friend work, not per-message delivery success."""
        clock = time.time() if now is None else now
        retained, oldest, queued, held, retrying = self.db.execute(
            """SELECT (SELECT COUNT(*) FROM receipts WHERE received >= :cutoff),
                      (SELECT MIN(received) FROM receipts WHERE received >= :cutoff),
                      COUNT(*),
                      COUNT(CASE WHEN q.until > :now AND p.seq <= q.through THEN 1 END),
                      COUNT(CASE WHEN p.retry_at > :now THEN 1 END)
               FROM pending p LEFT JOIN watch_quiet q ON p.subscriber=q.subscriber""",
            {"cutoff": int(clock) - RETENTION, "now": clock},
        ).fetchone()
        result = dict(
            capacity=LIMIT, retained=retained, queued=queued, held=held, retrying=retrying
        )
        # Intake prunes strictly before the integer-second cutoff. Do not predict
        # expiry after clock rollback or expose receipt times when space remains.
        if retained >= LIMIT and type(oldest) is int and oldest <= clock:
            result["first_expiry"] = oldest + RETENTION + 1
        return result

    def subscribed_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM subscribers").fetchone()[0]

    def subscribed(self, platform: str, bot: str, user: str) -> bool:
        return (
            self.db.execute(
                "SELECT 1 FROM subscribers WHERE platform=? AND bot=? AND user=?",
                (platform, bot, user),
            ).fetchone()
            is not None
        )

    def _prune_users(self):
        for sid, bot, user in self.db.execute("SELECT id,bot,user FROM subscribers").fetchall():
            if not authorized(self.config, Caller("aiocqhttp", bot, user, "private")):
                self.db.execute("DELETE FROM subscribers WHERE id=?", (sid,))

    def command(
        self, who: Caller, platform: str, message: str, *, now: int | None = None
    ) -> str | None:
        hold = quiet.QUIET.fullmatch(message.strip())
        match = hold or COMMAND.fullmatch(message.strip())
        if not match or not authorized(self.config, who):
            return None
        if who.kind != "private":
            return "提醒仅限授权好友私聊"
        if not isinstance(platform, str) or not platform.strip() or not platform.isprintable():
            return None
        if self.config.get("notify_mode") not in MODES:
            return "管理员尚未开启主动提醒。"
        action = match[1]
        clock = time.time() if now is None else now
        identity = (who.bot, who.user)
        with self.db:
            row = self.db.execute(
                "SELECT id,platform FROM subscribers WHERE bot=? AND user=?", identity
            ).fetchone()
            if hold:
                if row is None:
                    return "尚未订阅 Watch 提醒\n发送 MAA 订阅 开启"
                if row[1] != platform:
                    return "已在其他适配器订阅"
                return quiet.command(self.db, row[0], hold, clock)
            if action == "订阅状态":
                if row is None:
                    return "尚未订阅 AutoMAA 提醒\n发送 MAA 订阅 开启"
                count = self.db.execute(
                    "SELECT COUNT(*) FROM pending WHERE subscriber=?", (row[0],)
                ).fetchone()[0]
                text = f"已订阅 AutoMAA 私聊提醒\n类别 · {self._topic_label(row[0])}\n待送达 {count} 条"
                window = self.db.execute(
                    "SELECT until FROM watch_quiet WHERE subscriber=? AND until>?", (row[0], clock)
                ).fetchone()
                if window:
                    text += f"\n{quiet.label(window[0])}\n北京时间 · 仅 Watch"
                return text
            if action in ("退订", "取消订阅", "取消提醒"):
                self.db.execute("DELETE FROM subscribers WHERE bot=? AND user=?", identity)
                return "已退订 AutoMAA 提醒\n待发消息已清除"
            if row is None:
                sid = self.db.execute(
                    "INSERT INTO subscribers(bot,user,platform,since) VALUES(?,?,?,?)",
                    (*identity, platform, clock),
                ).lastrowid
            elif row[1] != platform:
                return "已在其他适配器订阅\n请先发送 MAA 退订"
            else:
                sid = row[0]
            if row is None or match[2]:
                selected = set(CATEGORIES) if match[2] in (None, "全部") else set(match[2].split())
                self._set_topics(sid, selected, clock)
            label = self._topic_label(sid)
        return f"已订阅 AutoMAA 私聊提醒\n类别 · {label}\n发送 MAA 退订 可关闭"

    def accept(self, raw: bytes, headers: Mapping[str, str], *, now: int | None = None) -> int:
        """Only acknowledge new events after committing per-user work and a deduplication receipt."""
        if self.config.get("notify_mode") not in MODES:
            return 503
        clock = _now(now)
        try:
            event = verify_event(raw, headers, self._secret, now=clock)
        except ValueError:
            return 401
        try:
            notice = format_notice(event)
            observed = _stamp(event["time"]).timestamp()
            if observed > clock + 60:
                return 400
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            return 400
        key = event["id"]
        digest = hashlib.sha256(raw).digest()
        with self.db:
            self.db.execute("DELETE FROM receipts WHERE received<?", (clock - RETENTION,))
            existing = self.db.execute("SELECT digest FROM receipts WHERE id=?", (key,)).fetchone()
            if existing:
                return 204 if existing[0] == digest else 409
            self._prune_users()
            if self.db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] >= LIMIT:
                return 503
            self.db.execute("INSERT INTO receipts VALUES(?,?,?)", (key, digest, clock))
            topic = TOPICS[event["type"]]
            self.db.execute("INSERT INTO event_topics VALUES(?,?)", (key, topic))
            self.db.execute(
                """INSERT INTO pending(subscriber,event,text)
                SELECT subscriber,?,? FROM topics WHERE topic=? AND since<=?""",
                (key, notice, topic, observed),
            )
            # Seal by enqueue time, not by the source timestamp. On a late wake
            # normal messages received after expiry stay outside the digest.
            self.db.execute(
                """UPDATE watch_quiet SET through=(
                   SELECT seq FROM pending WHERE subscriber=watch_quiet.subscriber AND event=?)
                   WHERE until>? AND subscriber IN (SELECT subscriber FROM pending WHERE event=?)""",
                (key, time.time() if now is None else now, key),
            )
        return 202

    def retry_wait(self, *, now: float | None = None) -> float:
        """Bound idle polling by the next eligible retry, ignoring blocked FIFO tails."""
        if self.config.get("notify_mode") not in MODES:
            return IDLE_POLL
        (due,) = self.db.execute(
            f"""SELECT MIN(MAX(p.retry_at,COALESCE(q.until,0))) FROM pending p
                LEFT JOIN watch_quiet q ON p.subscriber=q.subscriber WHERE p.seq IN ({HEADS})"""
        ).fetchone()
        if due is None:
            return IDLE_POLL
        # A deadline can pass between selecting ready rows and sampling the clock.
        remaining = due - (time.time() if now is None else now)
        return min(IDLE_POLL, max(0.05, remaining))

    async def deliver(self, send: Sender, *, now: float | None = None) -> int:
        """One head per recipient, so an unreachable friend cannot block the others."""
        async with self.lock:
            if self.config.get("notify_mode") not in MODES:
                return 0
            clock = time.time() if now is None else now
            with self.db:
                self._prune_users()
                self.db.execute("DELETE FROM receipts WHERE received<?", (int(clock) - RETENTION,))
                self.db.execute(
                    """DELETE FROM watch_quiet WHERE until<=? AND NOT EXISTS (
                       SELECT 1 FROM pending p WHERE p.subscriber=watch_quiet.subscriber
                       AND p.seq<=watch_quiet.through)""",
                    (clock,),
                )
                rows = self.db.execute(
                    f"""SELECT p.seq,s.platform,s.bot,s.user,p.text,p.attempts
                    FROM pending p JOIN subscribers s ON s.id=p.subscriber
                    LEFT JOIN watch_quiet q ON p.subscriber=q.subscriber
                    WHERE p.seq IN ({HEADS})
                    AND p.retry_at<=? AND COALESCE(q.until,0)<=? ORDER BY p.seq LIMIT 16""",
                    (clock, clock),
                ).fetchall()
            await asyncio.gather(*(self._one(send, now, *row) for row in rows))
            return len(rows)

    async def _one(
        self,
        send: Sender,
        now: float | None,
        seq: int,
        platform: str,
        bot: str,
        user: str,
        text: str,
        attempts: int,
    ):
        if self.config.get("notify_mode") not in MODES or not authorized(
            self.config, Caller("aiocqhttp", bot, user, "private")
        ):
            return
        clock = time.time() if now is None else now
        row = self.db.execute(
            """SELECT p.subscriber,COALESCE(q.through,0) FROM pending p
               LEFT JOIN watch_quiet q ON p.subscriber=q.subscriber
               WHERE p.seq=? AND COALESCE(q.until,0)<=?""",
            (seq, clock),
        ).fetchone()
        if row is None:
            return
        sid, through = row
        if through >= seq:
            text = quiet.digest(self.db, sid, through)
        else:
            through = seq
        try:
            ok = await asyncio.wait_for(send(platform, bot, user, text), timeout=8)
        except Exception:
            # SDK exceptions can contain account IDs and message content.
            ok = False
        with self.db:
            if ok is True:
                # A later hold or arrival may already exist when the acknowledgement
                # returns. Never claim work above this frozen sequence boundary.
                self.db.execute("DELETE FROM pending WHERE subscriber=? AND seq<=?", (sid, through))
            else:
                # Count from each failed acknowledgement, not from the start of the batch.
                failed_at = time.time() if now is None else now
                delay = min(30 * 2 ** min(attempts, 5), 900)
                self.db.execute(
                    "UPDATE pending SET retry_at=?, attempts=attempts+1 WHERE subscriber=? AND seq<=?",
                    (failed_at + delay, sid, through),
                )
