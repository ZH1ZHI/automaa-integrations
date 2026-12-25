"""Install or control only this user's local synthetic AstrBot integration lab."""

import argparse
import hashlib
import ipaddress
import json
import os
import plistlib
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import venv
from contextlib import closing
from datetime import datetime, timedelta, timezone
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lab_common as lab  # noqa: E402

ROOT = Path.home() / "Library/Application Support/AutoMAA-Local-Lab"
AGENTS = Path.home() / "Library/LaunchAgents"
DOMAIN = f"gui/{os.getuid()}"
PY = Path("venv/bin/python")
PREFIX = "io.github.zh1zhi.automaa-lab."


def agent(root, role):
    if role not in lab.JOBS:
        raise ValueError("Unknown worker")
    args = [str(root / PY), "-I", "-u", "-X", f"pycache_prefix={root / 'cache'}"]
    if role == "watch":
        args.extend(["-S", "-B"])
    return {
        "Label": PREFIX + role,
        "WorkingDirectory": str(root),
        "ProgramArguments": [*args, str(root / "worker.py"), role],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(root / f"{role}.log"),
        "StandardErrorPath": str(root / f"{role}.log"),
    }


def plist(role):
    job = agent(ROOT, role)
    path = AGENTS / (job["Label"] + ".plist")
    if path.is_symlink() or (path.exists() and path.read_bytes() != plistlib.dumps(job)):
        raise SystemExit(f"Refusing unrelated LaunchAgent {path}")
    return path


def ctl(*args, check=True):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, check=check)


def info(role):
    path = plist(role)
    result = ctl("print", f"{DOMAIN}/{PREFIX}{role}", check=False)
    if result.returncode:
        return {"state": "unloaded", "pid": None}
    if not path.exists() or f"path = {path}\n" not in result.stdout:
        raise SystemExit(f"Refusing unmanaged job {role}")
    pid = re.search(r"(?m)^\s*pid = (\d+)$", result.stdout)
    return {"state": "running" if pid else "waiting", "pid": int(pid[1]) if pid else None}


def start(role):
    path = plist(role)
    if info(role)["state"] == "unloaded":
        if not path.exists():
            with path.open("xb") as output:
                plistlib.dump(agent(ROOT, role), output)
        ctl("bootstrap", DOMAIN, str(path))


def stop(role, *, disable=False):
    path = plist(role)
    if info(role)["state"] != "unloaded":
        ctl("bootout", f"{DOMAIN}/{PREFIX}{role}")
    if disable:
        path.unlink(missing_ok=True)


def issue_certificate(directory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "AutoMAA local lab")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=2))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(lab.HOST))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    (directory / "watch.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    (directory / "watch.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def installed():
    files = (
        "lab.json",
        PY,
        "worker.py",
        "lab_common.py",
        "automaa-watch.pyz",
        "ws.token",
        lab.DATA / "watch.secret",
        lab.DATA / "watch.key",
        lab.DATA / "watch.crt",
        Path("astrbot/data/plugins") / lab.PLUGIN / "main.py",
    )
    return not ROOT.is_symlink() and all((ROOT / name).is_file() for name in files)


def install():
    """Build a private, relocatable copy without shell scripts, user profiles or pip."""
    if ROOT.exists() or ROOT.is_symlink() or any(plist(r).exists() for r in lab.JOBS):
        raise SystemExit("Existing lab found. Use status or start. No files replaced.")
    dist = HERE.parents[1] / "dist"
    sdk = distribution("astrbot")
    libraries = Path(sdk.locate_file("")).resolve()
    if (
        sdk.version != "4.29.4"
        or sys.prefix == sys.base_prefix
        or libraries.name != "site-packages"
    ):
        raise SystemExit("Use an isolated AstrBot 4.29.4 virtual environment")
    with socket.socket() as ws, socket.socket() as https:
        for sock in (ws, https):
            sock.bind((lab.HOST, 0))
        settings = {"ws": ws.getsockname()[1], "https": https.getsockname()[1]}
    bundle = dist / f"{lab.PLUGIN}.zip"
    watch = dist / "automaa-watch.pyz"
    with ZipFile(bundle) as archive:
        for path in map(Path, archive.namelist()):
            if path.parts[0] != lab.PLUGIN or ".." in path.parts:
                raise SystemExit("Unexpected plugin archive entry")
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (watch, bundle)}
        ROOT.mkdir(mode=0o700)
        archive.extractall(ROOT / "astrbot/data/plugins")
    for folder in (lab.DATA, "astrbot/data/config", "home", "tmp", "watch"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)
    for file in ("lab_common.py", "worker.py"):
        shutil.copyfile(HERE / file, ROOT / file)
    shutil.copyfile(watch, ROOT / watch.name)
    venv.EnvBuilder(symlinks=True, with_pip=False).create(ROOT / "venv")
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    shutil.copytree(
        libraries,
        ROOT / "venv/lib" / version / "site-packages",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pth", "sitecustomize.py", "usercustomize.py"
        ),
    )
    lab.write_json(ROOT / "lab.json", dict(settings, hashes=hashes, sdk=sdk.version))
    (ROOT / "ws.token").write_text(secrets.token_hex(32))
    directory = ROOT / lab.DATA
    (directory / "watch.secret").write_text(secrets.token_urlsafe(36))
    issue_certificate(directory)
    source = ROOT / "astrbot/data/plugins" / lab.PLUGIN / "demo.json"
    lab.write_json(
        directory / "status.json",
        lab.snapshot(json.loads(source.read_bytes()), datetime.now(timezone.utc), "idle", []),
    )
    lab.write_json(
        ROOT / "astrbot/data/config" / f"{lab.PLUGIN}_config.json",
        {
            "bot_id": str(lab.BOT),
            "users": [str(lab.FRIEND)],
            "groups": [],
            "source": "file",
            "notify_mode": "https",
            "notify_host": lab.HOST,
            "notify_port": settings["https"],
        },
    )
    print("Private mock lab prepared", ROOT, settings)


