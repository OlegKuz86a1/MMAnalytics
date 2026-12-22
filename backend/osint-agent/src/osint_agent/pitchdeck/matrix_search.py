"""Look up missing comparison criteria on the relevant suppliers' own sites."""

import asyncio
import re
from collections import defaultdict
from datetime import date

import httpx

from ..research import deep, industry_reader
from . import eis_makers, technical_sources, verification
from .intelligence import domain

# Only public categories, public catalogue designations and these generic terms may leave MMA.
ROUTES = [
    (
        "лицен|цен[ыае]|стоим|коммерч|тариф|оплат",
        "цены тарифы стоимость лицензии",
        "price|tarif|licen|до заказ|расчет|руб|₽|комисси|фиксиров",
    ),
    (
        "внедр|кейс|опыт|заказчик",
        "примеры внедрения проекты",
        "case|project|внедр|клиент|реализова|заказчик|использу",
    ),
    ("географ|покрыт|территор", "города обслуживания", "регио|город|стран|территор|област|cities"),
    (
        "режим|врем|поддерж|сервис|ремонт",
        "время работы условия сервиса",
        "support|срок|24 ?[/×хx] ?7|круглосуточ|прибыт|минут|час|сервис|ремонт",
    ),
    (
        "точност|диаметр|давлен|защит|резьб|нагрузк|грузопод|досягаем",
        "технические характеристики каталог",
        "паспорт|характеристик|каталог|мпа|IP[ -]?\\d|диаметр|точност|досягаем|грузопод",
    ),
    (
        "модул|архитектур|систем|управлен|платформ|программ|интерфейс",
        "функции продукта модули",
        "product|модул|функци|управлен|программ|платформ",
    ),
    ("техник|перевоз|услови|услуг", "виды услуг условия", "услуг|перевоз|виды|техник"),
]


def routes(title):
    return [r for r in ROUTES if re.search(r[0], title, re.I)]


def words(s):
    return {w[:6] for w in re.findall("[а-яёa-z]{4,}", s.casefold().replace("ё", "е"))}


def weight(title, s):
    plain = s.casefold().replace("ё", "е")
    return sum(4 for word in words(title) if word in plain) + sum(
        2 for _, _, rx in routes(title) if re.search(rx, plain, re.I)
    )


def allowed(url, host):
    return technical_sources.permitted(url, host) if host and domain(url) == host else ""


def targets(rec, intel, matrix):
    profile = (rec.get("verification") or {}).get("profile") or {}
    own = (profile.get("domain") or "").lower().removeprefix("www.")
    by_host = {r.get("domain"): r.get("study") or {} for r in intel.get("rivals", [])}
    groups = []
    for ti, t in enumerate(matrix["tables"]):
        if t["kind"] != "offers":
            continue
        for j, c in enumerate(t["columns"]):
            host = c.get("domain") if j else own
            if j and host == own:
                continue
            missing = [(k, r["title"]) for k, r in enumerate(t["rows"]) if not r["cells"][j]]
            if j:
                missing.extend(
                    (~k, g["title"])
                    for k, g in enumerate(matrix["gaps"])
                    if not any(r["title"].casefold() == g["title"].casefold() for r in t["rows"])
                )
            if not missing:
                continue
            urls = [r["cells"][j]["source"].get("url") for r in t["rows"] if r["cells"][j]]
            urls.extend(by_host.get(host, {}).get("urls") or [])
            groups.append(dict(ti=ti, col=j, host=host or "", missing=missing, urls=urls))
    return groups


def catalogue_jobs(intel, matrix):
    # A manufacturer's domain must already be tied to the designation or its maker.
    sites = {r["name"].casefold(): r.get("domain") for r in intel.get("rivals", [])}
    index = {x["code"]: x for x in (intel.get("eis_makers") or {}).get("items", [])}
    for t in matrix["tables"]:
        if t["kind"] != "measures":
            continue
        for j, c in enumerate(t["columns"][1:], 1):
            code = c["title"]
            if not eis_makers.valid(code) or not any(ch.isdigit() for ch in code):
                continue
            if all(row["cells"][j] for row in t["rows"]):
                continue
            item = index.get(code, {})
            for name in [x["name"] for x in item.get("catalogues", [])] + [
                x["name"] for x in item.get("makers", []) if x.get("status") == "corroborated"
            ]:
                host = sites.get(name.casefold())
                if host:
                    yield host, code
                    break


