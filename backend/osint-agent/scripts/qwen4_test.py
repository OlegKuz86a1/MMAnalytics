"""Single process. Default mode reads the list of models only."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import dotenv_values

BASE = Path(__file__).resolve().parents[1]
PROFILE = BASE / "profiles/qwen4-test.env"
SNAPSHOT = "a10b43972bf95538bf22915afc84ee08"
SHA = "5c8d11b1b6917a0d5bcfcbadd772aee57dea1d479594c9d90094699736df0d48"


async def main(window, offline):
    os.environ.update(dotenv_values(PROFILE, interpolate=False))
    from osint_agent.main import app
    from osint_agent.market.providers.factory import get_llm_client
    from osint_agent.market.providers.local_llm import LocalLLM
    from osint_agent.research.interpretation import interpret_once, packet

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as api:
        report = (await api.get("/api/v2/research/" + SNAPSHOT)).raise_for_status().json()["report"]
    data, _ = packet(report)
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if digest != SHA:
        raise SystemExit("Тестовая выборка изменилась. Нужна проверка.")
    if offline:
        print(json.dumps(data, ensure_ascii=False))
        return
    sent = 0

    async def guard(request):
        nonlocal sent
        if request.method == "GET" and str(request.url) == url + "/models":
            return
        if (
            not window
            or sent
            or request.method != "POST"
            or str(request.url) != url + "/chat/completions"
        ):
            raise RuntimeError("Выход за лимит теста")
        if json.loads(request.content)["model"] != "qwen4":
            raise RuntimeError("Другая модель")
        sent += 1

    async with httpx.AsyncClient(
        timeout=150, trust_env=False, follow_redirects=False, event_hooks={"request": [guard]}
    ) as client:
        model = get_llm_client(local_http=client)
        if (
            not isinstance(model, LocalLLM)
            or model.settings.model != "qwen4"
            or model.settings.api_key
        ):
            raise SystemExit("Недопустимый профиль")
        url = model.settings.base_url
        if url not in {"http://127.0.0.1:18094/v1", "http://127.0.0.1:18095/v1"}:
            raise SystemExit("Нужен локальный туннель")
        response = await client.get(url + "/models", timeout=8)
        if not any(r.get("id") == "qwen4" for r in response.raise_for_status().json()["data"]):
            raise SystemExit("Нет qwen4")
        print("GET /v1/models: qwen4", flush=True)
        if not window:
            return
        directory = BASE / "data" / "qwen4-tests"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        dest = directory / (window + ".json")
        entry = dict(
            started_at=datetime.now(ZoneInfo("Europe/Moscow")).isoformat(),
            snapshot=SNAPSHOT,
            requested_model=model.settings.model,
            base_url=url,
            input_sha256=digest,
            ok=False,
        )
        with dest.open("x", encoding="utf-8") as file:
            json.dump(entry, file)
        start = time.monotonic()
        try:
            entry.update(await asyncio.wait_for(interpret_once(model, report), timeout=165))
        except Exception as exc:
            entry["error"] = type(exc).__name__
        finally:
            entry.update(posts=sent, seconds=round(time.monotonic() - start, 2))
            dest.write_text(json.dumps(entry, indent=2, ensure_ascii=False))
            print({k: v for k, v in entry.items() if k not in ("sections", "sources")})
        if not entry["ok"]:
            raise SystemExit(1)


if __name__ == "__main__":
    from datetime import date

    arg = argparse.ArgumentParser()
    mode = arg.add_mutually_exclusive_group()
    mode.add_argument("--approved-window", type=lambda s: date.fromisoformat(s).isoformat())
    mode.add_argument("--preview", action="store_true")
    args = arg.parse_args()
    if (
        args.approved_window
        and args.approved_window != datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
    ):
        raise SystemExit("Дата окна не совпадает")
    asyncio.run(main(args.approved_window, args.preview))
