"""Check the standalone HA monitoring replay against the actual Core states and events."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "dist/ha-monitor-demo.html").read_text(encoding="utf-8")
assert "connect-src 'none'" in PAGE
for marker in (
    "http:",
    "https:",
    "<script src=",
    "fetch(",
    "XMLHttpRequest",
    "example.invalid",
    "access_token",
    "__Host-AutoMAA",
    "/*BUNDLE*/",
    "/*SCENES*/",
    "import {",
    "localStorage",
):
    assert marker not in PAGE, marker
assert not re.search(r"(?i)[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", PAGE)
assert "class AutoMAACard" in PAGE and "function discover(" in PAGE
raw = PAGE.split('<script id="scenes" type="application/json">', 1)[1].split("</script>", 1)[0]
scenes = json.loads(raw)
assert len(scenes) >= 11
counts = 0
for name, case in scenes.items():
    frames = case["frames"]
    assert 0 <= case["focus"] < len(frames)
    assert len(frames) >= 3 and frames[0]["time"] == "07:58"
    assert list(frame["time"] for frame in frames) == sorted({f["time"] for f in frames})
    events = [e for frame in frames for e in frame["events"]]
    if name == "late":
        assert [e["type"] for e in events] == ["schedule.unobserved", "schedule.observed"]
        assert [f["time"] for f in frames if f["events"]] == ["08:15", "08:18"]
    elif name in {"host", "service", "unknown", "auth"}:
        assert [e["type"] for e in events] == [
            "source.auth_required" if name == "auth" else "source.unavailable",
            "source.recovered",
        ]
        reason = {
            "host": "host_unreachable",
            "service": "service_error",
            "unknown": "source_error",
            "auth": "auth_required",
        }[name]
        assert [e["reason"] for e in events] == [reason, reason]
    else:
        assert not events, (name, events)
    for frame in frames:
        counts += 1
        assert len(frame["states"]) == len(case["entities"]) == 31
        assert frame["note"] and not any("private" in attr for attr in frame["states"])

        def values(key, frame=frame, case=case):
            return [
                frame["states"][id]["state"]
                for id, info in case["entities"].items()
                if info["translation_key"] == key
            ]

        (health,) = values("source_health")
        if name == "done" and frame["time"] == "08:15":
            assert "observed" in values("schedule_status") and values("state") == ["idle"]
        if name == "busy" and frame["time"] == "08:15":
            assert "deferred" in values("schedule_status")
        if name == "partial" and frame["time"] == "08:15":
            assert "uncertain" in values("schedule_status")
        if health not in ("healthy", "maintenance", "maintenance_unknown"):
            assert values("state") == ["unavailable"]
            assert set(values("schedule_status")) == {"paused"}
        if health == "healthy":
            assert "paused" not in values("schedule_status")
        if frame["events"]:
            for event in frame["events"]:
                assert set(event) <= {
                    "type",
                    "reason",
                    "plan",
                    "source",
                    "scheduled_at",
                    "observed_at",
                }
print(
    f"HA monitor replay verified: {len(scenes)} scenarios, {counts} frames, 31 real HA entities each"
)
