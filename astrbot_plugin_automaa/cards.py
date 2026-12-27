"""Compact status images from bounded, typed values only. No remote fonts or screenshots."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from .aliases import Aliases
from .automaa_status.insights import login_hint
from .brief import Brief, earliest
from .mobile import BEIJING, OUTCOMES, STATES, dot, local, short_time
from .readiness import LOGIN_LABELS, MAX_NUMBER, PEAK_LABELS, ranked_readings
from .reports import valid_runs
from .run_report import Reply, facts, headline

TITLES = {"状态图": "运行状态", "理智图": "理智看板", "日报图": "每日汇总", "出门图": "出门检查"}
COLORS = {"🟢": "#087C64", "🟡": "#916100", "🟠": "#B45608", "🔴": "#BF3C44", "⚪": "#566D7F"}
LIGHT = {"🟢": "#6BE5B9", "🟡": "#FFDC77", "🟠": "#FFBA6D", "🔴": "#FF8B80", "⚪": "#BDD0D9"}


@dataclass(frozen=True)
class Row:
    title: str
    value: str
    note: str
    sign: str = "⚪"
    ratio: float | None = None


@dataclass(frozen=True)
class Card:
    title: str
    stamp: str
    demo: bool
    top: Row
    section: str
    rows: tuple[Row, ...]
    footer: str
    progress: float | None = None

    def text(self):
        head = ("【模拟】\n" if self.demo else "") + self.title + " · " + self.stamp
        blocks = [f"{r.title}\n{r.sign} {r.value}\n{r.note}" for r in (self.top, *self.rows)]
        text = "\n\n".join([head, *blocks, self.footer])
        return "\n".join(
            re.sub(r"[ ]+[·/][ ]+", "\n", line)
            if sum(1 if c.isascii() else 2 for c in line) > 24
            else line
            for line in text.splitlines()
        )


def _clients(view):
    for client in view.clients:
        lines = client.lines()
        if not client.observation:
            yield Row(lines[0], client.problem, "读数暂不可用")
            continue
        value = lines[2]
        note = " · ".join(
            [lines[1], *(s.removeprefix("🔴 ").removeprefix("🟢 ") for s in lines[3:])]
        )
        yield Row(lines[0], value[1:].strip(), note, value[0])


def _status(view, aliases):
    status = view.status
    rows = list(_clients(view))
    title = "其他来源" if status or view.problem else "客户端状态"
    if not status:
        if view.problem:
            top = Row("AutoMAA", view.problem, "请检查 MAA 12 中的来源时间", "🟡")
        else:
            top = Row("已配置来源", f"{len(rows)} 个客户端", "每项状态按各自快照判断")
        return top, title, rows, "MAA 12  ·  查看来源时间", None
    plan = status.plans.get(status.active_plan)
    label = "AutoMAA" + (f"   /   方案 {plan.number}" if plan else "")
    note = f"快照 {local(status.generated)}"
    if plan and status.active_account:
        n = status.active_account
        note = aliases.account_title(plan.number, n).replace("\n", " · ") or f"账号 {n}"
    if status.stale:
        note = "进度长时间未更新"
    value = STATES[status.state]
    if status.progress is not None:
        value += f"   {status.progress:g}%"
    top = Row(label, value, note, "🟡" if status.stale else dot(status.state))
    if not rows:
        title = "方案概览"
        for p in sorted(status.plans.values(), key=lambda p: p.number):
            review = p.needs_review or p.unconfirmed or p.completed_notice
            active = p is plan
            state = "需核对" if review else STATES[status.state] if active else "待命"
            icon = "🟡" if review else dot(status.state) if active else "⚪"
            timing = f"下次 {local(p.next_run)}" if p.next_run else "暂无定时"
            rows.append(
                Row(
                    f"方案 {p.number}",
                    state,
                    f"读数 {p.covered}/{p.accounts}    ·    {timing}",
                    icon,
                )
            )
    return top, title, rows, "MAA 11  ·  查看进度和运行时长", status.progress


def _energy(status, aliases):
    plans = list(status.plans.values())
    total = sum(p.accounts for p in plans)
    covered = sum(p.covered for p in plans)
    soon = earliest(status)
    title = "最早回满"
    value = "时间未知"
    note = f"有效读数 {covered}/{total}"
    if soon:
        when, plan, n = soon
        value = "预计已回满" if when <= status.generated else short_time(when, status.generated)
        note = f"方案 {plan}  ·  账号 {n}     /     有效读数 {covered}/{total}"
    top = Row(title, value, note, "🟠" if soon else "⚪")
    rows = []
    readings = [(p, r) for p in plans for r in p.readings]
    end = datetime.max.replace(tzinfo=timezone.utc)
    readings.sort(key=lambda pair: (pair[1].full_at or end, pair[0].number, pair[1].number))
    for p, r in readings[:6]:
        alias = aliases.names.get((p.number, r.number))
        label = f"方案 {p.number}  ·  {alias or ('账号 ' + str(r.number))}"
        amount = r.estimated if r.estimated is not None else r.observed
        source = "预计" if r.estimated is not None else "实测"
        when = "回满未知"
        if r.full_at:
            when = (
                "预计已回满"
                if r.full_at <= status.generated
                else "回满 " + short_time(r.full_at, status.generated)
            )
        ratio = amount / r.maximum
        rows.append(
            Row(
                label,
                f"{amount}/{r.maximum}",
                f"{source}   ·   {when}",
                "🟠" if ratio >= 0.9 else "🟢",
                ratio,
            )
        )
    if total > covered:
        rows.append(Row("缺少读数", f"{total - covered} 个账号", "无读数时不估算回满时间"))
    return top, "按回满时间排序", rows, "MAA 13  ·  查看账号编号与读数", None


def _departure(view):
    status = view.status
    now = view.clock
    hint = login_hint(status, now)
    title = "AutoMAA"
    if hint.active_plan and hint.active_plan <= MAX_NUMBER:
        title += f"  ·  方案 {hint.active_plan}"
        if hint.active_account and hint.active_account <= MAX_NUMBER:
            title += f"  ·  账号 {hint.active_account}"
    if hint.state in LOGIN_LABELS:
        value = LOGIN_LABELS[hint.state]
        sign = "⚪" if hint.state == "idle" else "🟡"
    else:
        value = STATES[hint.state]
        sign = dot(hint.state)
    if status.progress is not None:
        value += f"   {status.progress:g}%"
    if hint.next_plan and hint.next_at:
        label = f"下次方案 {hint.next_plan}" if hint.next_plan <= MAX_NUMBER else "下次定时"
        note = f"{label}  ·  {local(hint.next_at)}"
    else:
        note = "计划待核对" if status.next_run else "暂无定时"
    if status.stale:
        note = "进度久未更新  ·  " + note
        sign = "🟡"
    top = Row(title, value, note, sign)
    rows = []
    ordered = ranked_readings(status, now)
    if len({plan.number for plan, _ in ordered}) != len(ordered):
        rows = [Row("方案编号重复", "需核对", "请在 Mac 核对编号", "🟡")]
    elif not ordered:
        rows = [Row("暂无方案", "—", "快照没有可用的方案")]
    else:
        for plan, summary in ordered[:6]:
            peak = summary.peak
            label = f"方案 {plan.number}" if plan.number <= MAX_NUMBER else "方案编号过长"
            if (
                max(plan.number, plan.accounts) > MAX_NUMBER
                or peak
                and max(peak.observed, peak.maximum) > MAX_NUMBER
            ):
                rows.append(Row(label, "数值超出范围", "请在 Mac 核对"))
                continue
            coverage = f"近期 {summary.recent}/{plan.accounts}"
            if not peak:
                rows.append(Row(label, "暂无近期实测", coverage))
                continue
            label += f"  ·  账号 {peak.number}"
            time = short_time(peak.observed_at, now)
            note = f"实测 {time}  ·  {coverage}"
            reason = PEAK_LABELS.get(summary.state)
            if summary.state == "no_schedule":
                reason = "计划待核对" if plan.next_run else "暂无定时"
            if reason:
                note += "  ·  " + reason
            sign = {"high": "🟡", "active": "🟠", "normal": "🟢"}.get(summary.state, "⚪")
            rows.append(
                Row(
                    label,
                    f"{peak.observed}/{peak.maximum}",
                    note,
                    sign,
                    peak.observed / peak.maximum,
                )
            )
    section = "近 1 小时最高实测" + ("  ·  前 6 项" if len(ordered) > 6 and len(rows) == 6 else "")
    return top, section, rows, "无法检测手机登录  ·  MAA 出门 查详情", status.progress


def _day(view):
    status = view.status
    if not view.same_day:
        return (
            Row("今日记录", "快照跨日", "没有采用昨天的统计", "🟡"),
            "运行结果",
            [],
            "MAA 12  ·  查看快照时间",
            None,
        )
    runs, incomplete = valid_runs(status)
    today = view.clock.astimezone(BEIJING).date()
    runs = [r for r in runs if r.started_at.astimezone(BEIJING).date() == today]
    runs.sort(key=lambda r: r.started_at, reverse=True)
    success = sum(r.outcome == "completed" and not r.failed and not r.unconfirmed for r in runs)
    issue = len(runs) - success
    note = f"完成 {success} 次   /   其余 {issue} 次" if runs else "暂无可用的结束记录"
    notices = sum(r.completed_notice for r in runs)
    if notices:
        note += f"  ·  {notices} 次有提醒"
    if incomplete:
        note += "  ·  历史不完整"
    top = Row(
        "今日已结束的运行",
        f"{len(runs)} 次",
        note,
        "🟡" if issue or incomplete or notices else "🟢" if runs else "⚪",
    )
    rows = []
    for r in runs[:6]:
        plan = status.plans.get(r.plan_id)
        label = f"方案 {plan.number}" if plan else "历史方案"
        value = OUTCOMES[r.outcome]
        sign = dot(r.outcome)
        if r.failed:
            value, sign = f"失败 {r.failed} 步", "🔴"
        elif r.unconfirmed:
            value, sign = f"{r.unconfirmed} 步待核对", "🟡"
        elif r.completed_notice:
            value, sign = "已完成，有提醒", "🟡"
        rows.append(
            Row(
                label,
                value,
                f"开始 {local(r.started_at)[-5:]}    ·    更新 {short_time(r.updated_at, status.generated)}",
                sign,
            )
        )
    return top, "快照内的结束记录", rows, "按北京时间开始日期统计  ·  仅限快照历史", None


def build_card(view: Brief, kind: str, aliases: Aliases) -> Card:
    status = view.status
    labels = aliases.for_snapshot(status) if status else Aliases({})
    if kind == "状态图":
        result = _status(view, labels)
    elif not status:
        result = (
            Row("AutoMAA", view.problem or "来源未启用", "本次没有可用的快照", "🟡"),
            "来源状态",
            list(_clients(view)),
            "MAA 12  ·  查看来源时间",
            None,
        )
    elif kind == "出门图":
        result = _departure(view)
    elif kind == "理智图":
        result = _energy(status, labels)
    else:
        result = _day(view)
    top, section, rows, footer, percent = result
    if len(rows) > 6 or (
        status and kind == "理智图" and sum(len(p.readings) for p in status.plans.values()) > 6
    ):
        section += "  ·  前 6 项"
    return Card(
        TITLES[kind], local(view.clock), view.demo, top, section, tuple(rows[:6]), footer, percent
    )


def report_card(reply: Reply) -> Card:
    """Use the historical account numbers, even if today's plan has other aliases."""
    view = reply.view
    detail = view.detail
    if detail is None:
        raise ValueError("An unavailable report has only a text summary")
    sign, result = headline(view)
    flagged = sum(a.attention for a in detail.accounts)
    counts = [f"{len(detail.accounts)} 个账号有新记录"]
    if flagged:
        counts.append(f"{flagged} 个需留意")
    if detail.carried:
        counts.append(f"沿用 {detail.carried} 个")
    rows = []
    more = len(detail.accounts) > 4
    for account in detail.accounts[:4]:
        lines = facts(account)
        if account.sanity:
            lines[-2:] = ["   ·   ".join(lines[-2:])]
        if len(account.drops) > 1:
            start = len(lines) - len(account.drops) - int(bool(account.sanity))
            lines[start : start + len(account.drops)] = [
                "   ·   ".join(lines[start : start + len(account.drops)])
            ]
        if detail.common_tasks:
            lines.insert(len(account.alerts), "共同完成 " + "、".join(detail.common_tasks))
        if len(lines) > 4:
            more = True
        rows.append(
            Row(
                f"账号 {account.number} · {account.server}",
                f"已处理 {account.resolved}/{account.total} 步",
                "\n".join(lines[:4]) or "本次没有其他记录",
                "🟡" if account.attention else "🟢",
            )
        )
    if not rows:
        rows.append(Row("沿用之前的结果", f"{detail.carried} 个账号", "本次没有新的账号记录"))
    return Card(
        "MAA 报告",
        local(view.updated_at),
        reply.demo,
        Row(reply.title + "   ·   最近一次运行结果", result, "   ·   ".join(counts), sign),
        "账号明细" + ("   ·   提醒优先" if flagged else ""),
        tuple(rows),
        "仅显示部分记录   ·   更多请在 Mac 查看"
        if more
        else "账号按运行时编号   ·   已处理含跳过和人工处理",
    )


