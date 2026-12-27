"""Capture real private message routing from the installed plugin in a disposable directory."""

import ast
import asyncio
import hashlib
import hmac
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

LAB = Path(__file__).resolve().parent
DIST = LAB.parent / "dist"
PLUGIN = "astrbot_plugin_automaa"
KEY = "synthetic-in-process-test-only"


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def settings_help(root):
    # Read the exact help text without importing the AstrBot SDK or executing main.py.
    module = ast.parse((root / PLUGIN / "main.py").read_bytes())
    for item in module.body:
        if isinstance(item, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "SETTINGS_HELP" for target in item.targets
        ):
            if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                return item.value.value
    raise ValueError("Missing settings help in installed plugin")


def samples(now):
    return {
        "run.failed": ("运行失败", dict(plan=1, failed_steps=2)),
        "run.interrupted": ("运行中断", dict(plan=1, failed_steps=None)),
        "run.partial": ("部分完成", dict(plan=1, failed_steps=1)),
        "run.stale": ("进度停滞", dict(plan=1)),
        "plan.review_required": ("需要核对", dict(plan=2, needs_review=True, unconfirmed_steps=1)),
        "integration.failed": ("MAA CLI 失败", dict(source="maa-cli")),
        "run.progress_resumed": ("进度恢复", dict(plan=1)),
        "plan.review_cleared": ("核对解除", dict(plan=2, needs_review=False, unconfirmed_steps=0)),
        "source.recovered": ("来源恢复", dict(reason="unavailable")),
        "integration.recovered": ("MaaCore 完成", dict(source="maa-core")),
        "integration.restored": ("MaaCore 恢复", dict(source="maa-core")),
        "sanity.near_full": (
            "理智即将回满",
            dict(plan=1, full_at=stamp(now + 1800), covered=2, total=2),
        ),
        "source.auth_required": ("需重新配对", {}),
        "source.unavailable": ("来源不可用", dict(reason="unavailable", failures=3)),
        "integration.unavailable": ("MAA CLI 离线", dict(source="maa-cli")),
        "schedule.unobserved": ("未见启动", dict(plan=1, scheduled_at=stamp(now - 900))),
        "schedule.observed": (
            "同方案已启动",
            dict(plan=1, scheduled_at=stamp(now - 1080), started_at=stamp(now - 120)),
        ),
        "integration.notice": ("Windows 通知", dict(source="maa-wpf")),
    }


def inject(queue, now, kind, fields):
    event = dict(version=1, id=str(uuid4()), time=stamp(now), type=kind, data=fields)
    raw = json.dumps(event).encode()
    signature = hmac.new(KEY.encode(), str(now).encode() + b"." + raw, hashlib.sha256).hexdigest()
    headers = {
        "X-AutoMAA-Timestamp": str(now),
        "X-AutoMAA-Signature": "sha256=" + signature,
        "Idempotency-Key": event["id"],
    }
    assert queue.accept(raw, headers, now=now) == 202, kind
    assert queue.accept(raw, headers, now=now) == 204


async def capture_quiet(queue, people, now, cases, states, send, sent):
    """One real hold and one aggregate per active subscriber, none for opt-outs."""
    from astrbot_plugin_automaa.queries import Caller
    from astrbot_plugin_automaa.quiet import ICONS, label

    def watch(user, command):
        caller = Caller("aiocqhttp", "10000", user, "private")
        return queue.command(caller, "local", "MAA " + command, now=now)

    off, first, *_ = people
    confirm = watch(first, "静默 45")
    meta = dict(
        icons=ICONS,
        confirm=confirm,
        empty=watch(first, "静默预览"),
        guide=watch(first, "静默 181"),
        ignored=watch(off, "静默 45"),
        end=watch(first, "结束静默"),
        inactive=watch(first, "结束静默"),
        deadlines=[label(now + n * 60) for n in range(1, 181)],
    )
    for user, key in people.items():
        if key:
            assert watch(user, "静默 45") == confirm
    sent.clear()
    for kind, (_, fields) in cases.items():
        inject(queue, now, kind, fields)
    assert await queue.deliver(send, now=now + 45 * 60 - 1) == 0 and not sent
    for user, key in people.items():
        if key:
            states[key]["holdStatus"] = watch(user, "订阅状态")
            states[key]["summary"] = watch(user, "静默预览")
    while await queue.deliver(send, now=now + 45 * 60):
        pass
    assert len(sent) == len(people) - 1 and off not in sent
    for user, text in sent.items():
        assert states[people[user]]["summary"] == text
    return meta


