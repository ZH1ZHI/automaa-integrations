"""Exercise the HACS 2.0.5 repository installer with a local ZIP and no GitHub session."""

import asyncio
import base64
import gzip
import hashlib
import io
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
REPO = "ZH1ZHI/automaa-integrations"
# https://github.com/hacs/integration/releases/download/2.0.5/hacs.zip
HACS_SHA256 = "97be6b824a4f38e683728cc6dd72367f6b8bad0a43428b1b3b987a3087adf413"


def block_network(event, _args):
    if event in {"socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto"}:
        raise AssertionError(f"Unexpected network operation: {event}")


def repository_files():
    # Supply integration sources independently of the installer's file allowlist.
    files = {}
    for path in (ROOT / "custom_components").rglob("*"):
        parts = path.relative_to(ROOT).parts
        if any(p.startswith(".") or p.endswith(".egg-info") or p == "__pycache__" for p in parts):
            continue
        if path.is_file():
            assert not path.is_symlink()
            files[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    for name in ("hacs.json", "README.md", "astrbot_plugin_automaa/metadata.yaml", "Makefile"):
        files[name] = (ROOT / name).read_bytes()
    return files


async def install(config: Path, ref: str, *, fallback=False):
    from custom_components.hacs.base import HacsBase
    from custom_components.hacs.repositories.integration import HacsIntegrationRepository
    from custom_components.hacs.utils.queue_manager import QueueManager
    from custom_components.hacs.validate import hacsjson, information, integration_manifest

    files = repository_files()
    folders = {str(p) for name in files for p in Path(name).parents if p != Path(".")}
    tree = [
        SimpleNamespace(
            full_path=name,
            filename=Path(name).name,
            is_directory=name in folders,
            download_url=f"https://raw.githubusercontent.com/{REPO}/{ref}/{name}",
        )
        for name in sorted(folders | files.keys())
    ]
    archive = io.BytesIO()
    with ZipFile(archive, "w") as source:
        for name, data in files.items():
            source.writestr(f"automaa-integrations-{ref}/{name}", data)

    async def api(*, repository, path, params, **_):
        assert repository == REPO and params["ref"] == ref
        return SimpleNamespace(data=SimpleNamespace(content=base64.b64encode(files[path]).decode()))

    async def download(url, **_):
        raw = f"https://raw.githubusercontent.com/{REPO}/{ref}/"
        if url.startswith(raw):
            return files[url.removeprefix(raw)]
        if ref == "main" and url.endswith("/refs/tags/main.zip"):
            return None
        kind = "heads" if ref == "main" else "tags"
        assert url == f"https://github.com/{REPO}/archive/refs/{kind}/{ref}.zip", url
        return None if fallback else archive.getvalue()

    hacs = HacsBase()
    hacs.core.config_path = str(config)
    hacs.hass = SimpleNamespace(async_add_executor_job=asyncio.to_thread)
    hacs.queue = QueueManager(hacs.hass)
    hacs.async_dispatch = MagicMock()
    hacs.githubapi = MagicMock()
    hacs.async_github_api_method = api
    hacs.async_download_file = download
    repo = HacsIntegrationRepository(hacs, REPO)
    metadata = SimpleNamespace(full_name=REPO, attributes={"default_branch": "main"})
    repo.async_get_legacy_repository_object = AsyncMock(return_value=(metadata, None))
    repo.get_tree = AsyncMock(return_value=tree)
    # An older prerelease must not win over the default branch. Also simulate a stable tag.
    release = SimpleNamespace(
        draft=False,
        prerelease=ref == "main",
        tag_name="v0.6.0" if ref == "main" else ref,
        assets=[],
    )
    repo.get_releases = AsyncMock(return_value=[release])
    assert await repo.validate_repository(), repo.validate.errors
    assert repo.ref == ref
    assert repo.content.path.remote == "custom_components/automaa"
    assert Path(repo.content.path.local) == config / "custom_components/automaa"
    assert repo.data.config_flow and repo.data.domain == "automaa"
    assert not repo.should_try_releases
    for module in (hacsjson, information, integration_manifest):
        await module.Validator(repo).async_validate()
    with ZipFile(ROOT / "dist/automaa-homeassistant.zip") as manual:
        expected = {p: manual.read(p) for p in manual.namelist()}
    assert {item.path for item in repo.gather_files_to_download()} == expected.keys()
    # A missing GitHub repository archive should trigger the slower per-file installer.
    with patch.object(repo.logger, "exception") as log_error:
        await repo.async_install_repository(version=ref)
        assert log_error.call_count == int(fallback)
    assert repo.data.installed and not repo.validate.errors
    assert repo.data.installed_version == (None if ref == "main" else ref)
    installed = {
        p.relative_to(config).as_posix(): p.read_bytes() for p in config.rglob("*") if p.is_file()
    }
    if fallback:
        # HACS also creates compressed copies when saving the JS files individually.
        for name in expected:
            if name.endswith(".js"):
                assert gzip.decompress(installed.pop(name + ".gz")) == expected[name]
    assert installed == expected, "HACS extracted different files than the manual HA installer"
    print(
        f"HACS 2.0.5 {ref} (fallback={fallback}): manifests, file selection, extraction and {len(installed)} files OK"
    )


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
        raise SystemExit("Supply the official HACS 2.0.5 hacs.zip as HACS_ZIP.")
    sys.addaudithook(block_network)
    raw = Path(sys.argv[1]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != HACS_SHA256:
        raise SystemExit("Unexpected HACS package. Expected the original 2.0.5 release ZIP.")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        with ZipFile(io.BytesIO(raw)) as package:
            package.extractall(root / "custom_components/hacs")
        sys.path.insert(0, tmp)
        for ref in ("main", "v1.0.0"):
            asyncio.run(install(root / ref, ref))
        asyncio.run(install(root / "fallback", "main", fallback=True))


if __name__ == "__main__":
    main()
