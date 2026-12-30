"""Optional macOS check against a trusted local AutoMAA commit, using synthetic data only."""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "custom_components/automaa"), str(ROOT), str(HERE)]
from automaa_status import project  # noqa: E402
from monitor import Monitor as HAMonitor  # noqa: E402
from upstream_reports import verify_reports  # noqa: E402

from automaa_watch.events import Policy  # noqa: E402
from automaa_watch.outbox import checkpoint  # noqa: E402

CASES = {"manual", "scheduled", "absent", "earlier", "other"}
POLL_SECONDS = (*range(-60, 901, 60), 970)


def replay(frames, mode):
    """Read both v1 shapes through the same code used for the committed sample."""
    ha = HAMonitor(mode)
    events = []
    with checkpoint(None, "fixture", mode) as queue:
        for item in frames:
            payload = item if mode == "file" else {"device": {"canControl": False}, "status": item}
            snap = project(payload)
            events.extend(ha.observe(snap, snap.generated))
            queue.capture(snap, snap.generated, Policy(schedule_grace=900, include_started_at=True))
        return events, queue.pending


def verify(samples):
    if not isinstance(samples, dict) or samples.keys() != CASES:
        raise ValueError("incomplete probe scenarios")
    for name, frames in samples.items():
        if not isinstance(frames, list) or len(frames) != len(POLL_SECONDS):
            raise ValueError(f"{name}: incomplete probe snapshots")
        if "probe-private-" in json.dumps(frames):
            raise ValueError(f"{name}: unexpected private fixture data in v1")
        snapshots = [project(frame) for frame in frames]
        due, last = snapshots[0].next_run, snapshots[-1]
        if due is None or [s.generated for s in snapshots] != [
            due + timedelta(seconds=t) for t in POLL_SECONDS
        ]:
            raise ValueError(f"{name}: missing schedule or incorrect poll times")
        if len(last.history) != int(name != "absent"):
            raise ValueError(f"{name}: incorrect history count")
        if last.history:
            run = last.history[0]
            start = due + timedelta(seconds=-10 if name == "earlier" else 960)
            if run.started_at != start or (run.plan_id in last.plans) != (name != "other"):
                raise ValueError(f"{name}: unexpected run time or plan")
        found = name in {"manual", "scheduled"}
        expected = ["schedule.unobserved"] + ["schedule.observed"] * int(found)
        for mode in ("file", "remote"):
            ha, watch = replay(frames, mode)
            if any([e["type"] for e in batch] != expected for batch in (ha, watch)):
                raise ValueError(f"{name}/{mode}: unexpected HA or Watch events")
            for local, notice in zip(ha, watch, strict=True):
                data = {"plan": 1, "scheduled_at": due.isoformat()}
                offset = 900
                if local["type"] == "schedule.observed":
                    offset = 970
                    data["started_at"] = (due + timedelta(seconds=960)).isoformat()
                if (
                    local["plan"] != data["plan"]
                    or local["scheduled_at"] != data["scheduled_at"]
                    or local.get("observed_at") != data.get("started_at")
                    or notice["data"] != data
                    or notice["time"] != (due + timedelta(seconds=offset)).isoformat()
                ):
                    raise ValueError(f"{name}/{mode}: schedule, start or detection time mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="trusted local AutoMAA Git repository")
    parser.add_argument("ref", help="local Git reference or commit, for example upstream/main")
    parser.add_argument(
        "--dump-reports", action="store_true", help="Print validated synthetic report fixtures only"
    )
    args = parser.parse_args()
    git = ["git", "-C", str(args.repo)]
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1")
    commit = subprocess.check_output(
        [*git, "rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"],
        env=env,
        text=True,
    ).strip()
    with TemporaryDirectory(prefix="automaa-v1-") as tmp:
        # Never build in the checkout or run its Package.swift, tests or application targets.
        work = Path(tmp)
        shutil.copytree(HERE / "upstream", work, dirs_exist_ok=True)
        sources = subprocess.check_output(
            [
                *git,
                "archive",
                "--format=zip",
                commit,
                "Sources/AutoMAAKit",
                "Sources/KeychainInteraction",
            ],
            env=env,
        )
        with ZipFile(BytesIO(sources)) as archive:
            archive.extractall(work)
        raw = subprocess.check_output(
            ["swift", "run", "-j", "4", "Probe"],
            cwd=work,
            timeout=300,
            env=dict(
                PATH=os.environ["PATH"],
                HOME=tmp,
                CFFIXED_USER_HOME=tmp,
                TMPDIR=tmp,
                TZ="Asia/Shanghai",
            ),
        )
        data = json.loads(raw)
        verify(data["schedules"])
        asyncio.run(verify_reports(data["reports"]))
    if args.dump_reports:
        for sample in data["reports"].values():
            # The server generates a fresh control revision. Read-only clients do not use it.
            sample["envelope"].pop("revision", None)
        print(json.dumps(data["reports"], sort_keys=True, ensure_ascii=False, indent=2))
        return
    print(f"AutoMAA {commit}: 5 schedules × 18 snapshots × 2 v1 formats passed for HA and Watch.")
    print("7 in-process report scenarios passed for the HA client and packaged AstrBot.")


if __name__ == "__main__":
    main()
