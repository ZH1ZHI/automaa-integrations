"""Serve a disposable HA instance without permitting external network connections."""

import ipaddress
import os
import socket
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / "config" / "preview"


def local_only(event, args):
    if event not in ("socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto"):
        return
    if event == "socket.getaddrinfo":
        host = args[0]
        if host in (None, "localhost", b"localhost"):
            return
    else:
        if args[0].family not in (socket.AF_INET, socket.AF_INET6):
            return
        host = args[-1][0]
    if isinstance(host, bytes):
        host = host.decode("ascii")
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise OSError("The AutoMAA lab permits loopback connections only")


if __name__ == "__main__":
    if DIR.is_symlink() or DIR.parent.is_symlink() or not (DIR / ".automaa-preview").exists():
        raise SystemExit("Run prepare.py first")
    os.umask(0o077)
    sys.addaudithook(local_only)
    from homeassistant import bootstrap
    from homeassistant.__main__ import main

    # A process-local allowlist avoids loading unrelated voice, discovery and cloud
    # integrations. HA still resolves the frontend and all transitive dependencies.
    bootstrap.DEFAULT_INTEGRATIONS.intersection_update(
        {
            "frontend",
            "logger",
            "network",
            "sensor",
            "binary_sensor",
            "input_select",
            "system_health",
            "zone",
            "person",
            "brands",
            "input_boolean",
        }
    )
    sys.argv = ["hass", "--config", str(DIR), "--skip-pip", "--log-no-color"]
    sys.exit(main())
