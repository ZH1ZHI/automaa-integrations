"""Smoke test the standalone wheel without accessing site-packages or HA."""

import json
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / "custom_components/automaa/manifest.json").read_text())["version"]
WHEEL = ROOT / "dist" / f"automaa_status-{VERSION}-py3-none-any.whl"
sys.path.insert(0, str(WHEEL))
import automaa_status  # noqa: E402
from automaa_status.remote import normalize_origin  # noqa: E402

assert normalize_origin("https://example.invalid:443/") == "https://example.invalid"
snapshot = automaa_status.read_snapshot(ROOT / "custom_components/automaa/demo.json")
reply = runpy.run_path(str(ROOT / "examples/astrbot_preview.py"))["reply"]
assert "130/135" in reply(snapshot, "MAA 理智", authorized=True)
assert str(WHEEL) in automaa_status.__file__
assert "homeassistant" not in sys.modules and "astrbot" not in sys.modules
print("Standalone Python wheel and chat preview OK")
