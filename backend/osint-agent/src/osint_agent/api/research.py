"""Local public research. Only server-approved topics, no access to deal data."""

import asyncio
import json
import logging
import os
import re
import uuid
from datetime import date
from ipaddress import ip_address
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from osint_agent import event_log, fund_scope
from osint_agent.research import independent
from osint_agent.research import russian as ru
from osint_agent.research.service import credentials, register_tool, root, run, save, topics
from osint_agent.research.standalone import Section, archive


async def local(request: Request):
    if request.scope.get("mma_private_gateway") is True:
        return
    try:
        ok = request.client and ip_address(request.client.host).is_loopback
    except ValueError:
        ok = False
    if not ok or request.url.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise HTTPException(403, "Только локальная проверка")
    origin = request.headers.get("origin")
    if origin and origin not in (
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        str(request.base_url).rstrip("/"),
    ):
        raise HTTPException(403, "Недопустимый источник")


router = APIRouter(
    prefix="/api/v2/research", tags=["public-research"], dependencies=[Depends(local)]
)
jobs = {}
tasks = set()
_by_fund = {}


def active_jobs():
    scope = fund_scope.current.get()
    if scope is None:
        return jobs
    return _by_fund.setdefault(scope.repository.root, {})


def task_name(rid):
    scope = fund_scope.current.get()
    return f"{scope.fund_id}/{rid}" if scope else rid


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str


def versions(key):
    folder = root() / key
    for p in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True):
        if len(p.stem) == 32 and all(c in "abcdef0123456789" for c in p.stem):
            yield p


def standalone_registry(request: Request) -> bool:
    return getattr(request.app.state, "standalone_registry", False)


RegistryMode = Annotated[bool, Depends(standalone_registry)]


@router.get("")
async def catalog(legacy: RegistryMode = False):
    return [
        {
            "key": key,
            "ru": topic.ru,
            "company": topic.company,
            "inn": topic.inn,
            "industry": topic.industry,
            "en": topic.en,
            "queries": 34 if topic.inn else topic.queries,
            "versions": [p.stem for p in versions(key)],
            "running": next(
                (
                    k
                    for k, j in active_jobs().items()
                    if j["key"] == key and j["state"] == "running"
                ),
                None,
            ),
            "enabled": os.getenv("MMA_PUBLIC_LIVE") == "1"
            and (legacy or not topic.inn)
            and not key.startswith("tool-"),
            "allow_inn": legacy and os.getenv("MMA_PUBLIC_LIVE") == "1",
        }
        for key, topic in topics().items()
    ]


def resolve_product(key):
    """Only accept a position in an existing version inside the server's own fund."""
    m = re.fullmatch(r"product-([a-f0-9]{32})-([0-3])", key)
    if not m:
        return None, None
    for folder, t in topics().items():
        path = root() / folder / (m[1] + ".json")
        if not t.inn or not path.is_file():
            continue
        data = json.loads(path.read_text())
        deep = data["deep"]
        rows = deep["products"]
        if (
            data["id"] != m[1]
            or t.inn != deep["identity"]["inn"]
            or t.domain != deep["identity"]["domain"]
            or int(m[2]) >= len(rows)
        ):
            break
        return ru.make_topic(deep["identity"], rows[int(m[2])]), rows
    raise HTTPException(422, "Продукт отсутствует в этой версии.")


@event_log.tracked("report.generate", "research.public", project_arg=2)
async def worker(key, topic, rid, products=None, approved=None):
    job = active_jobs()[rid]
    try:
        if approved:
            requests, keys, proxy, preview = approved
            report = await asyncio.wait_for(
                run(
                    topic,
                    lambda stage: job.update(stage=stage),
                    keys=keys,
                    approved_requests=requests,
                    proxy=proxy,
                ),
                timeout=160,
            )
            register_tool(key, topic)
            report["public_search"] = preview
        elif topic is None or topic.inn:
            inn = topic.inn if topic else key[4:]
            actual, report = await asyncio.wait_for(
                ru.run_inn(
                    inn,
                    lambda stage: job.update(stage=stage),
                    keys=credentials(),
                    requested=topic,
                    **({"saved_products": products} if products else {}),
                ),
                timeout=420,
            )
            key = ru.key_for(actual)
            ru.remember(actual)
            if report.get("deep", {}).get("identity"):
                from osint_agent.research.industry import supplement

                job.update(stage="industry")
                try:
                    report["industry"] = await asyncio.wait_for(
                        supplement(actual, report, credentials()), timeout=155
                    )
                except Exception as exc:
                    logging.getLogger(__name__).warning("Industry addendum: %s", type(exc).__name__)
                    report["industry"] = {
                        "error": "timeout"
                        if isinstance(exc, asyncio.TimeoutError)
                        else "unavailable"
                    }
        else:
            report = await run(topic, lambda stage: job.update(stage=stage))
        save(key, rid, report)
        job.update(state="partial", stage="done")
    except asyncio.CancelledError:
        job.update(state="cancelled")
        raise
    except ru.IdentityError as exc:
        event_log.failed(exc)
        job.update(state="error", stage="failed", message=str(exc))
    except (httpx.HTTPError, TimeoutError, asyncio.TimeoutError) as exc:
        event_log.failed(exc)
        job.update(
            state="error",
            stage="failed",
            message="Нет ответа от источника. Прежние версии сохранены.",
        )
    except Exception as exc:
        event_log.failed(exc)
        job.update(state="error", stage="failed")


