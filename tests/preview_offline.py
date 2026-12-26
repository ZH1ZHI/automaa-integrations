"""Check the generated HTML against the actual states and replies captured offline."""

import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
text = (root / "dist/maa-ecosystem-demo.html").read_text(encoding="utf-8")
assert "connect-src 'none'" in text
assert "<script src=" not in text and "http://" not in text and "https://" not in text
assert "private-" not in text and "query.session" not in text
assert "class AutoMAACard" in text and "function discover(" in text
assert "import {" not in text and "/*BUNDLE" not in text
raw = text.split('<script id="scenes" type="application/json">', 1)[1].split("</script>", 1)[0]
scenes = json.loads(raw)
assert len(scenes) == 6
for name, scene in scenes.items():
    assert len(scene["entities"]) == 55
    assert len(scene["states"]) == 55
    assert all(key in scene["states"] for key in scene["entities"])
    assert "130/135" in scene["answers"]["MAA 理智"]
    assert "终末地" in scene["answers"]["MAA 状态"]
    assert "运行中" not in scene["answers"]["MAA Windows 状态"]
    assert "方案" not in scene["answers"]["MAA 终末地 状态"]

    def state(kind, key, scene=scene):
        return next(
            scene["states"][key_id]["state"]
            for key_id, e in scene["entities"].items()
            if e["translation_key"] == key
            and scene["states"][key_id]["attributes"].get("automaa_source") == kind
        )

    query = scene["answers"]["MAA 终末地 状态"]
    if name == "运行中":
        assert state("mxu", "integration_state") == "running" and "第 2/3 项" in query
    if name == "作战失败":
        assert "失败 1" in query and "失败" in scene["answers"]["MAA CLI 上次"]
    if name == "数据过期":
        assert any(d["model_id"] == "mxu" for d in scene["devices"].values())
        assert "过期" in query and "第 2/3 项" not in query
        assert "40%" in scene["answers"]["MAA 状态"]
        assert sum(s["state"] == "unavailable" for s in scene["states"].values()) == 11
print("Offline preview verified with 55 HA entities and 6 matching synthetic scenes")
