"""Exercise the shipped view through AstrBot's actual in-process plugin router."""

import asyncio
import importlib
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from onebot_lab import ATTEMPTS, PACKAGE, offline  # noqa: E402


async def test_view(root: Path):
    import httpx
    import jwt
    from astrbot.api import AstrBotConfig
    from astrbot.core.star import Context
    from astrbot.dashboard.api.plugins import legacy_router, router
    from astrbot.dashboard.responses import ApiError
    from astrbot.dashboard.services.plugin_page_service import PluginPageService
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    directory = root / "data/plugins"
    with ZipFile(ROOT / "dist" / f"{PACKAGE}.zip") as z:
        z.extractall(directory)
    module = importlib.import_module(f"data.plugins.{PACKAGE}.main")
    schema = json.loads((directory / PACKAGE / "_conf_schema.json").read_bytes())
    cfg = AstrBotConfig(str(root / "test.json"), schema=schema)
    cfg.update(bot_id="10000", users=["10001"], account_aliases=["1.2=测试别名"])
    bot = SimpleNamespace(
        get_login_info=AsyncMock(return_value={"user_id": 10000}),
        get_status=AsyncMock(return_value={"online": True}),
        send_private_msg=AsyncMock(),
    )
    mock = SimpleNamespace(meta=lambda: SimpleNamespace(name="aiocqhttp"), get_client=lambda: bot)
    plugin = SimpleNamespace(name=PACKAGE, root_dir_name=PACKAGE, reserved=False, activated=True)
    config = {"dashboard": {"username": "local-test", "jwt_secret": secrets.token_hex(32)}}
    ctx = SimpleNamespace(
        registered_web_apis=[],
        get_all_stars=lambda: [plugin],
        get_config=lambda: config,
        platform_manager=SimpleNamespace(get_insts=lambda: [mock]),
    )
    ctx.register_web_api = Context.register_web_api.__get__(ctx)
    pages = PluginPageService(
        SimpleNamespace(plugin_store_path=directory, context=ctx), config=config
    )
    assert [p.name for p in await pages.discover_plugin_pages(plugin)] == ["diagnostics"]
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.include_router(legacy_router)
    app.state.core_lifecycle = SimpleNamespace(star_context=ctx)
    app.state.jwt_secret = config["dashboard"]["jwt_secret"]

    @app.exception_handler(ApiError)
    async def on_error(req, exc):
        return JSONResponse({"status": "error"}, status_code=exc.status_code)

    def headers(user):
        token = jwt.encode({"username": user}, app.state.jwt_secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    instance = module.AutoMAA(ctx, cfg)
    await instance.initialize()
    # Attach a disposable queue only after startup. No listener or drain task runs.
    cfg["notify_mode"] = "proxy"
    notifications = importlib.import_module(f"data.plugins.{PACKAGE}.notifications")
    queue = notifications.NotificationQueue(root, cfg, "synthetic-value")
    queue.pressure = Mock(wraps=queue.pressure)
    instance.receiver = SimpleNamespace(
        closing=False, worker=SimpleNamespace(done=lambda: False), queue=queue, stop=AsyncMock()
    )
    route = f"/api/v1/plugins/extensions/{PACKAGE}/diagnostics"
    owner = headers("local-test")
    try:
        view = await pages.serve_page_content(
            plugin_name=PACKAGE,
            view_name="diagnostics",
            asset_path="",
            asset_token="",
            username="local-test",
            locale="zh-CN",
            theme="dark",
        )
        assert "/api/plugin/page/bridge-sdk.js?asset_token=" in view.content
        assert "apiGet(" in view.content and "连接自检" in view.content
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test.invalid"
        ) as client:
            assert (await client.get(route)).status_code == 401
            for who in ("other", "api_key:example"):
                response = await client.get(route, headers=headers(who))
                assert response.status_code == 403
            bot.get_login_info.assert_not_awaited()
            # Opening a view or POSTing to its read-only route cannot send a test message.
            assert (await client.post(route, headers=owner)).json()["status"] == "error"
            bot.get_login_info.assert_not_awaited()
            queue.pressure.assert_not_called()
            replies = await asyncio.gather(*(client.get(route, headers=owner) for _ in range(4)))
            for reply in replies:
                assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
                data = reply.json()["data"]
                assert data["mode"] == "内置演示"
                checks = {c["key"]: c["level"] for c in data["checks"]}
                assert checks["connection"] == "ok" and checks["aliases"] == "ok"
                assert checks["watch_receipts"] == checks["watch_pending"] == "ok"
                assert checks["watch_sender"] == "info"
                assert all(s not in reply.text for s in ("10000", "测试别名", "synthetic-value"))
            queue.pressure.assert_called_once()
            cfg["notify_mode"] = "off"
            bot.get_login_info.assert_awaited_once_with(self_id=10000)
            bot.get_status.assert_awaited_once_with(self_id=10000)
            replacement = module.AutoMAA(ctx, cfg)
            await replacement.initialize()
            await instance.terminate()
            assert len(ctx.registered_web_apis) == 1
            bot.get_status.return_value = {"online": False}
            reply = await client.get(f"/api/plug/{PACKAGE}/diagnostics", headers=owner)
            rows = reply.json()["data"]["checks"]
            assert next(r for r in rows if r["key"] == "connection")["level"] == "error"
            assert not any(r["key"].startswith("watch_") for r in rows)
            await replacement.terminate()
            assert not ctx.registered_web_apis
            assert (await client.get(route, headers=owner)).json()["status"] == "error"
            bot.send_private_msg.assert_not_awaited()
    finally:
        await instance.terminate()
        queue.close()
    assert not ATTEMPTS, ATTEMPTS
    print("Dashboard ZIP verified: plugin view, dashboard auth, concurrent GET, reload, zero sends")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    os.umask(0o077)
    logging.disable(logging.INFO)
    with TemporaryDirectory(prefix="automaa-dashboard-") as tmp:
        root = Path(tmp).resolve()
        old = Path.cwd()
        os.environ.clear()
        os.environ.update(
            HOME=tmp, ASTRBOT_ROOT=tmp, TMPDIR=tmp, PATH="/usr/bin:/bin", LANG="en_US.UTF-8"
        )
        os.chdir(root)
        sys.path.insert(0, tmp)
        try:
            sys.addaudithook(offline)
            asyncio.run(test_view(root))
        finally:
            os.chdir(old)
