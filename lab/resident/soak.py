"""A bounded 30-minute exercise of only the local mock launchd agents."""

import argparse
import fcntl
import json
import math
import os
import signal
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lab_common as lab  # noqa: E402
import resident as service  # noqa: E402

ROOT = service.ROOT
DURATION = 1800
CONTROL = ROOT / "control.json"
STATUS = ROOT / lab.DATA / "status.json"


def audit(expected, frames):
    actual = [f for f in frames if f["kind"] == "ack" and f["label"] not in ("subscribed", "query")]
    issued = [e["label"] for e in expected]
    labels = [f["label"] for f in actual]
    missing = Counter(issued) - Counter(labels)
    extra = Counter(labels) - Counter(issued)
    exact = issued == labels
    latency = (
        sorted(round(f["at"] - e["at"], 3) for e, f in zip(expected, actual, strict=False))
        if exact
        else []
    )
    return {
        "expected": len(issued),
        "acked": len(labels),
        "exact": exact,
        "missing": sum(missing.values()),
        "extra": sum(extra.values()),
        "p95": latency[math.ceil(len(latency) * 0.95) - 1] if latency else None,
        "max_s": max(latency, default=None),
    }


def timeline():
    schedule = [
        (100, "disconnect"),
        (123, "reconnect"),
        (200, "reject"),
        (212, "allow"),
        (310, "stop_core"),
        (321, "crash_watch"),
        (330, "start_core"),
        (550, "invalid"),
        (568, "recovered"),
        (810, "disconnect"),
        (823, "crash_core"),
        (840, "reconnect"),
        (1060, "invalid"),
        (1078, "recovered"),
        (1330, "crash_sim"),
    ]
    for t in range(5, 1740, 10):
        if not (550 <= t <= 570 or 1060 <= t <= 1080):
            schedule.append((t, "burst" if t in {65, 745, 1245, 1645} else "publish"))
    for t in range(32, 1770, 60):
        if not (300 <= t < 360 or 800 <= t < 850 or 545 <= t < 575 or 1055 <= t < 1085):
            schedule.append((t, "query"))
    return sorted(schedule)


def metrics():
    import psutil

    values = {}
    for role in lab.JOBS:
        # launchd may expose a new PID before macOS permits task_info on it.
        for delay in (0, 0.12, 0.25):
            if delay:
                time.sleep(delay)
            pid = service.info(role)["pid"]
            if not pid:
                break
            try:
                proc = psutil.Process(pid)
                with proc.oneshot():
                    cpu = proc.cpu_times()
                    values[role] = {
                        "pid": pid,
                        "rss_mb": round(proc.memory_info().rss / 1048576, 2),
                        "cpu_s": round(cpu.user + cpu.system, 4),
                        "fds": proc.num_fds(),
                    }
                break
            except (psutil.NoSuchProcess, psutil.AccessDenied, PermissionError):
                continue
    return values


def read_frames(offset):
    with (ROOT / "frames.jsonl").open("rb") as f:
        f.seek(offset)
        return [json.loads(line) for line in f if line.endswith(b"\n")]


def summarize(samples):
    results = {}
    for role in lab.JOBS:
        seq = [s["procs"][role] for s in samples if role in s["procs"]]
        if not seq:
            continue
        results[role] = dict(
            missing_samples=len(samples) - len(seq),
            pids=list(dict.fromkeys(x["pid"] for x in seq)),
            rss_first=seq[0]["rss_mb"],
            rss_last=seq[-1]["rss_mb"],
            rss_peak=max(d["rss_mb"] for d in seq),
            fds_peak=max(d["fds"] for d in seq),
            fds_last=seq[-1]["fds"],
            cpu_seconds=round(
                sum(
                    max(0, b["cpu_s"] - a["cpu_s"]) if a["pid"] == b["pid"] else b["cpu_s"]
                    for a, b in zip(seq, seq[1:], strict=False)
                ),
                3,
            ),
        )
    return results


def report(samples, issued, frames, baseline, actions):
    result = audit(issued, frames)
    queues = [s["queues"] for s in samples if s.get("queues")]
    last = queues[-1]
    peaks = {
        name: max(q[name] for q in queues)
        for name in ("watch", "plugin", "watch_retries", "plugin_retries", "failures")
    }
    procs = summarize(samples)
    result.update(
        elapsed_s=samples[-1]["t"],
        samples=len(samples),
        wall_s=round(samples[-1]["at"] - samples[0]["at"], 2),
        max_sample_gap=round(
            max((b["at"] - a["at"] for a, b in zip(samples, samples[1:], strict=False)), default=0),
            2,
        ),
        receipt_delta=last["receipts"] - baseline,
        peaks=peaks,
        final=last,
        resources=procs,
        query_sent=sum(f["kind"] == "asked" for f in frames),
        query_acks=sum(f.get("label") == "query" and f["kind"] == "ack" for f in frames),
        rejected=sum(f["kind"] == "nack" and f["label"].startswith("run:") for f in frames),
        unexpected=sum(f.get("label") == "unexpected" for f in frames),
        reconnects=sum(f["kind"] == "connected" for f in frames),
        errors=sum(not s.get("queues") for s in samples),
    )
    checks = {
        "duration": result["elapsed_s"] >= DURATION and result["wall_s"] >= DURATION - 1,
        "coverage": result["max_sample_gap"] < 12
        and result["samples"] >= 350
        and not result["errors"],
        "timeline": [a["action"] for a in actions] == [a for t, a in timeline()],
        "delivery": result["exact"] and result["expected"] == result["receipt_delta"] == 202,
        "queries": result["query_sent"] == result["query_acks"] == 26,
        "retries": result["rejected"] == 1 and peaks["watch_retries"] and peaks["plugin_retries"],
        "outages": peaks["failures"] == 3 and peaks["plugin"] >= 2 and peaks["watch"] >= 1,
        "restarts": all(
            len(procs.get(k, {}).get("pids", [])) == n
            for k, n in (("sim", 2), ("watch", 2), ("core", 3))
        ),
        "clean": not result["unexpected"]
        and last["subscribers"] == 1
        and not any(last[k] for k in peaks)
        and len(samples[-1]["procs"]) == 3
        and last["age"] < 90,
    }
    result["failed_checks"] = [k for k, v in checks.items() if not v]
    return result


