"""Exercise HA Core, its UI configuration flow and the actual entity registry offline."""

import asyncio
import base64
import json
import shutil
import sys
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.components.brands import BrandsIntegrationView
from homeassistant.components.http import KEY_AUTHENTICATED
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import translation

ROOT = Path(__file__).resolve().parents[1]
A = "ff2fbb4c-85d3-4a5b-a57b-c83045540e8c"
B = "9f30f970-c65f-42a7-89f8-fa0931ca1f17"
C = "ccf8dca9-b963-4538-a11d-0948dbb3d5d6"


NETWORK_ATTEMPTS = []


def block_network(event, args):
    if event in {"socket.connect", "socket.bind", "socket.getaddrinfo"}:
        NETWORK_ATTEMPTS.append(event)
        raise AssertionError(f"Offline test attempted {event}")


USE_ARCHIVE = "--archive" in sys.argv
if USE_ARCHIVE:
    sys.argv.remove("--archive")


class CoreTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.addCleanup(self.assertEqual, NETWORK_ATTEMPTS, [])
        # HA caches imported platforms for the process. Keep each isolated copy on
        # disk until the last test has had a chance to import its lazy submodules.
        self.dir = Path(self.enterClassContext(TemporaryDirectory()))
        self.path = self.dir / "automaa" / "status.json"
        self.path.parent.mkdir()
        self.fixture = json.loads((ROOT / "custom_components/automaa/demo.json").read_text())
        if USE_ARCHIVE:
            with zipfile.ZipFile(ROOT / "dist" / "automaa-homeassistant.zip") as archive:
                names = set(archive.namelist())
                self.assertIn("custom_components/automaa/www/automaa-card.js", names)
                self.assertIn("custom_components/automaa/www/model.js", names)
                self.assertTrue(
                    all(name.startswith("custom_components/automaa/") for name in names)
                )
                self.assertFalse(any("preview" in name for name in names))
                archive.extractall(self.dir)
        else:
            shutil.copytree(
                ROOT / "custom_components",
                self.dir / "custom_components",
                ignore=shutil.ignore_patterns("*.egg-info", "__pycache__"),
            )
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        self.hass = core.HomeAssistant(str(self.dir))
        self.hass.config.skip_pip = True
        loader.async_setup(self.hass)
        self.hass.config_entries = config_entries.ConfigEntries(self.hass, {})
        await loader.async_get_custom_components(self.hass)
        self.assertTrue(await bootstrap.async_load_base_functionality(self.hass))
        self.registry = er.async_get(self.hass)
        self.manager = self.hass.config_entries
        self.addAsyncCleanup(self.hass.async_stop, force=True)

    async def select(self, mode):
        result = await self.manager.flow.async_init("automaa", context={"source": "user"})
        self.assertIn(mode, result["menu_options"])
        response = await self.manager.flow.async_configure(
            result["flow_id"], {"next_step_id": mode}
        )
        await self.hass.async_block_till_done()
        return response

    def entity(self, key, plan="hub", *, mode="file", binary=False):
        uid = f"{mode}:{plan}:{key}"
        domain = "binary_sensor" if binary else "sensor"
        entity_id = self.registry.async_get_entity_id(domain, "automaa", uid)
        self.assertIsNotNone(entity_id, uid)
        result = self.hass.states.get(entity_id)
        self.assertIsNotNone(result, entity_id)
        return result

    async def ask_report(self, entity_id, *, admin=True):
        user = SimpleNamespace(is_admin=admin, is_active=True)
        self.hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=user))
        return await self.hass.services.async_call(
            "automaa",
            "get_report",
            {"entity_id": entity_id},
            context=core.Context(user_id="synthetic"),
            blocking=True,
            return_response=True,
        )

    async def test_ha_serves_local_brand_for_both_themes_and_pixel_densities(self):
        integration = (await loader.async_get_custom_components(self.hass))["automaa"]
        self.assertTrue(integration.has_branding)
        view = BrandsIntegrationView(self.hass)
        request = MagicMock(query={})
        request.__getitem__.side_effect = {KEY_AUTHENTICATED: True}.__getitem__
        brand = self.dir / "custom_components/automaa/brand"
        with patch.dict(self.hass.data, {"brands": []}):
            for scale in ("", "@2x"):
                for kind in ("icon", "logo", "dark_icon", "dark_logo"):
                    image = f"{kind}{scale}.png"
                    # HA 2026.12 resolves missing wide logos to icon.png even at 2x.
                    icon = f"icon{scale}.png" if kind.endswith("icon") else "icon.png"
                    with self.subTest(image=image):
                        response = await view.get(request, "automaa", image)
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.content_type, "image/png")
                        self.assertEqual(response.body, (brand / icon).read_bytes())

    async def test_report_demo_and_file_only_on_admin_request(self):
        from homeassistant.exceptions import ServiceValidationError, Unauthorized

        demo = await self.select("demo")
        hub = self.entity("state", mode="demo").entity_id
        number = self.entity("number", A, mode="demo").entity_id
        states = list(self.hass.states.async_all())
        with self.assertRaises(Unauthorized):
            await self.ask_report(hub, admin=False)
        with self.assertRaises(Unauthorized):
            await self.hass.services.async_call(
                "automaa",
                "get_report",
                {"entity_id": hub},
                blocking=True,
                return_response=True,
            )
        with self.assertRaises(ServiceValidationError):
            await self.ask_report("sensor.missing")
        auto = await self.ask_report(hub)
        self.assertEqual(auto["source"], "demo")
        self.assertEqual(auto["number"], 2)
        self.assertIn("作战待确认", str(auto["detail"]))
        view = await self.ask_report(number)
        self.assertEqual(view["number"], 1)
        self.assertIn("固源岩", json.dumps(view, ensure_ascii=False))
        self.assertNotIn(A, str(view).lower())
        self.assertEqual(states, list(self.hass.states.async_all()))
        self.assertTrue(await self.manager.async_unload(demo["result"].entry_id))
        with self.assertRaises(ServiceValidationError):
            await self.ask_report(number)
        self.fixture["generatedAt"] = datetime.now(timezone.utc).isoformat()
        self.path.write_text(json.dumps(self.fixture))
        await self.select("file")
        view = await self.ask_report(self.entity("state").entity_id)
        self.assertEqual(view["source"], "file")
        self.assertEqual(view["problem"], "file")
        self.assertIsNone(view["detail"])
        self.assertNotIn("固源岩", str(view))

    async def test_read_report_uses_fresh_session_and_stable_plan(self):
        from custom_components.automaa.automaa_status.remote import RemoteError, Response

        calls = []
        mode = "ok"
        token = base64.b64encode(b"q" * 32).decode()
        demo = json.loads((ROOT / "custom_components/automaa/demo_reports.json").read_bytes())

        async def exchange(hass, method, url, headers, body):
            route = url.split("/api/v1/")[1]
            calls.append((method, route))
            if route == "pair":
                return Response(
                    200,
                    b"{}",
                    (f"__Host-AutoMAA={token}; Path=/; Secure; HttpOnly; SameSite=Strict",),
                )
            self.assertEqual(method, "GET")
            if route == "status":
                if mode == "unexpected":
                    raise RemoteError("private response")
                age = timedelta(minutes=10) if mode == "stale" else timedelta(0)
                doc = json.loads(json.dumps(self.fixture))
                doc.update(generatedAt=(datetime.now(timezone.utc) - age).isoformat())
                if mode == "reorder":
                    doc["plans"][0]["number"], doc["plans"][1]["number"] = 2, 1
                return Response(
                    200,
                    json.dumps(
                        dict(status=doc, device=dict(canControl=mode == "control"))
                    ).encode(),
                )
            self.assertEqual(route, "reports/" + self.fixture["history"][1]["id"].lower())
            if mode == "gone":
                return Response(404, b"private response")
            if mode == "revoke":
                self.hass.auth.async_get_user.return_value = SimpleNamespace(is_admin=False)
            return Response(200, json.dumps(demo[route.split("/")[1]]).encode())

        self.enterContext(patch("custom_components.automaa.transport.exchange", new=exchange))
        form = await self.select("remote")
        response = await self.manager.flow.async_configure(
            form["flow_id"], {"origin": "https://example.invalid", "code": "012345678912"}
        )
        await self.hass.async_block_till_done()
        number = self.entity("number", A, mode="remote").entity_id
        coord = response["result"].runtime_data
        await coord.async_refresh()
        self.assertFalse(any("/" in path for method, path in calls))
        for mode, word in (
            ("ok", "固源岩"),
            ("gone", "report_gone"),
            ("reorder", "plan_changed"),
            ("control", "control_granted"),
            ("stale", "stale"),
            ("unexpected", "unavailable"),
        ):
            calls.clear()
            view = await self.ask_report(number)
            self.assertIn(word, str(view))
            self.assertEqual(len(calls), 2 if mode in ("ok", "gone") else 1)
            self.assertEqual("固源岩" in str(view), mode == "ok")
            for sensitive in (token, "private response", A, "https://", "plan_id"):
                self.assertNotIn(sensitive, str(view))
        from homeassistant.exceptions import Unauthorized

        mode = "revoke"
        with self.assertRaises(Unauthorized):
            await self.ask_report(number)
        self.assertNotIn("固源岩", str(self.hass.states.async_all()))

    async def _pair_for_report(self, on_detail=None):
        from custom_components.automaa.automaa_status.remote import Response

        token = base64.b64encode(b"r" * 32).decode()
        demo = json.loads((ROOT / "custom_components/automaa/demo_reports.json").read_bytes())
        routes = []
        start = datetime.now(timezone.utc) - timedelta(seconds=55)
        self.fixture["generatedAt"] = start.isoformat()

        async def exchange(hass, method, url, headers, body):
            route = url.split("/api/v1/")[1]
            routes.append(route)
            if route == "pair":
                cookie = f"__Host-AutoMAA={token}; Path=/; Secure; HttpOnly; SameSite=Strict"
                return Response(200, b"{}", (cookie,))
            self.assertEqual(method, "GET")
            if route == "status":
                data = dict(status=self.fixture, device=dict(canControl=False))
            else:
                self.assertTrue(route.startswith("reports/"))
                if on_detail and (response := await on_detail()) is not None:
                    return response
                data = demo[route.split("/")[1]]
            return Response(200, json.dumps(data).encode())

        self.enterContext(patch("custom_components.automaa.transport.exchange", new=exchange))
        form = await self.select("remote")
        result = await self.manager.flow.async_configure(
            form["flow_id"], {"origin": "https://example.invalid", "code": "012345678912"}
        )
        await self.hass.async_block_till_done()
        self.assertFalse(any(path.startswith("reports/") for path in routes))
        routes.clear()
        return result["result"].runtime_data, routes, start

    async def test_beta8_reports_reach_only_the_admin_response(self):
        from homeassistant.exceptions import Unauthorized

        from custom_components.automaa.automaa_status.remote import Response

        samples = json.loads((ROOT / "tests/fixtures/automaa-v1-reports-beta8.json").read_bytes())
        sample = samples["complete"]
        self.fixture = sample["envelope"]["status"]

        async def detail():
            return Response(sample["code"], json.dumps(sample.get("report", {})).encode())

        _, routes, start = await self._pair_for_report(detail)
        hub = self.entity("state", mode="remote").entity_id
        states = list(self.hass.states.async_all())
        with self.assertRaises(Unauthorized):
            await self.ask_report(hub, admin=False)
        self.assertFalse(routes)
        expected = {
            "complete": "固源岩",
            "partial": "作战待确认",
            "warning": "MaaTools",
            "carried": None,
            "missing": "no_report",
            "evicted": "report_gone",
            "revoked": "invalid_auth",
        }
        self.assertEqual(samples.keys(), expected.keys())
        for tick, (case, marker) in enumerate(expected.items(), 1):
            with self.subTest(case=case):
                routes.clear()
                sample = samples[case]
                self.fixture = sample["envelope"]["status"]
                self.fixture["generatedAt"] = (start + timedelta(seconds=tick)).isoformat()
                result = await self.ask_report(hub)
                row = self.fixture["history"][0]
                reads = ["status"] + (["reports/" + row["id"].lower()] if row["hasReport"] else [])
                self.assertEqual(routes, reads)
                if case == "carried":
                    self.assertEqual(result["detail"]["carried"], 1)
                    self.assertFalse(result["detail"]["accounts"])
                elif sample["code"] == 200:
                    self.assertIn(marker, str(result["detail"]))
                else:
                    self.assertEqual(result["problem"], marker)
                    self.assertIsNone(result["detail"])
                for field in ("未知活动票", "Offline probe", row["id"], row["planID"]):
                    self.assertNotIn(field.lower(), str(result).lower())
                self.assertEqual(states, list(self.hass.states.async_all()))

    async def test_report_refuses_reverse_time_between_and_across_polls(self):
        coord, routes, start = await self._pair_for_report()
        hub = self.entity("state", mode="remote").entity_id
        plan = self.entity("number", A, mode="remote").entity_id
        self.fixture["generatedAt"] = (start + timedelta(seconds=40)).isoformat()
        result = await self.ask_report(hub)
        self.assertIn("作战待确认", str(result["detail"]))
        self.assertEqual(coord.data.generated, start)
        self.fixture["generatedAt"] = (start + timedelta(seconds=20)).isoformat()
        for refresh in (False, True):
            if refresh:
                await coord.async_refresh()
            routes.clear()
            older = await self.ask_report(plan)
            self.assertEqual(older["problem"], "clock")
            self.assertIsNone(older["detail"])
            self.assertEqual(routes, ["status"])
        self.fixture["generatedAt"] = (start + timedelta(seconds=50)).isoformat()
        self.assertIn("固源岩", str((await self.ask_report(plan))["detail"]))

    async def test_report_rejects_late_response_after_another_query(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def pause_first():
            if not started.is_set():
                started.set()
                await asyncio.wait_for(finish.wait(), timeout=5)

        _, _, start = await self._pair_for_report(pause_first)
        hub = self.entity("state", mode="remote").entity_id
        plan = self.entity("number", A, mode="remote").entity_id
        first = asyncio.create_task(self.ask_report(plan))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            self.fixture["generatedAt"] = (start + timedelta(seconds=10)).isoformat()
            self.assertIsNotNone((await self.ask_report(hub))["detail"])
        finally:
            finish.set()
            late = await first
        self.assertEqual(late["problem"], "clock")
        self.assertIsNone(late["detail"])

    async def test_report_hub_checks_plan_order_before_detail(self):
        coord, routes, _ = await self._pair_for_report()
        hub = self.entity("state", mode="remote").entity_id
        self.fixture["plans"][0]["number"], self.fixture["plans"][1]["number"] = 2, 1
        result = await self.ask_report(hub)
        self.assertEqual(result["problem"], "plan_changed")
        self.assertIsNone(result["detail"])
        self.assertEqual(routes, ["status"])
        await coord.async_refresh()
        await self.hass.async_block_till_done()
        refreshed = await self.ask_report(hub)
        self.assertEqual(refreshed["number"], 1)
        self.assertIn("作战待确认", str(refreshed["detail"]))

    async def test_reject_control_grant(self):
        from custom_components.automaa.automaa_status.remote import Response

        token = base64.b64encode(b"c" * 32).decode()
        send = AsyncMock(
            side_effect=[
                Response(
                    200,
                    b"{}",
                    (f"__Host-AutoMAA={token}; Secure; HttpOnly; SameSite=Strict; Path=/",),
                ),
                Response(200, b'{"device":{"canControl":true}}'),
                Response(200, b"{}"),
            ]
        )
        self.enterContext(patch("custom_components.automaa.transport.exchange", new=send))
        form = await self.select("remote")
        result = await self.manager.flow.async_configure(
            form["flow_id"], {"origin": "https://example.invalid", "code": "012345678912"}
        )
        self.assertEqual(result["errors"]["base"], "control_granted")
        self.assertEqual(self.manager.async_entries("automaa"), [])
        self.assertEqual(send.await_args.args[2], "https://example.invalid/api/v1/logout")
        self.assertNotIn(token, str(result))
        self.assertNotIn("012345678912", str(result))
        self.manager.flow.async_abort(form["flow_id"])

    async def test_ecosystem_files_privacy_and_recovery(self):
        from custom_components.automaa.automaa_status.ecosystem import Observation

        directory = self.path.parent / "sources"
        directory.mkdir()
        form = await self.select("ecosystem")
        self.assertEqual(form["data_schema"]({})["kind"], "maa-cli")

        async def submit(form, kind, port=0):
            result = await self.manager.flow.async_configure(
                form["flow_id"], {"kind": kind, "port": port}
            )
            await self.hass.async_block_till_done()
            return result

        form = await submit(form, "maa-cli", 9822)
        self.assertEqual(form["errors"]["base"], "invalid_port")
        form = await submit(form, "mxu")
        self.assertEqual(form["errors"]["base"], "invalid_observation")
        now = datetime.now(timezone.utc)
        status = Observation("mxu", now, "running", None, 1, 1, 1, 3, 1, 0, 2)
        file = directory / "mxu.json"
        file.write_bytes(status.encode())
        result = await submit(form, "mxu")
        entry = result["result"]
        self.assertEqual(entry.state, config_entries.ConfigEntryState.LOADED)
        self.assertEqual(dict(entry.data), {"mode": "mxu", "port": 0})
        self.assertEqual(self.entity("integration_state", mode="mxu").state, "running")
        self.assertEqual(self.entity("position", mode="mxu").state, "2")
        self.assertEqual(self.entity("total", mode="mxu").state, "3")
        self.assertEqual(self.entity("completed", mode="mxu").state, "1")
        self.assertEqual(self.entity("connected", mode="mxu").state, "1")
        self.assertEqual(
            (await submit(await self.select("ecosystem"), "mxu"))["reason"], "already_configured"
        )
        for doc in (
            b'{"private":"secret"}',
            Observation(
                "mxu", now - timedelta(seconds=10), "idle", "failed", 1, 0, 0, 2, 1, 1
            ).encode(),
        ):
            file.write_bytes(doc)
            await entry.runtime_data.async_refresh()
            self.assertEqual(self.entity("integration_state", mode="mxu").state, "unavailable")
        file.write_bytes(
            Observation(
                "mxu", datetime.now(timezone.utc), "idle", "failed", 1, 0, 0, 2, 1, 1
            ).encode()
        )
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("integration_result", mode="mxu").state, "failed")
        self.assertEqual(self.entity("task_issue", mode="mxu", binary=True).state, "on")
        for obs in (
            Observation("maa-wpf", now, "polling"),
            Observation("maa-cli", now, "idle", "failed", completed=0, failed=1),
            Observation("maa-core", now, "unknown", completed=1, failed=0),
        ):
            (directory / f"{obs.kind}.json").write_bytes(obs.encode())
            new = (await submit(await self.select("ecosystem"), obs.kind))["result"]
            self.assertEqual(new.state, config_entries.ConfigEntryState.LOADED)
            self.assertEqual(
                self.entity("integration_state", mode=obs.kind).attributes["automaa_source"],
                obs.kind,
            )
            self.assertIsNone(
                self.registry.async_get_entity_id("sensor", "automaa", f"{obs.kind}:hub:sanity")
            )
        self.assertEqual(self.entity("integration_state", mode="maa-wpf").state, "polling")
        self.assertEqual(self.entity("integration_state", mode="maa-core").state, "undetermined")
        strings = await translation.async_get_translations(
            self.hass, "zh-Hans", "entity", {"automaa"}
        )
        self.assertIn(
            "回执",
            strings.get(
                "component.automaa.entity.sensor.integration_result.state.acknowledged", ""
            ),
        )
        self.assertIn("实例", strings.get("component.automaa.entity.sensor.instances.name", ""))
        self.assertIn(
            "任务", strings.get("component.automaa.entity.binary_sensor.task_issue.name", "")
        )
        self.assertIn(
            "status",
            self.entity("integration_state", mode="mxu").attributes["friendly_name"].lower(),
        )
        self.assertTrue(await self.manager.async_reload(entry.entry_id))
        await self.hass.async_block_till_done()
        self.assertEqual(self.entity("integration_state", mode="mxu").state, "idle")
        for item in self.manager.async_entries("automaa"):
            await self.manager.async_remove(item.entry_id)

    async def test_direct_mxu_one_refresh_per_device(self):
        from custom_components.automaa.automaa_status.ecosystem import from_mxu

        obs = from_mxu({"instances": {}}, datetime.now(timezone.utc))
        with patch("custom_components.automaa.coordinator.read_mxu", return_value=obs) as get:
            form = await self.select("ecosystem")
            response = await self.manager.flow.async_configure(
                form["flow_id"], {"kind": "mxu", "port": 12345}
            )
            await self.hass.async_block_till_done()
            entry = response["result"]
            self.assertEqual(self.entity("integration_state", mode="mxu").state, "no_instance")
            get.reset_mock()
            await entry.runtime_data.async_refresh()
            get.assert_called_once_with(12345)
            self.assertTrue(await self.manager.async_unload(entry.entry_id))

    async def test_multi_source_lab_uses_the_actual_config_flow(self):
        sys.path[:0] = [str(ROOT / "lab"), str(ROOT / "lab/automaa_lab")]
        self.addCleanup(sys.path.remove, str(ROOT / "lab"))
        self.addCleanup(sys.path.remove, str(ROOT / "lab/automaa_lab"))
        from prepare import setup_sources
        from scenes import SCENES, write_scene

        await self.hass.async_add_executor_job(write_scene, self.dir, SCENES[0])
        self.assertEqual(await setup_sources(self.hass), 44)
        self.assertEqual(len(self.manager.async_entries("automaa")), 4)
        self.assertEqual(await setup_sources(self.hass, include_mxu=True), 55)
        self.assertEqual(await setup_sources(self.hass), 55)
        self.assertEqual(len(self.manager.async_entries("automaa")), 5)
        for scene in SCENES:
            await self.hass.async_add_executor_job(write_scene, self.dir, scene)
            for entry in self.manager.async_entries("automaa"):
                await entry.runtime_data.async_refresh()
            running = scene in ("运行中", "续跑中")
            self.assertEqual(self.entity("state").state, "running" if running else "idle")
            for mode in ("mxu", "maa-cli", "maa-core"):
                self.assertEqual(
                    self.entity("integration_state", mode=mode).state,
                    "running" if running else "idle",
                )
                self.assertEqual(
                    self.entity("failed", mode=mode).state, "1" if scene == "作战失败" else "0"
                )
            self.assertEqual(
                self.entity("integration_state", mode="maa-wpf").state,
                "polling" if running else "undetermined",
            )

    async def test_remote_lifecycle(self):
        from custom_components.automaa.automaa_status.remote import Response

        origin = "https://example.invalid:62480"
        codes = ["012345678912", "987654321012"]
        tokens = [base64.b64encode(b"a" * 32).decode(), base64.b64encode(b"b" * 32).decode()]
        paired = 0
        status = 200
        can_control = False
        calls = []

        async def exchange(hass, method, url, headers, body):
            nonlocal paired
            self.assertIs(hass, self.hass)
            self.assertEqual(headers["Origin"], origin)
            route = url.removeprefix(origin + "/api/v1/")
            calls.append((method, route))
            if route == "pair":
                self.assertEqual(body, dict(code=codes[paired], name="Home Assistant"))
                token = tokens[paired]
                paired += 1
                return Response(
                    200,
                    b"{}",
                    (f"__Host-AutoMAA={token}; Path=/; Secure; HttpOnly; SameSite=Strict",),
                )
            self.assertEqual(headers["Cookie"], "__Host-AutoMAA=" + tokens[paired - 1])
            if route == "logout":
                return Response(200, b"{}")
            self.assertEqual((method, route), ("GET", "status"))
            envelope = {"status": self.fixture, "device": {"canControl": can_control}}
            return Response(status, json.dumps(envelope).encode())

        self.enterContext(patch("custom_components.automaa.transport.exchange", new=exchange))
        form = await self.select("remote")
        self.assertEqual(form["type"], "form")
        strings = await translation.async_get_translations(
            self.hass, "zh-Hans", "config", {"automaa"}
        )
        self.assertIn("只读", strings["component.automaa.config.step.remote.title"])
        self.assertIn("控制权限", strings["component.automaa.config.error.control_granted"])
        flow_id = form["flow_id"]
        invalid = await self.manager.flow.async_configure(
            flow_id, {"origin": "http://example.invalid", "code": codes[0]}
        )
        self.assertEqual(invalid["errors"]["base"], "invalid_origin")
        self.assertFalse(calls)
        result = await self.manager.flow.async_configure(
            flow_id, {"origin": origin + "/", "code": codes[0]}
        )
        await self.hass.async_block_till_done()
        self.assertEqual(result["type"], "create_entry")
        entry = result["result"]
        self.assertEqual(entry.state, config_entries.ConfigEntryState.LOADED)
        self.assertEqual(entry.data["origin"], origin)
        self.assertNotIn("code", entry.data)
        self.assertEqual(entry.data["access_token"], tokens[0])
        self.assertEqual((await self.select("remote"))["reason"], "already_configured")
        states = er.async_entries_for_config_entry(self.registry, entry.entry_id)
        self.assertEqual(len(states), 28)
        for item in states:
            state = str(self.hass.states.get(item.entity_id))
            for secret in [origin, *tokens, *codes]:
                self.assertNotIn(secret, state)
        hub = self.entity("state", mode="remote")
        self.assertEqual(hub.attributes["automaa_source"], "remote")
        self.assertEqual(hub.state, "running")
        self.assertEqual(self.entity("pending", B, mode="remote", binary=True).state, "on")
        del self.fixture["history"][0]["unconfirmedSteps"]
        status = 503
        before = len(calls)
        with self.assertLogs("custom_components.automaa", level="ERROR") as logs:
            await entry.runtime_data.async_refresh()
        self.assertNotIn(tokens[0], str(logs.output))
        self.assertEqual(len(calls), before + 1)
        self.assertEqual(self.hass.states.get(hub.entity_id).state, "unavailable")
        status = 200
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.hass.states.get(hub.entity_id).state, "running")
        self.assertEqual(self.entity("pending", B, mode="remote", binary=True).state, "on")
        status = 401
        with self.assertLogs("custom_components.automaa", level="ERROR") as auth_logs:
            await entry.runtime_data.async_refresh()
        self.assertNotIn(tokens[0], str(auth_logs.output))
        await self.hass.async_block_till_done()
        flows = self.manager.flow.async_progress_by_handler("automaa")
        self.assertEqual(len(flows), 1)
        self.assertEqual(flows[0]["step_id"], "reauth_confirm")
        status = 200
        result = await self.manager.flow.async_configure(flows[0]["flow_id"], {"code": codes[1]})
        self.assertEqual(result["reason"], "reauth_successful")
        await self.hass.async_block_till_done()
        self.assertEqual(entry.data["access_token"], tokens[1])
        self.assertEqual(self.entity("state", mode="remote").entity_id, hub.entity_id)
        self.assertEqual(self.hass.states.get(hub.entity_id).state, "running")
        self.assertEqual(paired, 2)
        self.assertNotIn(("POST", "logout"), calls)
        await self.manager.async_remove(entry.entry_id)
        await self.hass.async_block_till_done()
        self.assertEqual(calls[-1], ("POST", "logout"))

    async def configure_monitor(self, entry, **changes):
        defaults = dict(monitor_enabled=True, grace_minutes=15, failure_threshold=3)
        result = await self.manager.options.async_init(entry.entry_id)
        self.assertEqual(result["type"], "form")
        response = await self.manager.options.async_configure(
            result["flow_id"], {**defaults, **changes}
        )
        await self.hass.async_block_till_done()
        self.assertEqual(response["type"], "create_entry", response)
        return response

    def listen_monitor(self):
        events = []

        @core.callback
        def collect(event):
            events.append(dict(event.data))

        self.addCleanup(self.hass.bus.async_listen("automaa_monitor", collect))
        return events

    async def test_advice_options_digest_and_unload(self):
        from custom_components.automaa.coordinator import monitor_store

        events = self.listen_monitor()
        quiet = "calendar.sample_course"
        self.hass.states.async_set(quiet, "off")
        clock = self.enterContext(patch("custom_components.automaa.coordinator.utcnow"))
        start = datetime(2026, 7, 8, tzinfo=timezone.utc)
        doc = self.fixture
        doc.pop("active")
        doc.update(busy=False, history=[])
        a, b = doc["plans"]
        for plan in doc["plans"]:
            plan.update(
                needsReview=False, nextRunAt=(start + timedelta(hours=4)).isoformat(), sanity=[]
            )

        def write(seconds):
            clock.return_value = start + timedelta(seconds=seconds)
            doc["generatedAt"] = clock.return_value.isoformat()
            self.path.write_text(json.dumps(doc))

        write(0)
        entry = (await self.select("file"))["result"]
        await self.configure_monitor(
            entry, advice=["attention", "sanity_notice", "login_hint"], quiet_entity=quiet
        )
        self.assertEqual(len(er.async_entries_for_config_entry(self.registry, entry.entry_id)), 36)
        self.assertEqual(self.entity("login_hint").state, "idle")
        labels = await translation.async_get_translations(
            self.hass, "zh-Hans", "selector", {"automaa"}
        )
        self.assertEqual(
            labels["component.automaa.selector.advice.options.attention"], "待处理事项"
        )
        self.assertEqual(self.entity("attention", A).state, "undetermined")
        self.assertEqual(self.entity("sanity_notice", A).state, "undetermined")
        self.hass.states.async_set(quiet, "on")
        a["needsReview"] = True
        b["needsReview"] = True
        a["sanity"] = [
            dict(
                accountNumber=2,
                current=123,
                maximum=135,
                estimatedCurrent=124,
                observedAt=start.isoformat(),
            )
        ]
        write(60)
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("attention", A).state, "review")
        self.assertEqual(self.entity("attention", A).attributes["quiet"], "on")
        self.assertEqual(self.entity("sanity_notice", A).state, "high")
        self.assertTrue(self.entity("sanity_notice", A).attributes["queued"])
        self.assertEqual(self.entity("sanity_notice", A).attributes["account_number"], 2)
        self.assertEqual(self.entity("sanity_notice", A).attributes["recent"], 1)
        self.assertEqual(self.entity("sanity_notice", A).attributes["observed"], 123)
        self.assertEqual(events, [])
        checkpoint = await monitor_store(self.hass, entry).async_load()
        self.assertNotIn("account_number", str(checkpoint))
        self.assertNotIn("observedAt", str(checkpoint))
        self.assertNotIn(quiet, str(checkpoint))
        self.assertTrue(await self.manager.async_reload(entry.entry_id))
        await self.hass.async_block_till_done()
        self.assertTrue(self.entity("attention", A).attributes["queued"])
        b["needsReview"] = False
        self.hass.states.async_remove(quiet)
        write(120)
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("attention", A).attributes["quiet"], "undetermined")
        self.hass.states.async_set(quiet, "off")
        self.path.write_bytes(b"{}")
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("login_hint").state, "unavailable")
        self.assertEqual(self.entity("attention", A).state, "unavailable")
        self.assertEqual(events, [])
        b["nextRunAt"] = (start + timedelta(minutes=11)).isoformat()
        write(180)
        await entry.runtime_data.async_refresh()
        await self.hass.async_block_till_done()
        self.assertEqual(
            events,
            [
                dict(
                    type="attention.digest",
                    source="file",
                    total=1,
                    items=[dict(plan=1, reasons=["review", "sanity_high"])],
                )
            ],
        )
        self.assertEqual(self.entity("login_hint").state, "soon")
        self.assertEqual(self.entity("login_hint").attributes["next_plan"], 2)
        self.assertFalse(self.entity("attention", A).attributes["queued"])
        self.assertTrue(await self.manager.async_reload(entry.entry_id))
        await self.hass.async_block_till_done()
        self.assertEqual(len(events), 1)
        await self.configure_monitor(entry, advice=["login_hint"])
        cleaned = await monitor_store(self.hass, entry).async_load()
        self.assertNotIn("high_queued", str(cleaned))
        self.assertEqual(self.entity("login_hint").state, "soon")
        await self.manager.async_remove(entry.entry_id)

    async def test_advice_only_displays_enabled_entities(self):
        self.fixture["generatedAt"] = datetime.now(timezone.utc).isoformat()
        self.path.write_text(json.dumps(self.fixture))
        entry = (await self.select("file"))["result"]
        await self.configure_monitor(entry, advice=["login_hint"])
        self.assertEqual(len(er.async_entries_for_config_entry(self.registry, entry.entry_id)), 32)
        self.assertEqual(self.entity("login_hint").state, "running")
        self.assertEqual(self.entity("login_hint").attributes["active_account"], 2)
        self.assertIsNone(
            self.registry.async_get_entity_id("sensor", "automaa", f"file:{A}:attention")
        )
        self.assertIsNone(
            self.registry.async_get_entity_id("sensor", "automaa", f"file:{A}:sanity_notice")
        )
        await self.manager.async_remove(entry.entry_id)

    async def test_monitor_option_limits_storage_and_dynamic_plans(self):
        import voluptuous as vol

        clock = self.enterContext(patch("custom_components.automaa.coordinator.utcnow"))
        start = datetime(2026, 5, 28, 20, 28, tzinfo=timezone.utc)
        clock.return_value = start
        doc = self.fixture
        doc["generatedAt"] = start.isoformat()
        self.path.write_text(json.dumps(doc))
        entry = (await self.select("file"))["result"]
        form = await self.manager.options.async_init(entry.entry_id)
        defaults = form["data_schema"]({})
        self.assertEqual(
            defaults, dict(monitor_enabled=False, grace_minutes=15, failure_threshold=3)
        )
        for changes in (
            {"grace_minutes": 0},
            {"grace_minutes": 181},
            {"failure_threshold": 0},
            {"failure_threshold": 11},
            {"host_sensor": "binary_sensor.test"},
            {"maintenance_entity": "switch.service"},
        ):
            with self.assertRaises(vol.Invalid):
                form["data_schema"](changes)
        for value in (1.75, "nan"):
            invalid = await self.manager.options.async_configure(
                form["flow_id"], {"grace_minutes": value}
            )
            self.assertEqual(invalid["errors"]["grace_minutes"], "whole_number")
        self.manager.options.async_abort(form["flow_id"])
        await self.configure_monitor(entry)
        co = entry.runtime_data

        async def poll(seconds):
            clock.return_value = start + timedelta(seconds=seconds)
            doc["generatedAt"] = clock.return_value.isoformat()
            self.path.write_text(json.dumps(doc))
            await co.async_refresh()
            await self.hass.async_block_till_done()

        with patch.object(co._store, "async_save", wraps=co._store.async_save) as save:
            for sec in range(1, 120, 15):
                await poll(sec)
            self.assertEqual(save.await_count, 0)
            await poll(120)
            self.assertEqual(save.await_count, 1)
            # A plan change is never subject to the timestamp-only write limit.
            row = doc["plans"].pop()
            await poll(121)
            self.assertEqual(save.await_count, 2)
            self.assertEqual(self.entity("schedule_status", B).state, "unavailable")
            doc["plans"].append({**row, "id": C})
            await poll(122)
            self.assertEqual(self.entity("schedule_status", C).state, "watching")
        await self.manager.async_remove(entry.entry_id)

    async def test_file_monitor_options_freshness_and_reloads(self):
        from custom_components.automaa.coordinator import monitor_store

        events = self.listen_monitor()
        doc = self.fixture
        doc.pop("active")
        doc.update(busy=False, history=[])
        due = datetime(2026, 5, 28, 20, 30, tzinfo=timezone.utc)
        doc["plans"][0]["nextRunAt"] = due.isoformat()
        doc["plans"][1].pop("nextRunAt", None)
        clock = self.enterContext(patch("custom_components.automaa.coordinator.utcnow"))

        def write(minute, *, stale=False):
            clock.return_value = due + timedelta(minutes=minute)
            if not stale:
                doc["generatedAt"] = clock.return_value.isoformat()
            self.path.write_text(json.dumps(doc))

        write(-1)
        entry = (await self.select("file"))["result"]
        self.assertTrue(entry.supports_options)
        self.assertIsNone(
            self.registry.async_get_entity_id("sensor", "automaa", "file:hub:source_health")
        )
        await self.configure_monitor(entry, grace_minutes=2)
        self.assertEqual(entry.state, config_entries.ConfigEntryState.LOADED)
        self.assertEqual(self.entity("source_health").state, "healthy")
        strings = await translation.async_get_translations(
            self.hass, "zh-Hans", "entity", {"automaa"}
        )
        self.assertEqual(
            strings["component.automaa.entity.sensor.schedule_status.state.unobserved"],
            "未观察到启动",
        )
        self.assertEqual(
            strings["component.automaa.entity.sensor.source_health.state.host_unreachable"],
            "Mac 可能离线",
        )
        options = await translation.async_get_translations(
            self.hass, "zh-Hans", "options", {"automaa"}
        )
        self.assertIn("只读", options["component.automaa.options.step.init.data.monitor_enabled"])
        entity = self.entity("schedule_status", A)
        self.assertEqual(entity.state, "watching")
        self.assertEqual(entity.attributes["scheduled_at"], due.isoformat())
        self.assertEqual(entity.attributes["grace_minutes"], 2)
        self.assertEqual(self.entity("schedule_status", B).state, "unscheduled")
        self.assertEqual(len(er.async_entries_for_config_entry(self.registry, entry.entry_id)), 31)
        doc["plans"][0]["nextRunAt"] = (due + timedelta(days=1)).isoformat()
        write(0)
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("schedule_status", A).state, "grace")
        write(2)
        await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("schedule_status", A).state, "unobserved")
        self.assertTrue(await self.manager.async_reload(entry.entry_id))
        await self.hass.async_block_till_done()
        self.assertEqual(self.entity("schedule_status", A).entity_id, entity.entity_id)
        self.assertEqual([e["type"] for e in events], ["schedule.unobserved"])
        self.assertEqual(self.entity("schedule_status", A).state, "unobserved")
        write(8, stale=True)
        for expected in ("checking", "checking", "stale", "stale"):
            await entry.runtime_data.async_refresh()
            self.assertEqual(self.entity("source_health").state, expected)
            self.assertEqual(self.entity("state").state, "unavailable")
            self.assertEqual(self.entity("schedule_status", A).state, "paused")
        write(9)
        await entry.runtime_data.async_refresh()
        await self.hass.async_block_till_done()
        self.assertEqual(self.entity("state").state, "idle")
        self.assertEqual(self.entity("schedule_status", A).state, "uncertain")
        self.assertEqual(
            [e["type"] for e in events],
            ["schedule.unobserved", "source.unavailable", "source.recovered"],
        )
        for item in (events, self.entity("schedule_status", A).attributes):
            self.assertNotIn(A, str(item))
        self.assertIsNotNone(await monitor_store(self.hass, entry).async_load())
        await self.configure_monitor(entry, monitor_enabled=False)
        self.assertIsNone(await monitor_store(self.hass, entry).async_load())
        self.assertIsNone(entry.runtime_data.monitor)
        self.assertEqual(self.entity("state").state, "idle")
        self.assertFalse((await self.select("demo"))["result"].supports_options)
        await self.manager.async_remove(entry.entry_id)

    async def test_remote_monitor_host_maintenance_reauth(self):
        from custom_components.automaa.automaa_status.remote import RemoteError, Response
        from custom_components.automaa.coordinator import monitor_store

        events = self.listen_monitor()
        host, window = "binary_sensor.sample_host", "calendar.sample_maintenance"
        self.hass.states.async_set(host, "on")
        self.hass.states.async_set(window, "off")
        token = base64.b64encode(b"z" * 32).decode()
        requests = []
        problem = None
        self.fixture.update(generatedAt=datetime.now(timezone.utc).isoformat(), history=[])

        async def exchange(hass, method, url, headers, body):
            route = url.rsplit("/", 1)[1]
            requests.append((method, route))
            if route == "pair":
                return Response(
                    200,
                    b"{}",
                    (f"__Host-AutoMAA={token}; Path=/; Secure; HttpOnly; SameSite=Strict",),
                )
            if route == "logout":
                return Response(200, b"{}")
            self.assertEqual((method, route), ("GET", "status"))
            if problem == "server":
                return Response(503, b"")
            if problem:
                raise RemoteError(problem)
            return Response(
                200, json.dumps({"status": self.fixture, "device": {"canControl": False}}).encode()
            )

        self.enterContext(patch("custom_components.automaa.transport.exchange", new=exchange))
        form = await self.select("remote")
        response = await self.manager.flow.async_configure(
            form["flow_id"], {"origin": "https://example.invalid", "code": "012345678912"}
        )
        await self.hass.async_block_till_done()
        entry = response["result"]
        await self.configure_monitor(entry, host_sensor=host, maintenance_entity=window)
        self.assertEqual(entry.options["host_sensor"], host)

        async def poll(expected):
            before = len(requests)
            await entry.runtime_data.async_refresh()
            await self.hass.async_block_till_done()
            self.assertEqual(requests[before:], [("GET", "status")])
            state = self.entity("source_health", mode="remote")
            self.assertEqual(state.state, expected)
            self.assertNotIn(token, str(state.attributes))
            self.assertNotIn("example.invalid", str(state.attributes))
            self.assertEqual(state.attributes["automaa_source"], "remote")

        problem = "cannot_connect"
        for expected in ("checking", "checking", "service_error", "service_error"):
            await poll(expected)
        self.assertEqual(self.entity("state", mode="remote").state, "unavailable")
        self.hass.states.async_set(host, "off")
        await poll("host_unreachable")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["reason"], "service_error")
        problem = None
        await poll("healthy")
        self.assertEqual(events[-1]["type"], "source.recovered")
        self.hass.states.async_set(window, "on")
        problem = "cannot_connect"
        for _ in range(4):
            await poll("maintenance")
        self.hass.states.async_remove(window)
        await poll("maintenance_unknown")
        self.assertEqual(len(events), 2)
        self.hass.states.async_set(window, "off")
        for expected in ("checking", "checking", "host_unreachable"):
            await poll(expected)
        self.assertEqual(events[-1]["reason"], "host_unreachable")
        problem = None
        await poll("healthy")
        problem = "server"
        for expected in ("checking", "checking", "service_error"):
            await poll(expected)
        problem = None
        await poll("healthy")
        await self.configure_monitor(entry)
        self.assertNotIn("host_sensor", entry.options)
        self.assertNotIn("maintenance_entity", entry.options)
        problem = "invalid_auth"
        await poll("auth_required")
        self.assertEqual(events[-1]["type"], "source.auth_required")
        flows = self.manager.flow.async_progress_by_handler("automaa")
        self.assertEqual(len(flows), 1)
        problem = None
        await self.manager.flow.async_configure(flows[0]["flow_id"], {"code": "111122223333"})
        await self.hass.async_block_till_done()
        self.assertEqual(
            events[-1], dict(type="source.recovered", source="remote", reason="auth_required")
        )
        self.assertEqual(len(events), 8)
        checkpoint = await monitor_store(self.hass, entry).async_load()
        for secret in (token, "example.invalid", "012345678912", host, window):
            self.assertNotIn(secret, str(events))
            self.assertNotIn(secret, str(checkpoint))
        await self.manager.async_remove(entry.entry_id)
        await self.hass.async_block_till_done()
        self.assertIsNone(await monitor_store(self.hass, entry).async_load())
        self.assertEqual(requests[-1], ("POST", "logout"))

    async def test_offline_lifecycle(self):
        demo = await self.select("demo")
        self.assertEqual(demo["type"], "create_entry")
        self.assertEqual(self.entity("state", mode="demo").state, "running")
        self.assertEqual(self.entity("state", mode="demo").attributes["automaa_source"], "demo")
        self.assertEqual(self.entity("number", A, mode="demo").attributes["automaa_source"], "demo")
        demo_entities = er.async_entries_for_config_entry(self.registry, demo["result"].entry_id)
        self.assertEqual(len(demo_entities), 28)
        self.assertEqual(self.entity("active_plan", mode="demo").state, "1")
        self.assertEqual(self.entity("observed", A, mode="demo").state, "100")
        self.assertEqual(self.entity("number", B, mode="demo").state, "2")
        self.assertEqual(self.entity("stale", mode="demo", binary=True).state, "off")
        self.assertEqual((await self.select("demo"))["reason"], "already_configured")
        self.assertTrue(await self.manager.async_unload(demo["result"].entry_id))

        self.assertEqual((await self.select("file"))["reason"], "invalid_snapshot")
        self.path.write_text(json.dumps(self.fixture))
        result = await self.select("file")
        self.assertEqual(result["type"], "create_entry")
        entry = result["result"]
        self.assertEqual(entry.state, config_entries.ConfigEntryState.LOADED)
        self.assertEqual(self.entity("state").attributes.get("automaa_source"), "file")
        self.assertEqual(self.entity("number", A).attributes.get("automaa_source"), "file")
        self.assertEqual(float(self.entity("progress").state), 40)
        self.assertEqual(self.entity("next_run").state, "2026-05-28T23:30:00+00:00")
        reading = self.entity("sanity", A)
        self.assertEqual(reading.state, "130")
        self.assertEqual(reading.attributes["account_number"], 2)
        self.assertEqual(self.entity("full_at", A).state, "2026-05-28T20:56:40+00:00")
        self.assertEqual(self.entity("sanity", B).state, "unknown")
        self.assertEqual(float(self.entity("coverage", B).state), 0)
        self.assertEqual(self.entity("outcome", B).state, "partial")
        self.assertEqual(self.entity("unconfirmed", B).state, "1")
        self.assertEqual(self.entity("failed", B).state, "0")
        pending = self.entity("pending", B, binary=True)
        self.assertEqual(pending.state, "on")
        self.assertEqual(self.entity("needs_review", B, binary=True).state, "on")

        async def refresh():
            self.path.write_text(json.dumps({"status": self.fixture, "revision": "private"}))
            await entry.runtime_data.async_refresh()
            await self.hass.async_block_till_done()

        self.fixture["plans"].reverse()
        self.fixture["plans"][0]["number"] = 1
        self.fixture["plans"][1]["number"] = 2
        self.fixture["history"][0]["id"] = C
        await refresh()
        for item in er.async_entries_for_config_entry(self.registry, entry.entry_id):
            self.assertNotIn("private", str(self.hass.states.get(item.entity_id).attributes))
        self.assertEqual(self.entity("sanity", A).entity_id, reading.entity_id)
        self.assertEqual(self.entity("pending", B, binary=True).last_changed, pending.last_changed)
        del self.fixture["history"][0]["unconfirmedSteps"]
        await refresh()
        self.assertEqual(self.entity("pending", B, binary=True).state, "on")
        self.assertEqual(self.entity("unconfirmed", B).state, "unknown")
        self.fixture["history"][0].update(unconfirmedSteps=0, failedSteps=1)
        self.fixture["plans"][0]["needsReview"] = False
        self.fixture["plans"].pop()
        self.fixture["plans"].append(dict(self.fixture["plans"][0], id=C, number=2))
        self.fixture.pop("active")
        self.fixture["busy"] = False
        await refresh()
        self.assertEqual(self.entity("pending", B, binary=True).state, "off")
        self.assertEqual(self.entity("failed", B).state, "1")
        self.assertEqual(self.entity("state").state, "idle")
        self.assertEqual(self.entity("sanity", A).state, "unavailable")
        self.assertEqual(self.entity("outcome", C).state, "unknown")
        self.assertEqual(self.entity("pending", C, binary=True).state, "unknown")
        self.path.write_text("{")
        with self.assertLogs("custom_components.automaa", level="ERROR"):
            await entry.runtime_data.async_refresh()
        self.assertEqual(self.entity("state").state, "unavailable")
        await refresh()
        self.assertEqual(self.entity("state").state, "idle")
        strings = await translation.async_get_translations(
            self.hass, "zh-Hans", "entity", {"automaa"}
        )
        self.assertIn("理智", strings.get("component.automaa.entity.sensor.sanity.name", ""))
        self.assertIn("sanity", reading.attributes.get("friendly_name", "").lower())
        self.assertTrue(await self.manager.async_reload(entry.entry_id))
        await self.hass.async_block_till_done()
        self.assertEqual(self.entity("pending", B, binary=True).entity_id, pending.entity_id)
        self.assertEqual(self.entity("pending", B, binary=True).state, "off")
        self.assertTrue(await self.manager.async_unload(entry.entry_id))
        self.assertNotEqual(entry.state, config_entries.ConfigEntryState.LOADED)


if __name__ == "__main__":
    sys.addaudithook(block_network)
    unittest.main()
