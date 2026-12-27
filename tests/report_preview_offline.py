"""Inspect the shareable report example. No running services are required."""

import base64
import json
import re
from pathlib import Path

page = (Path(__file__).resolve().parents[1] / "dist/maa-report.html").read_text()
assert "connect-src 'none'" in page and "class AutoMAACard" in page
for marker in (
    "http:",
    "https:",
    "<script src=",
    "fetch(",
    "XMLHttpRequest",
    "access_token",
    "query.session",
    "private-",
    "example.invalid",
    "__Host-",
    "localStorage",
    "/*BUNDLE*/",
    "/*DATA*/",
    "import {",
):
    assert marker not in page, marker
assert not re.search(r"(?i)[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", page)
frames = json.loads(
    page.split('<script type="application/json" id="data">')[1].split("</script>", 1)[0]
)
assert list(frames) == ["notice", "completed", "review", "gone"]
for name, scene in frames.items():
    text = scene["text"]
    result = scene["answers"][scene["selected"]]
    assert "【模拟】" in text and "MAA 报告" in text
    assert str(result["number"]) in text
    if name == "gone":
        assert "不可用" in text and result["problem"] == "report_gone"
        assert not scene["png"] and "MaaTools" not in text
        continue
    detail = result["detail"]
    assert bool(detail["accounts"])
    if scene["png"]:
        assert base64.b64decode(scene["png"], validate=True).startswith(b"\x89PNG")
    expected = {"notice": "MaaTools", "review": "作战待确认", "completed": "固源岩"}[name]
    assert expected in text and expected in str(detail)
    if name == "notice":
        assert result["needs_attention"] and result["outcome"] == "completed"
        assert "已完成，有提醒" in text
print("Four synthetic reports checked against installed HA and AstrBot packages.")
