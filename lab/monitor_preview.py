"""Replay synthesized observations through HA Core and the installable ZIP, offline."""

import asyncio
import base64
import json
import logging
import os
import sys
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from homeassistant import bootstrap, config_entries, core, loader

LAB = Path(__file__).resolve().parent
DIST = LAB.parent / "dist"
sys.path.insert(0, str(LAB))
from export import capture, card_bundle, offline  # noqa: E402

DUE = datetime(2026, 5, 29, tzinfo=timezone.utc)
HOST = "binary_sensor.sample_host"
MAINTENANCE = "calendar.sample_maintenance"
SCENES = {
    "late": (
        "未见启动",
        15,
        {
            0: "到达预计时间。方案 01 暂无启动记录，开始等待 15 分钟。",
            14: "仍在宽限期内，没有发出提醒。",
            15: "设备在线、任务空闲，历史里也没有匹配记录。首次报告未观察到启动。",
            16: "情况没有变化。同一轮计划只提醒一次。",
            18: "发现方案 01 在 08:17 启动。手动补跑和定时迟到都可能留下这条记录。",
        },
    ),
    "done": (
        "准时跑完",
        15,
        {
            0: "08:00 的计划进入宽限期。",
            5: "任务在两次轮询之间启动并结束。08:05 读到完成记录，已确认启动。",
            15: "当前虽然空闲，历史中有匹配记录，因此没有提醒。",
        },
    ),
    "busy": (
        "串行顺延",
        15,
        {
            0: "方案 02 正在运行，方案 01 可能需要排队。",
            15: "超过宽限期时仍有另一方案占用。等它结束再核对。",
            18: "方案 02 已结束，方案 01 随后启动，未触发异常提醒。",
        },
    ),
    "move": (
        "临时改期",
        15,
        {
            -1: "开始前收到改期，新的预计时间是 09:00。",
            0: "原来的 08:00 定时已取消。",
            15: "只保留新的计划时间，08:00 这一轮不再核对。",
        },
    ),
    "cancel": (
        "取消计划",
        15,
        {
            -1: "定时已移除，清除本次期待的启动时间。",
            0: "已取消的定时不会开始倒计时。",
            15: "方案依然存在，当前没有定时。无需提醒。",
        },
    ),
    "maintenance": (
        "维护窗口",
        15,
        {
            -1: "维护日历开启，暂停提醒并移除原来的预计时间。",
            0: "定时落在维护窗口内，暂停核对。",
            15: "维护仍在进行。不会产生未启动或连接故障事件。",
            18: "维护窗口已结束，仅跟踪下次计划。",
        },
    ),
    "partial": (
        "历史不足",
        15,
        {
            0: "08:00 进入宽限期。",
            12: "历史只提供摘要，缺少可核对的运行标识。",
            15: "无法确认是否启动。保留记录不足的提示，跳过本轮告警。",
        },
    ),
    "service": (
        "接口异常",
        15,
        {
            13: "接口开始返回 HTTP 503。先等待下一次读取。",
            14: "连续两次失败，尚未达到提醒阈值。",
            15: "连续三次收到 503。收到服务响应，优先检查接口。",
            16: "接口仍异常。保留原提示，不重复发事件。",
            18: "重新读到有效状态，报告恢复。中间有观测缺口，跳过未启动提醒。",
        },
    ),
    "host": (
        "Mac 可能离线",
        15,
        {
            13: "本轮连接失败，已有的主机传感器也显示不可达。",
            14: "第二次失败，继续复查。",
            15: "连续三次失败，主机仍不可达。可能处于休眠、关机或网络异常状态。",
            16: "故障持续期间没有重复提醒。",
            18: "连接恢复。记录一次恢复事件，本轮启动情况仍然未知。",
        },
    ),
    "unknown": (
        "连接未知",
        15,
        {
            13: "连接失败，主机可达性传感器也没有有效读数。",
            15: "已达到失败阈值，缺少判断主机是否离线的依据。",
            18: "重新读到快照，恢复连接。保留观测缺口。",
        },
    ),
    "auth": (
        "重新配对",
        15,
        {
            15: "接口返回 401，立即请求重新配对，跳过连续失败阈值。",
            18: "用模拟的只读凭据完成 HA 重新配对，收到一次恢复事件。",
        },
    ),
}
QUIET = "calendar.sample_course"
ADVICE = {
    "course": (
        "下课摘要",
        15,
        {
            3: "上课期间，方案 01 出现未确认作战，方案 02 需要人工核对。先暂存。",
            7: "方案 01 续跑后仍有同一项待核对，继续合并。",
            13: "方案 02 已处理。只剩方案 01 的未确认作战。",
            15: "课程结束，只汇总方案 01 仍待核对的一项。不会重复报已处理的事项。",
            18: "下一次读取没有新变化，保留实体提示，不重复发摘要。",
        },
    ),
    "resolved": (
        "课中已处理",
        15,
        {
            3: "两个方案都出现待处理事项，课程期间保持静默。",
            13: "方案 01 的新记录明确未确认数为零，方案 02 的人工核对标记也已解除。",
            15: "课程结束，没有仍待处理的事项，不发空摘要。",
        },
    ),
    "progress": (
        "进度久未更新",
        4,
        {
            3: "上游首次标记进度过久未更新，再等一份新快照。",
            4: "同一轮任务连续两次标记异常，只提示查看进度，不会停止或重启。",
            8: "长作战仍在进行，持续异常不会重复报告。",
            12: "任务进度已经更新，卡片移除提示。",
        },
    ),
    "energy": (
        "出门前看理智",
        5,
        {
            1: "刚才的任务已完成。下一轮方案 01 定时在明天。",
            5: "账号 2 刚测到 123/135。账号 1 预计更早回满，但实测较旧。两个读数分行展示。",
            10: "同一次高理智状态只产生一个事件。",
            12: "方案 01 改至 08:20 启动，距离现在仅 8 分钟。高理智提醒撤下，改为显示近期计划。",
        },
    ),
    "login": (
        "上号前检查",
        5,
        {
            0: "方案 01 已启动。建议先查看运行情况。",
            5: "当前正在执行方案 01 的账号 2。序号只对应当前快照。",
            15: "任务已结束。十分钟内未见其他计划，仍无法判断手机是否登录。",
        },
    ),
}
SCENES.update(ADVICE)
FIRST = "已提前记录方案 01 的 08:00 定时。此后每分钟读取一次。"


