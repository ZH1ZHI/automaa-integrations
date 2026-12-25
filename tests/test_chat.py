"""Check the output that an authorized chat user would see."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))
sys.path.insert(0, str(ROOT / "custom_components" / "automaa"))
from astrbot_preview import reply  # noqa: E402
from automaa_status import project  # noqa: E402


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "custom_components/automaa/demo.json").read_text())
        self.snapshot = project(self.data)

    def test_authorization_and_group_visibility(self):
        self.assertIsNone(reply(self.snapshot, "MAA 状态"))
        self.assertNotIn("方案", reply(self.snapshot, "MAA 状态", authorized=True, group=True))
        for query in ["MAA 计划", "MAA 上次", "MAA 理智"]:
            self.assertIn("私聊", reply(self.snapshot, query, authorized=True, group=True))
        self.assertIn("只读", reply(self.snapshot, "MAA 启动", authorized=True))

    def test_projection_only_exposes_one_consistent_reading(self):
        lines = reply(self.snapshot, "MAA 理智", authorized=True).splitlines()
        self.assertEqual(len(lines), 2)
        line, missing = lines
        self.assertIn("账号 2", line)
        self.assertIn("130/135", line)
        self.assertIn("20:56", line)
        self.assertIn("2/2", line)
        self.assertIn("无可靠", missing)

    def test_counts_not_raw_text(self):
        self.data["history"][0].update(reason="confidential", stepSummary="secret")
        text = reply(project(self.data), "MAA 上次", authorized=True)
        self.assertIn("未确认 1", text)
        for leak in ["confidential", "secret", self.data["plans"][0]["id"].lower()]:
            self.assertNotIn(leak, text)
        del self.data["history"][0]["unconfirmedSteps"]
        self.assertIn("未确认 未知", reply(project(self.data), "MAA 上次", authorized=True))

    def test_state_and_schedule(self):
        self.assertIn("40%", reply(self.snapshot, "MAA 状态", authorized=True))
        self.assertIn("23:30", reply(self.snapshot, "MAA 计划", authorized=True))
        self.data["active"]["stale"] = True
        self.assertIn("未更新", reply(project(self.data), "MAA 状态", authorized=True))
