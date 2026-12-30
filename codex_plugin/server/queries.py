"""Read only the bundled fixtures or four fixed, user-provisioned files."""

import json
import os
import stat
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from automaa_status import InvalidStatus, project
from automaa_status.ecosystem import MAX_FILE, Observation
from automaa_status.insights import RECENT, login_hint
from automaa_status.report import ReportError, offline_report

ROOT = Path(__file__).resolve().parent
CLIENTS = ("maa-cli", "maa-core", "maa-wpf")
PAGE = 20


class Unavailable(ValueError):
    """Only fixed reason codes may cross the MCP boundary."""


def read_local(name: str, limit: int) -> bytes:
    # Pin both directory and file descriptors. Refuse symlinks and devices before reading.
    folder = os.open(Path.home() / ".automaa-codex", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        expected = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if not stat.S_ISREG(expected.st_mode) or expected.st_size > limit:
            raise Unavailable("unavailable")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as stream:
            if not os.path.samestat(expected, os.fstat(stream.fileno())):
                raise Unavailable("unavailable")
            body = stream.read(limit + 1)
            if len(body) > limit:
                raise Unavailable("unavailable")
            return body
    finally:
        os.close(folder)


def page(rows, args, key):
    current = args.get("page", 1)
    start = (current - 1) * PAGE
    if start and start >= len(rows):
        raise Unavailable("unknown_page")
    return {
        key: rows[start : start + PAGE],
        "total": len(rows),
        "next_page": current + 1 if start + PAGE < len(rows) else None,
    }


def selected(snapshot, args):
    plans = list(snapshot.plans.values())
    if len({p.number for p in plans}) != len(plans) or any(
        max(p.number, p.accounts) > 999_999 for p in plans
    ):
        raise Unavailable("ambiguous_plans")
    if "plan" in args:
        plans = [p for p in plans if p.number == args["plan"]]
        if not plans:
            raise Unavailable("unknown_plan")
    return plans


def schedule(plans, args, now):
    ordered = sorted(plans, key=lambda p: (p.next_run is None, p.next_run, p.number))
    rows = [
        {
            "plan": p.number,
            "accounts": p.accounts,
            "next_run_at": p.next_run,
            "time_passed": p.next_run < now if p.next_run else None,
            "needs_review": p.needs_review,
        }
        for p in ordered
    ]
    return page(rows, args, "plans")


def sanity(plans, args, generated, now):
    account = args.get("account")
    if account and account > plans[0].accounts:
        raise Unavailable("unknown_account")
    total = 1 if account else sum(p.accounts for p in plans)
    rows = []
    for plan in plans:
        for r in plan.readings:
            if account and r.number != account:
                continue
            if r.observed_at > generated or max(r.observed, r.maximum, r.estimated or 0) > 999_999:
                raise Unavailable("invalid_reading")
            rows.append(
                {
                    "plan": plan.number,
                    "account": r.number,
                    "observed": r.observed,
                    "maximum": r.maximum,
                    "observed_at": r.observed_at,
                    "recent": timedelta(0) <= now - r.observed_at <= RECENT,
                    "estimated": r.estimated,
                    "full_at": r.full_at,
                }
            )
    rows.sort(key=lambda r: (r["full_at"] is None, r["full_at"], r["plan"], r["account"]))
    return {"without_reading": total - len(rows), **page(rows, args, "readings")}


class Reader:
    def __init__(self, source):
        if source not in {"demo", "files"}:
            raise ValueError("invalid source")
        self.demo = source == "demo"
        self.latest = {}

    def check(self, name, generated, now):
        age = (now - generated).total_seconds()
        if age < -60:
            raise Unavailable("future")
        if age > 300:
            raise Unavailable("stale")
        if name in self.latest and generated < self.latest[name]:
            raise Unavailable("rollback")
        self.latest[name] = generated

    def clients(self, args, now):
        if self.demo:
            stamp = project(json.loads((ROOT / "demo.json").read_bytes())).generated
            demo = {
                "maa-cli": Observation("maa-cli", stamp, "running", completed=2, failed=0),
                "maa-core": Observation(
                    "maa-core", stamp, "idle", "completed", completed=3, failed=0
                ),
                "maa-wpf": Observation("maa-wpf", stamp, "polling"),
            }
        data = {}
        for name in [args["client"]] if "client" in args else CLIENTS:
            try:
                if self.demo:
                    value = demo[name]
                else:
                    value = Observation.decode(read_local(name + ".json", MAX_FILE), name)
                    self.check(name, value.generated, now)
                data[name] = {
                    "generated_at": value.generated,
                    "state": value.state,
                    "outcome": value.outcome,
                    "completed": value.completed,
                    "failed": value.failed,
                    "notice_at": value.notice_at,
                }
            except Unavailable as exc:
                data[name] = {"error": str(exc)}
            except (OSError, InvalidStatus):
                data[name] = {"error": "unavailable"}
        return {"clients": data}

    def query(self, name, args):
        now = datetime.now(timezone.utc)
        if name == "maa_clients":
            return self.clients(args, now)
        raw = (
            (ROOT / "demo.json").read_bytes() if self.demo else read_local("status.json", 2_000_000)
        )
        snap = project(json.loads(raw))
        plans = selected(snap, args)
        if self.demo:
            now = snap.generated
        else:
            self.check("automaa", snap.generated, now)
        if name == "maa_status":
            result = {
                "state": snap.state,
                "progress_percent": None if snap.stale else snap.progress,
                "progress_stale": snap.stale,
                "login": asdict(login_hint(snap, now)),
                "plan_count": len(plans),
                "needs_review_count": sum(p.needs_review for p in plans),
            }
        elif name == "maa_schedule":
            result = schedule(plans, args, now)
        elif name == "maa_sanity":
            result = sanity(plans, args, snap.generated, now)
        elif name == "maa_report":
            try:
                result = {"report": asdict(offline_report(snap, args.get("plan"), demo=self.demo))}
            except ReportError as exc:
                raise Unavailable(str(exc)) from None
        else:
            raise Unavailable("unknown_query")
        return {"generated_at": snap.generated, **result}