class Simulation:
    def __init__(self, fixture):
        self.fixture = fixture
        self.name = ""
        self.minute = -2
        self.events = []
        self.reads = 0
        self.latest = None

    def stamp(self, minute):
        return (DUE + timedelta(minutes=minute)).isoformat()

    def status(self):
        name, minute = self.name, self.minute
        doc = deepcopy(self.fixture)
        active = doc.pop("active")
        doc.update(busy=False, history=[], generatedAt=self.stamp(minute))
        a, b = doc["plans"]
        for plan in (a, b):
            plan.update(needsReview=False, canStart=True)
        a["nextRunAt"] = self.stamp(0 if minute < 0 else 1440)
        b["nextRunAt"] = self.stamp(120)
        a["sanity"] = [
            dict(
                accountNumber=1,
                current=108,
                maximum=135,
                observedAt=self.stamp(-12),
                estimatedCurrent=108 + (minute + 12) // 6,
                fullAt=self.stamp(150),
            )
        ]
        b["sanity"] = [
            dict(
                accountNumber=1,
                current=88,
                maximum=135,
                observedAt=self.stamp(-12),
                estimatedCurrent=88 + (minute + 12) // 6,
                fullAt=self.stamp(270),
            )
        ]
        if name == "move" and minute >= -1:
            a["nextRunAt"] = self.stamp(60)
        if name == "cancel" and minute >= -1:
            del a["nextRunAt"]
        if name == "busy" and minute < 18:
            active.update(
                planID=b["id"],
                planNumber=2,
                accountNumber=1,
                accountCount=1,
                startedAt=self.stamp(-4),
                updatedAt=self.stamp(minute),
                progress=round((4 + minute) / 22, 2),
            )
            doc.update(active=active, busy=True)
        if (name == "done" and minute >= 5) or (name in {"late", "busy"} and minute >= 18):
            start = 4 if name == "done" else 17
            row = dict(
                self.fixture["history"][1],
                startedAt=self.stamp(start + 0.2),
                updatedAt=self.stamp(start + 0.8),
            )
            doc["history"] = [row]
        if name == "partial" and minute >= 12:
            row = dict(
                self.fixture["history"][0],
                startedAt=self.stamp(9),
                updatedAt=self.stamp(10),
                outcome="completed",
                unconfirmedSteps=0,
            )
            del row["id"]
            doc["history"] = [row]
        if name in ADVICE:
            self.advice_status(doc, active)
        return doc

    def advice_status(self, doc, active):
        name, minute = self.name, self.minute
        if minute < 0:
            return
        a, b = doc["plans"]

        def completed(start, end, number=1, **extra):
            row = dict(
                self.fixture["history"][1],
                id=f"{number:08x}-af5a-4b20-835e-b609e4c68b11",
                startedAt=self.stamp(start),
                updatedAt=self.stamp(end),
            )
            row.update(extra)
            doc["history"].insert(0, row)

        if name in {"course", "resolved"}:
            if minute >= 3:
                completed(0, 3, outcome="partial", unconfirmedSteps=1)
                b["needsReview"] = minute < 13
            if minute >= 7:
                completed(6, 7, 2, outcome="partial", unconfirmedSteps=1)
            if minute >= 13 and name == "resolved":
                completed(12, 13, 3)
        if name in {"progress", "login"}:
            if minute < 14:
                stale = name == "progress" and 3 <= minute < 12
                active.update(
                    startedAt=self.stamp(0),
                    updatedAt=self.stamp(2 if stale else minute),
                    stale=stale,
                    progress=0.4 if minute < 12 else 0.8,
                )
                doc.update(active=active, busy=True)
            else:
                completed(0, 14)
        if name == "energy" and minute >= 1:
            completed(0, 1)
            a["sanity"][0].update(
                current=109,
                observedAt=self.stamp(-120),
                estimatedCurrent=109 + (minute + 120) // 6,
                fullAt=self.stamp(36),
            )
            if minute >= 5:
                a["sanity"].append(
                    dict(
                        accountNumber=2,
                        current=123,
                        maximum=135,
                        observedAt=self.stamp(5),
                        estimatedCurrent=123 + (minute - 5) // 6,
                        fullAt=self.stamp(77),
                    )
                )
            if minute >= 12:
                a["nextRunAt"] = self.stamp(20)

    async def exchange(self, hass, method, url, headers, body):
        from custom_components.automaa.automaa_status.remote import RemoteError, Response

        route = url.rsplit("/", 1)[1]
        if route == "pair":
            assert method == "POST"
            token = base64.b64encode(bytes(32)).decode()
            return Response(
                200, b"{}", (f"__Host-AutoMAA={token}; Path=/; Secure; HttpOnly; SameSite=Strict",)
            )
        assert (method, route) == ("GET", "status")
        self.reads += 1
        self.latest = self.response()
        if self.latest is None:
            raise RemoteError("cannot_connect")
        return Response(*self.latest)

    def response(self):
        if 13 <= self.minute < 18:
            if self.name == "service":
                return 503, b""
            if self.name in {"host", "unknown"}:
                return None
            if self.name == "auth" and self.minute >= 15:
                return 401, b""
        return 200, json.dumps(dict(status=self.status(), device={"canControl": False})).encode()

    def signals(self, hass, clock, minute):
        self.minute = minute
        clock.return_value = DUE + timedelta(minutes=minute)
        host = "on"
        if 13 <= minute < 18:
            host = {"host": "off", "unknown": "unavailable"}.get(self.name, "on")
        hass.states.async_set(HOST, host)
        hass.states.async_set(
            QUIET, "on" if self.name in {"course", "resolved"} and -1 <= minute < 15 else "off"
        )
        hass.states.async_set(
            MAINTENANCE, "on" if self.name == "maintenance" and -1 <= minute < 18 else "off"
        )


