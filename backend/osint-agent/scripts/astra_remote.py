"""One private SSH session per experiment. No network listener or transferred logins."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from osint_agent.pitchdeck import documents, verification
from osint_agent.pitchdeck.llm import LocalLLMError
from scripts.astra_codex import MODEL, AstraClient, codex_call
from scripts.astra_deck_test import run_deck

REMOTE = (
    "cd ~/apps/mma-harness && exec systemd-run --user --pipe --wait --collect -q "
    '-p "WorkingDirectory=$PWD/astra-test" -p "EnvironmentFile=$PWD/runtime.env" '
    '-p "EnvironmentFile=$PWD/mma2/workspace.env" -p UMask=0077 '
    '"$PWD/.venv/bin/python" -u -m scripts.astra_remote --worker'
)


def frame(message):
    return json.dumps(message, ensure_ascii=False).encode() + b"\n"


async def worker():
    # Keep application output separate from the machine-readable stdout channel.
    wire = sys.stdout.buffer
    sys.stdout = sys.stderr
    ready = bool(os.getenv("MMA_DECK_AUTO") == "1" and all(verification.credentials().values()))
    wire.write(frame(dict(event="ready", configured=ready, model=MODEL)))
    wire.flush()
    request = json.loads(sys.stdin.buffer.readline())
    if request["action"] == "check":
        return
    if not ready or request["action"] != "analyze":
        raise ValueError()
    content = base64.b64decode(request["content"], validate=True)
    if len(content) > documents.MAX_FILE or request["suffix"] not in (".pdf", ".pptx"):
        raise ValueError()
    lock = asyncio.Lock()

    async def remote_call(prompt, schema):
        # One request at a time. Never reuse an interrupted reply for another question.
        async with lock:
            wire.write(frame(dict(event="inference", prompt=prompt, schema=schema)))
            wire.flush()
            reply = asyncio.create_task(asyncio.to_thread(sys.stdin.buffer.readline))
            try:
                line = await asyncio.shield(reply)
            except asyncio.CancelledError:
                await reply  # discard the reply before releasing the channel
                raise
            if not line:
                raise LocalLLMError("llm_unavailable", "Соединение с Codex закрыто.")
            return json.loads(line)

    client = AstraClient(max_calls=request["limit"], invoke=remote_call)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ("deck" + request["suffix"])
        path.write_bytes(content)
        meta = await run_deck(client, path, request["sha"], Path("results"))
    wire.write(
        frame(
            dict(
                event="done",
                result=meta,
                completed=client.completed,
                input_tokens=client.input_tokens,
                output_tokens=client.output_tokens,
            )
        )
    )
    wire.flush()


async def exchange(reader, writer, request, invoke=codex_call):
    ready = json.loads(await asyncio.wait_for(reader.readline(), timeout=25))
    if ready != dict(event="ready", configured=True, model=MODEL):
        raise ValueError("Нет готового тестового профиля на сервере моделей.")
    writer.write(frame(request))
    await writer.drain()
    if request["action"] == "check":
        return ready
    calls = 0
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout=650)
        if not line:
            raise ValueError("Сервер прервал проверку.")
        row = json.loads(line)
        if row["event"] == "done":
            return row
        if row["event"] != "inference" or calls >= request["limit"]:
            raise ValueError("Недопустимый запрос от сервера.")
        calls += 1
        events = await invoke(row["prompt"], row["schema"])
        writer.write(frame(events))
        await writer.drain()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true", help="Только доступность профиля")
    modes.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--public-deck", type=Path)
    parser.add_argument("--approved-sha256")
    parser.add_argument("--max-calls", type=int)
    args = parser.parse_args()
    if args.worker:
        await worker()
        return
    request = {"action": "check"}
    if args.public_deck:
        path = args.public_deck
        if (
            not args.max_calls
            or not 1 <= args.max_calls <= 500
            or path.suffix.lower() not in (".pdf", ".pptx")
            or path.stat().st_size > documents.MAX_FILE
        ):
            parser.error("Нужны PDF или PPTX до 25 МБ и --max-calls от 1 до 500.")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != args.approved_sha256:
            parser.error("Нужен --approved-sha256 именно этого документа.")
        request = dict(
            action="analyze",
            limit=args.max_calls,
            sha=args.approved_sha256,
            suffix=path.suffix.lower(),
            content=base64.b64encode(content).decode(),
        )
    proc = await asyncio.create_subprocess_exec(
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=7",
        "--",
        os.getenv("MMA_MODEL_SSH", "mma-models"),
        REMOTE,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=2**20,
    )
    try:
        result = await exchange(proc.stdout, proc.stdin, request)
        proc.stdin.close()
        if await asyncio.wait_for(proc.wait(), timeout=15):
            raise ValueError("Ошибка завершения теста.")
        print(json.dumps(result, ensure_ascii=False))
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        asyncio.run(main())
    except (ValueError, LocalLLMError, OSError, asyncio.TimeoutError) as error:
        raise SystemExit("Тест остановлен. " + type(error).__name__) from None
