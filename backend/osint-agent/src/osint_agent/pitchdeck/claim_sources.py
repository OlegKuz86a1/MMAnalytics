"""Public search only by already approved domain and sector. No deck quotes in queries."""

import asyncio
import re
from datetime import date

import httpx

from ..research import competitors, deep, industry_reader
from . import independent_sources as outside
from . import matrix_search, verification
from .intelligence import domain


def queries(host, topic):
    if (
        not re.fullmatch(r"[a-z0-9.-]{4,95}", host)
        or not matrix_search.allowed("https://" + host + "/", host)
        or not outside.PUBLIC.fullmatch(topic)
        or competitors.PRIVATE.search(topic)
    ):
        return []
    label = host.split(".")[0]
    return [
        ("ru", f'"{label}" {topic} внедрение испытания результаты заказчик -site:{host}'),
        ("en", f'"{label}" {topic} клиенты производство применение результаты -site:{host}'),
        ("ru", f'"{label}" {topic} сертификат реестр регистрация продукция'),
        ("ru", f'"{label}" {topic} стоимость сравнение аналогов цены условия поставки'),
        ("ru", f"site:{host} {topic} продукты проекты заказчики условия"),
    ]


def own(rec):
    profile = (rec.get("verification") or {}).get("profile") or {}
    return (profile.get("domain") or "").lower().removeprefix("www.")


def sector_queries(rec):
    """No company identifiers, only a category checked against the original text."""
    from . import discovery

    info = rec.get("_sector") or {}
    raw = info.get("profile") or {}
    if not all(isinstance(raw.get(k), str) for k in ("ru", "en", "brand", "quote")):
        return []
    if not (rec.get("result") or {}).get("slides"):
        return []
    valid = discovery.safe_topic(raw, discovery.local_text(rec))
    if not valid or any(competitors.PRIVATE.search(valid[x]) for x in ("ru", "en")):
        return []
    return [
        ("ru", valid["ru"] + " результаты испытаний заказчик поставщики отраслевой обзор"),
        ("ru_exa", valid["ru"] + " акт внедрения отраслевое исследование реальные поставки"),
        ("en", valid["en"] + " customer deployment independent testing results"),
    ]


async def collect(rec, intel, progress):
    host = own(rec)
    keys = verification.credentials()
    plan = (
        queries(host, intel.get("topic") or "")
        if keys.get("TAVILY_API_KEY") or keys.get("EXA_API_KEY")
        else []
    )
    # A missing website should not disable independent research. Only use the
    # registry's public company title and the validated public product category.
    if not plan and not host and (keys.get("TAVILY_API_KEY") or keys.get("EXA_API_KEY")):
        v = rec.get("verification") or {}
        title = re.sub(r"^(?:ООО|АО|ОАО|ПАО|ЗАО)\s+", "", v.get("company") or "", flags=re.I)
        title = title.strip(' «»"')
        topic = intel.get("topic") or ""
        if (
            v.get("registry") == "https://checko.ru/company/" + str(v.get("ogrn") or "")
            and re.fullmatch(r"[а-яёa-z -]{4,55}", title, re.I)
            and outside.PUBLIC.fullmatch(topic)
            and not competitors.PRIVATE.search(topic + " " + title)
        ):
            plan = [
                ("ru", f'"{title}" {topic} внедрение заказчик'),
                ("en", f'"{title}" {topic} результаты испытаний'),
            ]
    scoped = bool(plan)
    if not plan and (keys.get("TAVILY_API_KEY") or keys.get("EXA_API_KEY")):
        plan = sector_queries(rec)
    progress("Ищу внешние источники для проверки заявлений проекта")
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        proxy=verification.search_proxy(), trust_env=False, timeout=10
    ) as client:

        async def task(lang, q):
            async with gate:
                return await deep.fetch(client, keys, lang if keys.get("EXA_API_KEY") else "ru", q)

        results = await asyncio.gather(*(task(*q) for q in plan), return_exceptions=True)
    links = {}
    for result in results:
        if not isinstance(result, dict):
            continue
        n = 0
        for hit in result.get("items", []):
            addr = outside.clean(hit.get("url") or "")
            h = domain(addr)
            if not addr or h in outside.DIRECTORIES or addr in links:
                continue
            if list(links.values()).count(h) >= 3:
                continue
            links[addr] = h
            n += 1
            if n == 4:
                break
    gate = asyncio.Semaphore(6)

    async def get(addr, h):
        async with gate:
            d = await industry_reader.read(addr, h)
            if d.get("pages") and domain(d["url"]) == h and outside.clean(d["url"]):
                return dict(
                    url=d["url"],
                    title=d["title"],
                    sha=d["sha"],
                    pages=[p[:52000] for p in d["pages"][:12]],
                )

    docs = await asyncio.gather(*(get(*p) for p in links.items()), return_exceptions=True)
    return dict(
        pages=list({d["url"]: d for d in docs if isinstance(d, dict)}.values()),
        scope="company" if scoped else ("sector" if plan else "none"),
        requests=len(plan),
        responses=sum(bool(r.get("items")) for r in results if isinstance(r, dict)),
        date=date.today().isoformat(),
    )
