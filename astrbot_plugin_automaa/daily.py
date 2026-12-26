"""Explicit friend-only daily summaries. No webhook, external scheduler or message archive."""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from pathlib import Path

from .brief import collect, digest
from .notifications import Sender, private_database
from .queries import Caller, Queries

COMMAND = re.compile(r"(?i)/?maa[ \t]+(日报状态|取消日报|日报[ \t]+([^\r\n]+))")
CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
OFF = "管理员尚未开启日报推送\n发送 MAA 日报 可预览"
DAY = 86400
BEIJING_OFFSET = 8 * 3600
GRACE = 30 * 60
RETRY = (60, 300)
LOGGER = logging.getLogger(__name__)


class DailyReports:
    """One time per bot and friend. Claim a slot before calling OneBot, including across reloads."""

    def __init__(self, folder: Path, queries: Queries, send: Sender):
        self.queries = queries
        self.send = send
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.worker = None
        self.closed = False
        self.db = private_database(folder / "daily.sqlite3")
        try:
            with self.db:
                self.db.execute("""
                    CREATE TABLE IF NOT EXISTS daily (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, bot TEXT NOT NULL,
                        user TEXT NOT NULL, platform TEXT NOT NULL, minute INTEGER NOT NULL,
                        since REAL NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
                        last_day INTEGER NOT NULL DEFAULT -1, attempt_day INTEGER NOT NULL DEFAULT -1,
                        attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0,
                        UNIQUE(bot,user)
                    )
                """)
                self._prune()
        except sqlite3.Error:
            self.db.close()
            raise

    def enabled(self):
        return (
            not self.closed
            and not self.queries.closed
            and self.queries.config.get("daily_enabled") is True
        )

    def _prune(self):
        for sid, bot, user in self.db.execute("SELECT id,bot,user FROM daily").fetchall():
            if not self.queries.authorized(Caller("aiocqhttp", bot, user, "private")):
                self.db.execute("DELETE FROM daily WHERE id=?", (sid,))

    def subscribed(self, platform: str, bot: str, user: str):
        return (
            self.enabled()
            and self.db.execute(
                "SELECT 1 FROM daily WHERE platform=? AND bot=? AND user=?", (platform, bot, user)
            ).fetchone()
            is not None
        )

    def command(
        self, who: Caller, platform: str, message: str, *, now: float | None = None
    ) -> str | None:
        match = COMMAND.fullmatch(message.strip())
        if not match or not self.queries.authorized(who):
            return None
        if who.kind != "private":
            return "日报仅限授权好友私聊"
        if not isinstance(platform, str) or not platform.strip() or not platform.isprintable():
            return None
        if self.closed or self.queries.closed:
            return None
        identity = (who.bot, who.user)
        with self.db:
            row = self.db.execute(
                "SELECT platform,minute FROM daily WHERE bot=? AND user=?", identity
            ).fetchone()
            if match[1] == "取消日报":
                self.db.execute("DELETE FROM daily WHERE bot=? AND user=?", identity)
                self.wake.set()
                return "已关闭每日推送"
            if not self.enabled():
                return OFF if not row else "日报已暂停\n发送 MAA 取消日报 可退订"
            if match[1] == "日报状态":
                if not row:
                    return "日报未开启\n示例 MAA 日报 20:30"
                return f"日报 · 每天 {row[1] // 60:02d}:{row[1] % 60:02d}\n北京时间"
            clock = CLOCK.fullmatch(match[2])
            if not clock:
                return "请用 24 小时制\n示例 MAA 日报 20:30"
            minute = int(clock[1]) * 60 + int(clock[2])
            if row and row[0] != platform:
                return "已在其他适配器订阅\n请先发送 MAA 取消日报"
            if not row or row[1] != minute:
                self.db.execute(
                    """
                   INSERT INTO daily(bot,user,platform,minute,since) VALUES(?,?,?,?,?)
                   ON CONFLICT(bot,user) DO UPDATE SET minute=excluded.minute, since=excluded.since,
                       revision=daily.revision+1, retry_at=0,attempt_day=-1, attempts=0
                """,
                    (*identity, platform, minute, time.time() if now is None else now),
                )
                self.wake.set()
        return f"日报 · 每天 {match[2]}\n北京时间 · 从下次起\n发送 MAA 取消日报 关闭"

    def _ready(self, now: float):
        day = int((now + BEIJING_OFFSET) // DAY)
        midnight = day * DAY - BEIJING_OFFSET
        with self.db:
            self._prune()
            rows = self.db.execute(
                """
               SELECT id,revision,platform,bot,user,minute,CASE WHEN attempt_day=? THEN attempts ELSE 0 END
               FROM daily WHERE last_day<? AND retry_at<=? AND since<=?+minute*60
               AND ?+minute*60<=? AND ?+minute*60>? ORDER BY retry_at,id LIMIT 16
            """,
                (day, day, now, midnight, midnight, now, midnight, now - GRACE),
            ).fetchall()
        return day, midnight, rows

    async def tick(self, *, now: float | None = None) -> int:
        async with self.lock:
            if not self.enabled():
                return 0
            day, midnight, rows = self._ready(time.time() if now is None else now)
            if not rows:
                return 0
            # A single bounded read for the whole batch. No I/O inside a database transaction.
            text = digest(await collect(self.queries))
            if not self.enabled():
                return 0
            results = await asyncio.gather(
                *(self._one(day, midnight, row, text, now) for row in rows)
            )
            return sum(results)

    async def _one(self, day, midnight, row, text, now):
        sid, revision, platform, bot, user, minute, attempts = row
        clock = time.time() if now is None else now
        due = midnight + minute * 60
        if not (
            self.enabled()
            and due <= clock < min(midnight + DAY, due + GRACE)
            and self.queries.allowed(Caller("aiocqhttp", bot, user, "private"))
        ):
            return 0
        with self.db:
            claimed = self.db.execute(
                """
               UPDATE daily SET last_day=?,attempt_day=?,attempts=?
               WHERE id=? AND revision=? AND last_day<? AND retry_at<=?
            """,
                (day, day, attempts + 1, sid, revision, day, clock),
            ).rowcount
        if not claimed:
            return 0
        try:
            acknowledged = await asyncio.wait_for(self.send(platform, bot, user, text), 8)
        except Exception:
            # OneBot may already have accepted a timed-out request. Avoid a second copy.
            return 1
        if acknowledged is False and attempts < len(RETRY) and not self.closed:
            retry_at = (time.time() if now is None else now) + RETRY[attempts]
            with self.db:
                self.db.execute(
                    """
                   UPDATE daily SET last_day=?,retry_at=? WHERE id=? AND revision=? AND last_day=?
                """,
                    (day - 1, retry_at, sid, revision, day),
                )
        return 1

    def start(self):
        if self.enabled() and self.worker is None:
            self.worker = asyncio.create_task(self._run(), name="automaa-daily-reports")

    async def _run(self):
        while not self.closed:
            self.wake.clear()
            delay = 20
            try:
                if await self.tick():
                    delay = 1
            except (OSError, sqlite3.Error, ValueError, OverflowError):
                LOGGER.warning("AutoMAA 日报暂时不可用，请检查数据来源和存储。")
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    async def stop(self):
        if self.closed:
            return
        self.closed = True
        self.wake.set()
        try:
            if self.worker:
                await self.worker
        finally:
            self.db.close()
