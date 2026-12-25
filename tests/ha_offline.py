"""Exercise HA Core, its UI configuration flow and the actual entity registry offline."""

import base64
import json
import shutil
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from homeassistant import bootstrap, config_entries, core, loader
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
        self.dir = Path(self.enterContext(TemporaryDirectory()))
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
