"""Public search leads are separate from evidence acquired from a company's site."""

import asyncio
import re
from urllib.parse import urlsplit

import httpx

from ..research import deep, industry_reader, russian, search_routes
from ..research.memo_sources import source_url
from . import automatic, discovery, registry_match, team_search, verification
from .intro import LEGAL, name_key, normalized

DIRECTORIES = {
    "checko.ru",
    "rusprofile.ru",
    "list-org.com",
    "saby.ru",
    "sbis.ru",
    "audit-it.ru",
    "spark-interfax.ru",
    "zachestnyibiznes.ru",
    "companies.rbc.ru",
    "tbank.ru",
    "rbc.ru",
    "tadviser.ru",
    "kommersant.ru",
    "bo.nalog.gov.ru",
}
LEGAL_PAGE = re.compile(
    r"реквизит|контакт|оферт|соглашени|политик|юридическ|contact|requis|rekviz|"
    r"legal|imprint|mentions-legales|terms|policy|privacy|ofert|kontakt|about|"
    r"о компании|карточка (?:организации|компании)|company/documents|реквизиты",
    re.I,
)
FORM = re.compile(r"^(?:(?:пао|ао|ооо|зао|оао|ано|дпо|гк|группа компаний) )+")
FOREIGN = r"(?:SE|PLC|LLC|Ltd\.?|Inc\.?|Corp\.?|GmbH|AG|S\.?A\.?|SAS|BV|NV|Limited)"
TOKEN = re.compile(r"[a-zа-яё][a-zа-яё0-9-]{2,33}", re.I)
DOMAIN = re.compile(r"[a-z0-9][a-z0-9-]{1,60}\.[a-z]{2,12}")
REJECT = re.compile(
    r"конфиденциал|коммерческ\w+ тайн|не для распространения|confidential|internal use only", re.I
)


def root(text):
    return FORM.sub("", name_key(text))


def mark(text):
    return team_search.latin(root(text)).replace(" ", "").replace("ks", "x")


def names(f):
    return {mark(s) for s in (f["brand"], f.get("alias"), *f.get("applicant", {})) if s} - {""}


def site_names(f):
    return {
        domain
        for domain in f["sites"]
        if DOMAIN.fullmatch(domain)
        and domain not in automatic.EXCLUDE | deep.SKIP | DIRECTORIES
        and source_url("https://" + domain + "/")
    }


def foreign_name(f):
    """Literal brand + legal suffix on a separate slide. Never turn it into a Russian INN."""
    if "foreign_literal" in f:
        return f["foreign_literal"]
    # A project may use an acronym on the cover and a different registered name.
    # Accept an explicit applicant repeated on the cover, never the first partner.
    applicants = {}
    cover = name_key(f["text"].get(1, ""))
    for n, line in f["text"].items():
        if n == 1 or team_search.OUTSIDE.search(line[:75]):
            continue
        for m in re.finditer(
            rf"(?:заявитель проекта|project applicant)[\s:—–•▪-]+"
            rf"([a-z][a-z0-9-]{{2,30}}(?: [a-z0-9-]{{2,25}}){{0,3}}?[, ]+{FOREIGN})(?!\w)",
            line, re.I,
        ):
            label = m[1].rstrip(".")
            if label.isascii() and f" {name_key(label)} " in f" {cover} ":
                applicants[name_key(label)] = dict(company=label, slides=[1, n], applicant=True)
    if applicants:
        return next(iter(applicants.values())) if len(applicants) == 1 else None
    brand = f["brand"]
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{2,30}(?: [A-Za-z0-9-]{2,20}){0,2}", brand):
        return None
    pattern = re.compile(rf"(?<![\w-])({re.escape(brand)})[ ,]+({FOREIGN})(?!\w)", re.I)
    evidence = {}
    for n, line in f["text"].items():
        if team_search.OUTSIDE.search(line[:75]):
            continue
        for m in pattern.finditer(line):
            if m[2].isupper() or len(m[2]) > 2:
                evidence.setdefault(m[2].upper().rstrip("."), (m[0].rstrip("."), n))
    if len(evidence) == 1:
        label, page = next(iter(evidence.values()))
        return dict(company=label, slides=sorted({1, page}))


