"""Product literature from the company's public domain. No project text in network requests."""

import asyncio
import re
from urllib.parse import urlsplit

import httpx

from ..research import deep, industry, search_routes
from ..research import industry_reader as reader
from ..research.memo_sources import source_url
from . import verification

DETAIL = re.compile(
    r"filetype|\.pdf\b|паспорт|характеристик|типовой лист|каталог|datasheet|руководств|"
    r"спецификац|сертификат|испытан|патент|manual|параметр",
    re.I,
)


def permitted(raw, host):
    url = source_url(re.sub("^http:", "https:", raw or ""))
    if (
        url
        and reader.scoped(url, host)
        and reader.safe_link("", url)
        and not urlsplit(url).query
        and not industry.BAD.search(url)
    ):
        return url.split("#")[0]
    return ""


async def search(host, category, topic):
    keys = verification.credentials()
    if not search_routes.web(keys):
        return []
    term = category if re.fullmatch(r"[а-яёa-z -]{2,68}", category, re.I) else ""
    if not term and re.fullmatch(r"[а-яёa-z -]{2,68}", topic, re.I):
        term = topic
    q = (
        f"site:{host} {term} технические характеристики продукции "
        "каталог паспорт функциональные возможности условия"
    )
    async with httpx.AsyncClient(
        proxy=verification.search_proxy(), trust_env=False, timeout=12
    ) as client:
        jobs = []
        if keys.get("TAVILY_API_KEY") or search_routes.mode() != "auto":
            jobs.append(deep.fetch(client, keys, "ru", q))
            if term:
                jobs.append(
                    deep.fetch(
                        client,
                        keys,
                        "ru",
                        f"site:{host} {term} спецификация сертификаты испытания параметры "
                        "filetype:pdf",
                    )
                )
        if keys.get("EXA_API_KEY") and search_routes.mode() == "auto":
            jobs.append(deep.fetch(client, keys, "en", q))
        return [
            r for r in await asyncio.gather(*jobs, return_exceptions=True) if isinstance(r, dict)
        ]


async def collect(verification_data, topic):
    p = verification_data.get("profile") or {}
    host = (p.get("domain") or "").lower().removeprefix("www.")
    root = "https://" + host + "/"
    if not permitted(root, host) or urlsplit(root).hostname != host:
        return []
    try:
        results = await asyncio.wait_for(search(host, p.get("ru") or "", topic), 16)
    except (ValueError, httpx.HTTPError, asyncio.TimeoutError):
        results = []
    return await gather(host, (verification_data.get("product") or {}).get("url"), results, topic)


async def gather(host, product, results, topic):
    leads = {}
    copies = {}
    for result in results:
        for x in result.get("items", []):
            url = permitted(x.get("url"), host)
            if not url:
                continue
            heading = x.get("title") or ""
            body = x.get("document_text") or x.get("passage") or ""
            rank = (
                3 * bool(DETAIL.search(url + " " + heading))
                + bool(DETAIL.search(body[:1200]))
                + 3 * url.lower().endswith(".pdf")
            )
            rank += sum(
                2
                for term in set(topic.lower().split())
                if term[:6] in (heading + " " + url + " " + body[:400]).lower()
            )
            rank += int(urlsplit(url).hostname in {host, "www." + host})
            leads[url] = max(rank, leads.get(url, 0))
            if len(body) > max(120, len(copies.get(url, {}).get("pages", [""])[0])):
                copies[url] = dict(
                    url=url,
                    title=heading[:140],
                    pages=[body[:16000]],
                    format="copy",
                    provider=result.get("provider", "search").split("_")[0].capitalize(),
                )
    initial = ["https://" + host + "/", permitted(product, host)]
    initial.extend(sorted(leads, key=leads.get, reverse=True))
    initial = list(dict.fromkeys(filter(None, initial)))[:7]
    docs = {}
    used = set()

    async def read(url):
        used.add(url)
        try:
            d = await asyncio.wait_for(reader.read(url, host), 10)
        except (ValueError, OSError, asyncio.TimeoutError, httpx.HTTPError):
            return
        if d["status"] == "read" and permitted(d["url"], host) and not industry.unrelated(d):
            docs[d["url"]] = d
            copies.pop(url, None)

    await asyncio.gather(*(read(u) for u in initial))
    links = {}
    for d in list(docs.values()):
        for label, raw in d["links"][:700]:
            u = permitted(raw, host)
            if not u or u in used or u in docs or industry.BAD.search(label):
                continue
            tag = label + " " + u
            if industry.LINKS.search(tag) or DETAIL.search(tag):
                links[u] = 2 * bool(DETAIL.search(tag)) + int(".pdf" in u.lower())
    await asyncio.gather(*(read(u) for u in sorted(links, key=links.get, reverse=True)[:3]))
    return list(docs.values()) + [d for u, d in copies.items() if u not in docs]
