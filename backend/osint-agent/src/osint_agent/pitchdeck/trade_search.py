"""Look for delivery evidence, competing bids and prices in public documents."""

import asyncio
import re
from collections import defaultdict

from ..research import search_routes
from . import depth_search as search
from . import discovery as d
from . import independent_sources as public
from .checkpoints import checkpoint
from .project_form import fingerprint


def public_codes(mark, pages):
    """Expand only with stock codes printed next to a public mark in published material."""
    seen = defaultdict(set)
    for page in pages:
        pattern = rf"\b{re.escape(mark)}\s+([A-Z]{{2,8}}\s?\d{{1,4}}[A-Z]?)\b"
        for code in re.findall(pattern, page["body"], re.I):
            seen[code.upper().replace(" ", "")].add(d.deep.publisher(page["url"]))
    return sorted(seen, key=lambda x: -len(seen[x]))[:2]


def plan(web, items):
    p = web.get("topic") or {}
    topic = p.get("topic", "")
    if (
        not isinstance(topic, str)
        or not public.PUBLIC.fullmatch(topic)
        or d.competitors.PRIVATE.search(topic)
        or not p.get("en")
    ):
        return []
    term = topic.split()[-1]
    queries = [
        ("price", "ru", f"{topic} цена за единицу закупка протокол победитель"),
        ("acceptance", "ru_exa", f"{topic} заказчик подрядчик акты приёмки выполненных работ"),
        ("buyers", "ru", f"{topic} производители потребители поставки доли рынка"),
        ("delivery", "ru", f"{topic} «поставлены» опыт применения партия"),
    ]
    host = p.get("domain", "")
    mark = host.split(".")[0]
    if (
        public.PUBLIC.fullmatch(p["en"])
        and not d.competitors.PRIVATE.search(p["en"])
        and re.fullmatch(r"[a-zа-яё-]{4,36}", mark)
        and re.fullmatch("[a-zа-яё.-]+", host)
        and not d.competitors.PRIVATE.search(mark)
    ):
        queries.extend(
            [
                (
                    "shipment",
                    "ru",
                    f'"{mark}" {term} поставлено заказчик эксплуатация -site:{host}',
                ),
                (
                    "tender",
                    "ru_exa",
                    f'"{mark}" {term} техническое задание договор поставки -site:{host}',
                ),
                ("prices", "en", f'"{mark}" {p["en"]} unit price paid purchase -site:{host}'),
            ]
        )
        for code in public_codes(mark, web["pages"]):
            queries.append(
                ("model", "ru", f'"{code}" {term} результаты применения испытаний -site:{host}')
            )
    # Operators and procurement officers often describe the specification differently.
    terms = defaultdict(set)
    for x in web["pages"]:
        for phrase in re.findall(
            rf"(?i)\b{re.escape(term)} с (?:[а-яё]{{4,19}} ){{1,2}}[а-яё]{{4,19}}",
            d.flatten(x["body"]),
        ):
            if not d.competitors.PRIVATE.search(phrase):
                terms[phrase.lower()].add(d.deep.publisher(x["url"]))
    for phrase in sorted(terms, key=lambda k: -len(terms[k]))[:2]:
        if len(terms[phrase]) >= 2:
            queries.append(("substitute", "ru", f'"{phrase}" поставщик опыт эксплуатации'))
    # Reuse repeated terminology (e.g. material + service), not private slide wording.
    roots = {v[:5] for v in topic.lower().split() if len(v) > 5}
    variations = defaultdict(set)
    examples = {}
    for row in web["pages"]:
        host = d.deep.publisher(row["url"])
        if not search.applicable(row["body"], p):
            continue
        for match in re.finditer(
            r"\b([а-яё]{4,18})(ым|им|ые|ие|ое|ую|ых|ого) ([а-яё]{5,22})\b",
            d.flatten(row["body"]).lower(),
        ):
            stem, ending, right = match.groups()
            if (
                right[:5] in roots
                and stem[:5] not in roots
                and not d.competitors.PRIVATE.search(match[0])
            ):
                key = (stem, right[:5])
                variations[key].add(host)
                if ending in {"ым", "им"} and right.endswith(("ием", "ом")):
                    examples[key] = match[0]
    for key in sorted(examples, key=lambda k: -len(variations[k]))[:2]:
        if len(variations[key]) >= 2:
            phrase = examples[key]
            queries.append(("catalog", "ru", f"{term} с {phrase} каталог производитель"))
            queries.append(
                ("market", "ru", f"рынок {term} с {phrase} обзор конкурентов потребители цены")
            )
    for item in sorted(items, key=lambda x: not x["domain"].endswith(".ru"))[:5]:
        domain = item["domain"]
        ref = item["pairs"]["product"][1]
        if not re.fullmatch("[a-z0-9.-]{4,90}", domain) or d.deep.publisher(ref["url"]) != domain:
            continue
        name = item["name"]
        if not (
            re.fullmatch(r"[а-яёa-z -]{3,30}", name, re.I)
            and name.casefold() in (ref.get("place", "") + " " + ref["quote"]).casefold()
        ):
            name = domain.split(".")[0]
        if not re.fullmatch(r"[а-яёa-z -]{3,30}", name, re.I) or d.competitors.PRIVATE.search(name):
            continue
        if domain.endswith(".ru"):
            queries.append(
                (
                    "peer",
                    "ru",
                    f'"{name}" {term} опыт применения заказчик результаты испытаний -site:{domain}',
                )
            )
        elif public.PUBLIC.fullmatch(p["en"]) and not d.competitors.PRIVATE.search(p["en"]):
            queries.append(
                (
                    "peer",
                    "en",
                    f'"{name}" {p["en"]} field trial installed by operator results -site:{domain}',
                )
            )
    return queries


