"""Exercise the extracted Codex plugin over real pipes in a disposable home."""

import asyncio
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_codex import build  # noqa: E402

INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"},
}
TOOLS = {"maa_status", "maa_sanity", "maa_schedule", "maa_report", "maa_clients"}


def req(method, params=None, key=2):
    return {"jsonrpc": "2.0", "id": key, "method": method, "params": params or {}}


def call(name, **args):
    return req("tools/call", {"name": name, "arguments": args})


def decoded(reply):
    value = reply["result"]
    assert json.loads(value["content"][0]["text"]) == value["structuredContent"]
    return value["structuredContent"]


def now(delta=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta)).isoformat()


class CodexPlugin(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="maa codex 中文 ")))
        self.home = self.root / "home"
        self.data = self.home / ".automaa-codex"
        self.data.mkdir(parents=True)
        self.snapshot = self.data / "status.json"

    def install(self, mode="demo"):
        with ZipFile(build(self.root / "bundle.zip", source=mode)) as z:
            self.assertIsNone(z.testzip())
            z.extractall(self.root)
        root = self.root / "automaa-codex"
        catalog = json.loads((root / ".agents/plugins/marketplace.json").read_bytes())
        (entry,) = catalog["plugins"]
        self.folder = root / entry["source"]["path"]
        self.assertTrue(self.folder.resolve().is_relative_to(root.resolve()))
        meta = json.loads((self.folder / "plugin.json").read_bytes())
        self.assertEqual(entry["name"], meta["name"])
        self.assertEqual(meta["name"], "automaa")
        self.assertEqual(entry["policy"]["installation"], "AVAILABLE")
        self.assertEqual(meta["extensions"]["com.openai"]["interface"]["capabilities"], ["Read"])
        config = json.loads((self.folder / "mcp.json").read_bytes())
        (server,) = config["mcpServers"].values()
        self.assertEqual(server["type"], "stdio")
        self.assertEqual(server["command"], "python3")
        self.assertNotIn("env", server)
        self.assertTrue((self.folder / "skills/maa-status/SKILL.md").is_file())
        self.assertFalse((self.folder / "hooks").exists())
        self.command = [sys.executable] + [
            v.replace("$" + "{PLUGIN_ROOT}", str(self.folder)) for v in server["args"]
        ]

    def exchange(self, *messages, initialize=True):
        packets = []
        if initialize:
            packets.extend(
                [
                    req("initialize", INIT, 1),
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                ]
            )
        packets.extend(messages)
        result = subprocess.run(
            self.command,
            cwd=self.home,
            env={"HOME": str(self.home), "PATH": os.defpath, "LANG": "C"},
            input=b"".join(
                (p if isinstance(p, bytes) else json.dumps(p).encode()) + b"\n" for p in packets
            ),
            capture_output=True,
            timeout=8,
            check=True,
        )
        self.assertEqual(result.stderr, b"")
        self.assertNotIn(b"PRIVATE_MARKER", result.stdout)
        self.assertNotIn(str(self.root).encode(), result.stdout)
        self.assertNotRegex(result.stdout, rb"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-")
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        if initialize:
            start = responses.pop(0)["result"]
            self.assertEqual(start["capabilities"], {"tools": {}})
            self.assertEqual(start["protocolVersion"], INIT["protocolVersion"])
        return responses

    def write(self, age=30):
        raw = json.loads((ROOT / "custom_components/automaa/demo.json").read_bytes())
        raw["generatedAt"] = now(-age)
        raw["plans"][0].update(name="PRIVATE_MARKER", nextRunAt=now(600))
        raw["active"]["task"] = "PRIVATE_MARKER"
        raw["plans"][0]["sanity"][0].update(observedAt=now(-90), fullAt=now(3600))
        self.snapshot.write_text(json.dumps({"status": raw, "token": "PRIVATE_MARKER"}))
        return raw

    def test_package(self):
        self.install()
        self.assertEqual(
            build(self.root / "second.zip").read_bytes(), (self.root / "bundle.zip").read_bytes()
        )
        (response,) = self.exchange(req("tools/list"))
        tools = response["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, TOOLS)
        for t in tools:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["annotations"]["destructiveHint"])
            self.assertFalse(t["annotations"]["openWorldHint"])
            self.assertFalse(t["inputSchema"]["additionalProperties"])

    def test_demo(self):
        self.install()
        self.snapshot.write_text("PRIVATE_MARKER")
        before = set(self.home.rglob("*"))
        rows = self.exchange(
            call("maa_status"),
            call("maa_schedule"),
            call("maa_sanity", plan=1, account=2),
            call("maa_report"),
            call("maa_report", plan=1),
            call("maa_clients"),
        )
        self.assertEqual(set(self.home.rglob("*")), before)
        for row in rows:
            self.assertFalse(row["result"]["isError"])
            self.assertEqual(decoded(row)["source"], "demo")
        status, schedule, sanity, latest, plan, clients = map(decoded, rows)
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["progress_percent"], 40)
        self.assertEqual(status["login"]["active_account"], 2)
        self.assertEqual(status["login"]["next_plan"], 2)
        self.assertEqual([p["plan"] for p in schedule["plans"]], [2, 1])
        (row,) = sanity["readings"]
        self.assertEqual((row["observed"], row["estimated"], row["recent"]), (100, 130, False))
        self.assertEqual(latest["report"]["outcome"], "partial")
        self.assertEqual(latest["report"]["unconfirmed"], 1)
        self.assertEqual(plan["report"]["detail"]["accounts"][0]["drops"][0]["quantity"], 5)
        self.assertEqual(set(clients["clients"]), {"maa-cli", "maa-core", "maa-wpf"})

    def test_no_open_ended_arguments(self):
        self.install()
        rows = self.exchange(
            call("maa_status", path="PRIVATE_MARKER"),
            call("maa_report", plan=True),
            call("maa_report", plan="1"),
            call("maa_sanity", account=1),
            call("maa_schedule", page=0),
            call("maa_start", command="PRIVATE_MARKER"),
            call("maa_clients", client="../PRIVATE_MARKER"),
        )
        self.assertTrue(all(r["error"]["code"] == -32602 for r in rows))
        for response in self.exchange(call("maa_sanity", plan=3), call("maa_report", plan=3)):
            self.assertTrue(response["result"]["isError"])
            self.assertEqual(decoded(response)["error"], "unknown_plan")

    def test_protocol_recovers(self):
        self.install()
        before, start, ready, ping, unknown = self.exchange(
            req("tools/list"),
            req("initialize", dict(INIT, protocolVersion="2099-01-01"), "init"),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            req("tools/list"),
            req("ping", key=0),
            req("PRIVATE_MARKER"),
            initialize=False,
        )
        self.assertIn("error", before)
        self.assertEqual(start["result"]["protocolVersion"], INIT["protocolVersion"])
        self.assertEqual(len(ready["result"]["tools"]), len(TOOLS))
        self.assertEqual(ping["id"], 0)
        self.assertEqual(unknown["error"]["code"], -32601)
        out = self.exchange(b"{", b"\xff", b"[]", b"x" * 150_000, req("ping"))
        self.assertEqual([r["error"]["code"] for r in out[:-1]], [-32700, -32700, -32600, -32700])
        self.assertEqual(out[-1]["result"], {})

    def test_no_silent_fallback(self):
        self.install("files")
        self.assertFalse((self.folder / "server/demo.json").exists())
        for age, code in [(None, "unavailable"), (320, "stale"), (-80, "future")]:
            if age is not None:
                self.write(age)
            for r in self.exchange(call("maa_status"), call("maa_report")):
                self.assertTrue(r["result"]["isError"])
                self.assertEqual(decoded(r), {"source": "files", "error": code})
        raw = self.write()
        saved = self.snapshot.read_bytes()
        status, report = map(decoded, self.exchange(call("maa_status"), call("maa_report")))
        self.assertEqual(status["source"], "files")
        self.assertEqual(status["progress_percent"], 40)
        self.assertIsNone(report["report"]["detail"])
        self.assertEqual(report["report"]["problem"], "file")
        self.assertEqual(self.snapshot.read_bytes(), saved)
        raw["plans"][0]["number"] = 2
        self.snapshot.write_text(json.dumps(raw))
        self.assertTrue(self.exchange(call("maa_schedule"))[0]["result"]["isError"])

    def test_reject_unsafe_files(self):
        self.install("files")
        raw = self.write()
        self.snapshot.rename(self.home / "PRIVATE_MARKER")
        self.snapshot.symlink_to(self.home / "PRIVATE_MARKER")
        for kind in ("link", "fifo", "size", "malformed", "untrusted"):
            if kind != "link":
                self.snapshot.unlink()
            if kind == "fifo":
                os.mkfifo(self.snapshot)
            if kind == "size":
                self.snapshot.write_bytes(json.dumps(raw).encode() + b" " * 2_000_001)
            if kind == "malformed":
                self.snapshot.write_bytes(b"{PRIVATE_MARKER")
            if kind == "untrusted":
                raw["active"]["progress"] = float("nan")
                self.snapshot.write_text(json.dumps(raw))
            (r,) = self.exchange(call("maa_status"))
            self.assertTrue(r["result"]["isError"], kind)
            self.assertEqual(decoded(r)["error"], "unavailable")

    def test_clients_do_not_require_automaa(self):
        self.install("files")
        obj = {
            "format": "maa-observation-v1",
            "kind": "maa-cli",
            "generated": now(),
            "state": "idle",
            "outcome": "completed",
            "completed": 3,
            "failed": 0,
        }
        (self.data / "maa-cli.json").write_text(json.dumps(obj))
        (self.data / "maa-core.json").write_text(
            json.dumps(dict(obj, kind="maa-core", generated=now(-400)))
        )
        (self.data / "maa-wpf.json").write_text("PRIVATE_MARKER")
        (resp,) = self.exchange(call("maa_clients"))
        clients = decoded(resp)["clients"]
        self.assertEqual(clients["maa-cli"]["completed"], 3)
        self.assertEqual(clients["maa-core"], {"error": "stale"})
        self.assertEqual(clients["maa-wpf"], {"error": "unavailable"})

    def test_filters_pages_empty_data_and_stalled_progress(self):
        self.install("files")
        raw = self.write()
        raw["active"]["stale"] = True
        raw["plans"][0]["accountCount"] = 22
        raw["plans"][0]["sanity"] = [
            dict(raw["plans"][0]["sanity"][0], accountNumber=i, fullAt=now(i * 60))
            for i in range(22, 0, -1)
        ]
        self.snapshot.write_text(json.dumps(raw))
        results = self.exchange(
            call("maa_status"),
            call("maa_sanity"),
            call("maa_sanity", page=2),
            call("maa_sanity", plan=2),
            call("maa_schedule", plan=2),
            call("maa_sanity", plan=1, account=23),
        )
        status, one, two, empty, plan, unknown = map(decoded, results)
        self.assertTrue(status["progress_stale"])
        self.assertIsNone(status["progress_percent"])
        self.assertIsNone(status["login"]["active_account"])
        self.assertEqual(one["next_page"], 2)
        self.assertIsNone(two["next_page"])
        self.assertEqual(
            [r["account"] for r in one["readings"] + two["readings"]], list(range(1, 23))
        )
        self.assertEqual(empty["without_reading"], 1)
        self.assertEqual(empty["readings"], [])
        self.assertEqual(plan["total"], 1)
        self.assertEqual(unknown["error"], "unknown_account")

    def test_no_cross_plan_detail_and_no_guessing(self):
        self.install("files")
        raw = self.write()
        raw.pop("active")
        raw["busy"] = False
        raw["plans"][0]["nextRunAt"] = now(120)
        raw["history"] = []
        self.snapshot.write_text(json.dumps(raw))
        status, report = map(decoded, self.exchange(call("maa_status"), call("maa_report")))
        self.assertEqual(status["login"]["state"], "soon")
        self.assertEqual(report["error"], "no_history")
        self.assertNotIn("report", report)
        raw["plans"][0]["nextRunAt"] = now(-120)
        self.snapshot.write_text(json.dumps(raw))
        status, plans = map(decoded, self.exchange(call("maa_status"), call("maa_schedule")))
        self.assertEqual(status["login"]["state"], "pending")
        self.assertTrue(all(plan["time_passed"] for plan in plans["plans"]))

    def test_rollback_and_recovery_in_one_process(self):
        self.install("files")

        async def exercise():
            server = await asyncio.create_subprocess_exec(
                *self.command,
                cwd=self.home,
                env={"HOME": str(self.home), "PATH": os.defpath},
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            async def send(packet):
                server.stdin.write(json.dumps(packet).encode() + b"\n")
                await server.stdin.drain()
                if "id" in packet:
                    return json.loads(await asyncio.wait_for(server.stdout.readline(), 4))

            try:
                await send(req("initialize", INIT, 1))
                await send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                for index, delta in enumerate((-40, -100, -10), 1):
                    raw = self.write(age=-delta)
                    obs = dict(
                        format="maa-observation-v1",
                        kind="maa-wpf",
                        generated=raw["generatedAt"],
                        state="polling",
                    )
                    (self.data / "maa-wpf.json").write_text(json.dumps(obs))
                    status = decoded(
                        await send(req("tools/call", {"name": "maa_status"}, 2 * index))
                    )
                    clients = decoded(
                        await send(req("tools/call", {"name": "maa_clients"}, 2 * index + 1))
                    )
                    wpf = clients["clients"]["maa-wpf"]
                    if delta == -100:
                        self.assertEqual(status, {"error": "rollback", "source": "files"})
                        self.assertEqual(wpf, {"error": "rollback"})
                    else:
                        self.assertEqual(status["state"], "running")
                        self.assertEqual(wpf["state"], "polling")
            finally:
                server.stdin.close()
                try:
                    await asyncio.wait_for(server.wait(), 4)
                except asyncio.TimeoutError:
                    server.kill()
                    await server.wait()
                    raise
                self.assertEqual(server.returncode, 0)
                self.assertEqual(await server.stderr.read(), b"")

        asyncio.run(exercise())

    def test_legacy_protocol_only_gets_text(self):
        self.install()
        hello, result = self.exchange(
            req("initialize", dict(INIT, protocolVersion="2024-11-05"), 1),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            call("maa_status"),
            initialize=False,
        )
        self.assertEqual(hello["result"]["protocolVersion"], "2024-11-05")
        self.assertNotIn("structuredContent", result["result"])
        self.assertEqual(json.loads(result["result"]["content"][0]["text"])["source"], "demo")

    def test_parent_link_and_untrusted_extra_properties(self):
        self.install("files")
        self.write()
        actual = self.home / "PRIVATE_MARKER"
        self.data.rename(actual)
        self.data.symlink_to(actual, target_is_directory=True)
        result = self.exchange(call("maa_status"))[0]
        self.assertEqual(decoded(result)["error"], "unavailable")
        self.assertIs(result["result"]["isError"], True)