def plan(rec, intel, matrix):
    groups = targets(rec, intel, matrix)
    sites = defaultdict(lambda: dict(axes=[], codes=[], urls=[]))
    for g in groups:
        if not g["host"]:
            continue
        site = sites[g["host"]]
        site["axes"] = [title for _, title in g["missing"]]
        site["urls"].extend(g["urls"])
    for host, code in catalogue_jobs(intel, matrix):
        sites[host]["codes"].append(code)
    jobs = []
    topic = intel.get("topic") or ""
    if not re.fullmatch(r"[а-яёa-z -]{2,68}", topic, re.I):
        topic = ""
    for host, site in sites.items():
        if not re.fullmatch(r"[a-z0-9.-]{3,100}", host) or not allowed(
            "https://" + host + "/", host
        ):
            continue
        site["urls"] = list(
            dict.fromkeys(filter(None, (allowed(s, host) for s in site["urls"] if s)))
        )
        if site["axes"]:
            terms = list(dict.fromkeys(r[1] for axis in site["axes"] for r in routes(axis)))
            jobs.append(
                (
                    host,
                    "ru",
                    f"site:{host} {topic} "
                    + " ".join(terms[:2] or ["продукт характеристики услуги"]),
                )
            )
            if len(terms) > 2 or not site["urls"]:
                jobs.append(
                    (
                        host,
                        "en",
                        f"site:{host} {topic} "
                        + " ".join(terms[2:4] or ["кейсы описание продукта каталог"]),
                    )
                )
        for code in site["codes"][:3]:
            jobs.append((host, "ru", f'site:{host} "{code}" паспорт характеристики'))
    return sites, jobs[:14]


async def collect(rec, intel, matrix, progress):
    sites, jobs = plan(rec, intel, matrix)
    keys = verification.credentials()
    if not keys.get("TAVILY_API_KEY") and not keys.get("EXA_API_KEY"):
        jobs = []
    progress(f"Ищу сведения по пропускам матрицы · сайтов {len(sites)}")
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        proxy=verification.search_proxy(), trust_env=False, timeout=10
    ) as client:

        async def lookup(host, lang, q):
            async with gate:
                lang = lang if keys.get("EXA_API_KEY") else "ru"
                return await deep.fetch(client, keys, lang, q)

        responses = await asyncio.gather(*(lookup(*job) for job in jobs), return_exceptions=True)
    links = defaultdict(dict)
    for (host, _, _), resp in zip(jobs, responses):
        if isinstance(resp, dict):
            for hit in resp["items"]:
                if url := allowed(hit.get("url") or "", host):
                    links[host][url] = (
                        (hit.get("title") or "") + " " + (hit.get("passage") or "")[:500]
                    )
    gate = asyncio.Semaphore(8)

    async def scan(host, site):
        if not re.fullmatch(r"[a-z0-9.-]{3,100}", host) or not allowed(
            "https://" + host + "/", host
        ):
            return []

        def rank(kv):
            u, label = kv
            text = label + " " + u
            return sum(weight(a, text) for a in site["axes"]) + sum(
                25 for code in site["codes"] if eis_makers.occurrence(code, text)
            )

        async def read(url):
            async with gate:
                d = await asyncio.wait_for(industry_reader.read(url, host), 10)
                if d.get("pages") and allowed(d["url"], host):
                    return {k: d[k] for k in ("url", "title", "pages", "links", "format", "sha")}

        async def get(urls):
            results = await asyncio.gather(*(read(u) for u in urls), return_exceptions=True)
            return [d for d in results if isinstance(d, dict)]

        initial = [u for u, _ in sorted(links[host].items(), key=rank, reverse=True)[:5]]
        initial = list(dict.fromkeys(initial + site["urls"][:3] + ["https://" + host + "/"]))
        docs = await get(initial)
        extra = {}
        for d in docs:
            for label, link in d.pop("links")[:500]:
                if (url := allowed(link, host)) and url not in initial and rank((url, label)):
                    extra[url] = label
        follow = await get([u for u, _ in sorted(extra.items(), key=rank, reverse=True)[:3]])
        for d in follow:
            d.pop("links", None)
        return list({d["url"]: d for d in docs + follow}.values())

    pages = await asyncio.gather(*(scan(h, s) for h, s in sites.items()))
    return dict(
        pages=dict(zip(sites, pages)),
        requests=len(jobs),
        responses=sum(isinstance(r, dict) and bool(r["items"]) for r in responses),
        date=date.today().isoformat(),
    )
