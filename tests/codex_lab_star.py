"""Test-only AstrBot peer. Never installed outside the disposable mock lab."""

import asyncio
import json
import re
from contextlib import suppress
from pathlib import Path

import lab_common as lab
from astrbot.api.event import filter
from astrbot.api.star import Star


class CodexFixture(Star):
    task = None

    @filter.on_astrbot_loaded()
    async def start_fixture(self):
        root = Path.cwd().parent
        assert root.name == "AutoMAA-Local-Lab" and (root / "codex-synthetic").is_file()
        self.task = asyncio.create_task(self.relay(root))

    async def relay(self, root):
        plugin = next(s.star_cls for s in self.context.get_all_stars() if s.name == lab.PLUGIN)
        queue = root / "codex-pending.json"
        while True:
            if not queue.exists():
                await asyncio.sleep(0.02)
                continue
            text = json.loads(queue.read_bytes())
            queue.unlink()
            assert re.fullmatch(
                r"【模拟】Codex\n(?:🟢 本轮结束|🔴 本轮失败|🟠 本轮中断)\n用时(?:不足 1 秒| (?:\d+ 分 )?\d+ 秒)",
                text,
            )
            result = await plugin.send_alert("lab-onebot", str(lab.BOT), str(lab.FRIEND), text)
            lab.write_json(root / "codex-receipt.json", result)

    async def terminate(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
