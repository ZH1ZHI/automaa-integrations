"""Smoke test the standalone wheel without accessing site-packages or HA."""

import runpy
import sys
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
WHEEL = ROOT / "dist" / f"automaa_status-{VERSION}-py3-none-any.whl"
sys.path.insert(0, str(WHEEL))
import automaa_status  # noqa: E402
from automaa_status.ecosystem import Observation, TaskObserver, from_mxu  # noqa: E402
from automaa_status.insights import login_hint, measured_sanity  # noqa: E402
from automaa_status.mxu import read_mxu  # noqa: E402
from automaa_status.remote import normalize_origin  # noqa: E402

assert normalize_origin("https://example.invalid:443/") == "https://example.invalid"
snapshot = automaa_status.read_snapshot(ROOT / "custom_components/automaa/demo.json")
reply = runpy.run_path(str(ROOT / "examples/astrbot_preview.py"))["reply"]
assert snapshot.active and len(snapshot.history) == 2
assert "130/135" in reply(snapshot, "MAA 理智", authorized=True)
plan = snapshot.plans[snapshot.active_plan]
assert [r.number for r in plan.readings] == [1, 2] and plan.reading.number == 2
hint = login_hint(snapshot, snapshot.generated)
assert (hint.state, hint.active_plan, hint.active_account) == ("running", 1, 2)
reading = measured_sanity(snapshot, snapshot.active_plan, snapshot.generated)
assert (reading.state, reading.recent, reading.accounts) == ("partial", 1, 2)
assert reading.peak == plan.readings[0]
assert callable(read_mxu)
obs = from_mxu({"instances": {}}, snapshot.generated)
assert Observation.decode(obs.encode(), "mxu").state == "no_instance"
observer = TaskObserver("maa-cli")
assert observer.log("Fight Start", snapshot.generated).state == "running"
for line in ("Fight Completed", "StrongholdProtocol Start", "StrongholdProtocol Error"):
    assert observer.log(line, snapshot.generated) is not None
assert observer.log("AllTasksCompleted", snapshot.generated).outcome == "failed"
assert str(WHEEL) in automaa_status.__file__
assert not {"homeassistant", "astrbot", "aiohttp"}.intersection(sys.modules)
print("Standalone Python wheel and chat preview OK")