def public_term(f):
    """Allow a corroborated, short mark. Never interpolate a slide, person or product sentence."""
    if REJECT.search(f["text"].get(1, "")):
        return ""
    brand = f["brand"] or f.get("alias", "")
    words = brand.split()
    if not 1 <= len(words) <= 3 or len(brand) > 48:
        return ""
    if not all(TOKEN.fullmatch(w) or (w.isupper() and w.isalpha() and len(w) <= 2) for w in words):
        return ""
    if re.search(r"\d{4}", brand) or name_key(brand) in team_search.GENERIC:
        return ""
    if any(
        set(name_key(p).split()) & set(name_key(brand).split())
        for p in (*f["people"], *f.get("short_people", {}))
    ):
        return ""
    corroborated = (
        any(mark(d.split(".")[0]) == mark(brand) for d in site_names(f))
        or any(mark(k) == mark(brand) for k in f.get("applicant", {}))
        or foreign_name(f)
    )
    if not corroborated:
        if len(words) == 2 and words[1].isupper() and len(words[1]) <= 4:
            if (
                len(words[0]) >= 4
                and sum(f" {name_key(brand)} " in f" {name_key(t)} " for t in f["text"].values())
                >= 2
            ):
                return brand
        short_mark = (
            len(brand) == 3
            and brand.isupper()
            and any(
                mark(brand) == mark(root(k).split()[0]) for k in f.get("applicant", {}) if root(k)
            )
        )
        if len(words) != 1 or (len(brand) < 4 and not short_mark) or f["group"]:
            return ""
        if re.search(r"(?:ович|евич|овна|евна|ична|ский|ская|енко|ова|ева|ов|ев)$", brand, re.I):
            return ""
        if sum(f" {name_key(brand)} " in f" {name_key(t)} " for t in f["text"].values()) < 2:
            return ""
    return brand


def verified_terms(f, records):
    """Expand a mark only to a full registered name supported by a team member."""
    terms = set()
    for ident, row in records.values():
        legal = root(ident["legal_name"])
        if not re.fullmatch(r"[а-яёa-z0-9 -]{4,55}", legal, re.I):
            continue
        if not f["brand"] or name_key(f["brand"]) not in legal.split():
            continue
        officers = [p for p in (row.get("Руковод") or []) if not p.get("Недост")]
        founders = [p for p in (row.get("Учред") or {}).get("ФЛ") or [] if not p.get("Недост")]
        people = {name_key(p.get("ФИО") or "") for p in officers + founders}
        if any(name_key(full) in people for full in f["people"]):
            terms.add(legal)
            continue
        for short in f.get("short_people", {}):
            words = name_key(short).split()
            if len(words) == 2 and any(
                name_key(o.get("ФИО") or "").split()[:2] in (words, words[::-1]) for o in officers
            ):
                terms.add(legal)
    return terms


def public_queries(f, hits):
    if any(REJECT.search(line) for line in f["text"].values()):
        return []
    registered = sorted(
        {
            root(h["name"])
            for h in hits.values()
            if h.get("name")
            and mark(h["name"]) == mark(f["brand"])
            and re.fullmatch(r"[а-яёa-z0-9 -]{4,55}", root(h["name"]), re.I)
        }
    )
    official = f.get("registered_terms") or set()
    term = (
        next(iter(official))
        if len(official) == 1
        else (registered[0] if registered else public_term(f))
    )
    domains = sorted(site_names(f))
    if not term and len(domains) != 1:
        return []
    if term and (foreign := foreign_name(f)):
        term = foreign["company"]
        return [
            f'"{term}" official website legal notice registered office company registration',
            f'"{term}" legal information terms of use publisher',
        ]
    first = (
        f'"{term}" группа компаний официальный сайт структура группы'
        if f["group"]
        else f'"{term}" официальный сайт компания реквизиты ИНН'
    )
    if len(term) == 3 and f.get("applicant"):
        legal = next(iter(f["applicant"]))
        if re.fullmatch(r"[а-яёa-z0-9 -]{5,52}", legal, re.I) and not re.search(r"\d{4}", legal):
            return [first, f'"{legal}" ИНН реквизиты сайт']
    if len(domains) == 1:
        second = f"site:{domains[0]} ИНН ОГРН контакты реквизиты оферта"
        if term and not f["group"]:
            first = f'"{term}" "{domains[0]}" ИНН ОГРН организация'
        return [first, second] if term else [second]
    return [first, f'"{term}" компания производитель разработчик контакты ОГРН']


def related(f, url):
    host = deep.host(url)
    if (item := foreign_name(f)) and mark(deep.publisher(url).split(".")[0]) == mark(
        item["company"].rsplit(" ", 1)[0]
    ):
        return True
    return host in site_names(f) or mark(deep.publisher(url).split(".")[0]) in {
        name + suffix for name in names(f) if len(name) >= 3 for suffix in ("", "group", "holding")
    }


