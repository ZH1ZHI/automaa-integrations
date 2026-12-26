"""Release guardrails use synthetic GitHub responses and a throwaway output directory."""

import hashlib
import io
import json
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

    def test_both_installed_integrations_share_the_pure_status_layer(self):
        with ZipFile(self.files[release.BOT]) as bot, ZipFile(self.files[release.HA]) as ha:
            for filename in ("__init__.py", "insights.py", "remote.py", "ecosystem.py", "mxu.py"):
                path = "automaa_status/" + filename
                self.assertEqual(
                    bot.read("astrbot_plugin_automaa/" + path),
                    ha.read("custom_components/automaa/" + path),
                    path,
                )

    def publish(self, revision=SHA):
        return release.publish(self.remote, REPO, "feat/sample", revision, self.files)

    def test_draft_then_validate_then_prerelease(self):
        (self.folder / "other.txt").write_text("foreign")
        self.assertIn("/releases/tag/", self.publish())
        self.assertEqual(set(self.remote.uploads), set(self.files))
        self.assertEqual(self.remote.calls[-1][0], "PATCH")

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