async def configure(hass, entry, enabled, advice=False, *, grace_minutes=15):
    manager = hass.config_entries.options
    form = await manager.async_init(entry.entry_id)
    response = await manager.async_configure(
        form["flow_id"],
        dict(
            monitor_enabled=enabled,
            grace_minutes=grace_minutes,
            failure_threshold=3,
            host_sensor=HOST,
            maintenance_entity=MAINTENANCE,
            **(
                dict(advice=["attention", "sanity_notice", "login_hint"], quiet_entity=QUIET)
                if advice
                else {}
            ),
        ),
    )
    assert response["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.state == config_entries.ConfigEntryState.LOADED


async def pair_simulated(hass):
    manager = hass.config_entries
    menu = await manager.flow.async_init("automaa", context={"source": "user"})
    form = await manager.flow.async_configure(menu["flow_id"], {"next_step_id": "remote"})
    response = await manager.flow.async_configure(
        form["flow_id"], {"origin": "https://example.invalid", "code": "123456123456"}
    )
    entry = response["result"]
    await hass.async_block_till_done()
    return entry


async def chat(root, latest, now):
    """Ask the installed plugin against exactly the bytes HA saw on this tick."""
    from astrbot_plugin_automaa.automaa_status.remote import RemoteError, Response

    from astrbot_plugin_automaa import pairing
    from astrbot_plugin_automaa.queries import Caller, Queries

    calls = 0

    async def exchange(method, url, headers, body):
        nonlocal calls
        calls += 1
        assert method == "GET" and url.endswith("/api/v1/status") and body is None
        if latest is None:
            raise RemoteError("cannot_connect")
        return Response(*latest)

    session = pairing.Session("https://example.invalid", base64.b64encode(bytes(32)).decode())
    caller = Caller("aiocqhttp", "10000", "10001", "private")
    bot = Queries(dict(bot_id=caller.bot, users=[caller.user], source="https"), root / "unused")
    commands = ("MAA 上号", "MAA 出门 1", "MAA 理智", "MAA 异常")
    try:
        with (
            patch.object(pairing, "exchange", new=exchange),
            patch.object(pairing, "read_session", return_value=session),
            patch("astrbot_plugin_automaa.queries.datetime") as clock,
        ):
            clock.now.return_value = now
            replies = await asyncio.gather(*(bot.answer(caller, command) for command in commands))
            assert calls == 1 and all(replies)
            return dict(zip(commands, replies, strict=True))
    finally:
        await bot.close()


async def replay(hass, sim, clock):
    manager = hass.config_entries
    sim.signals(hass, clock, -2)
    entry = await pair_simulated(hass)

    @core.callback
    def collect(event):
        sim.events.append(dict(event.data))

    hass.bus.async_listen("automaa_monitor", collect)
    results = {}
    for name, (label, focus, notes) in SCENES.items():
        if entry.options:
            await configure(hass, entry, False)
        sim.name = name
        sim.signals(hass, clock, -2)
        sim.events.clear()
        await configure(hass, entry, True, name in ADVICE)
        frames = []
        for minute in range(-2, 19):
            sim.signals(hass, clock, minute)
            before = sim.reads
            if name == "auth" and minute in {16, 17}:
                continue
            if name == "auth" and minute == 18:
                (flow,) = manager.flow.async_progress_by_handler("automaa")
                assert flow["step_id"] == "reauth_confirm"
                result = await manager.flow.async_configure(
                    flow["flow_id"], {"code": "123456000000"}
                )
                assert result["reason"] == "reauth_successful"
            else:
                await entry.runtime_data.async_refresh()
                assert sim.reads == before + 1
            await hass.async_block_till_done()
            if minute not in notes and minute != -2:
                assert not sim.events, (name, minute, sim.events)
                continue
            captured = capture(hass)
            if minute == -2:
                scenario = results[name] = {
                    "label": label,
                    "frames": frames,
                    "entities": captured["entities"],
                    "devices": captured["devices"],
                }
            assert captured["entities"] == scenario["entities"]
            if minute == focus:
                scenario["focus"] = len(frames)
            frames.append(
                dict(
                    time=(clock.return_value + timedelta(hours=8)).strftime("%H:%M"),
                    states=captured["states"],
                    note=FIRST if minute == -2 else notes[minute],
                    events=sim.events.copy(),
                    private_replies=await chat(
                        Path(hass.config.config_dir), sim.latest, clock.return_value
                    ),
                )
            )
            sim.events.clear()
    return results


async def generate(root, run=replay, scenario=Simulation, *, wall=False):
    hass = core.HomeAssistant(str(root))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    try:
        await loader.async_get_custom_components(hass)
        assert await bootstrap.async_load_base_functionality(hass)
        sim = scenario(json.loads((root / "custom_components/automaa/demo.json").read_text()))
        with (
            patch("custom_components.automaa.transport.exchange", new=sim.exchange),
            (
                nullcontext(None) if wall else patch("custom_components.automaa.coordinator.utcnow")
            ) as clock,
        ):
            data = await run(hass, sim, clock)
    finally:
        await hass.async_stop(force=True)
    return data


def build(root):
    for name in ("automaa-homeassistant.zip", "astrbot_plugin_automaa.zip"):
        with ZipFile(DIST / name) as archive:
            assert archive.testzip() is None
            archive.extractall(root)
    sys.path.insert(0, str(root))
    sys.addaudithook(offline)
    data = asyncio.run(generate(root))
    frames = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    html = (LAB / "monitor_preview.html").read_text(encoding="utf-8")
    copy = (LAB / "command_copy.js").read_text(encoding="utf-8")
    html = html.replace("/*COPY*/", copy.replace("export function ", "function "))
    html = html.replace("/*BUNDLE*/", card_bundle(root)).replace("/*SCENES*/", frames)
    result = DIST / "ha-monitor-demo.html"
    result.write_text(html, encoding="utf-8")
    print(result)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Please enable assertions")
    os.umask(0o077)
    with TemporaryDirectory(prefix="automaa-monitor-") as tmp:
        os.environ.clear()
        os.environ.update(HOME=tmp, TMPDIR=tmp, LANG="en_US.UTF-8", PATH=os.defpath)
        logging.getLogger("custom_components.automaa.coordinator").setLevel(logging.CRITICAL)
        build(Path(tmp))
