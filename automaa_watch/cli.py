"""Foreground command. Delivery is enabled only by watch --send."""

import argparse
import asyncio
import getpass
import json
import os
import sys
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path

from automaa_status import InvalidStatus, read_snapshot
from automaa_status.ecosystem import SOURCES, read_observation
from automaa_status.remote import Client, RemoteError, normalize_origin

from . import collect
from .demo import demo
from .events import Policy
from .messages import format_event
from .outbox import StoreError, checkpoint, encode, private_dir, read_private, write_private
from .runner import runner_status
from .transport import Webhook, remote_send


def positive(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 86400:
        raise argparse.ArgumentTypeError("expected a number between 1 and 86400")
    return number


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="automaa-watch", description="AutoMAA 只读事件监控")
    commands = parser.add_subparsers(dest="command", required=True)
    collect.arguments(
        commands.add_parser(
            "collect", help="采集本机 MXU、MAA CLI、MaaCore 或 Windows MAA 的只读状态"
        )
    )
    sample = commands.add_parser("demo", help="用内置模拟数据离线演示")
    sample.add_argument("--json", action="store_true", help="每行输出一个事件")
    pair = commands.add_parser("pair", help="创建独立的只读 HTTPS 配对")
    pair.add_argument("--origin", required=True, help="AutoMAA HTTPS 地址，只含主机名和端口")
    pair.add_argument("--session", required=True, type=Path, help="保存在私有目录下的新文件")
    pair.add_argument("--code-stdin", action="store_true", help="从标准输入读取一行配对码")
    logout = commands.add_parser("logout", help="撤销并删除指定的独立配对")
    logout.add_argument("--session", required=True, type=Path)
    watch = commands.add_parser("watch", allow_abbrev=False, help="前台轮询，默认只在本机输出 JSON")
    source = watch.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="由外部程序定期更新的 v1 JSON")
    source.add_argument("--observation", type=Path, help="collect 生成的脱敏来源文件")
    source.add_argument("--session", type=Path, help="由 pair 生成的只读配对文件")
    source.add_argument(
        "--runner", type=Path, help="可信 AutoMAARunner 的绝对路径，只执行 --status"
    )
    watch.add_argument(
        "--data-directory", type=Path, help="仅用于 --runner，指定数据目录的绝对路径"
    )
    watch.add_argument("--once", action="store_true", help="只检查一次")
    watch.add_argument("--interval", type=positive, default=60, help="两次检查间隔的秒数，默认 60")
    watch.add_argument("--max-age", type=positive, default=300, help="允许的快照最大秒数，默认 300")
    watch.add_argument(
        "--failure-threshold", type=positive, default=3, help="连续失败提醒次数，默认 3"
    )
    watch.add_argument(
        "--schedule-grace-minutes", type=positive, help="启用未观察到开跑提醒，指定宽限分钟数"
    )
    watch.add_argument(
        "--include-started-at",
        action="store_true",
        help="在 schedule.observed 中附带同方案启动时间。启用前请确认接收端支持 started_at",
    )
    watch.add_argument(
        "--sanity-lead-minutes", type=positive, help="启用理智回满预警，指定提前分钟数"
    )
    watch.add_argument("--state-dir", type=Path, help="持久化去重和待发队列的专用私有目录")
    output = watch.add_mutually_exclusive_group()
    output.add_argument("--text", action="store_true", help="输出中文提醒，时间统一为 UTC")
    output.add_argument(
        "--send", action="store_true", help="向 AUTOMAA_WEBHOOK_URL 发送 HTTPS 事件"
    )
    return parser.parse_args()


def session(path: Path) -> tuple[Client, str]:
    try:
        obj = json.loads(read_private(path, 4096))
        if (
            obj["format"] != "automaa-watch-v1"
            or not isinstance(obj["token"], str)
            or not isinstance(obj["origin"], str)
        ):
            raise ValueError
        return Client(obj["origin"], remote_send), obj["token"]
    except (KeyError, ValueError, TypeError, RecursionError, FileNotFoundError):
        raise StoreError("invalid or missing session file") from None


async def pair(args: argparse.Namespace) -> None:
    origin = normalize_origin(args.origin)
    path = args.session
    if path.exists() or path.is_symlink():
        raise StoreError("session file exists, choose another file")
    private_dir(path.parent)
    if args.code_stdin:
        code = sys.stdin.readline(16).strip()
    elif sys.stdin.isatty():
        code = getpass.getpass("AutoMAA 12 位只读配对码　")
    else:
        raise StoreError("interactive terminal required, or use --code-stdin")
    client = Client(origin, remote_send)
    token = await client.pair(code, name="AutoMAA Webhook")
    try:
        write_private(
            path,
            encode({"format": "automaa-watch-v1", "origin": origin, "token": token}),
            exclusive=True,
        )
    except OSError:
        with suppress(RemoteError):
            await client.logout(token)
        raise
    print("已保存独立的 AutoMAA 只读配对。")


