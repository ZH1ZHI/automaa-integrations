"""Export a standalone local preview from real HA entities and packaged query handlers."""

import asyncio
import base64
import json
import logging
import os
import shutil
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

LAB = Path(__file__).resolve().parent
ROOT = LAB.parent
DIST = ROOT / "dist"
sys.path.insert(0, str(LAB))
from prepare import setup_sources  # noqa: E402

QUERIES = (
    "MAA 状态",
    "MAA 方舟 状态",
    "MAA 官方 状态",
    "MAA 理智",
    "MAA 上次",
    "MAA 计划",
    "MAA CLI 上次",
    "MAA Core 状态",
    "MAA Windows 状态",
    "MAA AutoMAA 状态",
    "MAA 菜单",
    "MAA 卡片",
    "MAA 上号",
    "MAA 出门",
    "MAA 出门 1",
    "MAA 出门 2",
    "MAA 方案 1",
    "MAA 方案 2",
    "MAA 账号 1",
    "MAA 账号 2",
    "MAA 账号 1 1",
    "MAA 账号 1 2",
    "MAA 账号 2 1",
    "MAA 账号 主号",
    "MAA 账号 副号",
    "MAA 账号 备用",
)
SAFE_ATTRS = (
    "automaa_source",
    "account_number",
    "maximum",
    "observed_at",
    "readings",
    "accounts",
    "scheduled_at",
    "grace_minutes",
    "failure_threshold",
    "consecutive_failures",
    "last_valid_at",
    "active_plan",
    "active_account",
    "next_plan",
    "next_at",
    "quiet",
    "queued",
    "needs_attention",
    "recent",
    "observed",
    "reasons",
)


def offline(event, args):
    # Python's platform.processor() falls back to an empty string on systems
    # where this optional probe is unavailable. Do not execute it in the lab.
    if event == "subprocess.Popen" and args[1] == ["uname", "-p"]:
        raise PermissionError("CPU probe disabled")
    if event in (
        "socket.connect",
        "socket.getaddrinfo",
        "socket.bind",
        "socket.sendto",
        "os.system",
        "subprocess.Popen",
    ):
        raise AssertionError("External operation in preview")


def capture(hass):
    registry = er.async_get(hass)
    registered = dr.async_get(hass)
    devices = {}
    groups = {}
    entities = {}
    states = {}
    for entry in hass.config_entries.async_entries("automaa"):
        for item in er.async_entries_for_config_entry(registry, entry.entry_id):
            current = hass.states.get(item.entity_id)
            # Keep only the fields which the read-only card actually needs.
            key = f"{item.domain}.sample_{len(entities)}"
            device = groups.setdefault(item.device_id, f"sample-{len(groups)}")
            devices[device] = {"model_id": registered.async_get(item.device_id).model_id}
            entities[key] = {
                "device_id": device,
                "translation_key": item.translation_key,
                "platform": "automaa",
            }
            states[key] = {
                "state": current.state,
                "attributes": {
                    k: current.attributes[k] for k in SAFE_ATTRS if k in current.attributes
                },
            }
    return {"entities": entities, "states": states, "devices": devices}


