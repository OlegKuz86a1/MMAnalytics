"""Independent retrieval by validated category and publicly attested product vocabulary."""

import asyncio
import re
from collections import Counter
from datetime import date

from ..research import search_routes
from . import claim_sources, named_peers, peer_review
from . import discovery as d
from . import independent_sources as public
from .checkpoints import checkpoint
from .project_form import fingerprint

NOISE = re.compile(
    r"privacy policy|copyright|подписаться|политик\w+ конфиден|введите|cookie|[<>]|"
    r"рекламодател|пресс-релиз предоставлен|@|телефон|вакансии|заполните форму",
    re.I,
)


def plan(rec, report):
    raw = (report.get("sector") or {}).get("profile") or {}
    if not all(isinstance(raw.get(k), str) for k in ("ru", "en", "brand", "quote")):
        return [], {}
    p = d.safe_topic(raw, d.local_text(rec))
    if not p or any(
        not public.PUBLIC.fullmatch(p[k]) or d.competitors.PRIVATE.search(p[k])
        for k in ("ru", "en")
    ):
        return [], {}
    check = rec.get("verification") or {}
    host = claim_sources.own(rec)
    if host and not claim_sources.queries(host, p["ru"]):
        host = ""
    maker = check.get("maker") or {}
    # Expand an abbreviation only if both the primary industry source and the
    # already grounded product description contain it. Never send a slide.
    title = p["ru"]
    words = (
        re.findall(r"\b[А-ЯЁ]{3,5}\b", maker.get("quote") or "")
        if (
            host
            and d.source_url(maker.get("source") or "")
            and d.deep.publisher(maker["source"]) == public.group(host)
        )
        else []
    )
    for w in words:
        if w in {"ООО", "ПАО", "ЗАО", "ОАО", "ИНН", "ОГРН"} or d.competitors.PRIVATE.search(w):
            continue
        if w.casefold() in p["brand"].casefold() or not re.search(r"\b" + w + r"\b", p["quote"]):
            continue
        local = " ".join(x for x in title.split() if re.search("[а-яё]", x))
        if local:
            title = local + " " + w
            break
    en = p["en"]
    yr = date.today().year - 1
    tasks = [
        ("catalog", "ru", title + " производители каталог продукция Россия"),
        (
            "customer",
            "ru_exa",
            title + " опыт эксплуатации поставка заказчику месторождение"
            if re.search("нефт|скважин", p["quote"], re.I)
            else title + " опыт эксплуатации поставка заказчику",
        ),
        ("contract", "ru", title + " поставил контракт заказчик поставщик"),
        ("trial", "ru_exa", title + " сравнительные испытания эффективность применение"),
        ("market", "ru", f"{title} объём рынка производство в России по итогам {yr}"),
        ("field", "en", en + " operator field performance case history deployed"),
    ]
    if host and check.get("registry") and check.get("company"):
        p["domain"] = host
        mark = host.split(".")[0]
        if re.fullmatch(r"[a-zа-яё-]{4,36}", mark) and not d.competitors.PRIVATE.search(mark):
            tasks.extend(
                [
                    ("study", "ru", f'"{mark}" {title.split()[-1]} испытания -site:{host}'),
                    ("record", "ru_exa", f'"{mark}" результаты применения поставки -site:{host}'),
                    ("operation", "en", f'"{mark}" {en} field case results -site:{host}'),
                ]
            )
        name = re.sub(r"^(?:ОАО|АО|ООО|ЗАО|ПАО)\s+", "", check["company"], flags=re.I).strip(' "«»')
        if (
            check["registry"] == "https://checko.ru/company/" + str(check.get("ogrn") or "")
            and re.fullmatch(r"[а-яёa-z -]{5,48}", name, re.I)
            and not d.competitors.PRIVATE.search(name)
        ):
            p["legal"] = name
            tasks.append(("customer", "ru", f'"{name}" заказчик поставки договор -site:{host}'))
    p["topic"] = title
    return tasks, p


def allowed(hit, p):
    url = public.clean(hit.get("url") or "")
    if not url or d.competitors.dated(hit, date.today()) == "after_cutoff":
        return False
    host = d.deep.publisher(url)
    return not (
        host in public.DIRECTORIES | peer_review.EXCLUDED | d.deep.SKIP
        or d.self_match(p, url, "")
        or (p.get("domain") and public.group(p["domain"]) == host)
        or d.competitors.BAD_HOST.search(host)
        or d.BAD.search(hit.get("title") or "")
    )


