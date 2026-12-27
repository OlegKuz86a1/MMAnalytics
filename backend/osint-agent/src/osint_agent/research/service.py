"""Development runner for public topics. No private documents or free-form queries."""

import json
import logging
import os
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from osint_agent.market.providers.exa_search import ExaSearchProvider
from osint_agent.market.providers.openalex import OpenAlexProvider
from osint_agent.market.providers.tavily_search import TavilySearchProvider
from osint_agent.market.research_budget import ResearchBudget
from osint_agent.research.collector import collect, plan
from osint_agent.research.evidence import analyze
from osint_agent.research.ops import OpsProvider
from osint_agent.research.patents import read_publications


class Topic(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    inn: str = ""
    company: str = ""
    domain: str = ""
    industry: str = ""
    brand: str = ""

    @field_validator("company", "brand", "industry")
    @classmethod
    def public_labels(cls, v):
        if not re.fullmatch(r"[а-яёА-ЯЁa-zA-Z0-9 -]{0,80}", v) or re.search(r"\d{6}", v):
            raise ValueError("Нужно открытое название компании или продукта")
        return v.strip()

    @field_validator("domain")
    @classmethod
    def site(cls, v):
        if v and not re.fullmatch(r"[a-z0-9-]+(?:[.][a-z0-9-]+)*[.][a-z]{2,}", v):
            raise ValueError("Нужно доменное имя сайта компании")
        return v

    ru: str = Field(min_length=2, max_length=110)
    en: str = Field(min_length=2, max_length=110)
    exclude: tuple[str, ...] = ()
    web: Literal["exa", "tavily", "split"] = "exa"
    queries: int = Field(default=14, ge=4, le=22)
    publications: int = Field(default=8, ge=0, le=16)

    @field_validator("ru", "en")
    @classmethod
    def terms(cls, v):
        if not re.fullmatch(r"[a-zA-Zа-яА-ЯёЁ0-9 ,()\-]+", v) or re.search(r"\d{6}", v):
            raise ValueError("Только открытые названия продуктов")
        return " ".join(v.split())

    @field_validator("exclude")
    @classmethod
    def domains(cls, v):
        if any(not re.fullmatch(r"[a-z0-9а-я.-]+\.[a-zа-я]{2,}", s) for s in v):
            raise ValueError("Нужен список доменов")
        return tuple(h.removeprefix("www.") for h in v)


def root():
    from osint_agent.fund_scope import current

    if scope := current.get():
        path = scope.repository.root / "research"
        if path.is_symlink():
            raise ValueError("Каталог исследований не может быть ссылкой")
        return path
    base = Path(
        os.getenv(
            "MMA_PUBLIC_RESEARCH_DIR",
            Path(__file__).resolve().parents[3] / "data" / "public-research",
        )
    )

    # Process configuration only. There is no client-supplied fund selector.
    fund = os.environ.get("MMA_PUBLIC_FUND")
    if fund is None:
        return base
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,59}", fund):
        raise ValueError("Некорректный код фонда")
    target = base / ".funds" / fund
    if target.parent.is_symlink() or target.is_symlink():
        raise ValueError("Каталог фонда не может быть ссылкой")
    return target


def library_path():
    return root() / "evidence.sqlite3"


def topics():
    p = root() / "topics.json"
    raw = json.loads(p.read_text()) if p.is_file() else {}
    for item in sorted((root() / ".companies").glob("ru-*.json")):
        if re.fullmatch(r"ru-[0-9]{10}-[0-9a-f]{12}", item.stem):
            raw[item.stem] = json.loads(item.read_text())
    for item in root().glob("tool-*/topic.json"):
        key = item.parent.name
        if (
            item.parent.is_symlink()
            or item.is_symlink()
            or key in raw
            or not re.fullmatch(
                r"tool-(?:competitors|technology|market|patents|radar)-[a-f0-9]{24}", key
            )
        ):
            continue
        try:
            spec = Topic.model_validate_json(item.read_text())
            if not spec.inn and not spec.company:
                raw[key] = spec.model_dump()
        except (ValueError, OSError):
            continue
    return {
        key: Topic.model_validate(v)
        for key, v in raw.items()
        if re.fullmatch("[a-z0-9_-]{1,60}", key)
    }