async def preview(root):
    from custom_components.automaa_lab.scenes import SCENES, write_scene

    from astrbot_plugin_automaa.brief import collect, digest
    from astrbot_plugin_automaa.cards import TITLES, build_card, render
    from astrbot_plugin_automaa.queries import MENU_HINT, SHORTCUTS, Caller, Queries, card_caption
    from custom_components.automaa.automaa_status.ecosystem import SOURCES, read_observation

    hass = core.HomeAssistant(str(root))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    query = Queries(
        {
            "bot_id": "10000",
            "users": ["10001"],
            "source": "file",
            "account_aliases": ["1.1=主号", "1.2=副号", "2.1=备用"],
            "extra_sources": [kind for kind in SOURCES if kind != "mxu"],
        },
        root / "automaa/status.json",
    )
    compact = Queries({**query.config, "compact_progress": True}, query.file)
    caller = Caller("aiocqhttp", "10000", "10001", "private")
    commands = dict.fromkeys(
        (*QUERIES, *(f"MAA {n}" for n in SHORTCUTS), *(f"MAA {q}" for q in SHORTCUTS.values()))
    )
    frames = {}
    try:
        await loader.async_get_custom_components(hass)
        assert await bootstrap.async_load_base_functionality(hass)
        await hass.async_add_executor_job(write_scene, root, SCENES[0])
        assert await setup_sources(hass, include_mxu=False) == 44
        for name in [*SCENES, "数据过期"]:
            expired = name == "数据过期"
            sampled = await hass.async_add_executor_job(
                write_scene, root, SCENES[0] if expired else name
            )
            if expired:
                path = root / "automaa/sources/maa-core.json"
                obs = await hass.async_add_executor_job(read_observation, path, "maa-core")
                old = replace(obs, generated=obs.generated - timedelta(minutes=15))
                await hass.async_add_executor_job(path.write_bytes, old.encode())
            for entry in hass.config_entries.async_entries("automaa"):
                await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            frames[name] = capture(hass)
            # Evaluate every shortcut, full command and card at the sample time.
            # Rendering a slower layout must not age only some replies by a second.
            with patch("astrbot_plugin_automaa.queries.datetime") as clock:
                clock.now.return_value = sampled
                frames[name]["answers"] = {
                    command: await query.answer(caller, command) for command in commands
                }
                frames[name]["answers"]["MAA 菜单"] += "\n\n" + MENU_HINT
                frames[name]["answers"]["MAA 卡片"] = card_caption(True)
                view = replace(await collect(query, now=sampled), demo=True)
                frames[name]["answers"]["MAA 日报"] = digest(view)
                frames[name]["images"] = {}
                for kind in TITLES:
                    command = "MAA " + kind
                    model = build_card(view, kind, query.aliases())
                    png = await hass.async_add_executor_job(render, model)
                    if png:
                        frames[name]["images"][command] = base64.b64encode(png).decode("ascii")
                        frames[name]["answers"][command] = (
                            f"【模拟】\n{model.title} · {model.stamp}"
                        )
                    else:
                        frames[name]["answers"][command] = "文字版\n" + model.text()
                # Capture both layouts with the shipped plugin. Keep one copy of other replies.
                frames[name]["compact"] = {
                    command: await compact.answer(caller, command)
                    for command, reply in frames[name]["answers"].items()
                    if "🟩" in reply or "🟥" in reply
                }
    finally:
        await compact.close()
        await query.close()
        await hass.async_stop(force=True)
    return frames


def card_bundle(root):
    """Bundle the unmodified production card and the local stand-in for HA icons."""
    script = root / "custom_components/automaa/www"
    model = (
        (script / "model.js").read_text(encoding="utf-8").replace("export function ", "function ")
    )
    card = (
        (script / "automaa-card.js")
        .read_text(encoding="utf-8")
        .replace('import { discover, headline } from "./model.js";', "")
    )
    return model + "\n" + card + "\n" + (LAB / "card_icons.js").read_text(encoding="utf-8")


def build(root):
    with ZipFile(DIST / "astrbot_plugin_automaa.zip") as bundle:
        bundle.extractall(root)
    if "--archive" in sys.argv:
        with ZipFile(DIST / "automaa-homeassistant.zip") as bundle:
            bundle.extractall(root)
    else:
        shutil.copytree(
            ROOT / "custom_components/automaa",
            root / "custom_components/automaa",
            ignore=shutil.ignore_patterns("*.egg-info", "__pycache__"),
        )
    shutil.copytree(LAB / "automaa_lab", root / "custom_components/automaa_lab")
    (root / "automaa").mkdir()
    sys.path.insert(0, str(root))
    sys.addaudithook(offline)
    data = asyncio.run(preview(root))
    bundle = card_bundle(root)
    frames = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    html = (LAB / "export.html").read_text(encoding="utf-8")
    copy = (LAB / "command_copy.js").read_text(encoding="utf-8")
    html = html.replace("/*COPY*/", copy.replace("export function ", "function "))
    html = html.replace("/*BUNDLE*/", bundle).replace("/*SCENES*/", frames)
    keyboard = json.loads((ROOT / "examples/qq-keyboard.json").read_text(encoding="utf-8"))
    rows = keyboard["keyboard"]["content"]["rows"]
    html = html.replace(
        "/*KEYBOARD*/", json.dumps(rows, ensure_ascii=False).replace("<", r"\u003c")
    )
    png = (root / "astrbot_plugin_automaa/menu.png").read_bytes()
    html = html.replace("/*CARD*/", base64.b64encode(png).decode("ascii"))
    output = DIST / "maa-ecosystem-demo.html"
    output.write_text(html, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Please enable assertions")
    os.umask(0o077)
    with TemporaryDirectory(prefix="automaa-preview-") as tmp:
        os.environ.clear()
        os.environ.update(HOME=tmp, TMPDIR=tmp, LANG="en_US.UTF-8", PATH=os.defpath)
        logging.getLogger("custom_components.automaa.coordinator").setLevel(logging.CRITICAL)
        build(Path(tmp))
