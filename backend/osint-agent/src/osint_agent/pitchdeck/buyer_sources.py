"""Public buyer-side search. Never put document text or customer names in queries."""

import asyncio
import re
from datetime import date

import httpx

from ..research import competitors, deep, industry_reader
from . import independent_sources as outside
from . import matrix_search, verification
from .intelligence import domain


def parties(rec, intel):
    profile = (rec.get("verification") or {}).get("profile") or {}
    own = (profile.get("domain") or "").lower().removeprefix("www.")
    result = [dict(name="Проект", host=own, role="Проект", urls=[])]
    for rival in sorted(intel.get("rivals", []), key=lambda r: r.get("category") != "direct"):
        if rival.get("category") not in ("direct", "likely"):
            continue
        host = rival.get("domain")
        if not host or any(outside.group(p["host"]) == outside.group(host) for p in result):
            continue
        study = rival.get("study") or {}
        urls = [
            x.get("url")
            for k, x in study.get("findings", {}).items()
            if k in ("deployment", "business")
        ]
        result.append(
            dict(
                name=rival["name"],
                host=host,
                role="Прямой конкурент" if rival["category"] == "direct" else "Вероятный конкурент",
                urls=urls,
            )
        )
        if len(result) == 3:
            break
    return result


def jobs(people, topic):
    if not outside.PUBLIC.fullmatch(topic) or competitors.PRIVATE.search(topic):
        return []
    requests = []
    for i, p in enumerate(people):
        h = p["host"]
        if not re.fullmatch(r"[a-z0-9.-]{4,95}", h) or not matrix_search.allowed(
            "https://" + h + "/", h
        ):
            continue
        requests.extend(
            [
                (i, "price", "ru", f"site:{h} {topic} цена тариф стоимость поставки"),
                (i, "case", "ru", f"site:{h} {topic} заказчик опыт внедрения результат"),
                (
                    i,
                    "outside",
                    "en",
                    f'"{h.split(".")[0]}" {topic} заказчик внедрили выбрали опыт '
                    f"использования -site:{h}",
                ),
            ]
        )
    return requests


async def collect(rec, intel, progress):
    people = parties(rec, intel)
    keys = verification.credentials()
    plan = (
        jobs(people, intel.get("topic") or "")
        if keys.get("TAVILY_API_KEY") or keys.get("EXA_API_KEY")
        else []
    )
    progress("Ищу тарифы, внедрения и отзывы заказчиков о выборе продукта")
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        proxy=verification.search_proxy(), trust_env=False, timeout=10
    ) as client:

        async def search(lang, q):
            async with gate:
                return await deep.fetch(client, keys, lang if keys.get("EXA_API_KEY") else "ru", q)

        results = await asyncio.gather(
            *(search(lang, q) for _, _, lang, q in plan), return_exceptions=True
        )
    by_host = {outside.group(x["host"]) for x in people}
    urls = {}
    for i, p in enumerate(people):
        for u in p["urls"]:
            if u and (addr := matrix_search.allowed(u, p["host"])):
                urls.setdefault(addr, set()).add(i)
    for (i, key, _, _), result in zip(plan, results):
        if not isinstance(result, dict):
            continue
        seen = set()
        for hit in result.get("items", []):
            addr = outside.clean(hit.get("url") or "")
            if not addr:
                continue
            host = domain(addr)
            if key == "outside":
                if outside.group(host) in by_host or host in outside.DIRECTORIES:
                    continue
            elif not matrix_search.allowed(addr, people[i]["host"]):
                continue
            urls.setdefault(addr, set()).add(i)
            seen.add(addr)
            if len(seen) == (4 if key == "outside" else 3):
                break
    gate = asyncio.Semaphore(7)

    async def read(addr):
        async with gate:
            d = await industry_reader.read(addr, domain(addr))
            if d.get("pages") and domain(d["url"]) == domain(addr) and outside.clean(d["url"]):
                return dict(
                    url=d["url"],
                    title=d["title"][:230],
                    pages=[x[:48000] for x in d["pages"][:15]],
                    sha=d["sha"],
                    format=d["format"],
                    owners=sorted(urls[addr]),
                )

    docs = await asyncio.gather(*(read(u) for u in urls), return_exceptions=True)
    pages = {d["url"]: d for d in docs if isinstance(d, dict)}
    return dict(
        pages=list(pages.values()),
        requests=len(plan),
        responses=sum(bool(r.get("items")) for r in results if isinstance(r, dict)),
        date=date.today().isoformat(),
    )


def fragments(text):
    """Keep adjacent tariff labels and units together, never cross a page."""
    from .matrix_fill import NOISE

    lines = []
    for line in text.splitlines():
        line = " ".join(line.split())
        parts = re.split(r"(?<=[.!?])\s+", line) if len(line) > 390 else [line]
        lines.extend(p for p in parts if p)
    for idx, line in enumerate(lines):
        if NOISE.search(line) or len(line) > 475:
            continue
        chunk = line
        for following in lines[idx + 1 : idx + 9]:
            if len(chunk) > 165 or len(chunk) + len(following) > 400 or NOISE.search(following):
                break
            chunk += " " + following
        if len(chunk) >= 18:
            yield chunk