async def public_sources(f, hits, keys):
    if not search_routes.corporate(keys):
        return [], "disabled"
    queries = public_queries(f, hits)
    if not queries:
        return [], "no_public_name"
    found = {}
    failed = False
    async with httpx.AsyncClient(
        timeout=12, trust_env=False, proxy=verification.search_proxy()
    ) as client:
        for query in queries:
            response = await deep.fetch(client, search_routes.corporate(keys), "ru", query)
            failed |= response.get("status") in {"error", "rate_limited", "unavailable"}
            for item in response.get("items") or []:
                url = source_url(item.get("url") or "")
                if not url or deep.publisher(url) in deep.SKIP | automatic.EXCLUDE:
                    continue
                from . import official_sources

                official_sources.suggest(url)
                text = normalized(
                    " ".join(item.get(k) or "" for k in ("title", "passage", "document_text"))
                )[:24000]
                own = related(f, url)
                if not own and not any(
                    f" {name_key(v)} " in f" {name_key(text)} "
                    for v in (f["brand"], f.get("alias"))
                    if v
                ):
                    continue
                found[url] = dict(url=url, text=text, related=own, read=False)
    return list(found.values()), "ok" if found else ("error" if failed else "empty")


async def pages(f, sources):
    """Read bounded HTTPS pages with the existing pinned-address reader, never a search snippet."""
    urls = {}
    for domain in sorted(site_names(f))[:2]:
        urls[f"https://{domain}/"] = domain
    for s in sources:
        url = s["url"]
        if not s["related"] or deep.publisher(url) in DIRECTORIES or urlsplit(url).query:
            continue
        domain = deep.publisher(url)
        if domain not in urls.values() and len(set(urls.values())) >= 3:
            continue
        if LEGAL_PAGE.search(urlsplit(url).path) and list(urls.values()).count(domain) < 3:
            urls[url] = domain
        urls.setdefault(f"https://{domain}/", domain)
    gate = asyncio.Semaphore(4)

    async def read(url, domain):
        async with gate:
            from . import official_sources

            return await discovery.limited(
                official_sources.read, url, domain, seconds=7, default={}
            )

    fetched = []
    # Keep the existing crawl bounded. A company card is often a PDF one
    # click beyond the contact page. Read only labelled same-site files.
    cards = {}
    for _ in range(2):
        batch = list(urls.items())[: max(0, 9 - len(fetched))]
        if not batch:
            break
        docs = await asyncio.gather(*(read(u, d) for u, d in batch))
        fetched.extend(zip(batch, docs))
        urls = {}
        for (_, domain), doc in fetched:
            for label, link in doc.get("links", []):
                if (
                    source_url(link)
                    and industry_reader.scoped(link, domain)
                    and LEGAL_PAGE.search(label + " " + urlsplit(link).path)
                    and not urlsplit(link).query
                    and len(link) < 350
                    and not any(link == u for (u, _), _doc in fetched)
                ):
                    if urlsplit(link).path.lower().endswith(".pdf") and re.search(
                        r"реквизит|карточк|requisites|rekviz|company.card", label + " " + link, re.I
                    ):
                        cards.setdefault(link, domain)
                    urls.setdefault(link, domain)
        urls = dict(sorted(urls.items(), key=lambda pair: not automatic.CONTACT.search(pair[0])))
    seen = {u for (u, _), _doc in fetched}
    extra = [(u, d) for u, d in cards.items() if u not in seen][:2]
    if extra:
        fetched.extend(zip(extra, await asyncio.gather(*(read(u, d) for u, d in extra))))
    result = {}
    for (_, domain), doc in fetched:
        url = source_url(doc.get("url", ""))
        if not url or not industry_reader.scoped(url, domain) or not doc.get("pages"):
            continue
        if doc.get("format") == "pdf":
            for page_no, page in enumerate(doc["pages"], 1):
                ref = f"{url}#page={page_no}"
                result[ref] = dict(url=ref, text=normalized(page), related=True, read=True)
        else:
            text = normalized(" ".join([*doc["pages"], *doc.get("legal_labels", [])])[:650000])
            result[url] = dict(url=url, text=text, related=True, read=True)
    return list(result.values())


def foreign_evidence(f, sources):
    literal = foreign_name(f)
    if not literal:
        return None
    label = name_key(literal["company"])
    for s in sorted(sources, key=lambda x: not x.get("read")):
        if not s.get("related") or not LEGAL_PAGE.search(urlsplit(s["url"]).path):
            continue
        if deep.publisher(s["url"]) in DIRECTORIES or not s.get("read"):
            continue
        if f" {label} " in f" {name_key(s['text'])} ":
            return dict(literal, url=s["url"])
    return literal


