"""Create a local preview with the packaged diagnostics page and only mock OneBot calls."""

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

DIST = Path(__file__).resolve().parents[1] / "dist"
PACKAGE = "astrbot_plugin_automaa"
BRIDGE = '<script src="/api/plugin/page/bridge-sdk.js"></script>'
BANNER = """
<style>
.sim{padding:12px 16px;display:flex;gap:12px;flex-wrap:wrap;align-items:center;
background:var(--surface);color:var(--quiet);border-bottom:1px solid var(--line);
font-size:13px;justify-content:center}
.sim label{display:flex;align-items:center;gap:6px}
.sim select{font:inherit;background:var(--bg);color:var(--tone);border:1px solid var(--line);padding:6px;border-radius:7px}
</style>
<nav class="sim" aria-label="离线模拟">
<strong>离线模拟</strong>
<label>场景 <select id="scenario"></select></label>
<label><input type="checkbox" id="theme">深色模式</label>
</nav>
<script>
const reports=/*REPORTS*/;
const select=document.getElementById("scenario");
for(const label of ["连接与来源","提醒服务"]){
  const group=document.createElement("optgroup");
  group.label=label;
  for(const [title,report] of Object.entries(reports)){
    const services=report.checks.some(row=>row.key==="daily");
    if(services===(label==="提醒服务"))group.append(new Option(title,title));
  }
  select.append(group);
}
select.onchange=()=>document.getElementById("retry").click();
document.getElementById("theme").onchange=e=>document.documentElement.dataset.theme=e.target.checked?"dark":"light";
window.AstrBotPluginView={
  ready:async()=>{},
  apiGet:async path=>{if(path!=="diagnostics")throw Error();return reports[select.value]}
};
</script>
"""


async def scenarios(root: Path):
    from astrbot_plugin_automaa.diagnostics import inspect_connections
    from astrbot_plugin_automaa.notifications import LIMIT
    from astrbot_plugin_automaa.queries import Queries

    base = dict(bot_id="10000", users=["10001"], account_aliases=["1.2=副号"], source="file")
    with_alerts = dict(base, notify_mode="https", daily_enabled=True)
    path = root / "status.json"
    snapshot = json.loads((root / PACKAGE / "demo.json").read_bytes())
    now = datetime.now(timezone.utc)
    # Same shape as NotificationQueue.pressure(). No database, network or recipients.
    counts = {
        "提醒与日报已就绪": (8, 0, 0, 0),
        "接收库已满": (LIMIT, 0, 0, 0),
        "好友静默中": (18, 12, 12, 0),
        "等待投递重试": (23, 3, 2, 2),
        "积压已清空": (23, 0, 0, 0),
    }
    cases = {}
    for title, cfg, online, age in [
        ("连接正常", base, True, 25),
        ("首次安装", {}, None, 0),
        ("QQ 离线", base, False, 45),
        ("快照过期", base, True, 900),
        ("别名冲突", dict(base, account_aliases=["1.1=测试", "1.2=测试"]), True, 15),
        ("提醒与日报已就绪", with_alerts, True, 15),
        ("提醒与日报未就绪", with_alerts, True, 15),
        *((title, with_alerts, True, 15) for title in counts if title != "提醒与日报已就绪"),
    ]:
        client = SimpleNamespace(
            get_login_info=AsyncMock(return_value={"user_id": 10000}),
            get_status=AsyncMock(return_value={"online": online}),
        )
        adapter = SimpleNamespace(
            meta=lambda: SimpleNamespace(name="aiocqhttp"), get_client=lambda c=client: c
        )
        snapshot["generatedAt"] = (now - timedelta(seconds=age)).isoformat()
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        q = Queries(cfg, path)
        try:
            # Pass only lifecycle state. No listener, scheduler or account is started.
            receiver = reports = None
            if title in counts:
                retained, queued, held, retrying = counts[title]
                row = dict(
                    capacity=LIMIT, retained=retained, queued=queued, held=held, retrying=retrying
                )
                if retained == LIMIT:
                    row["first_expiry"] = int(now.timestamp()) + 1800
                queue = SimpleNamespace(pressure=row.copy)
                running = SimpleNamespace(done=lambda: False)
                receiver = SimpleNamespace(closing=False, worker=running, queue=queue)
                reports = SimpleNamespace(enabled=lambda: True, worker=running)
            cases[title] = await inspect_connections(
                q, [adapter] if online is not None else [], receiver, reports
            )
        finally:
            await q.close()
    return cases


def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        with ZipFile(DIST / f"{PACKAGE}.zip") as z:
            z.extractall(root)
        sys.path.insert(0, tmp)
        raw = (root / PACKAGE / "views/diagnostics/index.html").read_text(encoding="utf-8")
        reports = asyncio.run(scenarios(root))
        encoded = json.dumps(reports, ensure_ascii=False).replace("<", r"\u003c")
        if BRIDGE not in raw or any(s in encoded for s in ("10000", "10001", "副号")):
            raise ValueError("Unexpected plugin input")
        csp = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'">"""
        html = raw.replace(BRIDGE, "").replace("<head>", "<head>" + csp)
        html = html.replace("<body>", "<body>" + BANNER.replace("/*REPORTS*/", encoded))
        output = DIST / "astrbot-diagnostics-demo.html"
        output.write_text(html, encoding="utf-8")
        print(output)


if __name__ == "__main__":
    main()
