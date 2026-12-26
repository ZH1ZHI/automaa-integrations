"""Build deterministic install assets, publish a verified prerelease, or fetch one file."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_astrbot  # noqa: E402
import build_watch  # noqa: E402

REPO = "ZH1ZHI/automaa-integrations"
BOT = "astrbot_plugin_automaa.zip"
HA = "automaa-homeassistant.zip"
WATCH = "automaa-watch.pyz"
SUMS = "SHA256SUMS"
ASSETS = (BOT, HA, WATCH, SUMS)
HA_FILES = (
    *build_astrbot.SHARED_FILES,
    "__init__.py",
    "binary_sensor.py",
    "config_flow.py",
    "coordinator.py",
    "entity.py",
    "sensor.py",
    "transport.py",
    "manifest.json",
    "translations/en.json",
    "translations/zh-Hans.json",
    "www/automaa-card.js",
    "www/model.js",
)
MAX_SIZE = 32 * 1024 * 1024


class ReleaseError(Exception):
    pass


def tag() -> str:
    raw = (ROOT / "astrbot_plugin_automaa/metadata.yaml").read_text(encoding="utf-8")
    match = re.search(r"^version: (v[0-9]+\.[0-9]+\.[0-9]+)$", raw, re.M)
    if not match:
        raise ReleaseError("无法从插件 metadata.yaml 确定版本。")
    return match[1]


def pack(path: Path, entries: dict[str, bytes]):
    # Stable ordering, member timestamps and permissions across clean checkouts.
    with ZipFile(path, "w") as z:
        for name, data in sorted(entries.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=ZIP_DEFLATED)
    with ZipFile(path) as z:
        if z.testzip() is not None or set(z.namelist()) != entries.keys():
            raise ReleaseError("压缩包验证失败。")


def build(directory: Path) -> dict[str, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as tmp:
        work = Path(tmp)
        for name, builder in ((BOT, build_astrbot.build), (WATCH, build_watch.build)):
            with ZipFile(builder(work / "input.zip")) as z:
                entries = {n: z.read(n) for n in z.namelist()}
            pack(work / name, entries)
        pack(
            work / HA,
            {
                "custom_components/automaa/" + n: (build_astrbot.COMPONENT / n).read_bytes()
                for n in HA_FILES
            },
        )
        (work / SUMS).write_bytes(
            "".join(
                f"{hashlib.sha256((work / n).read_bytes()).hexdigest()}  {n}\n"
                for n in sorted((BOT, HA, WATCH))
            ).encode("ascii")
        )
        for name in ASSETS:
            (work / name).replace(directory / name)
    return {name: directory / name for name in ASSETS}


def github(repo: str, token: str = ""):
    def request(method: str, path: str, body=None):
        upload = isinstance(body, bytes)
        host = "uploads.github.com" if upload else "api.github.com"
        headers = {
            "User-Agent": "automaa-integrations-release",
            "Accept": "application/vnd.github+json",
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        if body is not None:
            if not upload:
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/octet-stream" if upload else "application/json"
        conn = HTTPSConnection(host, timeout=30)
        try:
            conn.request(method, f"/repos/{repo}{path}", body, headers)
            response = conn.getresponse()
            if response.status == 404 and method == "GET":
                return None
            if response.status not in (200, 201):
                raise ReleaseError(f"GitHub {method} {path} 返回 HTTP {response.status}。")
            return json.loads(response.read(2_000_000))
        finally:
            conn.close()

    return request


def matches(asset: dict, name: str, data: bytes) -> bool:
    return (
        asset.get("name") == name
        and asset.get("state") == "uploaded"
        and asset.get("size") == len(data)
        and asset.get("digest") == "sha256:" + hashlib.sha256(data).hexdigest()
    )


def check_refs(api, branch: str, commit: str, version: str):
    ref = api("GET", "/git/ref/heads/" + quote(branch, safe="/"))
    if not ref or ref["object"]["sha"] != commit:
        raise ReleaseError("当前分支尚未推送或远端已更新。")
    if api("GET", "/git/ref/tags/" + version):
        raise ReleaseError("同名标签已存在，本工具不会替换已有版本。")


def check_draft(draft: dict, version: str, commit: str):
    if (
        draft.get("draft") is not True
        or draft.get("prerelease") is not True
        or draft.get("tag_name") != version
        or draft.get("target_commitish") != commit
    ):
        raise ReleaseError("无法确认草稿的目标版本和提交，已停止。")


def publish(api, repo: str, branch: str, commit: str, files: dict[str, Path]) -> str:
    version = tag()
    check_refs(api, branch, commit, version)
    source = f"https://github.com/{repo}/blob/{commit}"
    notes = (
        f"AstrBot {version} · 预发布测试版。\n\n"
        f"- QQ 只读查询、账号别名、后台连接自检。上传 \x60{BOT}\x60。[安装指南]({source}/astrbot_plugin_automaa/README.md)\n"
        f"- Home Assistant 用户下载 \x60{HA}\x60。[配置指南]({source}/README.md)\n"
        f"- 独立状态监控工具 \x60{WATCH}\x60。[Watch 说明]({source}/docs/webhook.md)\n\n"
        "按需下载附件，校验值见 \x60SHA256SUMS\x60。默认使用模拟数据。GitHub 自动生成的源码压缩包用于开发。"
    )
    draft = api(
        "POST",
        "/releases",
        {
            "tag_name": version,
            "target_commitish": commit,
            "name": f"AutoMAA Integrations {version}",
            "body": notes,
            "prerelease": True,
            "draft": True,
            "make_latest": "false",
        },
    )
    check_draft(draft, version, commit)
    if type(draft.get("id")) is not int:
        raise ReleaseError("未确认草稿，停止上传。")
    path = f"/releases/{draft['id']}"
    print(f"草稿 #{draft['id']}，上传中。如中断请在 GitHub 核对草稿。")
    for name in ASSETS:
        data = files[name].read_bytes()
        asset = api("POST", f"{path}/assets?name={name}", data)
        if not matches(asset, name, data):
            raise ReleaseError(f"{name} 校验不一致，已保留草稿。")
    # Fail closed if someone changed the draft or refs during the uploads.
    latest = api("GET", path)
    if not latest:
        raise ReleaseError("未找到草稿，已停止。")
    check_draft(latest, version, commit)
    assets = latest.get("assets", [])
    by_name = {a.get("name"): a for a in assets}
    if len(assets) != len(ASSETS) or any(
        not matches(by_name.get(name, {}), name, files[name].read_bytes()) for name in ASSETS
    ):
        raise ReleaseError("草稿附件清单或校验值已变更，已保留草稿。")
    check_refs(api, branch, commit, version)
    result = api("PATCH", path, {"draft": False, "prerelease": True, "make_latest": "false"})
    if (
        result.get("draft") is not False
        or result.get("prerelease") is not True
        or result.get("tag_name") != version
    ):
        raise ReleaseError("未能确认预发布状态，请在 GitHub 核对。")
    return result["html_url"]


def save_download(metadata: dict, name: str, data: bytes, directory: Path) -> Path:
    asset = next((a for a in metadata["assets"] if a["name"] == name), {})
    if name not in ASSETS or not matches(asset, name, data):
        raise ReleaseError("下载文件的名称、大小或 SHA-256 不匹配。")
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    if target.is_symlink() or (target.exists() and target.read_bytes() != data):
        raise ReleaseError("已存在不同文件，请更换下载目录。")
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(data)
    return target


def download(repo: str, name: str, version: str, target: Path) -> Path:
    if name not in ASSETS or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ReleaseError("版本或文件名无效。")
    meta = github(repo)("GET", f"/releases/tags/{version}")
    if not meta or meta["draft"] or meta["tag_name"] != version:
        raise ReleaseError("未找到可下载的版本。")
    assets = [a for a in meta.get("assets", []) if a.get("name") == name]
    if (
        len(assets) != 1
        or assets[0].get("state") != "uploaded"
        or not re.fullmatch("sha256:[a-f0-9]{64}", assets[0].get("digest") or "")
        or type(assets[0].get("size")) is not int
        or not 0 < assets[0]["size"] <= MAX_SIZE
    ):
        raise ReleaseError("未找到可校验的附件。")
    # Public downloads follow GitHub's CDN redirect without any API credentials.
    url = f"https://github.com/{repo}/releases/download/{version}/{name}"
    with urlopen(url, timeout=45) as stream:
        if urlsplit(stream.url).scheme != "https":
            raise ReleaseError("下载需要 HTTPS。")
        data = stream.read(MAX_SIZE + 1)
    if len(data) > MAX_SIZE:
        raise ReleaseError("文件超出大小上限。")
    return save_download(meta, name, data, target)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "prerelease", "download"))
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--asset", choices=ASSETS, default=BOT)
    parser.add_argument("--tag", default=tag())
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9._-]*", args.repo):
        raise ReleaseError("仓库名应为 owner/repository。")
    if args.action == "download":
        print(download(args.repo, args.asset, args.tag, args.output or ROOT / "dist/downloads"))
        return
    if args.tag != tag():
        raise ReleaseError("请使用插件中声明的版本。")
    if args.action == "build":
        for file in build(args.output or ROOT / "dist/release" / tag()).values():
            print(file)
        return
    # Keep release credentials out of git and the isolated build subprocess.
    token = os.environ.pop("GH_TOKEN", None)
    fallback = os.environ.pop("GITHUB_TOKEN", None)
    token = token or fallback
    if not token:
        raise ReleaseError("请通过环境提供仅可写目标仓库 Contents 的 GH_TOKEN。")
    branch = git("branch", "--show-current")
    commit = git("rev-parse", "HEAD")
    if not branch or git("status", "--porcelain"):
        raise ReleaseError("请从干净且已推送的分支发布。")
    # Package only files recorded in this commit. Ignored local files stay outside.
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        raw = subprocess.check_output(["git", "archive", "--format=zip", commit], cwd=ROOT)
        (folder / "tracked.zip").write_bytes(raw)
        with ZipFile(folder / "tracked.zip") as z:
            z.extractall(folder / "source")
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "tools/release.py",
                "build",
                "--output",
                str(folder / "assets"),
            ],
            cwd=folder / "source",
            check=True,
        )
        files = {name: folder / "assets" / name for name in ASSETS}
        print(publish(github(args.repo, token), args.repo, branch, commit, files))


if __name__ == "__main__":
    try:
        main()
    except (
        ReleaseError,
        OSError,
        URLError,
        HTTPException,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
    ) as error:
        raise SystemExit(
            str(error)
            if isinstance(error, ReleaseError)
            else f"操作未完成（{type(error).__name__}），请检查网络、版本和构建环境。"
        ) from None
