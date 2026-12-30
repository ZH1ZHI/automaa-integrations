"""Build an isolated Codex marketplace. Never package user snapshots or credentials."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from install_archive import pack  # noqa: E402

COMPONENT = ROOT / "custom_components" / "automaa"
PLUGIN = ROOT / "codex_plugin"
SDK = ("__init__", "ecosystem", "insights", "report", "drop_names")


def document(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def build(output: Path, *, source="demo") -> Path:
    if source not in ("demo", "files"):
        raise ValueError("Unknown source")
    meta = json.loads((PLUGIN / "plugin.json").read_bytes())
    config = json.loads((PLUGIN / "mcp.json").read_bytes())
    config["mcpServers"]["automaa"]["args"][-1] = source
    if source == "files":
        meta["extensions"]["com.openai"]["interface"].update(
            displayName="AutoMAA · 本机文件",
            shortDescription="只读查询本机选定的 AutoMAA 与 MAA 状态文件。",
            longDescription="仅读取用户准备的固定文件。提取的状态摘要会进入 Codex 对话。没有演示回退或控制工具。",
        )
    bundle = {
        "plugin.json": document(meta),
        "mcp.json": document(config),
        "assets/icon.png": (COMPONENT / "brand/icon.png").read_bytes(),
    }
    for file in ("server/main.py", "server/queries.py", "skills/maa-status/SKILL.md"):
        bundle[file] = (PLUGIN / file).read_bytes()
    for module in SDK:
        rel = f"automaa_status/{module}.py"
        bundle[f"server/{rel}"] = (COMPONENT / rel).read_bytes()
    if source == "demo":
        for filename in ("demo.json", "demo_reports.json"):
            bundle[f"server/{filename}"] = (COMPONENT / filename).read_bytes()
    files = {f"automaa-codex/plugins/automaa/{key}": content for key, content in bundle.items()}
    files["automaa-codex/.agents/plugins/marketplace.json"] = (
        PLUGIN / "marketplace.json"
    ).read_bytes()
    return pack(output, files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("demo", "files"), default="demo")
    mode = parser.parse_args().source
    print(build(ROOT / "dist" / f"automaa-codex-{mode}.zip", source=mode))
