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
ADVICE = {"course", "resolved", "progress", "energy", "login"}
assert len(scenes) >= 16 and ADVICE <= scenes.keys()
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
    elif name == "course":
        assert events == [
            dict(
                source="remote",
                type="attention.digest",
                total=1,
                items=[dict(plan=1, reasons=["unconfirmed"])],
            )
        ]
    elif name == "progress":
        assert events == [
            dict(source="remote", type="attention.required", plan=1, reasons=["stale"])
        ]
    elif name == "energy":
        assert events == [dict(source="remote", type="sanity.high", plan=1, recent=1, accounts=2)]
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
        replies = frame["private_replies"]
        assert set(replies) == {"MAA 上号", "MAA 出门 1", "MAA 理智", "MAA 异常"}
        for command, reply in replies.items():
            assert reply.startswith("AutoMAA")
            assert all(
                sum(1 if c.isascii() else 2 for c in line) <= 24 for line in reply.splitlines()
            ), (name, command)
            assert all(k not in reply for k in ("https:", "private-", "上次记录", "登录成功"))
        login, energy = replies["MAA 上号"], replies["MAA 出门 1"]
        assert len(frame["states"]) == len(case["entities"]) == (36 if name in ADVICE else 31)
        assert frame["note"] and not any("private" in attr for attr in frame["states"])

        def values(key, frame=frame, case=case):
            return [
                frame["states"][id]["state"]
                for id, info in case["entities"].items()
                if info["translation_key"] == key
            ]

        (health,) = values("source_health")
        if name in ADVICE:
            assert len(values("attention")) == len(values("sanity_notice")) == 2
            assert len(values("login_hint")) == 1
        if name == "energy" and frame["time"] == "08:05":
            assert "high" in values("sanity_notice")

            def attributes(k, entities=case["entities"], states=frame["states"]):
                return [
                    states[id]["attributes"]
                    for id, meta in entities.items()
                    if meta["translation_key"] == k
                ]

            assert attributes("sanity_notice")[0]["account_number"] == 2
            assert attributes("sanity")[0]["account_number"] == 1
            assert "实测 123/135" in energy and "账号 2" in energy and "🟡 理智偏高" in energy
            assert "账号 1" in replies["MAA 理智"] and "回满 05-29 08:36" in replies["MAA 理智"]
        if name == "energy" and frame["time"] == "08:12":
            assert "理智偏高" not in energy and "2 小时内有计划" in energy
            assert "10 分钟内有计划" in login
        if name == "login":
            if frame["time"] == "07:58":
                assert values("login_hint") == ["soon"]
                assert "10 分钟内有计划" in login
            if frame["time"] == "08:05":
                assert values("login_hint") == ["running"]
                assert "账号 2" in login and "🟩" * 4 + "🟥" * 6 in login
            if frame["time"] == "08:15":
                assert values("login_hint") == ["idle"]
                assert "当前未见占用" in login
        if name == "done" and frame["time"] == "08:15":
            assert "observed" in values("schedule_status") and values("state") == ["idle"]
        if name == "busy" and frame["time"] == "08:15":
            assert "deferred" in values("schedule_status")
        if name == "partial" and frame["time"] == "08:15":
            assert "uncertain" in values("schedule_status")
        if health not in ("healthy", "maintenance", "maintenance_unknown"):
            assert values("state") == ["unavailable"]
            assert set(values("schedule_status")) == {"paused"}
            for reply in replies.values():
                assert ("配对已失效" if name == "auth" else "无法获取最新状态") in reply
                assert "实测" not in reply and "未见占用" not in reply
        else:
            assert "无法检测手机登录" in login
            assert "近期读数" in energy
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
                    "total",
                    "items",
                    "reasons",
                    "recent",
                    "accounts",
                }
assert 'id="quick-reply"' in PAGE and 'id="quick-query"' in PAGE
assert "navigator.clipboard.writeText" in PAGE and "clipboard.read" not in PAGE
assert "/*COPY*/" not in PAGE
print(
    f"HA monitor replay verified: {len(scenes)} scenarios, {counts} frames, 31 or 36 HA entities per frame"
)
