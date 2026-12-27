"""Find corporate documents. Only fetch public HTTPS pages scoped to each origin."""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

import httpx

from ..research import deep, search_routes
from ..research import industry_reader as reader
from ..research.memo_sources import source_url
from . import automatic, identity_roles, identity_web, team_search, verification
from .identity_web import mark, root
from .intro import name_key, normalized

VERSION = "official-1"
_active = ContextVar("official_sites", default=None)
CONTACT = re.compile(
    r"контакт|реквизит|реквизи|contact|kontakt|rekviz|requis|карточка компании|"
    r"юридическ|сведения об организац|legal|правовые документы|/(?:docs|documents)/?$",
    re.I,
)
CONTRACT = re.compile(
    r"оферт|условия|лиценз|правооблад|пользовательск|license|terms|eula|договор|agreement|ofert",
    re.I,
)
ABOUT = re.compile(
    r"^о нас\b|о компани|о группе|about|/company/?$|сведения|it-компани|аккредитац", re.I
)
POLICY = re.compile(
    r"политик|персональн|обработк. данных|конфиденц|privacy|policy|personaldata", re.I
)
URL = re.compile(r"(?:@|https?://|www\.)(?:www\.)?((?:[a-z0-9-]+\.)+[a-z]{2,12})\b", re.I)
BLOCK = (
    identity_web.DIRECTORIES
    | automatic.EXCLUDE
    | deep.SKIP
    | {
        "companium.ru",
        "firmalyze.ru",
        "b2book.ru",
        "b2b.house",
        "okvedo.ru",
        "tochka.com",
        "innproverka.ru",
        "datanewton.ru",
        "rusprofile.com",
        "yell.ru",
        "habr.com",
        "2gis.ru",
    }
)


@dataclass
class Session:
    docs: dict = field(default_factory=dict)
    attempted: set = field(default_factory=set)
    leads: list = field(default_factory=list)
    records: dict = field(default_factory=dict)
    product: str = ""


@contextmanager
def collect():
    state = Session()
    token = _active.set(state)
    try:
        yield state
    finally:
        _active.reset(token)


async def read(url, domain):
    state = _active.get()
    if state is not None and (url, domain) in state.docs:
        return state.docs[url, domain]
    if state is not None:
        state.attempted.add(url)
    doc = await reader.read(url, domain)
    if state is not None and len(state.docs) < 28 and doc.get("status") in ("read", "needs_ocr"):
        state.docs[url, domain] = doc
    return doc


def policy_only(source, state):
    url = source.split("#", 1)[0]
    return bool(
        POLICY.search(urlsplit(url).path)
        or any(
            doc.get("url") == url
            and POLICY.search(
                (doc.get("title") or "") + " " + normalized(" ".join(doc.get("pages") or []))[:85]
            )
            for doc in state.docs.values()
        )
    )


def suggest(url):
    state = _active.get()
    if state is not None and url not in state.leads and len(state.leads) < 70:
        state.leads.append(url)


def remember_card(ident, raw):
    # A hit from a search result is only a way to find the registry card.
    state = _active.get()
    if state is not None:
        state.records[ident["inn"]] = (ident, raw)


def remember(f, sources, records):
    state = _active.get()
    if state is None:
        return
    state.leads.extend(x["url"] for x in sources if x.get("url"))
    state.product = f.get("product") or ""
    state.records.update(records)


def safe_host(host):
    if not host or not identity_web.DOMAIN.fullmatch(host) or len(host) > 96:
        return False
    if not host.endswith(
        (
            ".ru",
            ".su",
            ".com",
            ".org",
            ".io",
            ".tech",
            ".net",
            ".pro",
            ".ai",
            ".xyz",
            ".company",
            ".group",
        )
    ):
        return False
    url = source_url("https://" + host + "/")
    return bool(url and host not in BLOCK and deep.publisher(url) not in BLOCK)


def explicit_sites(report):
    """Treat the contact address and printed URL on a final slide as a shared lead."""
    sites = {h: set(ns) for h, ns in automatic.domains(report).items() if safe_host(h)}
    for page in report["slides"][-2:]:
        text = page["text"].lower()
        if re.search(r"контакты (клиента|партнёра|заказчика)|источник:|сравнение|конкуренты", text):
            continue
        found = Counter(URL.findall(text))
        for host, count in found.items():
            if count >= 2 and "@" + host in text and safe_host(host):
                sites.setdefault(host, set()).add(page["number"])
    return sites


def labels(report, roles):
    labels = {}

    def add(label, n):
        if not label or not 4 <= len(label) <= 50 or len(label.split()) > 4:
            return
        if not re.fullmatch(r"[a-zа-яё0-9 -]+", label, re.I) or re.search(r"\d{4}", label):
            return
        if name_key(label) in team_search.GENERIC or not re.search("[а-яa-z]", label, re.I):
            return
        if any(
            set(name_key(m["name"]).split()) & set(name_key(label).split())
            for m in roles["mentions"]
            if m.get("kind") == "person"
        ):
            return
        if any(
            m["role"] in identity_roles.EXTERNAL and root(m["name"]) == root(label)
            for m in roles["mentions"]
        ):
            return
        labels.setdefault(label, set()).add(n)

    for m in roles["mentions"]:
        if m["role"] == "applicant" and identity_roles.FORM.match(m["name"]):
            add(root(m["name"]), m["slide"])
    if roles.get("brand"):
        add(roles["brand"]["name"], roles["brand"]["slide"])
    for m in roles["mentions"]:
        if m["role"] in ("applicant", "parent"):
            add(root(m["name"]), m["slide"])
    # A repeated product mark can locate a site, but cannot select its legal entity.
    if not labels:
        marks = Counter(
            k
            for s in report["slides"]
            for k in re.findall(r"\b[A-Z][a-z]+[A-Z][a-zA-Z]+\b", s["text"])
        )
        for key, n in marks.most_common(2):
            if n > 1:
                for s in report["slides"]:
                    if key in s["text"]:
                        add(key, s["number"])
    return labels


