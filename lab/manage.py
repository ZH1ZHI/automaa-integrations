"""Local preview start/stop. Operate on this project's lab process only."""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

LAB = Path(__file__).resolve().parent
CFG = LAB.parent / "config/preview"
PID_FILE = CFG / "preview.pid"
SERVER = LAB / "server.py"


def running(pid):
    if pid <= 1:
        return False
    result = subprocess.run(["ps", "-p", str(pid), "-o", "args="], text=True, capture_output=True)
    return result.returncode == 0 and str(SERVER) in result.stdout


def main():
    os.umask(0o077)
    if CFG.is_symlink() or CFG.parent.is_symlink():
        raise SystemExit("Refusing a redirected directory")
    pid = int(PID_FILE.read_text()) if PID_FILE.is_file() else 0
    if sys.argv[1:] == ["stop"]:
        if running(pid):
            os.kill(pid, signal.SIGTERM)
            for _ in range(60):
                if not running(pid):
                    break
                time.sleep(0.2)
            if running(pid):
                raise SystemExit("Waiting for HA to stop")
            PID_FILE.unlink(missing_ok=True)
            print("Stopped AutoMAA lab")
        else:
            print("No matching process")
        return
    if sys.argv[1:] != ["start"]:
        raise SystemExit("Expected start or stop")
    if running(pid):
        print("AutoMAA lab is already running")
        return
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 18123))
    subprocess.run([sys.executable, "-I", str(LAB / "prepare.py")], check=True)
    with (CFG / "preview.log").open("w") as log:
        proc = subprocess.Popen(
            [sys.executable, "-I", str(SERVER)],
            cwd=LAB.parent,
            start_new_session=True,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
    PID_FILE.write_text(str(proc.pid))
    for _ in range(100):
        if proc.poll() is not None:
            raise SystemExit("Startup failed. See config/preview/preview.log")
        try:
            with socket.create_connection(("127.0.0.1", 18123), timeout=0.3):
                print("http://127.0.0.1:18123/automaa-lab/overview")
                return
        except OSError:
            time.sleep(0.3)
    raise SystemExit("HA is taking longer than expected. See config/preview/preview.log")


if __name__ == "__main__":
    main()
