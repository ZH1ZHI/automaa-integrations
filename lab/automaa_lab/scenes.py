"""Scenario inputs for a disposable, localhost-only Home Assistant."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCENES = ["运行中", "等待核对", "续跑中", "已完成", "作战失败"]


def scenario(fixture, name, now):
    if name not in SCENES:
        raise ValueError("Unknown simulation")

    def stamp(minutes):
        return (
            (now + timedelta(minutes=minutes)).isoformat(timespec="seconds").replace("+00:00", "Z")
        )

    doc = deepcopy(fixture)
    a, b = doc["plans"]
    current = doc.pop("active")
    run_b, run_a = doc["history"]
    pending = name in ("等待核对", "续跑中")
    failure = name == "作战失败"
    running = name in ("运行中", "续跑中")
    doc.update(generatedAt=stamp(0), busy=running)
    a.update(nextRunAt=stamp(90), needsReview=name == "等待核对", canStart=not (pending or running))
    b.update(nextRunAt=stamp(225), needsReview=False, canStart=not running)
    a["sanity"][0].update(observedAt=stamp(0), fullAt=stamp(90))
    a["sanity"][1].update(observedAt=stamp(-180), fullAt=stamp(30))
    b["sanity"] = [
        dict(
            accountNumber=1,
            current=63,
            estimatedCurrent=71,
            maximum=130,
            observedAt=stamp(-48),
            fullAt=stamp(354),
        )
    ]
    run_b.update(
        outcome="completed",
        completedSteps=1,
        unconfirmedSteps=0,
        needsAttention=False,
        stepSummary="1/1 个步骤完成",
        startedAt=stamp(-79),
        updatedAt=stamp(-63),
    )
    run_a.update(
        outcome="partial" if pending or failure else "completed",
        failedSteps=int(failure),
        unconfirmedSteps=int(pending),
        needsAttention=pending or failure,
        completedSteps=4 if failure or pending else 5,
        totalSteps=5,
        startedAt=stamp(-108 if name == "运行中" else -32),
        updatedAt=stamp(-91 if name == "运行中" else -4),
    )
    run_a.pop("stepSummary", None)
    if name != "运行中":
        doc["history"] = [run_a, run_b]
    if running:
        current.update(
            startedAt=stamp(-3 if pending else -12),
            updatedAt=stamp(0),
            progress=0.8 if pending else 0.4,
            totalSteps=5,
            completedSteps=4 if pending else 2,
        )
        doc["active"] = current
    return doc


def write_scene(config_dir, name):
    fixture = json.loads((Path(config_dir) / "custom_components/automaa/demo.json").read_bytes())
    dest = Path(config_dir) / "automaa/status.json"
    data = scenario(fixture, name, datetime.now(timezone.utc))
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(dest)
