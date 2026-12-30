"""Opt-in smoke test with the Codex CLI. No account, prompts, user config or provider calls."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_codex import build  # noqa: E402
from build_watch import build as build_watch  # noqa: E402

MARKET = "automaa-integrations"
ID = f"automaa@{MARKET}"
CONFIG = """
cli_auth_credentials_store = "file"
mcp_oauth_credentials_store = "file"
model_provider = "offline-test"
[model_providers.offline-test]
name = "Offline test"
base_url = "http://127.0.0.1:1/v1"
wire_api = "responses"
supports_websockets = false
[analytics]
enabled = false
"""


async def check_thread(server, workspace, mode):
    serial = 0

    async def rpc(method, params, notice=False):
        nonlocal serial
        serial += 1
        msg = {"method": method, "params": params}
        if not notice:
            msg["id"] = serial
        server.stdin.write(json.dumps(msg).encode() + b"\n")
        await server.stdin.drain()
        if notice:
            return
        while raw := await server.stdout.readline():
            answer = json.loads(raw)
            if "method" in answer:
                if "id" in answer:
                    raise AssertionError(f"Unexpected server request: {answer['method']}")
                continue
            assert answer.get("id") == serial and "result" in answer, method
            return answer["result"]
        raise RuntimeError(f"Server closed during {method}")

    await rpc(
        "initialize",
        {
            "clientInfo": {"name": "automaa_test", "title": "Local test", "version": "1"},
            "capabilities": {"experimentalApi": True},
        },
    )
    await rpc("initialized", {}, True)
    skills = await rpc("skills/list", {"cwds": [str(workspace)], "forceReload": True})
    assert any(
        s["name"].split(":")[-1] == "maa-status"
        for group in skills["data"]
        for s in group["skills"]
    )
    # Start an empty, ephemeral thread to obtain its MCP inventory. Do not submit a turn.
    thread = await rpc(
        "thread/start",
        {"ephemeral": True, "cwd": str(workspace), "sandbox": "read-only", "useSearchMcp": False},
    )
    tid = thread["thread"]["id"]
    inventory = await rpc("mcpServerStatus/list", {"threadId": tid})
    (registered,) = [s for s in inventory["data"] if s["name"] == "automaa"]
    assert len(registered["tools"]) == 5

    async def query(tool, **args):
        result = await rpc(
            "mcpServer/tool/call",
            {"threadId": tid, "server": "automaa", "tool": tool, "arguments": args},
        )
        value = json.loads(result["content"][0]["text"])
        assert value["source"] == mode and not result.get("isError"), (tool, value.get("error"))
        if result.get("structuredContent"):
            assert value == result["structuredContent"]
        return value

    assert (await query("maa_status"))["progress_percent"] == 40
    assert len((await query("maa_schedule"))["plans"]) == 2
    assert (await query("maa_sanity", plan=1, account=2))["readings"][0]["estimated"] == 130
    assert (await query("maa_report"))["report"]["unconfirmed"] == 1
    report = (await query("maa_report", plan=1))["report"]
    clients = (await query("maa_clients"))["clients"]
    if mode == "demo":
        assert report["detail"]["accounts"][0]["drops"][0]["quantity"] == 5
        assert clients["maa-core"]["completed"] == 3
    else:
        assert report["detail"] is None and report["problem"] == "file"
        assert clients["maa-cli"]["completed"] == 1
        assert clients["maa-core"]["failed"] == 1
        assert clients["maa-wpf"]["state"] == "polling"
    print(f"{mode}: skill discovered, 5 tools, 6 calls, no model turn")


@contextmanager
def installed(binary, root, env, mode):
    def plugin(*args):
        result = subprocess.run(
            [binary, "plugin", *args, "--json"],
            cwd=root,
            env=env,
            check=True,
            timeout=25,
            capture_output=True,
        )
        return json.loads(result.stdout)

    with ZipFile(build(root / f"{mode}.zip", source=mode)) as package:
        package.extractall(root / mode)
    market = root / mode / "automaa-codex"
    plugin("marketplace", "add", str(market))
    registration = plugin("add", ID)
    target = Path(registration["installedPath"])
    assert target.resolve().is_relative_to(root.resolve())
    try:
        assert (target / "server" / "demo.json").exists() == (mode == "demo")
        yield
    finally:
        plugin("remove", ID)
        plugin("marketplace", "remove", MARKET)
    assert not (target / "plugin.json").exists()
    assert not (Path(env["CODEX_HOME"]) / "auth.json").exists()


async def check_mode(binary, root, env, mode):
    home = Path(env["HOME"])
    workspace = root / "workspace"
    with installed(binary, root, env, mode):
        if mode == "files":
            data = home / ".automaa-codex"
            data.mkdir(mode=0o700)
            raw = json.loads((ROOT / "custom_components/automaa/demo.json").read_bytes())
            stamp = datetime.now(timezone.utc).isoformat()
            raw["generatedAt"] = stamp
            (data / "status.json").write_text(json.dumps(raw))
            watcher = str(build_watch(root / "watch.pyz"))
            for source, events in [
                ("maa-cli", b"Fight Start\nFight Completed\nAllTasksCompleted\n"),
                ("maa-core", b'{"msg":10001}\n{"msg":10000}\n{"msg":3}\n'),
            ]:
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        watcher,
                        "collect",
                        source,
                        "--directory",
                        str(data),
                    ],
                    cwd=workspace,
                    env=env,
                    input=events,
                    timeout=10,
                    check=True,
                    capture_output=True,
                )
            poll = {
                "format": "maa-observation-v1",
                "kind": "maa-wpf",
                "generated": stamp,
                "state": "polling",
            }
            (data / "maa-wpf.json").write_text(json.dumps(poll))
        proc = await asyncio.create_subprocess_exec(
            binary,
            "app-server",
            "--stdio",
            cwd=workspace,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=4 * 1024 * 1024,
        )
        try:
            await asyncio.wait_for(check_thread(proc, workspace, mode), timeout=35)
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()


async def main():
    binary = shutil.which("codex")
    if not __debug__ or not binary:
        raise SystemExit("Requires Codex CLI and assertions")
    with TemporaryDirectory(prefix="automaa codex ") as temp:
        root = Path(temp).resolve()
        env = {"PATH": os.environ["PATH"], "LANG": "en_US.UTF-8", "TERM": "dumb", "NO_COLOR": "1"}
        for key in ("HOME", "CODEX_HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            path = root / key.lower()
            path.mkdir()
            env[key] = str(path)
        (root / "workspace").mkdir()
        (root / "codex_home/config.toml").write_text(CONFIG)
        for mode in ("demo", "files"):
            await check_mode(binary, root, env, mode)
        print("Temporary marketplaces and plugins removed")


if __name__ == "__main__":
    asyncio.run(main())