def equivalent(brand, domain):
    def folded(v):
        return (
            mark(v)
            .replace("kh", "h")
            .replace("c", "k")
            .replace("z", "s")
            .replace("ey", "ei")
            .replace("y", "i")
        )

    a, b = folded(brand), folded(domain.split(".")[0])
    # A camel-case product may share a prefix with its manufacturer. Discovery only.
    if (m := re.match(r"^([A-Z][a-z]{4,})[A-Z]", brand)) and b.startswith(folded(m[1])):
        return True
    return len(a) >= 4 and b in {a, a + "group", a + "holding", a + "ru"}


def urls_for(urls, labels):
    for url in urls:
        if not source_url(url):
            continue
        host = deep.publisher(url)
        if safe_host(host) and any(equivalent(b, host) for b in labels):
            yield host


async def origins(report, roles, review, state, keys):
    sites = explicit_sites(report)
    words = labels(report, roles)
    seeds = list(sorted(sites, key=lambda h: (-len(sites[h]), h)))
    for c in review.get("candidates", []):
        rec = state.records.get(c["inn"])
        if rec and (c.get("director") or c.get("domain_match") or c.get("applicant")):
            domain = rec[0].get("domain")
            if safe_host(domain):
                seeds.append(domain)
    seeds.extend(urls_for(state.leads, words))
    if (
        not seeds
        and words
        and search_routes.corporate(keys)
        and not any(identity_web.REJECT.search(s["text"]) for s in report["slides"])
    ):
        terms = {}
        for word in words:
            terms.setdefault(word.casefold(), word)
        for term in list(terms.values())[:2]:
            # Public marks only. Never send slide sentences, contacts, or people.
            if len(term.split()) > 3 or len(term) > 42 or re.search(r"\d{4}", term):
                continue
            if len(term.split()) > 1 and not any(
                root(m["name"]) == root(term) and identity_roles.FORM.match(m["name"])
                for m in roles["mentions"]
            ):
                continue
            if (
                not any(
                    root(m["name"]) == root(term) and identity_roles.FORM.match(m["name"])
                    for m in roles["mentions"]
                )
                and sum(name_key(term) in name_key(page["text"]) for page in report["slides"]) < 2
            ):
                continue
            query = f'"{term}" сайт разработчика реквизиты ИНН правообладатель'
            async with httpx.AsyncClient(
                timeout=8, trust_env=False, proxy=verification.search_proxy()
            ) as client:
                result = await deep.fetch(client, search_routes.corporate(keys), "ru", query)
            state.leads.extend(x["url"] for x in result.get("items", []) if x.get("url"))
            seeds.extend(urls_for(state.leads, words))
            if seeds:
                break
    return list(dict.fromkeys(seeds))[:3], sites, words


def priority(label, url, brands):
    path = unquote(urlsplit(url).path)
    hint = normalized(label + " " + path)
    if path.lower().endswith(".pdf") and (CONTRACT.search(hint) or CONTACT.search(hint)):
        return 1
    if CONTACT.search(hint):
        return 1
    if any(len(mark(b)) >= 5 and mark(b) == mark(label) for b in brands):
        return 2
    if CONTRACT.search(hint):
        return 3
    if ABOUT.search(hint):
        return 4
    if POLICY.search(hint):
        return 5
    if path.lower().endswith(".pdf") and re.search(r"устав|лиценз|карточк|выписк", hint):
        return 6
    return 0


async def crawl(origins, state, words):
    """Prioritise company and product pages, then the legal files they link to."""
    docs = {}
    seen = set(state.attempted)
    gate = asyncio.Semaphore(4)

    async def get(url, host):
        async with gate:
            try:
                doc = await asyncio.wait_for(read(url, host), 9)
            except (TimeoutError, asyncio.TimeoutError, httpx.HTTPError, ValueError):
                return
            target = source_url(doc.get("url", ""))
            if (
                target
                and reader.scoped(target, host)
                and doc.get("status") in ("read", "needs_ocr")
            ):
                docs[target] = doc

    queue = {}

    def offer(host, url, label, home=False):
        if (
            not source_url(url)
            or not reader.scoped(url, host)
            or len(url) > 410
            or urlsplit(url).query
        ):
            return
        if not reader.safe_link("https://" + host + "/", url) or url in seen or url in docs:
            return
        rank = priority(label, url, [*words, state.product])
        if home or rank:
            # Prefer legal documents actually linked by the site over duplicate regional contacts.
            queue[url] = (0 if home else rank + (5 if not label else 0), host)

    for host in origins:
        offer(host, "https://" + host + "/", "", True)
        for url in state.leads:
            offer(host, url, "")
        for (u, _), doc in state.docs.items():
            if reader.scoped(u, host) and reader.scoped(doc["url"], host):
                docs[doc["url"]] = doc
                seen.add(u)
    for limit in [4, 6, 4]:
        for doc in list(docs.values()):
            for host in origins:
                if reader.scoped(doc["url"], host):
                    for label, url in doc.get("links", []):
                        offer(host, url, label)
        batch = sorted(
            (u for u in queue if u not in seen and u not in docs),
            key=lambda u: (queue[u][0], len(u), u),
        )[:limit]
        if not batch:
            break
        seen.update(batch)
        await asyncio.gather(*(get(url, queue[url][1]) for url in batch))
    return list(docs.values())
