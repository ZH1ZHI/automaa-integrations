"""An independent read-only device. Run this installed file locally to pair or log out."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import ssl
import stat
import sys
import tempfile
import warnings
from base64 import b64decode
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

if __name__ == "__main__":
    # Also works under python -I from the extracted ZIP, without importing AstrBot.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from automaa_status.remote import MAX_BYTES, Client, RemoteError, Response, normalize_origin
else:
    from .automaa_status.remote import MAX_BYTES, Client, RemoteError, Response, normalize_origin

FILE = "query.session.json"
FORMAT = "automaa-astrbot-v1"


async def exchange(method: str, url: str, headers: dict, body: dict | None) -> Response:
    """Isolate each exchange from the bot's cookies, connections and proxy settings."""
    try:
        import aiohttp
    except ImportError:
        raise RemoteError("missing_aiohttp") from None

    try:
        context = await asyncio.to_thread(ssl.create_default_context)
        async with aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
            auto_decompress=False,
            timeout=aiohttp.ClientTimeout(total=5, ceil_threshold=6),
        ) as session:
            async with session.request(
                method,
                url,
                headers={**headers, "Accept-Encoding": "identity"},
                json=body,
                ssl=context,
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return Response(response.status, b"")
                payload = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    if len(payload) + len(chunk) > MAX_BYTES:
                        raise RemoteError("invalid_response")
                    payload.extend(chunk)
                return Response(
                    200, bytes(payload), tuple(response.headers.getall("Set-Cookie", ()))
                )
    except (aiohttp.ClientSSLError, ssl.SSLError):
        raise RemoteError("invalid_tls") from None
    except (aiohttp.ClientError, OSError, TimeoutError):
        raise RemoteError("cannot_connect") from None


@dataclass(frozen=True)
class Session:
    origin: str = field(repr=False)
    token: str = field(repr=False)


def _directory(home: Path) -> None:
    info = home.lstat()
    if not stat.S_ISDIR(info.st_mode) or (
        os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o022)
    ):
        raise RemoteError("unsafe_directory")


def read_session(home: Path) -> Session:
    try:
        _directory(home)
        path = home / FILE
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))
        ):
            raise ValueError
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError
        doc = json.loads(raw)
        if (
            doc["format"] != FORMAT
            or not isinstance(doc["origin"], str)
            or not isinstance(doc["token"], str)
            # A damaged local token must never be mistaken for a server-side 401 on logout.
            or len(b64decode(doc["token"], validate=True)) != 32
        ):
            raise ValueError
        return Session(normalize_origin(doc["origin"]), doc["token"])
    except FileNotFoundError:
        raise RemoteError("unpaired") from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise RemoteError("invalid_session") from None


def _save(path: Path, session: Session) -> None:
    # Link a complete 0600 file without ever replacing an existing pairing.
    record = {"format": FORMAT, "origin": session.origin, "token": session.token}
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".pending-", suffix=".session.json")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(record).encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


async def administer(args: argparse.Namespace) -> None:
    home = args.data_dir
    path = home / FILE
    if args.command == "logout":
        device = read_session(home)
        try:
            await Client(device.origin, exchange).logout(device.token)
        except RemoteError as error:
            if str(error) != "invalid_auth":
                raise
        if read_session(home) != device:
            raise RemoteError("session_changed")
        path.unlink()
        print("配对已失效，已移除本地会话。")
        return

    client = Client(args.origin, exchange)
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    _directory(home)
    if path.exists() or path.is_symlink():
        raise RemoteError("already_paired")
    if args.code_stdin:
        code = sys.stdin.readline(16).rstrip("\r\n")
    elif sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            code = getpass.getpass("请输入 12 位只读配对码　")
    else:
        raise RemoteError("no_terminal")
    token = await client.pair(code, name="AutoMAA AstrBot")
    try:
        _save(path, Session(client.origin, token))
    except OSError:
        with suppress(RemoteError):
            await client.logout(token)
        raise
    print("已保存 AstrBot 独立只读配对。查询来源可设为 https。")


def main() -> int:
    parser = argparse.ArgumentParser(description="管理 AstrBot 插件的 AutoMAA 只读配对")
    actions = parser.add_subparsers(dest="command", required=True)
    pair = actions.add_parser("pair", allow_abbrev=False, help="新建只读配对")
    pair.add_argument("--origin", required=True, help="HTTPS 地址，仅包含主机名和可选端口")
    pair.add_argument("--code-stdin", action="store_true", help="从标准输入读取一行配对码")
    logout = actions.add_parser("logout", help="撤销并移除此插件的配对")
    for command in (pair, logout):
        command.add_argument(
            "--data-dir",
            type=Path,
            default=Path("data/plugin_data/astrbot_plugin_automaa"),
            help="AstrBot 插件数据目录",
        )
    try:
        asyncio.run(administer(parser.parse_args()))
        return 0
    except RemoteError as error:
        message = {
            "already_paired": "已有会话文件，请先执行 logout。",
            "no_terminal": "请在交互式终端运行，或显式指定 --code-stdin。",
            "control_granted": "拒绝控制权限。请在 Mac 核对授权并生成新的只读码。",
            "invalid_origin": "请填写 HTTPS 地址，仅含主机名和可选端口。",
            "invalid_code": "请检查 12 位只读配对码是否有效。",
            "missing_aiohttp": "请使用安装了 aiohttp 的 AstrBot Python 环境运行。",
            "invalid_tls": "请检查 HTTPS 证书和主机名。",
            "unpaired": "当前目录没有配对文件。",
            "unsafe_directory": "请检查插件数据目录的所有者和写权限。",
            "invalid_session": "请检查会话文件的内容和访问权限。",
            "rate_limited": "请求过于频繁，请稍后再试。",
        }.get(str(error), "操作失败，请检查网络、Mac 授权及本地会话。")
    except (OSError, EOFError, getpass.GetPassWarning, KeyboardInterrupt):
        message = "操作未完成，请检查终端、数据目录和 Mac 端授权。"
    print(message, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