async def registry_evidence(client, f, foreign, sources):
    """Look up only a public, site-confirmed legal name. No contacts or slide text."""
    label = foreign["company"]
    if (
        not foreign.get("url") or not public_term(f)
        or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9 ,.-]{2,79}", label)
        or any(REJECT.search(line) for line in f["text"].values())
    ):
        return None
    own = [s for s in sources if s.get("read") and s.get("related")
           and s["url"] == foreign["url"] and LEGAL_PAGE.search(urlsplit(s["url"]).path)
           and deep.publisher(s["url"]) not in DIRECTORIES
           and f" {name_key(label)} " in f" {name_key(s['text'])} "]
    if not own or not related(f, foreign["url"]):
        return None
    endpoint = "https://api.gleif.org/api/v1/lei-records"
    response = await client.get(
        endpoint, params={"filter[entity.legalName]": label, "page[size]": 10},
        timeout=5, follow_redirects=False,
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload["data"]
    pagination = payload["meta"]["pagination"]
    if pagination["total"] != len(rows) or pagination["lastPage"] != 1:
        return None
    matches = [
        row for row in rows
        if name_key(row["attributes"]["entity"]["legalName"]["name"]) == name_key(label)
    ]
    if len(matches) != 1:
        return None
    attributes = matches[0]["attributes"]
    lei = matches[0]["id"]
    entity, registration = attributes["entity"], attributes["registration"]
    if not (
        re.fullmatch(r"[A-Z0-9]{18}\d{2}", lei) and attributes.get("lei") == lei
        and entity["status"] == "ACTIVE" and registration["status"] == "ISSUED"
        and registration["corroborationLevel"] == "FULLY_CORROBORATED"
    ):
        return None
    number = re.sub(r"[\s.-]", "", entity.get("registeredAs") or "")
    # A name alone is not proof of identity. Distinguish name and number matches.
    numbered = False
    if re.fullmatch(r"[A-Za-z0-9]{7,25}", number):
        pattern = r"(?<!\w)" + r"[\s.-]*".join(number) + r"(?!\w)"
        numbered = any(
            f" {name_key(label)} " in f" {name_key(s['text'][max(0,m.start()-650):m.end()+650])} "
            for s in own for m in re.finditer(pattern, s["text"], re.I)
        )
    return dict(url=endpoint + "/" + lei, number_match=numbered)


def address_pages(f, row, legal):
    """Exact street address in the same applicant block. A city alone is not enough."""
    address = row.get("ЮрАдрес") or {}
    if not isinstance(address, dict) or address.get("Недост"):
        return []
    value = name_key(address.get("АдресРФ") or "")
    if len(value.split()) < 5 or not re.search(r"\b\d{1,5}\b", value):
        return []
    return [
        n
        for n in f.get("applicant", {}).get(legal, ())
        if f" {value} " in f" {name_key(f['text'][n])} "
        and len(set(name_key(m[0]) for m in LEGAL.finditer(f["text"][n]))) == 1
    ]


def web_ids(sources):
    """Prefer numbered details on first-party pages. Never use a directory as proof."""
    ids = {}
    for s in sorted(sources, key=lambda v: not v.get("read")):
        a, b = automatic.identifiers(s["text"])
        if len(a) == 1 and len(b) <= 1:
            ids.setdefault(next(iter(a)), next(iter(b), None))
    return ids


async def add_cards(client, key, f, sources, records):
    from . import official_sources

    leads = web_ids(sources)
    missing = [i for i in leads if i not in records]
    partial = len(missing) > 5
    for inn in missing[:5]:
        try:
            response = await russian.registry(client, key, inn)
            row = response["data"]
            card = registry_match.record(row, inn)
            if not card or not card["active"] or (leads[inn] and leads[inn] != card["ogrn"]):
                continue
            ident = russian.identify(inn, response)
            official_sources.remember_card(ident, row)
            if card["company"] and (
                mark(card["company"]) in names(f)
                or ident["domain"] in site_names(f)
                or any(
                    s.get("read") and inn in automatic.identifiers(s["text"])[0] for s in sources
                )
            ):
                records[inn] = (ident, row)
        except (ValueError, KeyError, TypeError, httpx.HTTPError):
            partial = True
    return partial


def corporate_link(f, ident, row, sources):
    """Require a single unambiguous pair on the same origin. Veto mixed-company pages."""
    inn, ogrn = ident["inn"], row["ОГРН"]
    domain = ident.get("domain")

    def priority(s):
        labels = {name_key(m[0]) for m in LEGAL.finditer(s["text"])} if s.get("read") else set()
        return labels != {name_key(ident["legal_name"])}

    for s in sorted(sources, key=priority):
        if not s.get("read"):
            continue
        host = deep.host(s["url"])
        if domain and host != domain:
            continue
        a, b = automatic.identifiers(s["text"])
        if a != {inn} or b - {ogrn}:
            continue
        if any(
            x.get("read")
            and deep.host(x["url"]) == host
            and (
                automatic.identifiers(x["text"])[0] - {inn}
                or automatic.identifiers(x["text"])[1] - {ogrn}
            )
            for x in sources
        ):
            continue
        titles = {name_key(m[0]) for m in LEGAL.finditer(s["text"])}
        if name_key(ident["legal_name"]) not in titles:
            continue
        if host not in site_names(f) and mark(ident["legal_name"]) not in names(f):
            if domain != host or root(ident["legal_name"]) not in f.get("registered_terms", ()):
                continue
        return s["url"]
    return ""