async def search_pages(web, items, *, tasks=None):
    if tasks is None:
        tasks = plan(web, items)
    keys = d.v.credentials()
    if not tasks or not search_routes.web(keys):
        return {}
    answers = await public.request(tasks, keys)
    found = {}
    for kind, answer in answers:
        for x in answer.get("items") or []:
            if not search.allowed(x, web["topic"]):
                continue
            url = public.clean(x["url"])
            body = x.get("document_text") or ""
            if url not in found or len(body) > len(found[url]["body"]):
                found[url] = dict(
                    url=url,
                    kind=kind,
                    body=body[:24000],
                    place=d.flatten(x.get("title") or "")[:145],
                )
    gate = asyncio.Semaphore(4)

    async def read(page):
        host = d.deep.publisher(page["url"])
        async with gate:
            record = await d.limited(
                d.industry_reader.read, page["url"], host, seconds=8, default={}
            )
            if (
                record
                and record.get("pages")
                and search.allowed(record, web["topic"])
                and d.deep.publisher(record["url"]) == host
            ):
                page.update(url=record["url"], body="\n".join(record["pages"])[:24000])

    await asyncio.gather(
        *(read(x) for x in [s for s in found.values() if len(s["body"]) < 500][:12])
    )
    return dict(
        pages=[x for x in found.values() if len(x["body"]) >= 300],
        requested=len(tasks),
        responses=sum(bool(a.get("items")) for _, a in answers),
    )


async def gather(web, items):
    return await checkpoint(
        "trade.sources",
        plan(web, items),
        lambda: search_pages(web, items),
        usable=lambda x: bool(x and x.get("pages")),
    )


def corpus(*bundles):
    seen = set()
    pages = {}
    for bundle in bundles:
        for row in bundle.get("pages", []):
            url = public.clean(row["url"])
            text = d.flatten(row["body"])
            digest = fingerprint(text.casefold())
            if url and digest not in seen and len(text) > len(pages.get(url, {}).get("body", "")):
                pages[url] = dict(row, body=text, sha=digest)
                seen.add(digest)
    return list(pages.values())


def leads(web, results, existing):
    """Treat publisher lists as leads. Find the product independently on the vendor site."""
    p = web["topic"]
    sites = {}
    for x in results.get("pages", []):
        text = d.flatten(x["body"])
        if x["kind"] not in {"market", "buyers", "comparison"} or not search.applicable(text, p):
            continue
        if not re.search("обзор конкурент|производител|поставщик|изготовител", text, re.I):
            continue
        for match in re.finditer(
            r"https?://(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+){0,3}\.(?:ru|com|net|by|kz))(?=[/ "
            r"\]]|$)",
            text,
            re.I,
        ):
            host = match[1].lower()
            dom = public.group(host)
            if (
                dom in existing
                or dom in sites
                or dom in {d.deep.publisher(x["url"]), public.group(p.get("domain"))}
            ):
                continue
            if len(host) > 60 or not search.allowed(dict(url="https://" + host + "/"), p):
                continue
            q = text[max(0, match.start() - 125) : match.end()]
            if re.search(r"\b(?:ООО|АО|ОАО|ПАО|ЗАО|завод|компания|фирма)\b", q, re.I):
                sites[dom] = dict(url=x["url"], place=x["place"], quote=q, host=host)
    return dict(list(sites.items())[:9])


