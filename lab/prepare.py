"""Seed the isolated preview using HA's config flow and the component under test."""

import asyncio
import os
import shutil
import sys
from pathlib import Path

import yaml
from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.auth import auth_manager_from_config
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.components.onboarding import (
    STEPS,
    STORAGE_KEY,
    STORAGE_VERSION,
    OnboardingStorage,
)
from homeassistant.helpers import entity_registry as er

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "lab"
CONFIG = ROOT / "config" / "preview"
PORT = 18123
MARKER = CONFIG / ".automaa-preview"


async def prepare():
    if CONFIG.is_symlink() or CONFIG.parent.is_symlink():
        raise SystemExit("Refusing a redirected directory")
    if CONFIG.exists() and not MARKER.is_file():
        raise SystemExit("Refusing to write an unrelated config")
    CONFIG.mkdir(exist_ok=True, parents=True, mode=0o700)
    MARKER.touch()
    for d in ("automaa", "www", "custom_components"):
        (CONFIG / d).mkdir(exist_ok=True)
    for directory in (ROOT / "custom_components" / "automaa", LAB / "automaa_lab"):
        shutil.copytree(
            directory,
            CONFIG / "custom_components" / directory.name,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("*.egg-info", "__pycache__"),
        )
    sys.path.insert(0, str(CONFIG))
    from custom_components.automaa_lab.scenes import SCENES, write_scene

    write_scene(CONFIG, SCENES[0])
    hass = core.HomeAssistant(str(CONFIG))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    if not await bootstrap.async_load_base_functionality(hass):
        raise RuntimeError("Unable to load HA registries")
    hass.auth = await auth_manager_from_config(hass, [], [])
    users = await hass.auth.async_get_users()
    if not any(u.is_owner for u in users):
        await hass.auth.async_create_user(
            "Preview owner", group_ids=[GROUP_ID_ADMIN], local_only=True
        )
    viewer = next((u for u in users if u.name == "本地演示" and not u.is_admin), None)
    if viewer is None:
        viewer = await hass.auth.async_create_user(
            "本地演示", group_ids=[GROUP_ID_USER], local_only=True
        )
    if viewer.is_admin or not viewer.local_only:
        raise RuntimeError("Expected a local non-admin viewer")
    await OnboardingStorage(hass, STORAGE_VERSION, STORAGE_KEY, private=True).async_save(
        {"done": list(STEPS)}
    )
    conf = {
        "homeassistant": dict(
            name="AutoMAA Lab",
            latitude=0.0,
            longitude=0.0,
            elevation=0,
            unit_system="metric",
            time_zone="Asia/Shanghai",
            country="CN",
            language="zh-Hans",
            auth_providers=[
                dict(
                    type="trusted_networks",
                    trusted_networks=["127.0.0.1/32"],
                    trusted_users={"127.0.0.1/32": [viewer.id]},
                    allow_bypass_login=True,
                )
            ],
        ),
        "http": dict(server_host="127.0.0.1", server_port=PORT),
        "frontend": {},
        "logger": dict(default="warning"),
        "input_select": {
            "automaa_scene": dict(
                name="模拟场景", initial=SCENES[0], options=SCENES, icon="mdi:flask-outline"
            )
        },
        "automaa_lab": {},
        "lovelace": dict(
            resource_mode="yaml",
            resources=[dict(url="/local/automaa-preview.js?v=2", type="module")],
            dashboards={
                "automaa-lab": dict(
                    mode="yaml",
                    title="AutoMAA",
                    icon="mdi:robot-outline",
                    show_in_sidebar=True,
                    filename="dashboard.yaml",
                    require_admin=False,
                )
            },
        ),
    }
    (CONFIG / "configuration.yaml").write_text(
        yaml.safe_dump(conf, allow_unicode=True, sort_keys=False)
    )
    manager = hass.config_entries
    if not manager.async_entries("automaa"):
        step = await manager.flow.async_init("automaa", context={"source": "user"})
        await manager.flow.async_configure(step["flow_id"], {"next_step_id": "file"})
    else:
        await manager.async_setup(manager.async_entries("automaa")[0].entry_id)
    await hass.async_block_till_done()
    entry = manager.async_entries("automaa")[0]
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(entities) == 28
    card = {
        "type": "custom:automaa-preview",
        "source": "file",
        "selector": "input_select.automaa_scene",
    }
    dashboard = {
        "title": "AutoMAA",
        "views": [
            dict(path="overview", title="运行总览", type="panel", cards=[card]),
            dict(
                path="card", title="只读卡片", type="panel", cards=[{"type": "custom:automaa-card"}]
            ),
        ],
    }
    (CONFIG / "dashboard.yaml").write_text(
        yaml.safe_dump(dashboard, allow_unicode=True, sort_keys=False)
    )
    shutil.copy2(LAB / "automaa-preview.js", CONFIG / "www" / "automaa-preview.js")
    print(f"Registered {len(entities)} entities in {CONFIG}")
    await hass.async_stop(force=True)


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(prepare())
