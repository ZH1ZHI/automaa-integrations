"""Check a local maa-cli task_type.rs without running Rust, MAA or the game."""

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components/automaa"))
from automaa_status.ecosystem import TaskObserver  # noqa: E402


def verify(source: str) -> int:
    # Cross-check the spelling table against the declaration and the public variant count.
    # Fail visibly if upstream changes its Rust layout instead of testing an empty subset.
    enum = re.search(r"pub\s+enum\s+TaskType\s*\{([^{}]*)}", source)
    count = re.search(r"impl_enum_utils!\s*\(\s*TaskType\s*,\s*(\d+)\s*,", source)
    pairs = re.findall(r'Self::(\w+)\s*=>\s*"(\w+)"', source, re.ASCII)
    members = re.findall(r"\b(\w+)\s*,", enum[1], re.ASCII) if enum else []
    if (
        not count
        or not members
        or len(pairs) != len(members)
        or len(set(members)) != len(members)
        or len(members) != int(count[1])
        or {name for name, _ in pairs} != set(members)
        or len({value for _, value in pairs}) != len(members)
    ):
        raise ValueError("Cannot verify the complete TaskType definition. Check the Rust layout.")
    now = datetime.now(timezone.utc)
    unknown = [
        value for _, value in pairs if TaskObserver("maa-cli").log(f"{value} Start", now) is None
    ]
    if unknown:
        raise ValueError("Unrecognized maa-cli task names: " + ", ".join(sorted(unknown)))
    return len(pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="crates/maa-types/src/task_type.rs or - for stdin")
    args = parser.parse_args()
    try:
        source = (
            sys.stdin.read() if str(args.file) == "-" else args.file.read_text(encoding="utf-8")
        )
        print(f"Recognized all {verify(source)} maa-cli task names.")
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
