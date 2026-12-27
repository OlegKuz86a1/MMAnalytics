"""Private SSH stream socket. Only the laptop owns the Cloud.ru credential."""

import asyncio
import json
import os
import stat
from contextlib import suppress
from pathlib import Path

from .. import analysis_profile as profile
from . import gigachat
from .project_form import fingerprint

VERSION = fingerprint(
    [gigachat.TOPICS, gigachat.STATES, gigachat.ORIGINS, gigachat.TASK, gigachat.ITEM]
)
OFFLINE = {"error": "offline"}


def _private(path):
    if not path.is_absolute():
        return False
    parent = path.parent.lstat()
    return (
        stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.getuid() and not parent.st_mode & 0o077
    )


async def _call(path, codes):
    if not _private(path):
        return OFFLINE
    st = path.lstat()
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
        return OFFLINE
    reader, writer = await asyncio.open_unix_connection(str(path))
    try:
        packet = json.dumps([VERSION, codes], separators=(",", ":"), allow_nan=False)
        writer.write(packet.encode() + b"\n")
        await writer.drain()
        reply = json.loads(await reader.readline())
        if not isinstance(reply, dict):
            return OFFLINE
        if codes is None:
            return {"ready": reply.get("ready") is True}
        if isinstance(reply.get("answers"), dict):
            return {"answers": reply["answers"]}
        return {"error": reply.get("error") or "service"}
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()


async def exchange(codes):
    if codes is not None:
        if not profile.cloud():
            return {"error": "disabled"}
        gigachat._request(codes)
    try:
        return await asyncio.wait_for(
            _call(Path(profile.relay_path()), codes), timeout=3 if codes is None else 360
        )
    except (OSError, ValueError, asyncio.TimeoutError):
        return OFFLINE


async def handle(reader, writer):
    try:
        version, codes = json.loads(await asyncio.wait_for(reader.readline(), timeout=6))
        if version != VERSION:
            reply = OFFLINE
        elif codes is None:
            reply = {"ready": bool(profile.key())}
        else:
            # Always rebuild the prompt here. The other end cannot set URL, model or messages.
            reply = await gigachat._complete(codes)
        writer.write(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
        await writer.drain()
    except (TypeError, ValueError, OSError, asyncio.TimeoutError, RecursionError):
        pass
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()


async def serve():
    path = Path(os.environ["MMA_GIGACHAT_LISTEN"])
    if not _private(path) or not profile.key() or profile.relay_path():
        raise RuntimeError("Проверьте закрытый каталог и локальный ключ GigaChat.")
    os.umask(0o077)
    async with await asyncio.start_unix_server(handle, str(path), limit=8192) as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
