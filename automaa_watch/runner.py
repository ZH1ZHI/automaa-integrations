"""Explicit same-Mac status source. Never search for or start a game."""

import asyncio
import json
import os
from contextlib import suppress
from pathlib import Path

from automaa_status import InvalidStatus, Snapshot, project
from automaa_status.remote import MAX_BYTES


async def _collect(process: asyncio.subprocess.Process) -> Snapshot:
    try:
        await process.stdout.readexactly(MAX_BYTES + 1)
    except asyncio.IncompleteReadError as stream:
        if await process.wait() != 0:
            raise InvalidStatus("Runner unavailable") from None
        try:
            return project(json.loads(stream.partial))
        except (RecursionError, ValueError):
            raise InvalidStatus("Invalid Runner output") from None
    raise InvalidStatus("Excessive Runner output")


async def runner_status(path: Path, directory: Path | None) -> Snapshot:
    args = [str(path), "--status"]
    if directory:
        args.extend(["--data-directory", str(directory)])
    env = {
        key: os.environ[key]
        for key in ("HOME", "CFFIXED_USER_HOME", "TMPDIR", "LANG")
        if key in os.environ
    }
    env["PATH"] = "/usr/bin:/bin"
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            return await asyncio.wait_for(_collect(proc), timeout=10)
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.communicate()
    except (OSError, asyncio.TimeoutError):
        raise InvalidStatus("Runner unavailable") from None
