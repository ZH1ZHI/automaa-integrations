"""Use a private Codex app server with a deterministic loopback Responses fixture."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_host import installed  # noqa: E402

CONFIG = """
cli_auth_credentials_store = "file"
mcp_oauth_credentials_store = "file"
model_provider = "stub"
model = "test-local"
check_for_update_on_startup = false
[model_providers.stub]
name = "In-memory fixture"
base_url = "{base}"
wire_api = "responses"
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
[analytics]
enabled = false
"""


class Local:
    def __init__(self):
        self.mode = "completed"
        self.open = asyncio.Event()
        self.count = 0

    def response_item(self, payload):
        """Script two calls, checking the tool result seen by the loopback model each time."""
        request = json.loads(payload)
        tools = {
            f["name"]
            for t in request["tools"]
            if t.get("name") == "mcp__automaa"
            for f in t["tools"]
        }
        assert tools == {"maa_status", "maa_report", "maa_clients", "maa_schedule", "maa_sanity"}
        calls = {
            it["call_id"]: it["output"]
            for it in request["input"]
            if it["type"] == "function_call_output"
        }
        if self.count >= 2:
            out = calls["tool_1"]
            status = json.loads(out[out.index("{") :])
            assert status["source"] == "demo" and status["progress_percent"] == 40
            assert status["login"]["active_plan"] == 1
        if self.count == 3:
            out = calls["tool_2"]
            report = json.loads(out[out.index("{") :])
            assert report["source"] == "demo" and report["report"]["number"] == 2
            assert report["report"]["unconfirmed"] == 1
            return {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "PRIVATE_MARKER local answer"}],
            }
        assert self.count in (1, 2)
        return {
            "type": "function_call",
            "namespace": "mcp__automaa",
            "name": ("maa_status", "maa_report")[self.count - 1],
            "arguments": "{}",
            "call_id": f"tool_{self.count}",
            "id": f"fc_{self.count}",
        }

    async def serve(self, reader, writer):
        try:
            header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=8)
            if not header.startswith(b"POST /v1/responses "):
                writer.write(
                    b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                )
                await writer.drain()
                return
            body_len = next(
                int(x.split(b":", 1)[1])
                for x in header.lower().splitlines()
                if x.startswith(b"content-length:")
            )
            assert 0 <= body_len < 5_000_000
            payload = await asyncio.wait_for(reader.readexactly(body_len), timeout=8)
            self.count += 1
            if self.mode == "failed":
                body = b'{"error":{"message":"PRIVATE_MARKER simulated failure","type":"invalid_request_error","code":"bad_args"}}'
                writer.write(
                    b"HTTP/1.1 400 Bad Request\r\nContent-Type: application/json\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\nConnection: close\r\n\r\n"
                    + body
                )
            elif self.mode == "interrupted":
                self.open.set()
                await asyncio.wait_for(reader.read(), timeout=8)
                return
            else:
                if b"content-encoding: zstd" in header.lower():
                    from compression.zstd import decompress

                    payload = decompress(payload)
                reply = self.response_item(payload)
                response_id = f"resp_local_{self.count}"
                frames = [
                    {"type": "response.created", "response": {"id": response_id}},
                    {"type": "response.output_item.done", "item": reply},
                    {
                        "type": "response.completed",
                        "response": {"id": response_id, "status": "completed"},
                    },
                ]
                body = b"".join(
                    b"event: " + i["type"].encode() + b"\ndata: " + json.dumps(i).encode() + b"\n\n"
                    for i in frames
                )
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\nConnection: close\r\n\r\n"
                    + body
                )
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()


async def run(root, local, port):
    assert 1024 < port < 65536
    endpoint = f"http://127.0.0.1:{port}/v1"
    env = {
        "PATH": os.environ["PATH"],
        "LANG": "en_US.UTF-8",
        "OPENAI_BASE_URL": endpoint,
        "TERM": "dumb",
        "NO_COLOR": "1",
    }
    for key in ("HOME", "CODEX_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "TMPDIR"):
        f = root / key
        f.mkdir()
        env[key] = str(f)
    (root / "CODEX_HOME/config.toml").write_text(CONFIG.format(base=endpoint))
    work = root / "empty"
    work.mkdir()
    binary = shutil.which("codex")
    with installed(binary, root, env, "demo"):
        return await run_turns(binary, work, env, local)


async def run_turns(binary, work, env, local):
    proc = await asyncio.create_subprocess_exec(
        binary,
        "app-server",
        "--stdio",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=4 * 1024 * 1024,
        env=env,
        cwd=work,
    )
    seq = 0
    events = []
    observed = []

    async def read():
        raw = await asyncio.wait_for(proc.stdout.readline(), timeout=15)
        if not raw:
            raise RuntimeError("Closed.")
        message = json.loads(raw)
        if message.get("method") == "item/completed":
            item = message["params"]["item"]
            if item["type"] == "mcpToolCall":
                assert item["server"] == "automaa" and item["status"] == "completed"
                observed.append(item["tool"])
        if message.get("method") == "turn/completed":
            events.append(message)
        if "id" in message and "method" in message:
            raise RuntimeError(message["method"])
        return message

    async def rpc(method, params, notify=False):
        nonlocal seq
        seq += 1
        req = {"method": method, "params": params}
        if not notify:
            req["id"] = seq
        proc.stdin.write(json.dumps(req).encode() + b"\n")
        await proc.stdin.drain()
        if notify:
            return
        while True:
            msg = await read()
            if msg.get("id") == seq:
                if "result" not in msg:
                    raise RuntimeError(method + ": " + str(msg["error"].get("code")))
                return msg["result"]

    try:
        await rpc(
            "initialize",
            {
                "capabilities": {"experimentalApi": True},
                "clientInfo": {"name": "codex_notice_fixture", "version": "0.1.0"},
            },
        )
        await rpc("initialized", {}, True)
        thread = await rpc(
            "thread/start",
            {
                "ephemeral": True,
                "useSearchMcp": False,
                "cwd": str(work),
                "sandbox": "read-only",
                "modelProvider": "stub",
                "model": "test-local",
            },
        )
        assert thread["modelProvider"] == "stub" and thread["model"] == "test-local"
        tid = thread["thread"]["id"]
        for i, mode in enumerate(("completed", "failed", "interrupted")):
            local.mode = mode

            start = await rpc(
                "turn/start",
                {
                    "threadId": tid,
                    "input": [
                        {
                            "type": "text",
                            "text": "PRIVATE_MARKER 用 AutoMAA 查当前状态，再查最近的 MAA 报告。",
                        }
                    ],
                },
            )
            if mode == "interrupted":
                await asyncio.wait_for(local.open.wait(), timeout=10)
                await rpc("turn/interrupt", {"threadId": tid, "turnId": start["turn"]["id"]})
            while len(events) <= i:
                await read()
            meta = events[i]["params"]
            turn = meta["turn"]

            assert (
                meta["threadId"] == tid
                and turn["id"] == start["turn"]["id"]
                and turn["status"] == mode
            )
        assert observed == ["maa_status", "maa_report"]
        return events
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=4)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


async def collect():
    if not __debug__ or not shutil.which("codex"):
        raise RuntimeError("Requires Codex CLI and assertions")
    local = Local()
    server = await asyncio.start_server(local.serve, "127.0.0.1", 0)
    async with server:
        with tempfile.TemporaryDirectory(prefix="codex-turns-") as temp:
            events = await asyncio.wait_for(
                run(Path(temp).resolve(), local, server.sockets[0].getsockname()[1]), timeout=50
            )
    assert local.count == 5
    return events


if __name__ == "__main__":
    print(
        "Mock provider, App Server (maa_status + maa_report):",
        [m["params"]["turn"]["status"] for m in asyncio.run(collect())],
    )
