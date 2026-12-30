"""Package the AstrBot integration with the same parser and demo as Home Assistant."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
from install_archive import pack  # noqa: E402

REPO = "ZH1ZHI/automaa-integrations"
NAME = "astrbot_plugin_automaa"
PLUGIN = ROOT / NAME
COMPONENT = ROOT / "custom_components" / "automaa"
PLUGIN_FILES = (
    "main.py",
    "menu.png",
    "pairing.py",
    "queries.py",
    "reports.py",
    "run_report.py",
    "readiness.py",
    "mobile.py",
    "aliases.py",
    "brief.py",
    "cards.py",
    "daily.py",
    "diagnostics.py",
    "views/diagnostics/index.html",
    "quiet.py",
    "notifications.py",
    "receiver.py",
    "metadata.yaml",
    "_conf_schema.json",
)
SHARED_FILES = (
    "automaa_status/__init__.py",
    "automaa_status/remote.py",
    "automaa_status/report.py",
    "automaa_status/drop_names.py",
    "automaa_status/insights.py",
    "automaa_status/ecosystem.py",
    "automaa_status/mxu.py",
    "demo.json",
    "demo_reports.json",
)


def build(output: Path, *, repo: str = REPO, ref: str = "main") -> Path:
    # Only the installed guide lacks a parent checkout. Keep in-page anchors intact.
    guide = (PLUGIN / "README.md").read_text(encoding="utf-8")
    guide = guide.replace("](../", f"](https://github.com/{repo}/blob/{ref}/")
    guide = guide.replace(
        f"](https://github.com/{REPO}/releases)", f"](https://github.com/{repo}/releases)"
    )
    entries = {f"{NAME}/README.md": guide.encode("utf-8")}
    for source, files in ((PLUGIN, PLUGIN_FILES), (COMPONENT, SHARED_FILES)):
        for file in files:
            entries[f"{NAME}/{file}"] = (source / file).read_bytes()
    entries[f"{NAME}/messages.py"] = (ROOT / "automaa_watch/messages.py").read_bytes()
    entries[f"{NAME}/verify_webhook.py"] = (ROOT / "examples/verify_webhook.py").read_bytes()
    return pack(output, entries)


if __name__ == "__main__":
    print(build(ROOT / "dist" / f"{NAME}.zip"))