async def visit(web, results, existing):
    sites = leads(web, results, existing)
    p = web["topic"]
    tasks = [
        (dom, "ru", f"site:{key} {p['topic']} применение продукция")
        for dom in sites
        for key in [sites[dom]["host"]]
    ]
    if not tasks:
        return {}

    async def lookup():
        answers = await public.request(tasks, d.v.credentials())
        pages = []
        for domain, row in answers:
            for x in row.get("items") or []:
                body = x.get("document_text") or ""
                if (
                    search.allowed(x, p)
                    and d.deep.publisher(x["url"]) == domain
                    and len(body) > 260
                    and search.applicable(body, p)
                ):
                    pages.append(
                        dict(
                            kind="catalog",
                            url=public.clean(x["url"]),
                            place=d.flatten(x.get("title") or "")[:145],
                            body=body[:18000],
                        )
                    )
        return dict(
            pages=pages, requested=len(tasks), responses=sum(bool(a["items"]) for _, a in answers)
        )

    return await checkpoint("trade.catalog", tasks, lookup, usable=lambda r: bool(r.get("pages")))


def catalog(web, extra, found, known):
    """No sales inference from a report's list. Verify up to four new manufacturer sites."""
    from . import depth_peers as dp

    subset = []
    hosts = set()
    for x in corpus(extra, found):
        host = d.deep.publisher(x["url"])
        if x["kind"] != "catalog" or host in known or not search.allowed(x, web["topic"]):
            continue
        if host not in hosts and len(hosts) >= 4:
            continue
        if not search.applicable(x["body"], web["topic"]) or dp.contains(
            x["body"], dp.nameset(web["topic"])
        ):
            continue
        if re.search(r"исследовани[ея] рынка|цена отчета|рейтинг|справочник", x["place"], re.I):
            continue
        hosts.add(host)
        subset.append(x)
    return dict(topic=web["topic"], pages=subset, marks={})


def delivery_plan(p, cards, items):
    """Second pass: only buyer and product names that occur in a re-opened publication."""
    brand = p.get("domain", "").split(".")[0]
    term = p["topic"].split()[-1]
    result = []
    for card in cards:
        if card["role"] not in {"buyer", "peer"} or not card.get("buyer"):
            continue
        refs = card["sources"]
        if not refs or not all(s.get("retrieved") == "original" for s in refs):
            continue
        buyer = card["buyer"].strip()
        public_text = " ".join(x["quote"] for x in refs)
        if (
            buyer not in public_text
            or not re.fullmatch(r"[а-яёa-z «»\-]{5,54}", buyer, re.I)
            or d.competitors.PRIVATE.search(buyer)
        ):
            continue
        if not (
            re.search(r"\b(?:ООО|ПАО|АО|ОАО|ЗАО|НГДУ|ГБУ|МУП|ФГУП)\b", buyer)
            or (
                "-" in buyer
                and " " not in buyer
                and re.search(r"филиал|предприяти|компани", public_text, re.I)
            )
        ):
            continue
        if (
            card["role"] == "buyer"
            and re.fullmatch("[a-zа-яё-]{4,36}", brand)
            and brand in public_text.lower()
            and not d.competitors.PRIVATE.search(brand)
        ):
            result.extend(
                [
                    (
                        "actual",
                        "ru_exa",
                        f'"{buyer}" "{brand}" {term} объём поставок договор поставщик',
                    ),
                    (
                        "actual",
                        "ru",
                        f'"{buyer}" "{brand}" {term} закупка акты приёмки отгрузки стоимость',
                    ),
                ]
            )
        elif card["role"] == "peer":
            codes = re.findall(r"\b[A-ZА-ЯЁ]{2,6}\d{2,5}[A-ZА-ЯЁ]?\b", card["text"])
            for code in codes[:1]:
                if code in public_text:
                    result.append(
                        (
                            "actual",
                            "ru_exa",
                            f'"{code}" {term} поставка опыт эксплуатации заказчик цена',
                        )
                    )
    for x in items:
        if x.get("category") not in {"direct", "likely"}:
            continue
        name = x["name"]
        src = x["pairs"]["product"][1]
        if (
            d.deep.publisher(src["url"]) == x["domain"]
            and name.lower() in (src["place"] + " " + src["quote"]).lower()
            and re.fullmatch("[а-яёa-z -]{4,26}", name, re.I)
            and not d.competitors.PRIVATE.search(name)
        ):
            result.append(
                (
                    "actual",
                    "ru_exa",
                    f'"{name}" {p["topic"]} отгрузили поставили для заказчика цена',
                )
            )
    return list(dict.fromkeys(result))[:6]


async def receipts(web, cards, items):
    tasks = delivery_plan(web["topic"], cards, items)
    if not tasks:
        return {}
    return await checkpoint(
        "trade.receipts",
        tasks,
        lambda: search_pages(web, items, tasks=tasks),
        usable=lambda x: bool(x.get("pages")),
    )