async def capture(folder):
    from astrbot_plugin_automaa.daily import DailyReports
    from astrbot_plugin_automaa.notifications import CATEGORIES, TOPICS, NotificationQueue
    from astrbot_plugin_automaa.queries import Caller, Queries

    clock = json.loads((folder / PLUGIN / "demo.json").read_bytes())["generatedAt"]
    now = int(datetime.fromisoformat(clock.replace("Z", "+00:00")).timestamp())
    people = {}
    for mask in range(1 << len(CATEGORIES)):
        key = " ".join(name for bit, name in enumerate(CATEGORIES) if mask & (1 << bit))
        people[str(10001 + mask)] = key
    cfg = dict(
        source="demo", users=list(people), bot_id="10000", notify_mode="proxy", daily_enabled=True
    )
    query = Queries(cfg, folder / "status.json")
    queue = NotificationQueue(folder, cfg, KEY)
    sent = {}

    async def send(adapter, bot, user, text):
        assert adapter == "local" and bot == cfg["bot_id"] and user in people and user not in sent
        sent[user] = text
        return True

    reports = DailyReports(folder, query, send)
    states, events = {}, []
    try:
        for user, key in people.items():
            caller = Caller("aiocqhttp", cfg["bot_id"], user, "private")
            confirm = queue.command(caller, "local", f"MAA 订阅 {key}", now=now - 1) if key else ""
            status = queue.command(caller, "local", "MAA 订阅状态", now=now)
            states[key] = dict(confirm=confirm, status=status, deliver=[])
        cases = samples(now)
        assert cases.keys() == TOPICS.keys()
        for kind, topic in TOPICS.items():
            sent.clear()
            name, fields = cases[kind]
            inject(queue, now, kind, fields)
            count = 0
            while batch := await queue.deliver(send, now=now):
                count += batch
                assert count <= len(people)
            expected = {u for u, key in people.items() if topic in key.split()}
            assert sent.keys() == expected and count == len(expected)
            assert len(set(sent.values())) == 1
            for user in sent:
                states[people[user]]["deliver"].append(kind)
            events.append(dict(kind=kind, topic=topic, label=name, text=next(iter(sent.values()))))
        quiet = await capture_quiet(queue, people, now, cases, states, send, sent)
        sent.clear()
        person = Caller("aiocqhttp", cfg["bot_id"], next(iter(people)), "private")
        cancel = queue.command(person, "local", "MAA 取消提醒", now=now)

        def command(s):
            return reports.command(person, "local", "MAA " + s, now=now)

        off = command("日报状态")
        bad_time = command("日报 24:00")
        confirm = command("日报 20:30")
        status = command("日报状态")
        due = (now + 28800) // 86400 * 86400 - 28800 + 1230 * 60
        if due < now:
            due += 86400
        assert await reports.tick(now=due) == 1
        assert await reports.tick(now=due + 60) == 0
        return dict(
            help=settings_help(folder),
            quiet=quiet,
            categories=CATEGORIES,
            states=states,
            events=events,
            cancel=cancel,
            digest=sent[person.user],
            confirm=confirm,
            status=status,
            off=off,
            badTime=bad_time,
            stop=command("取消日报"),
        )
    finally:
        await reports.stop()
        queue.close()
        await query.close()


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        with ZipFile(DIST / f"{PLUGIN}.zip") as archive:
            archive.extractall(root)
        sys.path.insert(0, str(root))
        data = asyncio.run(capture(root))
    fixtures = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    model = "\n".join(
        (LAB / script).read_text(encoding="utf-8").replace("export function ", "function ")
        for script in ("reminders.js", "command_copy.js")
    )
    template = (LAB / "reminders.html").read_text(encoding="utf-8")
    html = template.replace("/*MODEL*/", model).replace("/*FIXTURES*/", fixtures)
    output = DIST / "astrbot-reminders-demo.html"
    output.write_text(html, encoding="utf-8")
    print(f"{output.name} · {len(data['states'])} 种设置，{len(data['events'])} 种事件")


if __name__ == "__main__":
    main()