def queues():
    db = ROOT / lab.DATA / "notifications.sqlite3"
    state = json.loads((ROOT / "watch/state.json").read_bytes())
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        subscribers, receipts, pending, retries = conn.execute("""
            SELECT (SELECT COUNT(*) FROM subscribers), (SELECT COUNT(*) FROM receipts),
            COUNT(*), COALESCE(MAX(attempts),0) FROM pending
        """).fetchone()
    return {
        "receipts": receipts,
        "subscribers": subscribers,
        "plugin": pending,
        "plugin_retries": retries,
        "watch": len(state["pending"]),
        "watch_retries": state["attempts"],
        "failures": state["state"]["failures"],
        "age": round(time.time() - (state["state"]["last_generated"] or 0), 2),
    }


def status():
    result = {role: info(role) for role in lab.JOBS}
    try:
        result["queues"] = queues()
        sim = json.loads((ROOT / "heartbeat.json").read_bytes())
        result["mock"] = dict(sim, age=round(time.time() - sim["at"], 1))
    except (OSError, ValueError, sqlite3.Error):
        result["queues"] = "not ready"
    return result


def problems(health):
    """Distinguish a loaded process from a connected, up-to-date test lab."""
    issues = [f"{r} missing" for r in lab.JOBS if not health[r]["pid"]]
    queues = health["queues"]
    if not isinstance(queues, dict):
        return [*issues, "waiting for queue or heartbeat"]
    mock = health["mock"]
    if not mock["connected"] or not 0 <= mock["age"] < 30:
        issues.append("simulated OneBot offline or heartbeat expired")
    if queues["subscribers"] != 1:
        issues.append("synthetic friend subscription missing")
    if queues["failures"] or not 0 <= queues["age"] < 90:
        issues.append("mock status invalid or old")
    if queues["watch"] or queues["plugin"]:
        issues.append("delivery in progress")
    return issues


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["install", "start", "stop", "status", "check"])
    args = parser.parse_args()
    if sys.platform != "darwin" or ROOT.is_symlink():
        raise SystemExit("Only supported on macOS in a private directory")
    if args.command == "install":
        install()
        return
    if args.command == "start":
        if not installed():
            raise SystemExit("Install the private lab first or restore missing files")
        AGENTS.mkdir(exist_ok=True)
        for role in lab.JOBS:
            start(role)
    if args.command == "stop":
        for role in reversed(lab.JOBS):
            stop(role, disable=True)
    health = status()
    health["issues"] = problems(health)
    print(json.dumps(health, indent=2))
    if args.command == "check" and health["issues"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