def pool(people, docs, web, intel):
    for doc in docs or []:
        for page in doc["pages"]:
            part = page["number"]
            for q in fragments(page["text"]):
                yield (
                    0,
                    "deck",
                    doc["name"],
                    dict(
                        quote=q,
                        file=doc["name"],
                        part=part,
                        place=f"Страница {part}",
                        ocr=page["ocr"],
                    ),
                )
    for page in web["pages"]:
        host = domain(page["url"])
        if not host or not outside.clean(page["url"]):
            continue
        for i in page["owners"]:
            own = host == people[i]["host"]
            if not own and outside.group(host) in {outside.group(p["host"]) for p in people}:
                continue
            for n, text in enumerate(page["pages"], 1):
                place = host + (f" · стр. {n}" if page["format"] == "pdf" else "")
                for q in fragments(text):
                    yield (
                        i,
                        "vendor" if own else "external",
                        page["title"],
                        dict(url=page["url"], place=place, quote=q, sha=page["sha"]),
                    )
    for t in (intel.get("competitor_matrix") or {}).get("tables", []):
        if t["kind"] != "offers":
            continue
        for j, c in enumerate(t["columns"]):
            for row in t["rows"]:
                cell = row["cells"][j]
                if not cell:
                    continue
                src = cell["source"]
                h = domain(src.get("url"))
                owner = next((k for k, p in enumerate(people) if h and h == p["host"]), None)
                if (
                    owner is not None
                    and (j > 0) == (owner > 0)
                    and outside.clean(src["url"])
                    and not src.get("comparison")
                    and not src.get("copy")
                ):
                    yield owner, "vendor", row["title"], src


def followups(result):
    # Only public organisation names present verbatim on downloaded pages.
    seen = set()
    for x in result["found"]:
        q = x["source"]["quote"]
        name = x["buyer"].strip("«» ")
        person = result["people"][x["person"]]
        host = person["host"]
        if (
            x["kind"] not in ("use", "why")
            or x["origin"] not in ("vendor", "external")
            or not x["source"].get("url")
            or not outside.clean(x["source"]["url"])
            or not re.fullmatch(r"[a-z0-9.-]{4,95}", host)
            or not re.fullmatch(r"[a-zA-Zа-яА-ЯёЁ0-9 «»‑-]{3,54}", name)
            or not re.fullmatch(
                r"[A-ZА-ЯЁ][A-ZА-ЯЁ0-9‑-]{2,}|(?:АО |ООО |ГК |ПАО ).+|"
                r".+(?:завод|комбинат)|[А-ЯЁа-яёA-Za-z-]*-[A-Z]+ [а-яё]*",
                name,
            )
            or name not in q
            or competitors.PRIVATE.search(name)
            or re.search(r"\d{5}|пилотн|позволит|намерен|предстоит", q, re.I)
        ):
            continue
        key = (name, host)
        if key in seen:
            continue
        seen.add(key)
        yield name, host, f'"{name}" "{host.split(".")[0]}" внедрение выбор результат'
        if len(seen) >= 6:
            return


async def follow(result, web):
    keys = verification.credentials()
    plan = list(followups(result))
    if not plan or not (keys.get("TAVILY_API_KEY") or keys.get("EXA_API_KEY")):
        return dict(requests=0, responses=0, pages=[])
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        proxy=verification.search_proxy(), trust_env=False, timeout=10
    ) as client:

        async def task(q):
            async with gate:
                return await deep.fetch(client, keys, "ru", q)

        results = await asyncio.gather(*(task(q) for _, _, q in plan), return_exceptions=True)
    blocked = {outside.group(p["host"]) for p in result["people"]}
    known = {d["url"] for d in web["pages"]}
    pairs = []
    for (buyer, h, _), resp in zip(plan, results):
        if not isinstance(resp, dict):
            continue
        seen = set()
        for hit in resp["items"]:
            url = outside.clean(hit.get("url") or "")
            publisher = outside.group(domain(url))
            if not url or url in known or publisher in seen | blocked | outside.DIRECTORIES:
                continue
            seen.add(publisher)
            pairs.append((buyer, h, url))
            if len(seen) == 4:
                break
    gate = asyncio.Semaphore(7)

    async def get(buyer, h, url):
        async with gate:
            d = await industry_reader.read(url, domain(url))
            if d.get("pages") and domain(d["url"]) == domain(url) and outside.clean(d["url"]):
                return dict(
                    buyer=buyer,
                    host=h,
                    url=d["url"],
                    title=d["title"],
                    sha=d["sha"],
                    pages=[p[:45000] for p in d["pages"][:6]],
                )

    docs = await asyncio.gather(*(get(*p) for p in pairs), return_exceptions=True)
    return dict(
        pages=[p for p in docs if isinstance(p, dict)],
        requests=len(plan),
        responses=sum(bool(r.get("items")) for r in results if isinstance(r, dict)),
    )