@router.post("", status_code=202)
async def create(
    body: Start, idempotency_key: Annotated[uuid.UUID, Header()], legacy: RegistryMode = False
):
    if os.getenv("MMA_PUBLIC_LIVE") != "1":
        raise HTTPException(503, "Новые поиски отключены")
    if not legacy and body.topic.startswith(("inn-", "product-")):
        raise HTTPException(403, "Сверка с Чеко доступна в анализе входящих документов.")
    if body.topic.startswith("tool-"):
        raise HTTPException(403, "Подтвердите запросы в разделе инструментов.")
    product, products = resolve_product(body.topic)
    topic = product or topics().get(body.topic)
    if topic is None and not (body.topic.startswith("inn-") and ru.legal(body.topic[4:])):
        raise HTTPException(
            422, "Нужна согласованная тема или действительный ИНН юрлица из 10 цифр."
        )
    if not legacy and (topic is None or topic.inn):
        raise HTTPException(403, "Сверка с Чеко доступна в анализе входящих документов.")
    if (topic is None or topic.inn) and not credentials().get("CHECKO_API_KEY"):
        raise HTTPException(503, "Не настроено подключение Checko.")
    if not any(
        credentials().get(k)
        for k in (
            {
                "exa": ["EXA_API_KEY"],
                "tavily": ["TAVILY_API_KEY"],
                "split": ["EXA_API_KEY", "TAVILY_API_KEY"],
            }[topic.web if topic else "split"]
        )
    ):
        raise HTTPException(503, "Нет ключа выбранного поискового сервиса")
    return schedule(idempotency_key.hex, body.topic, topic, product, products)


@router.get("/independent/options")
async def public_options():
    keys = independent.connections()
    return dict(
        enabled=bool(keys.get("EXA_API_KEY") or keys.get("TAVILY_API_KEY")),
        science=bool(keys.get("OPENALEX_API_KEY")),
        ops=bool(keys.get("EPO_OPS_TOKEN")),
        rospatent=bool(keys.get("ROSPATENT")),
        running={
            job["key"].split("-")[1]: rid
            for rid, job in active_jobs().items()
            if job["state"] == "running" and job["key"].startswith("tool-")
        },
    )


def preview_query(body):
    keys = independent.connections()
    try:
        key, topic, requests, preview = independent.prepare(body, keys)
    except ValueError:
        raise HTTPException(
            422,
            "Укажите до восьми общих терминов на каждом языке. "
            "Исключите имена, контакты, реквизиты и условия сделки.",
        ) from None
    except RuntimeError as err:
        raise HTTPException(503, str(err)) from None
    return key, topic, requests, preview, keys


@router.post("/independent/preview")
async def public_preview(body: independent.PublicTopic):
    return preview_query(body)[3]


@router.post("/independent/start", status_code=202)
async def public_start(
    body: independent.ConfirmedTopic, idempotency_key: Annotated[uuid.UUID, Header()]
):
    from osint_agent.pitchdeck.verification import search_proxy

    key, topic, requests, preview, keys = preview_query(body)
    if body.preview != preview["preview"]:
        raise HTTPException(409, "Список запросов изменился. Проверьте его повторно.")
    try:
        proxy = search_proxy()
    except (ValueError, httpx.InvalidURL):
        raise HTTPException(503, "Проверьте настройки сервера поиска.") from None
    return schedule(idempotency_key.hex, key, topic, approved=(requests, keys, proxy, preview))