def save(key, run_id, report):
    directory = root()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = directory / key
    folder.mkdir(parents=True, exist_ok=True)
    result = {
        **report,
        "id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    # Publish atomically and never replace a version already cited in a memo.
    with NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8") as tmp:
        json.dump(result, tmp, ensure_ascii=False)
        tmp.flush()
        os.link(tmp.name, folder / (run_id + ".json"))
    if result.get("sections"):
        from .library import index

        try:
            index(library_path(), result)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            logging.getLogger(__name__).warning("Версия сохранена без индекса открытых материалов")
    return result


def credentials():
    return {
        name: os.environ.get("MMA_PUBLIC_" + name) or os.environ.get(name, "")
        for name in (
            "CHECKO_API_KEY",
            "EXA_API_KEY",
            "TAVILY_API_KEY",
            "OPENALEX_API_KEY",
            "EPO_OPS_TOKEN",
        )
    }


def register_tool(key, topic):
    if not re.fullmatch(r"tool-(?:competitors|technology|market|patents|radar)-[a-f0-9]{24}", key):
        raise ValueError("Неверная тема")
    folder = root() / key
    if folder.is_symlink() or (folder / "topic.json").is_symlink():
        raise ValueError("Недопустимый каталог")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as tmp:
        tmp.write(topic.model_dump_json())
    os.replace(tmp.name, folder / "topic.json")


async def run(t, stage, *, keys=None, transport=None, approved_requests=None, proxy=None):
    # Requests are limited to an approved registry entry or a confirmed public plan.
    keys = credentials() if keys is None else keys
    if t.company:
        from .deep import run_deep

        return await run_deep(t, stage, keys=keys, transport=transport)
    cutoff = date.today()
    budget = ResearchBudget(
        max_search_queries=t.queries, max_document_reads=t.publications, max_seconds=130
    )
    mounts = None
    if proxy and transport is None:
        mounts = {
            host: httpx.AsyncHTTPTransport(proxy=proxy, trust_env=False)
            for host in ("https://api.exa.ai", "https://api.tavily.com")
        }
    async with httpx.AsyncClient(
        timeout=20, trust_env=False, transport=transport, mounts=mounts
    ) as client:
        exa = ExaSearchProvider(api_key=keys.get("EXA_API_KEY", ""), client=client)
        tavily = TavilySearchProvider(
            api_key=keys.get("TAVILY_API_KEY", ""), search_depth="basic", client=client
        )
        sources = {}
        if keys.get("ROSPATENT") and approved_requests:
            from .rospatent import Rospatent
            sources["rospatent"] = Rospatent(client, keys.get("ROSPATENT_TOKEN", ""))
        if keys.get("OPENALEX_API_KEY"):
            sources["science"] = OpenAlexProvider(api_key=keys["OPENALEX_API_KEY"], client=client)
        if keys.get("EPO_OPS_TOKEN"):
            sources["ops"] = OpsProvider(keys["EPO_OPS_TOKEN"], client)
        for lang in ("ru", "en"):
            web = tavily if t.web == "tavily" or (t.web == "split" and lang == "ru") else exa
            if web.api_key:
                sources[("web", lang)] = web
        permitted = set()
        for req in approved_requests if approved_requests is not None else plan(t.ru, t.en, cutoff):
            channel = (req.channel, req.lang) if req.channel == "web" else req.channel
            if channel in sources:
                permitted.add((sources[channel].name, req))

        def allow(name, req):
            if (name, req) not in permitted:
                return False
            permitted.remove((name, req))
            return True

        stage("search")
        data = await collect(
            t.ru,
            t.en,
            cutoff,
            sources,
            budget,
            allow=allow,
            recent_science=True,
            approved_requests=approved_requests,
        )
        if not data["leads"] and not any(
            e["status"] in ("ok", "empty", "partial") for e in data["attempts"]
        ):
            raise RuntimeError("no_channels")
        data.update(ru=t.ru, en=t.en)
        stage("publications")
        docs = (
            await read_publications(data, client, budget, t.publications) if t.publications else {}
        )
        stage("analysis")
        data["budget"] = budget.snapshot()
        return analyze(data, docs, exclude=t.exclude)