async def gather(rec, report, progress):
    tasks, p = plan(rec, report)
    keys = d.v.credentials()
    if not tasks or not search_routes.web(keys):
        return {}
    progress("Ищем материалы заказчиков, поставщиков и отраслевые исследования")

    async def lookup(batch):
        return await public.request(batch, keys)

    first = await checkpoint(
        "depth.discovery",
        [tasks],
        lambda: lookup(tasks),
        usable=lambda rows: any(r.get("items") for _, r in rows),
    )
    items = [x for _, r in first for x in r.get("items", []) if allowed(x, p)]
    # Only public names observed on open pages can enter a second search.
    hits = named_peers.anchors(
        report.get("deck_rivals", []),
        items
        + [
            ref
            for row in ((report.get("chapter_research") or {}).get("peers") or {}).get("named", [])
            for hit in row.get("matched", [])
            if (ref := hit.get("source")) and allowed(ref, p)
        ],
        p,
    )
    follow = []
    for mark in list(dict.fromkeys(x["mark"] for x in hits.values()))[:4]:
        follow.extend(
            [
                ("branded", "ru", f'"{mark}" {p["topic"]} эксплуатация поставки'),
                ("branded", "en", f'"{mark}" {p["en"]} customer case study'),
            ]
        )
    pages = list(first)
    if follow:
        pages.extend(
            await checkpoint(
                "depth.brands",
                follow,
                lambda: lookup(follow),
                usable=lambda rows: any(r.get("items") for _, r in rows),
            )
        )
    records = {}
    for purpose, page in pages:
        for doc in page["items"]:
            if allowed(doc, p):
                url = public.clean(doc["url"])
                old = records.get(url)
                if old and len(old["body"]) >= len(doc.get("document_text") or ""):
                    continue
                records[url] = dict(
                    url=url,
                    place=d.flatten(doc.get("title") or "")[:145],
                    kind=purpose,
                    body=(doc.get("document_text") or "")[:18000],
                    date=(doc.get("published_date") or "")[:10],
                )
    gate = asyncio.Semaphore(5)

    async def read(x):
        async with gate:
            domain = d.deep.publisher(x["url"])
            doc = await d.limited(d.industry_reader.read, x["url"], domain, seconds=9, default={})
            if (
                doc
                and doc.get("pages")
                and allowed(doc, p)
                and d.deep.publisher(doc["url"]) == domain
            ):
                x.update(
                    body="\n".join(doc["pages"])[:18000],
                    url=doc["url"],
                    place=d.flatten(doc.get("title") or x["place"])[:145],
                )

    seen = set()
    todo = []
    for x in records.values():
        domain = d.deep.publisher(x["url"])
        if len(x["body"]) < 400 and domain not in seen:
            seen.add(domain)
            todo.append(x)
    await asyncio.gather(*(read(x) for x in todo[:16]))
    docs = []
    hashes = set()
    for x in records.values():
        body = d.flatten(x["body"])
        sha = fingerprint(body.lower())
        if len(body) < 400 or sha in hashes:
            continue
        hashes.add(sha)
        docs.append(dict(x, sha=sha))
    return dict(
        pages=docs,
        topic=p,
        marks=hits,
        requested=len(pages),
        responses=sum(bool(r.get("items")) for _, r in pages),
        providers=dict(Counter(r.get("provider", "none") for _, r in pages)),
        date=date.today().isoformat(),
    )


def applicable(q, p):
    return (
        any(
            re.search(r"(?<!\w)" + re.escape(x) + r"(?!\w)", q, re.I)
            for x in re.findall(r"\b[A-ZА-ЯЁ]{3,}\b", p["topic"] + " " + p["en"])
        )
        or d.deep.relevance(d.Topic(ru=p["topic"], en=p["en"]), q) >= 0.43
    )