def restart(role):
    if not service.info(role)["pid"]:
        raise RuntimeError(f"Already stopped: {role}")
    service.ctl("kill", "SIGKILL", f"{service.DOMAIN}/{service.PREFIX}{role}")


def execute(output, suite):
    demo = json.loads((ROOT / "astrbot/data/plugins" / lab.PLUGIN / "demo.json").read_bytes())
    status = service.status()
    initial = status["queues"]
    if not isinstance(initial, dict) or initial["subscribers"] != 1 or initial["receipts"] > 3800:
        raise SystemExit("Subscriber missing or receipt retention budget too small")
    if (
        any(initial[k] for k in ("failures", "plugin", "watch"))
        or not status["mock"]["connected"]
        or status["mock"]["age"] > 15
        or lab.control(CONTROL, time.time())
        or len(metrics()) != 3
    ):
        raise SystemExit("Lab not ready or in use")
    baseline = initial["receipts"]
    start = time.monotonic()
    offset = (ROOT / "frames.jsonl").stat().st_size
    issued, samples, actions = [], [], []
    flags = {}
    sequence = 0
    schedule = timeline()
    next_sample = next_progress = next_lease = 0
    core_down = False
    with (output / "trace.jsonl").open("x") as log:

        def save(kind, **values):
            row = dict(kind=kind, at=time.time(), t=round(time.monotonic() - start, 3), **values)
            print(json.dumps(row), file=log, flush=True)
            return row

        def publish(numbers):
            lab.write_json(STATUS, lab.snapshot(demo, datetime.now(timezone.utc), suite, numbers))

        def renew():
            lab.write_json(CONTROL, dict(flags, until=time.time() + 20))

        print(f"start {suite} baseline={baseline} output={output}", flush=True)
        try:
            renew()
            publish([])
            while True:
                elapsed = time.monotonic() - start
                if elapsed >= next_lease:
                    renew()
                    next_lease = elapsed + 4
                while schedule and schedule[0][0] <= elapsed:
                    due, action = schedule.pop(0)
                    actions.append(save("action", action=action, due=due))
                    if action in ("publish", "burst"):
                        numbers = list(
                            range(sequence + 1, sequence + (9 if action == "burst" else 2))
                        )
                        sequence = numbers[-1]
                        publish(numbers)
                        issued.extend(save("issue", label=f"run:{n}") for n in numbers)
                    elif action in ("invalid", "recovered"):
                        if action == "invalid":
                            lab.write_json(STATUS, {"schemaVersion": -1})
                        else:
                            publish([])
                        issued.append(save("issue", label=action))
                    elif action in ("disconnect", "reconnect"):
                        flags["disconnect"] = action == "disconnect"
                    elif action in ("reject", "allow"):
                        flags["reject"] = action == "reject"
                    elif action == "query":
                        flags["query"] = due
                    elif action == "stop_core":
                        core_down = True
                        service.stop("core")
                    elif action == "start_core":
                        service.start("core")
                        core_down = False
                    elif action.startswith("crash_"):
                        restart(action.removeprefix("crash_"))
                    else:
                        raise RuntimeError("Unknown scenario")
                    renew()
                    if action not in ("query", "publish"):
                        print(f"{elapsed:.1f}s {action}", flush=True)
                if flags.get("query") and elapsed - flags["query"] > 6:
                    flags.pop("query")
                    renew()
                if elapsed >= next_sample or elapsed >= DURATION:
                    try:
                        queues = service.queues()
                    except (OSError, sqlite3.Error):
                        queues = None
                    samples.append(save("sample", queues=queues, procs=metrics()))
                    next_sample += 5
                    if elapsed >= next_progress:
                        snapshot = audit(issued, read_frames(offset))
                        print(
                            f"{elapsed:.1f}s ack={snapshot['acked']}/{len(issued)} queues={queues}",
                            flush=True,
                        )
                        next_progress += 60
                if elapsed >= DURATION:
                    break
                time.sleep(0.25)
        finally:
            CONTROL.unlink(missing_ok=True)
            if core_down:
                service.start("core")
            publish([])
            if not samples or samples[-1]["t"] < DURATION:
                lab.write_json(output / "frames.json", read_frames(offset))
                lab.write_json(
                    output / "summary.json",
                    {"failed_checks": ["interrupted"], "samples": len(samples)},
                )
    frames = read_frames(offset)
    lab.write_json(output / "frames.json", frames)
    summary = report(samples, issued, frames, baseline, actions)
    lab.write_json(output / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return int(bool(summary["failed_checks"]))


def interrupted(signum, frame):
    raise SystemExit(128 + signum)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", required=True, help="Inject local faults for 30 minutes"
    )
    parser.parse_args()
    if sys.platform != "darwin" or ROOT.is_symlink() or not (ROOT / "lab.json").is_file():
        raise SystemExit("Requires a local synthetic lab")
    signal.signal(signal.SIGTERM, interrupted)
    with (ROOT / "soak.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        suite = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:6]
        output = HERE.parents[1] / "dist" / f"soak-{suite}"
        output.mkdir(parents=True)
        return execute(output, suite)


if __name__ == "__main__":
    raise SystemExit(main())
