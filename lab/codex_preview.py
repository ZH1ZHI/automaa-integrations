"""Render a standalone offline walkthrough from a fresh build of the demo marketplace."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

LAB = Path(__file__).resolve().parent
ROOT = LAB.parent
sys.path[:0] = [str(LAB), str(ROOT / "tools")]
from build_codex import build  # noqa: E402
from codex_notices import samples  # noqa: E402

QUESTIONS = (
    ("maa_status", {}),
    ("maa_sanity", {}),
    ("maa_schedule", {}),
    ("maa_report", {}),
    ("maa_report", {"plan": 1}),
    ("maa_clients", {}),
)


def interview(root):
    """Use the packaged stdio command, with an empty HOME and no caller-supplied path."""
    with ZipFile(build(root / "demo.zip")) as archive:
        archive.extractall(root)
    path = root / "automaa-codex/plugins/automaa"
    config = json.loads((path / "mcp.json").read_bytes())["mcpServers"]["automaa"]
    args = [arg.replace("$" + "{PLUGIN_ROOT}", str(path)) for arg in config["args"]]
    if args[-1] != "demo":
        raise ValueError("The preview only accepts the demo package")
    init = {
        "jsonrpc": "2.0",
        "method": "initialize",
        "id": 0,
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "automaa-preview", "version": "1"},
        },
    }
    frames = [init, {"jsonrpc": "2.0", "method": "notifications/initialized"}]
    for index, (name, arguments) in enumerate(QUESTIONS, 1):
        frames.append(
            {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": index,
                "params": {"name": name, "arguments": arguments},
            }
        )
    process = subprocess.run(
        [sys.executable, *args],
        cwd=path,
        env={"HOME": str(root), "PATH": os.defpath, "LANG": "C"},
        input=b"".join(json.dumps(f).encode() + b"\n" for f in frames),
        capture_output=True,
        check=True,
        timeout=10,
    )
    header, *results = [json.loads(line) for line in process.stdout.splitlines()]
    out = []
    for frame, reply in zip(frames[2:], results, strict=True):
        result = reply["result"]
        data = result["structuredContent"]
        if reply["id"] != frame["id"] or result["isError"] or data.get("source") != "demo":
            raise ValueError("Incomplete demo response")
        out.append({**frame["params"], "result": data})
    return {"queries": out, "version": header["result"]["serverInfo"]["version"]}


def render():
    with TemporaryDirectory(prefix="codex-preview-") as temp:
        payload = interview(Path(temp))
    payload["notices"] = asyncio.run(samples())
    data = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    template = (LAB / "codex_preview.html").read_text(encoding="utf-8")
    script = (LAB / "codex_preview.js").read_text(encoding="utf-8")
    return template.replace("__CAPTURE__", data).replace("__PREVIEW_JS__", script)


if __name__ == "__main__":
    page = ROOT / "dist/automaa-codex-preview.html"
    page.parent.mkdir(exist_ok=True)
    page.write_text(render(), encoding="utf-8")
    print(page)
