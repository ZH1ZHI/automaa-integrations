"""Build the standalone standard-library watcher from an explicit file list."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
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
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(
            "__main__.py", "from automaa_watch.cli import main\nraise SystemExit(main())\n"
        )
        for file in WATCH_FILES:
            archive.write(ROOT / "automaa_watch" / file, f"automaa_watch/{file}")
        for file in (
            "__init__.py",
            "remote.py",
            "report.py",
            "drop_names.py",
            "ecosystem.py",
            "mxu.py",
        ):
            archive.write(COMPONENT / "automaa_status" / file, f"automaa_status/{file}")
        archive.write(COMPONENT / "demo.json", "automaa_watch/demo.json")
    return output


if __name__ == "__main__":
    print(build(ROOT / "dist" / "automaa-watch.pyz"))