async def expand(bundle, progress):
    if not bundle:
        return {}
    p = bundle["topic"]
    kind = p["topic"]
    short = " ".join(kind.split()[-2:]) if len(kind.split()) >= 3 else kind
    plan = [
        ("buyer", "ru_exa", short + " поставлены поставка объекты заказчики"),
        ("offer", "ru_exa", short + " завод изготовитель продукция каталог"),
        (
            "comparison",
            "ru",
            short + " опыт применения сравнение месторождения"
            if re.search("нефт|скважин", p["quote"], re.I)
            else short + " опыт применения сравнение предприятий",
        ),
    ]
    subjects = set()
    for x in bundle["pages"]:
        host = d.deep.publisher(x["url"])
        if (
            host in subjects
            or not host.endswith(".ru")
            or not applicable(x["place"], p)
            or not re.search(
                r"производител|изготовител|каталог продукции|наша продукция|поставляем",
                x["body"],
                re.I,
            )
            or not re.fullmatch(r"[a-z0-9.-]{4,90}", host)
        ):
            continue
        subjects.add(host)
        plan.append(("offer", "ru_exa", f"site:{host} {short} поставки эксплуатация"))
        if len(subjects) == 3:
            break
    for hit in list(bundle["marks"].values())[:3]:
        mark = hit["mark"]
        if not re.fullmatch("[a-zа-яё]{5,29}", mark, re.I) or d.competitors.PRIVATE.search(mark):
            continue
        plan.append(
            ("buyer", "en", f'"{mark}" {p["en"]} delivered field installed contract operator')
        )
    progress("Проверяем внедрения и поставки по документам заказчиков")
    pages = await checkpoint(
        "depth.buyers",
        plan,
        lambda: public.request(plan, d.v.credentials()),
        usable=lambda x: any(r.get("items") for _, r in x),
    )
    used = {x["sha"] for x in bundle["pages"]}
    urls = {x["url"] for x in bundle["pages"]}
    more = []
    for purpose, page in pages:
        for x in page["items"]:
            text = (x.get("document_text") or "")[:18000]
            if not allowed(x, p) or len(text) < 400 or not applicable(text, p):
                continue
            u = public.clean(x["url"])
            sha = fingerprint(d.flatten(text).lower())
            if sha in used or u in urls:
                continue
            urls.add(u)
            used.add(sha)
            more.append(
                dict(
                    url=u,
                    place=d.flatten(x.get("title") or "")[:145],
                    body=text,
                    kind=purpose,
                    date=(x.get("published_date") or "")[:10],
                    sha=sha,
                )
            )
    return dict(
        bundle,
        pages=bundle["pages"] + more,
        requested=bundle["requested"] + len(pages),
        responses=bundle["responses"] + sum(bool(r.get("items")) for _, r in pages),
        providers=dict(Counter(bundle["providers"]) + Counter(r["provider"] for _, r in pages)),
    )


def follow_plan(items, p):
    plan = []
    topic = " ".join(p["topic"].split()[-2:])
    for x in items[:6]:
        host = x["domain"]
        ref = x["pairs"]["product"][1]
        if (
            not re.fullmatch(r"[a-z0-9.-]{4,90}", host)
            or not allowed(dict(ref, title=ref.get("place")), p)
            or d.deep.publisher(ref["url"]) != host
        ):
            continue
        local = host.endswith(".ru") or re.search("[а-яё]", ref["quote"], re.I)
        place = ref["place"]
        tag = x["name"]
        if tag == host and "::" in place:
            tag = place.split("::")[-1].strip()
        if not (
            re.fullmatch(r"[а-яёa-z-]{3,30}", tag, re.I)
            and not d.competitors.PRIVATE.search(tag)
            and tag.lower() in (place + " " + ref["quote"]).lower()
        ):
            tag = host.split(".")[0]
        if not re.fullmatch(r"[a-zа-яё-]{3,32}", tag, re.I):
            continue
        plan.append(
            (
                host,
                "ru_exa" if local else "en",
                f"site:{host} {topic} поставки заказчику внедрили применение Россия"
                if local
                else f"site:{host} {p['en']} {tag} installed customer supply contract",
            )
        )
        plan.append(
            (
                host,
                "ru" if local else "en",
                f'"{tag}" {topic} контракт заказчик поставил -site:{host}'
                if local
                else f'"{tag}" {p["en"]} operator field contract -site:{host}',
            )
        )
    return plan


async def follow(items, p):
    tasks = follow_plan(items, p)
    if not tasks:
        return {}
    results = await checkpoint(
        "depth.contracts",
        tasks,
        lambda: public.request(tasks, d.v.credentials()),
        usable=lambda rows: any(r.get("items") for _, r in rows),
    )
    pages = {}
    for domain, row in results:
        for x in row["items"]:
            text = x.get("document_text") or ""
            if len(text) < 400 or not allowed(x, p) or not applicable(text, p):
                continue
            u = public.clean(x["url"])
            pages[(domain, u)] = dict(
                source=domain,
                place=d.flatten(x.get("title") or "")[:127],
                url=u,
                body=text[:15500],
                sha=fingerprint(text),
            )
    return dict(
        pages=list(pages.values()),
        requested=len(tasks),
        responses=sum(bool(r.get("items")) for _, r in results),
    )
