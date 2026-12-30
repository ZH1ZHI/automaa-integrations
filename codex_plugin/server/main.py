"""Small tools-only MCP stdio entry point for the self-contained local package."""

import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from queries import CLIENTS, Reader, Unavailable  # noqa: E402

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LIMIT = 128 * 1024
PARAMS = {
    "plan": {"type": "integer", "minimum": 1, "maximum": 999999, "description": "方案编号"},
    "account": {
        "type": "integer",
        "minimum": 1,
        "maximum": 999999,
        "description": "账号序号，需同时指定 plan",
    },
    "page": {
        "type": "integer",
        "minimum": 1,
        "maximum": 999999,
        "description": "从 1 开始，每页 20 条",
    },
    "client": {"type": "string", "enum": list(CLIENTS)},
}
QUERIES = {
    "maa_status": ("AutoMAA 任务占用、进度与上号提示，只代表这份快照。", ()),
    "maa_sanity": ("实测理智、估算与预计回满，按预计回满时间排序。", ("plan", "account", "page")),
    "maa_schedule": ("列出 AutoMAA 计划与待复核标记，按计划时间排序。", ("plan", "page")),
    "maa_report": ("查询最近结束的 MAA 报告。文件来源仅有摘要。", ("plan",)),
    "maa_clients": ("分别读取 maa-cli、MaaCore 和 Windows MAA 观测。", ("client",)),
}
ERRORS = {
    -32700: "Parse error",
    -32600: "Invalid Request",
    -32601: "Method not found",
    -32602: "Invalid params",
    -32002: "Not initialized",
}


def tools(source):
    prefix = "模拟数据。" if source == "demo" else "本机只读文件。"
    return [
        {
            "name": name,
            "description": prefix + description,
            "inputSchema": {
                "type": "object",
                "properties": {key: PARAMS[key] for key in keys},
                "additionalProperties": False,
            },
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "openWorldHint": False,
                "idempotentHint": True,
            },
        }
        for name, (description, keys) in QUERIES.items()
    ]


def valid(name, args):
    if not isinstance(name, str) or name not in QUERIES or not isinstance(args, dict):
        return False
    if "account" in args and "plan" not in args:
        return False
    for key, value in args.items():
        if key not in QUERIES[name][1]:
            return False
        if key == "client":
            if value not in CLIENTS:
                return False
        elif type(value) is not int or not 1 <= value <= 999999:
            return False
    return True


def error(code):
    return {"error": {"code": code, "message": ERRORS[code]}}


def encode(value):
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    raise TypeError()


class Session:
    def __init__(self, source):
        self.source = source
        self.reader = Reader(source)
        self.version = None
        self.ready = False

    def call(self, params):
        name = params.get("name")
        args = params.get("arguments", {})
        if not valid(name, args):
            return error(-32602)
        try:
            result = self.reader.query(name, args)
        except Unavailable as exc:
            result = {"error": str(exc)}
        except (TypeError, ValueError, OverflowError, RecursionError, OSError):
            result = {"error": "unavailable"}
        data = {"source": self.source, **result}
        output = {
            "content": [
                {"type": "text", "text": json.dumps(data, ensure_ascii=False, default=encode)}
            ],
            "isError": "error" in result,
        }
        if self.version in PROTOCOLS[:2]:
            output["structuredContent"] = data
        return {"result": output}

    def dispatch(self, method, params):
        if not isinstance(params, dict):
            return error(-32602)
        if method == "ping":
            return {"result": {}}
        if method == "initialize":
            version = params.get("protocolVersion")
            if self.version or not isinstance(version, str):
                return error(-32602)
            self.version = version if version in PROTOCOLS else PROTOCOLS[0]
            manifest = json.loads((HERE.parent / "plugin.json").read_bytes())
            return {
                "result": {
                    "protocolVersion": self.version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "automaa", "version": manifest["version"]},
                }
            }
        if not self.ready:
            return error(-32002)
        if method == "tools/list":
            return {"result": {"tools": tools(self.source)}}
        if method == "tools/call":
            return self.call(params)
        return error(-32601)

    def respond(self, raw):
        try:
            packet = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return {"id": None, **error(-32700)}
        if (
            not isinstance(packet, dict)
            or packet.get("jsonrpc") != "2.0"
            or not isinstance(packet.get("method"), str)
        ):
            return {"id": None, **error(-32600)}
        if "id" not in packet:
            if packet["method"] == "notifications/initialized" and self.version:
                self.ready = True
            return None
        if type(packet["id"]) not in (int, str):
            return {"id": None, **error(-32600)}
        return {"id": packet["id"], **self.dispatch(packet["method"], packet.get("params", {}))}


def run(source):
    session = Session(source)
    stream = sys.stdin.buffer
    while line := stream.readline(LIMIT + 1):
        if len(line) > LIMIT:
            while line and not line.endswith(b"\n"):
                line = stream.readline(LIMIT + 1)
            response = {"id": None, **error(-32700)}
        else:
            response = session.respond(line)
        if response is not None:
            print(
                json.dumps({"jsonrpc": "2.0", **response}, default=encode, separators=(",", ":")),
                flush=True,
            )


if __name__ == "__main__":
    run(sys.argv[1])
