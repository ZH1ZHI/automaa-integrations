"""Replay synthetic AutoMAA v1 exchanges in the HA client and the installed AstrBot plugin."""

import json
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from plugin_fixture import install_plugin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components/automaa"))
from automaa_status import project, remote  # noqa: E402
from automaa_status.report import offline_report  # noqa: E402

ORIGIN = "https://fixture.invalid:62480"
CASES = {"complete", "warning", "partial", "carried", "missing", "evicted", "revoked"}


async def read(module, sample):
    """No socket transport. A detail request may only target the newest ended run."""
    envelope = sample["envelope"]
    status = project(envelope["status"])
    latest = max(status.history, key=lambda r: (r.updated_at, r.started_at))
    url = ORIGIN + "/api/v1/"
    pending = [("status", 200, envelope)]
    if latest.has_report:
        pending.append(("reports/" + latest.id, sample["code"], sample.get("report", {})))

    async def send(method, target, headers, body):
        if not pending or method != "GET" or body is not None:
            raise ValueError("unexpected report request")
        route, code, payload = pending.pop(0)
        if target != url + route:
            raise ValueError("wrong run selected")
        return module.Response(code, json.dumps(payload).encode())

    async def validate(snapshot):
        if snapshot.generated != status.generated or snapshot.state != status.state:
            raise ValueError("mismatched status")

    client = module.Client(ORIGIN, send)
    try:
        view = await client.latest_report("A" * 43 + "=", plan_number=1, validate=validate)
    except module.RemoteError as exc:
        if sample["code"] != 401 or str(exc) != "invalid_auth" or pending:
            raise
        return None
    if pending or view.updated_at != latest.updated_at or view.number != 1:
        raise ValueError("report requests do not match the status")
    return view


async def replay_report(sample):
    install_plugin()
    from astrbot_plugin_automaa.automaa_status import remote as plugin

    from astrbot_plugin_automaa.run_report import Reply

    if "probe-private-" in json.dumps(sample):
        raise ValueError("private fixture marker in v1 response")
    envelope = sample["envelope"]
    if envelope["device"]["canControl"] is not False:
        raise ValueError("expected a read-only session")
    if (
        sample.keys() - {"envelope", "code", "report"}
        or sample["code"] not in {200, 401, 404}
        or (sample["code"] == 200) != ("report" in sample)
    ):
        raise ValueError("unexpected report response")
    status = project(envelope["status"])
    local = offline_report(status, 1, demo=False)
    if local.detail is not None or local.problem != "file":
        raise ValueError("file mode did not stay summary-only")
    view, bot = await read(remote, sample), await read(plugin, sample)
    if sample["code"] == 401:
        if view is not None or bot is not None:
            raise ValueError("revoked device obtained a report")
        return None, ""
    if asdict(view) != asdict(bot):
        raise ValueError("HA and packaged AstrBot project different reports")
    text = Reply(bot, demo=True, generated=status.generated).text()
    public = (str(asdict(view)) + text).lower()
    private = ["未知活动票", "probe-private-", envelope["device"].get("name", "fixture-name")]
    for row in envelope["status"]["history"]:
        private.extend(str(UUID(row[k])) for k in ("id", "planID"))
    if any(value and value.lower() in public for value in private):
        raise ValueError("private fields reached a public report")
    return view, text


async def verify_reports(samples):
    if not isinstance(samples, dict) or samples.keys() != CASES:
        raise ValueError("incomplete report scenarios")
    for name, sample in samples.items():
        code = {"missing": 404, "evicted": 404, "revoked": 401}.get(name, 200)
        if sample.get("code") != code:
            raise ValueError(f"{name}: unexpected upstream HTTP status")
        view, text = await replay_report(sample)
        if name == "revoked":
            if view is not None:
                raise ValueError("expected rejection after revocation")
            continue
        if name in {"missing", "evicted"}:
            expected = "no_report" if name == "missing" else "report_gone"
            if view.problem != expected or view.detail is not None:
                raise ValueError(f"{name}: expected the latest summary only")
            continue
        if view is None or view.detail is None or view.problem:
            raise ValueError(f"{name}: expected report detail")
        detail = view.detail
        if name == "complete":
            first, second = detail.accounts
            if not (
                view.outcome == "completed"
                and not view.needs_attention
                and detail.carried == 1
                and detail.common_tasks == ("基建",)
                and first.server == "官服"
                and second.server == "B服"
                and first.battles == ("1-7 × 2（理智不足）",)
                and first.sanity
                and first.sanity.current == 19
                and first.sanity.maximum == 135
                and first.sanity.full_at == view.updated_at + timedelta(minutes=116 * 6)
                and first.hidden_drops
                and "固源岩 × 4" in text
                and "其他掉落请在 Mac 查看" in text
            ):
                raise ValueError("unexpected completion, carried accounts, battle, drops or sanity")
        elif name == "warning":
            if not (
                view.outcome == "completed" and view.needs_attention and "已完成，有提醒" in text
            ):
                raise ValueError("completion notice lost")
        elif name == "partial":
            first = detail.accounts[0]
            if not (
                view.outcome == "partial"
                and view.failed == view.unconfirmed == 1
                and view.needs_attention
                and first.number == 2
                and "作战待确认，请核对结算记录" in first.alerts
                and first.battles == ("OF-F4 至少 2 次（结算掉落未识别）",)
            ):
                raise ValueError("incomplete battle no longer leads the report")
        elif name == "carried":
            if detail.accounts or detail.carried != 1 or "沿用上次 1 个账号" not in text:
                raise ValueError("expected carried-only run")
