"""Package the AstrBot integration with the same parser and demo as Home Assistant."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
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
    output.parent.mkdir(parents=True, exist_ok=True)
    # Only the installed guide lacks a parent checkout. Keep in-page anchors intact.
    guide = (PLUGIN / "README.md").read_text(encoding="utf-8")
    guide = guide.replace("](../", f"](https://github.com/{repo}/blob/{ref}/")
    guide = guide.replace(
        f"](https://github.com/{REPO}/releases)", f"](https://github.com/{repo}/releases)"
    )
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(f"{NAME}/README.md", guide)
        for source, files in ((PLUGIN, PLUGIN_FILES), (COMPONENT, SHARED_FILES)):
            for file in files:
                archive.write(source / file, f"{NAME}/{file}")
        archive.write(ROOT / "automaa_watch/messages.py", f"{NAME}/messages.py")
        archive.write(ROOT / "examples/verify_webhook.py", f"{NAME}/verify_webhook.py")
    return output


if __name__ == "__main__":
    print(build(ROOT / "dist" / f"{NAME}.zip"))
