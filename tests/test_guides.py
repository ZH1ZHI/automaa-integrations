"""Offline checks for guide navigation, including links from older installed clients."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_guides import anchors, check, links  # noqa: E402


class GuideTests(unittest.TestCase):
    def test_local_targets_and_bookmarks(self):
        self.assertEqual(check(ROOT), [])

    def test_installer_and_existing_bookmarks_still_have_targets(self):
        overview = (ROOT / "README.md").read_text(encoding="utf-8")
        manifest = json.loads((ROOT / "custom_components/automaa/manifest.json").read_bytes())
        expected = {
            urlsplit(manifest["documentation"]).fragment,
            "快速体验",
            "maa-报告",
            "通过-astrbot-查询远程-mac",
            "在手机上组合私聊指令",
            "验证私聊指令卡",
            "在本机体验-qq-主动提醒",
            "无人值守的-mac",
            "在浏览器里看模拟仪表盘",
            "在本机试用",
            "配对远程-mac实验性可选",
            "添加-automaa-卡片",
            "实体与提醒",
            "python-状态库",
            "上游依据",
        }
        self.assertEqual(expected - anchors(overview), set())

    def test_each_installation_route_is_reachable_from_the_overview(self):
        overview = (ROOT / "README.md").read_text(encoding="utf-8")
        targets = {urlsplit(url).path for _, url in links(overview)}
        for page in (
            "docs/quickstart.md",
            "docs/home-assistant.md",
            "docs/release.md",
            "docs/report.md",
            "docs/development.md",
            "docs/webhook.md",
            "astrbot_plugin_automaa/README.md",
        ):
            with self.subTest(page=page):
                self.assertIn(page, targets)
                self.assertTrue((ROOT / page).is_file())

    def test_ha_install_guide_identifies_the_repository_and_both_versions(self):
        overview = (ROOT / "README.md").read_text(encoding="utf-8")
        route = "docs/home-assistant.md#通过-hacs-自定义仓库安装"
        self.assertIn(route, {url for _, url in links(overview)})
        guide = (ROOT / "docs/home-assistant.md").read_text(encoding="utf-8")
        manifest = json.loads((ROOT / "custom_components/automaa/manifest.json").read_bytes())
        self.assertIn(manifest["issue_tracker"].removesuffix("/issues"), guide)
        self.assertIn(manifest["version"], guide.split("\n## ", 1)[0])
        self.assertIn("custom_components/automaa/manifest.json", guide)
        self.assertIn("make test-hacs", (ROOT / "docs/verification.md").read_text(encoding="utf-8"))

    def test_finds_wrong_case_missing_targets_and_bad_fragments(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            (root / "README.md").write_text(
                "[ok](docs/usage.md#%E7%94%A8%E6%B3%95) [same](docs/usage.md#用法-1)\n"
                "[stale](docs/Usage.md)\n"
                "[gone](missing.md)\n"
                "[moved](docs/usage.md#旧标题)\n"
                "[external](https://example.invalid/path)\n"
                "`[inline](sample.md)`\n"
                "```md\n[example](not-a-real-link)\n```\n",
                encoding="utf-8",
            )
            (docs / "usage.md").write_text(
                "# 用法\n## 用法\n[home](../README.md)\n[escape](../../outside.md)\n",
                encoding="utf-8",
            )
            self.assertCountEqual(
                check(root),
                [
                    "README.md:2: docs/Usage.md",
                    "README.md:3: missing.md",
                    "README.md:4: docs/usage.md#旧标题",
                    "docs/usage.md:4: ../../outside.md",
                ],
            )
