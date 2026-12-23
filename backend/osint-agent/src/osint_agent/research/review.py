"""Single-use approval for a local, public, version-specific run. No automatic generation."""

import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import dotenv_values

from osint_agent.market.providers.factory import get_llm_client
from osint_agent.market.providers.local_llm import LocalLLMSettings
from osint_agent.pitchdeck.private import workspace_inference
from osint_agent.research import memo
from osint_agent.research.grounding import VERSION, catalog, digest, validate
from osint_agent.research.interpretation import interpret_once
from osint_agent.research.service import root, topics


class ReviewUnavailable(Exception):  # noqa: N818 - existing public exception
    pass


def profile():
    if url := workspace_inference():
        return LocalLLMSettings(model="qwen4", base_url=url, max_tokens=300, timeout_s=150)
    path = Path(__file__).resolve().parents[3] / "profiles/qwen4-test.env"
    cfg = dotenv_values(path, interpolate=False)
    if (
        cfg.get("LLM_PROVIDER") != "local"
        or cfg.get("LLM_MODEL") != "qwen4"
        or cfg.get("LLM_BASE_URL")
        not in {
            "http://127.0.0.1:8090/v1",
            "http://127.0.0.1:18094/v1",
            "http://127.0.0.1:18095/v1",
        }
    ):
        raise ReviewUnavailable("Проверьте локальный профиль модели.")
    return LocalLLMSettings(
        model="qwen4", base_url=cfg["LLM_BASE_URL"], max_tokens=300, temperature=0, timeout_s=150
    )


def snapshot(rid):
    for topic in topics():
        file = root() / topic / (rid.hex + ".json")
        if file.is_file():
            report = json.loads(file.read_text())
            if report.get("id") != rid.hex:
                raise ReviewUnavailable("Номер версии не совпадает.")
            return report
    raise FileNotFoundError


def folder():
    return root().parent / ("." + root().name + "-review")


def proof(report):
    return digest([VERSION, report["id"], report["cutoff"], report["ru"], catalog(report)])


def cache_file(report):
    return folder() / (proof(report) + ".json")


def approve(report, *, analytical=False):
    """Called from a terminal only. Approval is bound to the exact evidence and expires."""
    if not any((memo.make_sources(report) if analytical else catalog(report)).values()):
        raise ReviewUnavailable("Нет оснований для проверки.")
    if (memo_file(report) if analytical else cache_file(report)).exists():
        raise ReviewUnavailable("Проверка уже сохранена.")
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder() / "window"
    if path.exists() and json.loads(path.read_text())["expires"] > time.time():
        raise ReviewUnavailable("Предыдущее окно ещё открыто.")
    tmp = folder() / uuid.uuid4().hex
    tmp.write_text(
        json.dumps(
            dict(
                proof=memo.fingerprint(report) if analytical else proof(report),
                expires=time.time() + 300,
                base=profile().base_url,
            )
        )
    )
    tmp.replace(path)


def window(report, *, analytical=False):
    try:
        slot = json.loads((folder() / "window").read_text())
        if (
            slot["proof"] == (memo.fingerprint(report) if analytical else proof(report))
            and slot["base"] == profile().base_url
            and 170 < slot["expires"] - time.time() <= 300
        ):
            return slot
    except (OSError, ValueError, KeyError, TypeError, ReviewUnavailable):
        pass
    return None


def legacy_rejected(report):
    """Previous free-form test output has no claim-level provenance. Do not serve its text."""
    if "MMA_PUBLIC_FUND" in os.environ:
        return False
    for p in (root().parent / "qwen4-tests").glob("*.json"):
        try:
            row = json.loads(p.read_text())
            if (
                row.get("ok")
                and row.get("snapshot") == report["id"]
                and row.get("requested_model") == "qwen4"
                and isinstance(row.get("sections"), dict)
                and any(isinstance(v, str) for v in row["sections"].values())
            ):
                return True
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return False


def memo_file(report):
    return folder() / ("memo-" + memo.fingerprint(report) + ".json")