def render(card: Card) -> bytes | None:
    """A missing local graphics stack must never prevent text queries."""
    try:
        from PIL import Image, ImageDraw, ImageFont

        return _draw(card, Image, ImageDraw, ImageFont)
    except (ImportError, OSError, ValueError, OverflowError, RuntimeError):
        return None


def _draw(card, image, draw_module, fonts):
    # These are local OS font files. Never interpret user input as a path.
    candidates = [
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0, 2),
        ("/System/Library/Fonts/STHeiti Medium.ttc", 0, 0),
        ("C:/Windows/Fonts/msyh.ttc", 0, 0),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2, 2),
        ("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc", 2, 2),
        ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 2, 2),
        ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0, 0),
        ("/usr/share/fonts/opentype/noto/NotoSansSC-Regular.otf", 0, 0),
        ("/usr/share/fonts/truetype/noto/NotoSansSC-Regular.ttf", 0, 0),
    ]
    source = next((f for f in candidates if Path(f[0]).is_file()), None)
    if not source:
        return None
    file, regular, heavy = source
    cache = {}

    def font(size, bold=False):
        if (size, bold) not in cache:
            cache[size, bold] = fonts.truetype(file, size, index=heavy if bold else regular)
        return cache[size, bold]

    tall = any(r.ratio is not None for r in card.rows)
    jump = 158 if tall else 130
    rows = card.rows
    base = 558
    heights = [jump + 40 * row.note.count("\n") for row in rows]
    end = base + (sum(heights) or jump)
    screen = image.new("RGB", (864, end + 116), "#EFF4F5")
    d = draw_module.Draw(screen)
    ink, quiet, mint = "#102D39", "#536E78", "#53E4B3"

    def label(x, y, s, size, fill=ink, bold=False, limit=None, align="l"):
        s = s.replace("\n", " ")
        if limit is not None:
            while size > 26 and d.textlength(s, font=font(size, bold)) > limit:
                size -= 2
            if d.textlength(s, font=font(size, bold)) > limit:
                s = s[:44]
                while s and d.textlength(s + "…", font=font(size, bold)) > limit:
                    s = s[:-1]
                s += "…"
        f = font(size, bold)
        stroke = 1 if bold and regular == heavy else 0
        d.text(
            (x, y), s, font=f, fill=fill, anchor=align + "m", stroke_width=stroke, stroke_fill=fill
        )

    # Header and small heartbeat mark.
    d.rounded_rectangle((40, 43, 122, 125), 24, fill=ink)
    d.line(
        [(52, 86), (65, 86), (74, 63), (86, 104), (96, 82), (111, 82)],
        fill=mint,
        width=6,
        joint="curve",
    )
    label(146, 61, card.title, 45, bold=True)
    label(147, 112, "北京时间   " + card.stamp, 28, quiet)
    if card.demo:
        d.rounded_rectangle((640, 51, 823, 111), 30, fill="#FFE9C1")
        label(732, 80, "模拟数据", 30, "#815614", True, align="m")
    else:
        label(823, 80, "MAA", 41, "#157665", True, align="r")
    # Hero with a graphic accent. Only a reported percentage gets a progress scale.
    d.rounded_rectangle((40, 161, 824, 459), 36, fill=ink)
    for delta in range(0, 8):
        right = 790 - 18 * delta
        d.line([(right - 38, 225), (right - 4, 190)], fill="#265260", width=4)
    top = card.top
    label(78, 214, top.title, 32, "#B8D3D5", True, 530)
    d.ellipse((80, 277, 108, 305), fill=LIGHT[top.sign])
    if card.progress is not None:
        pct = f"{card.progress:g}%"
        label(132, 291, top.value.removesuffix("   " + pct), 60, "white", True, 334)
        label(786, 286, pct, 75, "#FFFFFF", True, 311, "r")
        for i in range(10):
            x = 79 + i * 71.5
            d.rounded_rectangle(
                (x, 350, x + 62, 375), 8, fill=mint if i < card.progress // 10 else "#FA827C"
            )
    else:
        label(132, 291, top.value, 62, "#FFFFFF", True, 645)
        d.line([(80, 362), (784, 362)], fill="#39606B", width=2)
    label(79, 411, top.note, 31, "#D3E7E7", limit=708)
    label(45, 509, card.section, 34, ink, True, 640)
    if rows:
        label(817, 508, f"{len(rows):02d}", 29, quiet, True, align="r")
    d.rounded_rectangle((40, base, 824, end), 30, fill="white", outline="#DFE9E9", width=2)
    if not rows:
        label(432, base + 62, "暂无可展示的记录", 32, quiet, align="m")
    for i, row in enumerate(rows):
        y = base + sum(heights[:i])
        if i > 0:
            d.line((75, y, 788, y), fill="#E4EBED", width=2)
        color = COLORS[row.sign]
        d.ellipse((79, y + 35, 101, y + 57), fill=color)
        label(121, y + 44, row.title, 36, ink, True, 390)
        label(786, y + 44, row.value, 36, color, True, 255, "r")
        for line, text in enumerate(row.note.split("\n")):
            label(121, y + 92 + 40 * line, text, 29, quiet, limit=666)
        if row.ratio is not None:
            y += heights[i] - jump
            d.rounded_rectangle((121, y + 123, 786, y + 135), 6, fill="#E4ECEE")
            if row.ratio > 0:
                d.rounded_rectangle(
                    (121, y + 123, 121 + max(12, min(665, int(665 * row.ratio))), y + 135),
                    6,
                    fill="#DD8334" if row.ratio >= 0.9 else "#15A080",
                )
    label(46, end + 55, card.footer, 28, quiet, limit=776)
    with BytesIO() as out:
        screen.save(out, format="PNG", compress_level=4)
        return out.getvalue() if out.tell() <= 512_000 else None
