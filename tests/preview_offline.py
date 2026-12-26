"""Check the generated HTML against the actual states and replies captured offline."""

import base64
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
text = (root / "dist/maa-ecosystem-demo.html").read_text(encoding="utf-8")
assert "connect-src 'none'" in text
assert 'href="astrbot-reminders-demo.html"' in text
assert (root / "dist/astrbot-reminders-demo.html").is_file()
assert "MAA 提醒设置" in text
assert 'id="copy-command"' in text and "/*COPY*/" not in text
assert "navigator.clipboard.writeText" in text and "clipboard.read" not in text
assert "<script src=" not in text and "http://" not in text and "https://" not in text
assert "private-" not in text and "query.session" not in text
assert "class AutoMAACard" in text and "function discover(" in text
assert "import {" not in text and "/*BUNDLE" not in text
raw = text.split('<script id="scenes" type="application/json">', 1)[1].split("</script>", 1)[0]
scenes = json.loads(raw)
assert len(scenes) == 6
assert 'id="keyboard"' in text and "/*KEYBOARD*/" not in text
png = text.split('card.src="data:image/png;base64,', 1)[1].split('"', 1)[0]
assert (
    base64.b64decode(png, validate=True) == (root / "astrbot_plugin_automaa/menu.png").read_bytes()
)
for name, scene in scenes.items():
    assert set(scene["images"]) <= {"MAA 日报图", "MAA 理智图", "MAA 状态图", "MAA 出门图"}
    for key in ["MAA 日报图", "MAA 理智图", "MAA 状态图", "MAA 出门图"]:
        assert "模拟" in scene["answers"][key]
        if key in scene["images"]:
            picture = base64.b64decode(scene["images"][key], validate=True)
            assert picture.startswith(b"\x89PNG") and len(picture) <= 512_000
            assert int.from_bytes(picture[16:20], "big") == 864
        else:
            assert "文字版" in scene["answers"][key]
    assert "日报" in scene["answers"]["MAA 日报"]
    assert len(scene["entities"]) == 44
    assert len(scene["states"]) == 44
    assert all(key in scene["states"] for key in scene["entities"])
    assert "130/135" in scene["answers"]["MAA 理智"]
    assert "终末地" not in scene["answers"]["MAA 状态"]
    assert set(scene["compact"]) == {
        command for command, answer in scene["answers"].items() if "🟩" in answer or "🟥" in answer
    }
    for command, compact in scene["compact"].items():
        original = scene["answers"][command]
        bar = next(row for row in original.splitlines() if row and set(row) <= {"🟩", "🟥"})
        assert len(bar) == 10
        assert compact == original.replace(bar, bar[1::2])
    assert "MaaCore" in scene["answers"]["MAA 官方 状态"]
    assert "方案" not in scene["answers"]["MAA 官方 状态"]
    assert not any(v["model_id"] == "mxu" for v in scene["devices"].values())
    for i, cmd in enumerate(
        (
            "状态",
            "理智",
            "上次",
            "计划",
            "官方 状态",
            "AutoMAA 状态",
            "回满",
            "异常",
            "今日",
            "历史",
            "进度",
            "来源",
            "账号",
            "方案",
            "官方 上次",
            "提醒",
        ),
        1,
    ):
        assert scene["answers"][f"MAA {i}"] == scene["answers"]["MAA " + cmd]
    # Source age belongs to the sample, even when an export straddles a second.
    live = 3 if name == "数据过期" else 4
    assert scene["answers"]["MAA 来源"].count("刚刚生成") == live
    assert "MAA 16" in scene["answers"]["MAA 菜单"]
    assert "无法检测手机登录" in scene["answers"]["MAA 上号"]
    assert "实测 120/135" in scene["answers"]["MAA 出门 1"]
    assert "近期读数 1/2" in scene["answers"]["MAA 出门 1"]
    assert "130/135" not in scene["answers"]["MAA 出门"]
    assert "实测 63/130" in scene["answers"]["MAA 出门 2"]
    assert "备用" in scene["answers"]["MAA 出门"]
    assert "早于定时" in scene["answers"]["MAA 7"]
    assert "方案 2" in scene["answers"]["MAA 方案 2"]
    assert "120/135" in scene["answers"]["MAA 账号 1"]
    assert "实测 100" in scene["answers"]["MAA 账号 1 2"]
    for alias, slot in (("主号", "1 1"), ("副号", "1 2"), ("备用", "2 1")):
        assert scene["answers"]["MAA 账号 " + alias] == scene["answers"]["MAA 账号 " + slot]
        assert alias in scene["answers"]["MAA 账号 " + alias]
    assert "尚未开启" in scene["answers"]["MAA 16"]
    caption = scene["answers"]["MAA 卡片"]
    assert "MAA 1" in caption and "120 秒" in caption and len(caption.splitlines()) == 3
    for cmd, answer in scene["answers"].items():
        for line in answer.splitlines():
            assert sum(1 if c.isascii() else 2 for c in line) <= 24, (cmd, line)
    if name == "已完成":
        assert "🟢 完成 3 项" in scene["answers"]["MAA 1"]
    if name == "运行中":
        for command in ("MAA 1", "MAA 6", "MAA 11"):
            assert "副号" in scene["answers"][command]
            assert "🟩" * 4 + "🟥" * 6 in scene["answers"][command].splitlines()
            assert "🟩" * 2 + "🟥" * 3 in scene["compact"][command].splitlines()
    if name == "作战失败":
        assert "🔴 失败 1 项" in scene["answers"]["MAA 1"]
    assert "运行中" not in scene["answers"]["MAA Windows 状态"]

    def state(kind, key, scene=scene):
        return next(
            scene["states"][key_id]["state"]
            for key_id, e in scene["entities"].items()
            if e["translation_key"] == key
            and scene["states"][key_id]["attributes"].get("automaa_source") == kind
        )

    query = scene["answers"]["MAA Core 状态"]
    if name == "运行中":
        assert state("maa-core", "integration_state") == "running" and "运行中" in query
    if name == "作战失败":
        assert "失败 1" in query and "失败" in scene["answers"]["MAA CLI 上次"]
    if name == "数据过期":
        assert "过期" in query and "运行中" not in query
        assert "过期" in scene["answers"]["MAA 来源"]
        assert "过期" in scene["answers"]["MAA 异常"]
        assert "40%" in scene["answers"]["MAA 状态"]
        core_entities = {
            eid
            for eid, info in scene["entities"].items()
            if scene["devices"][info["device_id"]]["model_id"] == "maa-core"
        }
        unavailable = {eid for eid, st in scene["states"].items() if st["state"] == "unavailable"}
        assert len(core_entities) == 6 and unavailable == core_entities
print("Offline preview verified with 44 HA entities and 6 matching synthetic scenes")
