"""Build one portable comparison using the installed QQ and HA integrations."""

import asyncio
import base64
import json
import os
import sys
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from homeassistant import core
from homeassistant.helpers import entity_registry as er

LAB = Path(__file__).resolve().parent
sys.path.insert(0, str(LAB))
from export import DIST, capture, card_bundle, offline  # noqa: E402
from monitor_preview import generate, pair_simulated  # noqa: E402

TOKEN = base64.b64encode(bytes(32)).decode()


class Simulation:
    def __init__(self, fixture):
        self.base = fixture
        self.base.pop("active", None)
        self.base["busy"] = False
        self.now = datetime.fromisoformat(fixture["generatedAt"].replace("Z", "+00:00"))
        self.status = fixture
        self.gone = False
        self.warning = json.loads(
            (LAB.parent / "tests/fixtures/automaa-v1-report.json").read_bytes()
        )

    def choose(self, name):
        self.status = deepcopy(self.base)
        self.gone = name == "gone"
        if name in {"notice", "gone"}:
            # Place the beta.8 sample inside the bundled demo's second plan and clock.
            row = self.status["history"][0]
            original = self.warning["status"]["history"][0]
            for field in (
                "id",
                "outcome",
                "needsAttention",
                "unconfirmedSteps",
                "completedSteps",
                "stepSummary",
            ):
                row[field] = original[field]
            self.status["plans"][1]["needsReview"] = False
            self.reports[row["id"].lower()] = self.warning["report"]

    async def exchange(self, hass, method, url, headers, body):
        from custom_components.automaa.automaa_status.remote import Response

        route = url.split("/api/v1/")[1]
        if route == "pair":
            assert method == "POST" and hass is not None
            return Response(
                200, b"{}", (f"__Host-AutoMAA={TOKEN}; Path=/; Secure; HttpOnly; SameSite=Strict",)
            )
        assert method == "GET" and body is None
        if route == "status":
            value = dict(device=dict(canControl=False), status=self.status)
        else:
            assert route.startswith("reports/")
            if self.gone:
                return Response(404, b"")
            value = self.reports[route.split("/")[1]]
        return Response(200, json.dumps(value).encode())


async def replay(hass, sim, clock):
    from astrbot_plugin_automaa import pairing, run_report
    from astrbot_plugin_automaa.cards import render, report_card
    from astrbot_plugin_automaa.queries import Caller, Queries

    root = Path(hass.config.config_dir)
    sim.reports = json.loads((root / "astrbot_plugin_automaa/demo_reports.json").read_bytes())
    clock.return_value = sim.now
    hass.auth = SimpleNamespace(
        async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True, is_active=True))
    )
    entry = await pair_simulated(hass)
    caller = Caller("aiocqhttp", "10000", "10001", "private")
    queries = Queries(dict(bot_id=caller.bot, users=[caller.user], source="https"), root / "unused")
    session = pairing.Session("https://example.invalid", TOKEN)
    registry = er.async_get(hass)
    frames = {}
    try:
        with (
            patch.object(pairing, "read_session", return_value=session),
            patch.object(pairing, "exchange", new=lambda *args: sim.exchange(None, *args)),
            patch("astrbot_plugin_automaa.queries.datetime") as qclock,
            patch("astrbot_plugin_automaa.run_report.datetime") as rclock,
            patch("custom_components.automaa.report_service.datetime") as hclock,
        ):
            qclock.now.return_value = rclock.now.return_value = hclock.now.return_value = sim.now
            for name in ("notice", "completed", "review", "gone"):
                sim.choose(name)
                await entry.runtime_data.async_refresh()
                await hass.async_block_till_done()
                frame = frames[name] = capture(hass)
                frame["answers"] = {}
                number = 1 if name == "completed" else None
                for index, item in enumerate(
                    er.async_entries_for_config_entry(registry, entry.entry_id)
                ):
                    if item.translation_key not in {"number", "state"}:
                        continue
                    public = f"{item.domain}.sample_{index}"
                    result = await hass.services.async_call(
                        "automaa",
                        "get_report",
                        {"entity_id": item.entity_id},
                        context=core.Context(user_id="preview"),
                        blocking=True,
                        return_response=True,
                    )
                    frame["answers"][public] = result
                    value = frame["states"][public]["state"]
                    if (number is None and item.translation_key == "state") or str(number) == value:
                        frame["selected"] = public
                reply = await run_report.read(queries, caller, number)
                assert isinstance(reply, run_report.Reply)
                reply = replace(reply, demo=True)
                frame["text"] = reply.text()
                frame["suffix"] = " 1" if number else ""
                image = render(report_card(reply)) if reply.view.detail else None
                frame["png"] = base64.b64encode(image).decode() if image else ""
    finally:
        await queries.close()
    return frames


def build(root):
    for name in ("astrbot_plugin_automaa.zip", "automaa-homeassistant.zip"):
        with ZipFile(DIST / name) as bundle:
            bundle.extractall(root)
    sys.path.insert(0, str(root))
    sys.addaudithook(offline)
    frames = asyncio.run(generate(root, run=replay, scenario=Simulation))
    template = (LAB / "report_preview.html").read_text()
    data = json.dumps(frames, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    output = DIST / "maa-report.html"
    output.write_text(template.replace("/*DATA*/", data).replace("/*BUNDLE*/", card_bundle(root)))
    print(output)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions to use the offline preview.")
    os.umask(0o077)
    with TemporaryDirectory(prefix="automaa-report-") as tmp:
        os.environ.clear()
        os.environ.update(HOME=tmp, TMPDIR=tmp, LANG="en_US.UTF-8", PATH=os.defpath)
        build(Path(tmp))