async def logout(path: Path) -> None:
    client, token = session(path)
    try:
        await client.logout(token)
    except RemoteError as error:
        if str(error) != "invalid_auth":
            raise
    current, key = session(path)
    if (current.origin, key) != (client.origin, token):
        raise StoreError("session file changed during logout, kept")
    path.unlink()
    print("配对已失效，已移除本地会话文件。")


def to_stdout(message: dict) -> int:
    print(encode(message).decode(), flush=True)
    return 200


def to_text(message: dict) -> int:
    print(format_event(message), flush=True)
    return 200


def destination(args: argparse.Namespace):
    if args.text:
        return "text", to_text
    if not args.send:
        return "stdout", to_stdout
    if not args.state_dir:
        raise StoreError("--send requires --state-dir")
    url = os.environ.get("AUTOMAA_WEBHOOK_URL")
    if not url:
        raise StoreError("missing AUTOMAA_WEBHOOK_URL")
    try:
        secret = os.environ.get("AUTOMAA_WEBHOOK_SECRET")
        binding = ("signed:" if secret is not None else "unsigned:") + url
        return binding, Webhook(url, secret)
    except ValueError as error:
        raise StoreError(str(error)) from None


async def watch(args: argparse.Namespace) -> int:
    if args.include_started_at and not args.schedule_grace_minutes:
        raise StoreError("--include-started-at requires --schedule-grace-minutes")
    target, send = destination(args)
    policy = Policy(
        args.failure_threshold,
        args.max_age,
        args.schedule_grace_minutes and args.schedule_grace_minutes * 60,
        args.sanity_lead_minutes and args.sanity_lead_minutes * 60,
        include_started_at=args.include_started_at or args.text,
    )
    if args.data_directory and (not args.runner or not args.data_directory.is_absolute()):
        raise StoreError("--data-directory requires --runner and an absolute directory")
    kind = None
    if args.observation:
        kind = args.observation.stem
        if kind not in SOURCES or args.observation.name != f"{kind}.json":
            raise StoreError("--observation requires a recognized source filename")
        if args.schedule_grace_minutes or args.sanity_lead_minutes:
            raise StoreError("observations do not contain plans or sanity")
        source = "observation:" + str(args.observation.absolute())
    elif args.runner:
        if not args.runner.is_absolute():
            raise StoreError("--runner requires an absolute executable path")
        source = "runner:" + json.dumps([str(args.runner), str(args.data_directory or "default")])
    elif args.file:
        source = "file:" + str(args.file.absolute())
    else:
        client, token = session(args.session)
        source = client.origin

    with checkpoint(args.state_dir, source, target) as queue:
        while True:
            now = datetime.now(timezone.utc)
            retry = queue.flush(now, send)
            error = "unavailable"
            snapshot = None
            try:
                if args.observation:
                    snapshot = read_observation(args.observation, kind)
                elif args.runner:
                    snapshot = await runner_status(args.runner, args.data_directory)
                elif args.file:
                    snapshot = read_snapshot(args.file)
                else:
                    snapshot = await client.status(token)
            except InvalidStatus:
                error = "invalid"
            except RemoteError as exc:
                if str(exc) in ("invalid_auth", "forbidden", "control_granted"):
                    error = "auth"
                elif str(exc) == "invalid_response":
                    error = "invalid"
            now = datetime.now(timezone.utc)
            queue.capture(snapshot, now, policy, error=error, kind=kind)
            if queue.state.failures:
                print(kind or "AutoMAA", error if snapshot is None else "stale", file=sys.stderr)
            if retry is None:
                retry = queue.flush(now, send)
            if retry is not None:
                print("Webhook delivery deferred, queue retained", file=sys.stderr)
            if args.once:
                return int(bool(queue.state.failures or queue.pending))
            await asyncio.sleep(args.interval)


async def run(args: argparse.Namespace) -> int:
    if args.command == "collect":
        return await collect.collect(args)
    if os.name == "nt" and args.command != "demo":
        raise StoreError("Windows supports collect and demo. Use macOS or Linux for delivery.")
    if args.command == "demo":
        demo(args.json)
    elif args.command == "pair":
        await pair(args)
    elif args.command == "logout":
        await logout(args.session)
    else:
        return await watch(args)
    return 0


def main() -> int:
    try:
        return asyncio.run(run(arguments()))
    except (RemoteError, StoreError) as error:
        print("automaa-watch", error, file=sys.stderr)
        return 2
    except (OSError, EOFError):
        print("automaa-watch local I/O error, check paths and permissions", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
