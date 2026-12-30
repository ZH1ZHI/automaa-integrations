"""Release guardrails use synthetic GitHub responses and a throwaway output directory."""

import hashlib
import io
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import release  # noqa: E402

REPO = "owner/project"
SHA = "1" * 40


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class FakeGitHub:
    def __init__(self):
        self.calls = []
        self.uploads = {}
        self.broken = False
        self.conflict = False
        self.remote_sha = SHA
        self.discard_asset = False
        self.version = release.tag()
        self.draft = None

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and path == "/releases?per_page=100":
            return [self.draft] if self.draft else []
        if path.startswith("/git/ref/tags/"):
            return {"ref": "registered"} if self.conflict else None
        if path.startswith("/git/ref/heads/"):
            return {"object": {"sha": self.remote_sha}}
        if method == "POST" and path == "/releases":
            assert body["draft"] and body["prerelease"] and body["target_commitish"] == SHA
            self.draft = {
                **body,
                "assets": [],
                "id": 42,
                "draft": True,
                "tag_name": self.version,
                "target_commitish": SHA,
                "prerelease": True,
                "html_url": "https://github.com/owner/project/releases/42",
            }
            return self.draft
        if path.startswith("/releases/42/assets?name="):
            name = path.split("=")[-1]
            self.uploads[name] = body
            return {
                "name": name,
                "state": "uploaded",
                "size": len(body),
                "digest": digest(b"bad" if self.broken else body),
            }
        if method == "GET" and path == "/releases/42":
            return {
                **self.draft,
                "assets": [
                    {"name": n, "size": len(data), "state": "uploaded", "digest": digest(data)}
                    for n, data in self.uploads.items()
                    if not (self.discard_asset and n == release.SUMS)
                ],
            }
        if method == "PATCH" and path == "/releases/42":
            assert body["prerelease"] and not body["draft"]
            return {
                "draft": False,
                "prerelease": True,
                "tag_name": self.version,
                "html_url": f"https://github.com/owner/project/releases/tag/{self.version}",
            }
        raise AssertionError((method, path))


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.files = release.build(self.folder)
        self.remote = FakeGitHub()

    def test_install_archives_are_standalone_and_reproducible(self):
        self.assertEqual(
            set(self.files),
            {
                "astrbot_plugin_automaa.zip",
                "automaa-homeassistant.zip",
                "automaa-watch.pyz",
                "SHA256SUMS",
            },
        )
        first = {name: path.read_bytes() for name, path in self.files.items()}
        (self.folder / "old-build.zip").write_text("exclude-me")
        again = release.build(self.folder)
        self.assertEqual(first, {n: p.read_bytes() for n, p in again.items()})
        expected = {
            n: hashlib.sha256(data).hexdigest() for n, data in first.items() if n != "SHA256SUMS"
        }
        self.assertEqual(
            first["SHA256SUMS"].decode(), "".join(f"{expected[k]}  {k}\n" for k in sorted(expected))
        )
        for name, marker in (
            ("astrbot_plugin_automaa.zip", "astrbot_plugin_automaa/views/diagnostics/index.html"),
            ("automaa-homeassistant.zip", "custom_components/automaa/manifest.json"),
            ("automaa-watch.pyz", "__main__.py"),
        ):
            with ZipFile(self.files[name]) as z:
                self.assertIn(marker, z.namelist())
                self.assertEqual(len(z.namelist()), len(set(z.namelist())))
                self.assertIsNone(z.testzip())
                self.assertFalse(
                    any("session" in f or "sqlite" in f or f.endswith(".key") for f in z.namelist())
                )
                if name.startswith("astrbot"):
                    schema = json.loads(z.read("astrbot_plugin_automaa/_conf_schema.json"))
                    self.assertEqual(schema["account_aliases"]["default"], [])

    def test_custom_repository_and_manual_ha_installs_have_the_same_files(self):
        repo = json.loads((ROOT / "hacs.json").read_bytes())
        self.assertEqual(repo["name"], "AutoMAA")
        self.assertFalse(repo.get("content_in_root"))
        self.assertFalse(repo.get("zip_release"))
        self.assertFalse(repo.get("filename"))
        self.assertFalse(repo.get("hide_default_branch"))
        components = ROOT / "custom_components"
        self.assertEqual(
            [
                p.name
                for p in components.iterdir()
                if p.is_dir() and not p.name.startswith((".", "_"))
            ],
            ["automaa"],
        )
        source = {
            p.relative_to(ROOT).as_posix(): p
            for p in (components / "automaa").rglob("*")
            if p.is_file()
            and not any(
                part.startswith(".") or part.endswith(".egg-info") or part == "__pycache__"
                for part in p.relative_to(components).parts
            )
        }
        with ZipFile(self.files[release.HA]) as ha:
            self.assertEqual(set(ha.namelist()), set(source))
            for name, path in source.items():
                self.assertFalse(path.is_symlink(), name)
                self.assertEqual(ha.read(name), path.read_bytes(), name)
            manifest = json.loads(ha.read("custom_components/automaa/manifest.json"))
            self.assertEqual(manifest["domain"], "automaa")
            self.assertEqual(manifest["name"], repo["name"])
            self.assertTrue(manifest["config_flow"])
            self.assertIn("@ZH1ZHI", manifest["codeowners"])
            for image, size in (("icon.png", 256), ("icon@2x.png", 512)):
                data = ha.read("custom_components/automaa/brand/" + image)
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(data[12:16], b"IHDR")
                self.assertEqual(data[16:24], size.to_bytes(4, "big") * 2)

    def test_development_builds_match_the_local_release_byte_for_byte(self):
        for name, build in (
            (release.BOT, release.build_astrbot.build),
            (release.WATCH, release.build_watch.build),
        ):
            with self.subTest(asset=name):
                output = self.folder / "standalone" / name
                self.assertEqual(build(output), output)
                self.assertEqual(digest(output.read_bytes()), digest(self.files[name].read_bytes()))
        for name in (release.BOT, release.HA, release.WATCH):
            with self.subTest(asset=name), ZipFile(self.files[name]) as archive:
                self.assertEqual(archive.namelist(), sorted(archive.namelist()))
                for member in archive.infolist():
                    self.assertEqual(member.date_time, (1980, 1, 1, 0, 0, 0))
                    self.assertEqual(member.create_system, 3)
                    self.assertEqual(member.external_attr >> 16, 0o100644)

    def test_failed_standalone_build_keeps_the_previous_install_package(self):
        for name, build in (
            (release.BOT, release.build_astrbot.build),
            (release.HA, lambda path: release.build_ha(path.parent)),
            (release.WATCH, release.build_watch.build),
        ):
            with self.subTest(asset=name):
                output = self.folder / name
                before = digest(output.read_bytes())
                with (
                    patch.object(ZipFile, "writestr", side_effect=OSError("full")),
                    self.assertRaisesRegex(OSError, "full"),
                ):
                    build(output)
                self.assertEqual(digest(output.read_bytes()), before)
                with (
                    patch.object(ZipFile, "testzip", return_value="invalid member"),
                    self.assertRaises(OSError),
                ):
                    build(output)
                self.assertEqual(digest(output.read_bytes()), before)
                self.assertEqual(set(self.folder.iterdir()), set(self.files.values()))

    def test_ha_only_build_matches_release_and_does_not_publish(self):
        folder = self.folder / "ha-only"
        args = ["release.py", "build-ha", "--output", str(folder)]
        with (
            patch.object(sys, "argv", args),
            patch.object(sys, "stdout", new_callable=io.StringIO),
            patch.object(release, "github") as github,
            patch.object(release, "publish") as publish,
        ):
            release.main()
        github.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(list(folder.iterdir()), [folder / release.HA])
        self.assertEqual((folder / release.HA).read_bytes(), self.files[release.HA].read_bytes())

    def test_installed_clients_use_the_same_status_parsers(self):
        with (
            ZipFile(self.files[release.BOT]) as bot,
            ZipFile(self.files[release.HA]) as ha,
            ZipFile(self.files[release.WATCH]) as watch,
        ):
            for path in release.build_astrbot.SHARED_FILES:
                source = ha.read("custom_components/automaa/" + path)
                self.assertEqual(bot.read("astrbot_plugin_automaa/" + path), source, path)
                # Watch needs neither the interactive insights nor the report demo data.
                if path.startswith("automaa_status/") and not path.endswith("/insights.py"):
                    self.assertEqual(watch.read(path), source, path)

    def test_local_installer_links_work_outside_a_git_checkout(self):
        with ZipFile(self.files[release.BOT]) as bot:
            guide = bot.read("astrbot_plugin_automaa/README.md").decode()
        self.assertNotIn("](../", guide)
        self.assertIn(
            "(https://github.com/ZH1ZHI/automaa-integrations/blob/main/docs/webhook.md#收到哪些事件)",
            guide,
        )
        self.assertIn("](#分类提醒)", guide)
        self.assertIn(
            "](../docs/webhook.md)", (ROOT / "astrbot_plugin_automaa/README.md").read_text()
        )

    def test_ha_documentation_and_feedback_open_the_integration_project(self):
        with ZipFile(self.files[release.HA]) as ha:
            manifest = json.loads(ha.read("custom_components/automaa/manifest.json"))
        self.assertEqual(
            manifest["documentation"],
            "https://github.com/ZH1ZHI/automaa-integrations#在-home-assistant-中查看",
        )
        self.assertEqual(
            manifest.get("issue_tracker"), "https://github.com/ZH1ZHI/automaa-integrations/issues"
        )

    def test_current_install_guides_identify_the_components_in_the_archives(self):
        with ZipFile(self.files[release.HA]) as ha, ZipFile(self.files[release.BOT]) as bot:
            ha_version = json.loads(ha.read("custom_components/automaa/manifest.json"))["version"]
            metadata = bot.read("astrbot_plugin_automaa/metadata.yaml").decode()
            bot_version = release.plugin_tag(metadata).removeprefix("v")
            bot_intro = bot.read("astrbot_plugin_automaa/README.md").decode().split("\n## ", 1)[0]
        self.assertIn(bot_version, bot_intro)
        overview = (ROOT / "README.md").read_text(encoding="utf-8")
        current = [
            row
            for row in overview.splitlines()
            if row.startswith("|") and "](docs/release.md#本地构建)" in row
        ]
        self.assertEqual(len(current), 1)
        self.assertIn(f"[{bot_version}](astrbot_plugin_automaa/README.md)", current[0])
        self.assertIn(f"[{ha_version}](#在-home-assistant-中查看)", current[0])
        for guide in ("report.md", "ha-monitor.md"):
            intro = (ROOT / "docs" / guide).read_text(encoding="utf-8").split("\n## ", 1)[0]
            self.assertIn(ha_version, intro, guide)

    def test_source_commit_is_only_accepted_for_a_build_with_a_full_revision(self):
        for action, commit in (("build", SHA[:7]), ("build", "z" * 40), ("download", SHA)):
            with (
                self.subTest(action=action, commit=commit),
                patch.object(sys, "argv", ["release.py", action, "--source-commit", commit]),
                patch.object(sys, "stderr", new_callable=io.StringIO) as errors,
                patch.object(release, "github") as api,
                patch.object(release, "build") as build,
            ):
                with self.assertRaises(SystemExit) as failure:
                    release.main()
                self.assertEqual(failure.exception.code, 2)
                self.assertIn("--source-commit", errors.getvalue())
                api.assert_not_called()
                build.assert_not_called()

    def test_archived_build_pins_cross_project_links_to_the_selected_source(self):
        target = self.folder / "fork"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                str(ROOT / "tools/release.py"),
                "build",
                "--repo",
                REPO,
                "--source-commit",
                SHA,
                "--output",
                str(target),
            ],
            capture_output=True,
            text=True,
            cwd=self.folder,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        prefix = f"https://github.com/owner/project/blob/{SHA}/"
        with ZipFile(target / release.BOT) as bot:
            installed = bot.read("astrbot_plugin_automaa/README.md").decode()
        original = (ROOT / "astrbot_plugin_automaa/README.md").read_text()
        links = re.findall(r"\]\(\.\./([^)]+)\)", original)
        self.assertTrue(links)
        for link in links:
            self.assertTrue((ROOT / link.partition("#")[0]).is_file(), link)
            self.assertIn(f"]({prefix}{link})", installed)
        self.assertIn("](https://github.com/owner/project/releases)", installed)
        self.assertNotIn("](../", installed)
        with ZipFile(target / release.HA) as ha:
            manifest = json.loads(ha.read("custom_components/automaa/manifest.json"))
        self.assertEqual(manifest["documentation"], prefix + "README.md#在-home-assistant-中查看")
        self.assertEqual(manifest["issue_tracker"], "https://github.com/owner/project/issues")

    def publish(self, revision=SHA):
        return release.publish(self.remote, REPO, "feat/sample", revision, self.files)

    def test_draft_then_validate_then_prerelease(self):
        (self.folder / "other.txt").write_text("foreign")
        self.assertIn("/releases/tag/", self.publish())
        self.assertEqual(set(self.remote.uploads), set(self.files))
        self.assertEqual(self.remote.calls[-1][0], "PATCH")

    def test_prerelease_labels_the_component_versions_in_the_built_archives(self):
        self.files = release.build(self.folder, repo=REPO, source_commit=SHA)
        self.publish()
        with ZipFile(self.files[release.HA]) as ha:
            manifest = json.loads(ha.read("custom_components/automaa/manifest.json"))
        notes = self.remote.draft["body"]
        self.assertIn(f"AstrBot 插件 {release.tag()}", notes)
        self.assertIn("Home Assistant 集成 v" + manifest["version"], notes)
        self.assertIn("(" + manifest["documentation"] + ")", notes)

    def test_mislabeled_plugin_stops_before_contacting_the_release_service(self):
        release.pack(
            self.files[release.BOT],
            {"astrbot_plugin_automaa/metadata.yaml": b"version: v987.65.4\n"},
        )
        with self.assertRaisesRegex(release.ReleaseError, "版本"):
            self.publish()
        self.assertEqual(self.remote.calls, [])

    def test_unpublished_download_identifies_the_version_and_offers_a_local_build(self):
        with patch.object(release, "github", return_value=lambda *_: None):
            with self.assertRaises(release.ReleaseError) as missing:
                release.download(REPO, release.BOT, "v9.8.7", self.folder / "download")
        self.assertIn("v9.8.7", str(missing.exception))
        self.assertIn("make release", str(missing.exception))
        self.assertFalse((self.folder / "download").exists())

    def interrupted(self):
        def upload(*args):
            result = self.remote(*args)
            if args[1].endswith("name=" + release.BOT):
                raise ConnectionResetError
            return result

        with self.assertRaises(ConnectionResetError):
            release.publish(upload, REPO, "feat/sample", SHA, self.files)
        self.remote.calls.clear()

    def test_resume_skips_existing_verified_upload_without_replacing_the_draft(self):
        self.interrupted()
        with self.assertRaises(release.ReleaseError):
            self.publish()
        self.assertTrue(all(m == "GET" for m, _, _ in self.remote.calls))
        result = release.publish(self.remote, REPO, "feat/sample", SHA, self.files, resume=42)
        self.assertIn("/releases/tag/", result)
        posted = [p for m, p, _ in self.remote.calls if m == "POST"]
        self.assertEqual(len(posted), 3)
        self.assertFalse(any(release.BOT in p or p == "/releases" for p in posted))
        self.assertEqual(self.remote.calls[-1][0], "PATCH")

    def test_resume_rejects_changed_draft_or_bad_attachments_before_any_write(self):
        for field in (
            "body",
            "name",
            "id",
            "target_commitish",
            "draft",
            "prerelease",
            "tag_name",
            "bad",
            "extra",
        ):
            self.remote = FakeGitHub()
            self.interrupted()
            if field == "bad":
                self.remote.uploads[release.BOT] = b"mismatch"
            elif field == "extra":
                self.remote.uploads["unrequested"] = b"external"
            else:
                self.remote.draft[field] = None
            with self.assertRaises(release.ReleaseError):
                release.publish(self.remote, REPO, "feat/sample", SHA, self.files, resume=42)
            self.assertTrue(all(m == "GET" for m, _, _ in self.remote.calls))

    def test_tls_uses_a_verified_context(self):
        import ssl

        ctx = release.https_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_no_publish_on_corruption_existing_tag_or_branch_change(self):
        self.remote.conflict = True
        with self.assertRaises(release.ReleaseError):
            self.publish()
        self.remote.conflict = False
        with self.assertRaises(release.ReleaseError):
            self.publish("2" * 40)
        self.assertTrue(all(m == "GET" for m, _, _ in self.remote.calls))
        self.remote.broken = True
        with self.assertRaises(release.ReleaseError):
            self.publish()
        self.assertFalse(any(m == "PATCH" for m, _, _ in self.remote.calls))

    def test_download_validates_before_writing_and_never_overwrites_mismatched_data(self):
        target = self.folder / "get"
        name = "astrbot_plugin_automaa.zip"
        data = self.files[name].read_bytes()
        meta = {
            "assets": [
                {"name": name, "digest": digest(data), "state": "uploaded", "size": len(data)}
            ]
        }
        with self.assertRaises(release.ReleaseError):
            release.save_download(meta, name, b"bad", target)
        self.assertFalse((target / name).exists())
        path = release.save_download(meta, name, data, target)
        self.assertEqual(path.read_bytes(), data)
        with self.assertRaises(release.ReleaseError):
            release.save_download(meta, "../any", data, target)
        path.write_bytes(b"existing")
        with self.assertRaises(release.ReleaseError):
            release.save_download(meta, name, data, target)
        self.assertEqual(path.read_bytes(), b"existing")

    def test_incomplete_or_wrong_draft_is_never_published(self):
        self.remote.discard_asset = True
        with self.assertRaises(release.ReleaseError):
            self.publish()
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.remote.calls))
        self.remote = FakeGitHub()
        self.remote.version = "v0.0.0"
        with self.assertRaises(release.ReleaseError):
            self.publish()
        self.assertFalse(self.remote.uploads)

    def test_branch_or_tag_change_during_upload_leaves_draft(self):
        for change in ({"remote_sha": "3" * 40}, {"conflict": True}):
            remote = FakeGitHub()

            def update(method, path, body=None, *, remote=remote, change=change):
                if method == "POST" and "/assets?" in path:
                    vars(remote).update(change)
                return remote(method, path, body)

            with self.assertRaises(release.ReleaseError):
                release.publish(update, REPO, "feat/sample", SHA, self.files)
            self.assertFalse(any(method == "PATCH" for method, _, _ in remote.calls))

    def test_public_download_round_trip_does_not_use_api_credentials(self):
        self.publish()
        meta = self.remote("GET", "/releases/42")
        meta["draft"] = False
        target = self.folder / "download"
        version = release.tag()
        with patch.object(release, "github") as api, patch.object(release, "urlopen") as open_url:
            api.return_value.return_value = meta
            for name, data in self.remote.uploads.items():
                stream = io.BytesIO(data)
                stream.url = "https://assets.example.invalid/download"
                open_url.return_value = stream
                result = release.download(REPO, name, version, target)
                self.assertEqual(result.read_bytes(), data)
                api.assert_called_with(REPO)
                api.return_value.assert_called_with("GET", f"/releases/tags/{version}")
                open_url.assert_called_with(
                    f"https://github.com/{REPO}/releases/download/{version}/{name}",
                    timeout=45,
                    context=ANY,
                )
            open_url.reset_mock()
            meta["draft"] = True
            with self.assertRaises(release.ReleaseError):
                release.download(REPO, release.BOT, version, target)
            meta["draft"] = False
            meta["assets"] = []
            with self.assertRaises(release.ReleaseError):
                release.download(REPO, release.BOT, version, target)
            open_url.assert_not_called()