def schedule(rid, requested_key, topic, product=None, products=None, approved=None):
    local_jobs = active_jobs()
    if rid in local_jobs:
        if local_jobs[rid]["key"] != requested_key:
            raise HTTPException(409, "Номер запроса занят")
        return {"run_id": rid}
    for key in topics():
        if (root() / key / (rid + ".json")).is_file():
            if (
                key != requested_key
                and not (product and key == ru.key_for(product))
                and not (
                    requested_key.startswith("inn-")
                    and re.fullmatch(r"ru-" + re.escape(requested_key[4:]) + r"-[a-f0-9]{12}", key)
                )
            ):
                raise HTTPException(409, "Номер запроса занят")
            return {"run_id": rid}
    # The process limit still applies across funds. Never reveal another fund's request.
    all_jobs = [v for group in (jobs, *_by_fund.values()) for v in group.values()]
    if any(v["state"] == "running" for v in all_jobs):
        raise HTTPException(429, "Уже идёт исследование")
    if sum(v["day"] == date.today() for v in all_jobs) >= 10:
        raise HTTPException(429, "Лимит запусков процесса на сегодня")
    local_jobs[rid] = dict(key=requested_key, state="running", stage="queue", day=date.today())
    event_log.bind_project(rid)
    event_log.emit("report.generate", "research.public", "queued")
    task = asyncio.create_task(
        worker(requested_key, topic, rid, products, approved), name=task_name(rid)
    )
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return {"run_id": rid}


@router.get("/industry/search")
async def industry_search(q: str):
    from osint_agent.research.industry_knowledge import lookup

    if len(q) > 100 or not re.search("[а-яёА-ЯЁa-zA-Z0-9]{2}", q) or len(q.split()) > 8:
        raise HTTPException(422, "Введите от двух символов до восьми слов.")
    try:
        rows = await asyncio.wait_for(asyncio.to_thread(lookup, q), timeout=8)
    except Exception:
        rows = None
    if rows is None:
        raise HTTPException(503, "Нет связи с базой отраслевых публикаций.")
    return {"rows": rows}


@router.get("/archive/{section}")
def archive_search(section: Section, version: uuid.UUID | None = None):
    return archive(section, (versions(key) for key in topics()), version.hex if version else None)


@router.get("/{rid}")
async def status(rid: uuid.UUID):
    for key in topics():
        p = root() / key / (rid.hex + ".json")
        if p.is_file():
            from osint_agent.research.deep import present
            from osint_agent.research.industry import include

            return dict(
                state="partial", stage="done", report=present(include(json.loads(p.read_text())))
            )
    if os.getenv("MMA_FUND_DIRECTORY"):
        from .transfers import snapshot

        if (saved := snapshot(rid.hex)) is not None:
            from osint_agent.research.deep import present
            from osint_agent.research.industry import include

            return dict(state="partial", stage="done", report=present(include(saved)))
    if rid.hex in active_jobs():
        return active_jobs()[rid.hex]
    raise HTTPException(404, "Исследование не найдено")


@router.post("/{rid}/cancel")
async def cancel(rid: uuid.UUID):
    for t in tasks:
        if t.get_name() == task_name(rid.hex) and rid.hex in active_jobs() and not t.done():
            t.cancel()
            active_jobs()[rid.hex]["state"] = "cancelled"
            return {"state": "cancelled"}
    raise HTTPException(409, "Запуск уже завершён")


@router.get("/{rid}/review")
async def review_snapshot(rid: uuid.UUID):
    from osint_agent.research import review

    try:
        return review.view(review.snapshot(rid))
    except FileNotFoundError:
        raise HTTPException(404, "Исследование не найдено") from None
    except review.ReviewUnavailable as e:
        raise HTTPException(409, str(e)) from None


@router.post("/{rid}/review")
async def select_evidence(rid: uuid.UUID, request: Request):
    return await _generate(rid, request, False)


@router.post("/{rid}/memo")
async def analytical_memo(rid: uuid.UUID, request: Request):
    return await _generate(rid, request, True)


async def _generate(rid, request, analytical):
    from osint_agent.research import review

    if request.headers.get("X-MMA-Review") != "confirm" or await request.body():
        raise HTTPException(422, "Разрешён только запрос по выбранной версии без входного текста.")
    try:
        return await review.generate(review.snapshot(rid), analytical=analytical)
    except FileNotFoundError:
        raise HTTPException(404, "Исследование не найдено") from None
    except review.ReviewUnavailable as e:
        raise HTTPException(409, str(e)) from None