def read_memo(report):
    path = memo_file(report)
    if path.exists():
        try:
            row = json.loads(path.read_text())
            if row.pop("checksum") == digest(row):
                return memo.display(report, row)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
    return memo.display(report)


def view(report):
    cards = catalog(report)
    cache = cache_file(report)
    choices = None
    timestamp = None
    if cache.exists():
        try:
            row = json.loads(cache.read_text())
            if (
                row["proof"] == proof(report)
                and row["snapshot"] == report["id"]
                and isinstance(row["choices"], dict)
            ):
                timestamp = row["created_at"]
                choices = row["choices"]
        except (OSError, KeyError, ValueError, TypeError):
            pass
    sections = validate(cards, choices)
    return dict(
        snapshot=report["id"],
        memo=read_memo(report),
        deep=bool(report.get("deep")),
        memo_enabled=bool(window(report, analytical=True)),
        sections=sections,
        version=VERSION,
        created_at=timestamp,
        linked=sum(v["state"] == "linked" for v in sections.values()),
        enabled=choices is None and bool(window(report)),
        generated=choices is not None,
        legacy_rejected=legacy_rejected(report),
    )


async def generate(report, *, analytical=False):
    if (read_memo(report) if analytical else view(report))["generated"]:
        return view(report)
    slot = window(report, analytical=analytical)
    if not slot:
        raise ReviewUnavailable("Нет согласованного окна для этой версии. Запрос не отправлен.")
    settings = profile()
    if settings.base_url != slot["base"]:
        raise ReviewUnavailable("Профиль изменён.")
    async with httpx.AsyncClient(timeout=150, trust_env=False, follow_redirects=False) as client:
        try:
            advertised = (
                (await client.get(settings.base_url + "/models", timeout=5))
                .raise_for_status()
                .json()
            )
            if not any(r.get("id") == "qwen4" for r in advertised["data"]):
                raise ReviewUnavailable("Стенд не подтвердил qwen4.")
        except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
            raise ReviewUnavailable("Стенд недоступен. Исследование сохранено.") from None
        # Atomic rename before POST prevents duplicate sends even on overlapping clicks.
        consumed = folder() / ("used-" + uuid.uuid4().hex)
        try:
            (folder() / "window").rename(consumed)
        except FileNotFoundError:
            raise ReviewUnavailable("Окно уже использовано.") from None
        if json.loads(consumed.read_text()) != slot or slot["expires"] - time.time() <= 165:
            raise ReviewUnavailable("Окно изменилось или истекло.")
        if analytical:
            settings.max_tokens = 1350
        model = get_llm_client(local_http=client, local_profile=settings)
        started = time.monotonic()
        try:
            result = await asyncio.wait_for(
                memo.compose(model, report) if analytical else interpret_once(model, report),
                timeout=165,
            )
        except (
            asyncio.TimeoutError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ):
            raise ReviewUnavailable("Ответ не удалось проверить. Автоповтор отключён.") from None
    if analytical:
        record = dict(
            snapshot=report["id"],
            proof=memo.fingerprint(report),
            model="qwen4",
            version=memo.VERSION,
            created_at=datetime.now(timezone.utc).isoformat(),
            seconds=round(time.monotonic() - started, 2),
            **result,
        )
        record["checksum"] = digest(record)
        tmp = folder() / uuid.uuid4().hex
        tmp.write_text(json.dumps(record, ensure_ascii=False))
        tmp.replace(memo_file(report))
        return view(report)
    if not result["ok"]:
        raise ReviewUnavailable("Не получен проверяемый ответ. Автоповтор отключён.")
    record = dict(
        snapshot=report["id"],
        proof=proof(report),
        model="qwen4",
        version=VERSION,
        created_at=datetime.now(timezone.utc).isoformat(),
        seconds=round(time.monotonic() - started, 2),
        choices=result["choices"],
        prompt_tokens=result["prompt_tokens"],
        completion_tokens=result["completion_tokens"],
    )
    tmp = folder() / uuid.uuid4().hex
    tmp.write_text(json.dumps(record, ensure_ascii=False))
    tmp.replace(cache_file(report))
    return view(report)
