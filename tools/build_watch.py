"""Build the standalone standard-library watcher from an explicit file list."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
from install_archive import pack  # noqa: E402

COMPONENT = ROOT / "custom_components" / "automaa"
WATCH_FILES = (
    "__init__.py",
    "events.py",
    "messages.py",
    "outbox.py",
    "transport.py",
    "demo.py",
    "cli.py",
    "runner.py",
    "collect.py",
    "wpf.py",
)


def build(output: Path) -> Path:
    entries = {
        "__main__.py": b"from automaa_watch.cli import main\nraise SystemExit(main())\n",
        "automaa_watch/demo.json": (COMPONENT / "demo.json").read_bytes(),
    }
    for file in WATCH_FILES:
        entries[f"automaa_watch/{file}"] = (ROOT / "automaa_watch" / file).read_bytes()
    for file in (
        "__init__.py",
        "remote.py",
        "report.py",
        "drop_names.py",
        "ecosystem.py",
        "mxu.py",
    ):
        entries[f"automaa_status/{file}"] = (COMPONENT / "automaa_status" / file).read_bytes()
    return pack(output, entries)


if __name__ == "__main__":
    print(build(ROOT / "dist" / "automaa-watch.pyz"))
