"""Fast forward a synthetic timeline through the same monitor and outbox as watch."""

import json
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from uuid import UUID

from automaa_status import project

from .events import Policy
from .messages import format_event
from .outbox import checkpoint, encode


def demo(as_json: bool) -> None:
    doc = json.loads(files("automaa_watch").joinpath("demo.json").read_bytes())
    start = datetime(2026, 5, 28, 20, 26, 40, tzinfo=timezone.utc)
    policy = Policy(schedule_grace=60, sanity_lead=19 * 60, include_started_at=not as_json)
    doc.pop("active")
    doc["busy"] = False

    def show(msg: dict) -> int:
        if as_json:
            print(encode(msg).decode())
        else:
            print(format_event(msg))
        return 200

    def finish(index: int, minute: int, *, failed: bool = False) -> None:
        doc["history"].insert(
            0,
            dict(
                doc["history"][0],
                id=str(UUID(int=minute)),
                planID=doc["plans"][index]["id"],
                planNumber=index + 1,
                startedAt=(start + timedelta(minutes=minute, seconds=-30)).isoformat(),
                updatedAt=(start + timedelta(minutes=minute)).isoformat(),
                outcome="failed" if failed else "completed",
                failedSteps=int(failed),
                unconfirmedSteps=0,
                needsAttention=failed,
            ),
        )

    if not as_json:
        print("AutoMAA 离线演示 · 模拟时间 UTC · 只显示新事件")
    with checkpoint(None, "demo", "stdout") as queue:
        for minute in range(12):
            now = start + timedelta(minutes=minute)
            doc["generatedAt"] = now.isoformat()
            if minute == 2:
                doc["plans"][1]["needsReview"] = False
                finish(1, minute)
            elif minute == 3:
                finish(0, minute, failed=True)
            elif minute == 7:
                doc["plans"][1]["nextRunAt"] = (now + timedelta(minutes=1)).isoformat()
            elif minute == 8:
                doc["plans"][1]["nextRunAt"] = (now + timedelta(days=1)).isoformat()
            elif minute == 10:
                finish(1, minute)
            queue.capture(None if 4 <= minute <= 6 else project(doc), now, policy)
            queue.flush(now, show)
