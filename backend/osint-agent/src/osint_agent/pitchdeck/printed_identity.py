"""Resolve a printed company name using its own site and an active registry card."""

import asyncio
import re
from collections import defaultdict
from urllib.parse import urlsplit

import httpx

from ..connectors.checko import CheckoConnector
from ..research import deep, russian
from . import automatic, discovery, identity_probe, identity_web, registry_match, team_search
from .intro import LEGAL, name_key


def _spelling(value):
    # For finding a site only. Never compare two legal names by transliteration.
    return identity_web.mark(value).replace("c", "k").replace("kh", "h")


def lead(report):
    """The legal label and the domain may be printed on different pages."""
    if not identity_probe.eligible(report):
        return None
    pages, companies, _ = identity_probe.snippets(report)
    if not companies:
        return None
    sites = automatic.domains(report)
    repeated = defaultdict(set)
    for n, text in pages.items():
        if re.search(r"источник[и]?\s*:|конкурент|сайт партн[её]ра|наши клиенты", text, re.I):
            continue
        for match in automatic.DOMAIN.finditer(text.lower()):
            repeated[match[1]].add(n)
    for host, ns in repeated.items():
        if len(ns) >= 2 and len(ns) * 2 >= len(pages):
            sites.setdefault(host, set()).update(ns)
    hosts = identity_web.site_names({"sites": sites})
    if len(hosts) != 1:
        return None
    host = next(iter(hosts))
    names = {
        name_key(c["name"])
        for c in companies
        if _spelling(c["query"]) == _spelling(host.split(".")[0])
    }
    if len(names) != 1:
        return None
    legal = next(iter(names))
    if set(automatic.introductions(report)) - {legal}:
        return None
    entries = [c for c in companies if name_key(c["name"]) == legal]
    label = entries[0]["query"]
    if len(label) < 4 or label.casefold() in team_search.GENERIC:
        return None
    for text in pages.values():
        for match in LEGAL.finditer(text):
            if name_key(match[0]) != legal:
                continue
            before = text[max(0, match.start() - 85) : match.start()]
            if identity_probe.OTHER.search(before) or registry_match.MAKER.search(before):
                return None
    return dict(
        legal=legal,
        label=entries[0]["name"],
        query=label,
        host=host,
        domain_slides=sites[host],
        slides={c["slide"] for c in entries},
        years={c["year"] for c in entries if c["year"]},
    )


async def _by_name(client, key, cue):
    # Multiword queries often return a union. Search is a lead, never proof of uniqueness.
    response = await CheckoConnector()._search(
        key, dict(by="name", obj="org", query=cue["query"], active=True, limit=100), client=client
    )
    if not response.success:
        return {}
    return {
        h["inn"]: h.get("ogrn")
        for h in response.data["results"]
        if russian.legal(h.get("inn")) and name_key(h.get("name") or "") == cue["legal"]
    }


def _policy(doc):
    return re.search(
        r"privacy|policy|политик\w* (?:обработки|конфиденциальности)",
        urlsplit(doc["url"]).path + " " + doc["text"][:120],
        re.I,
    )


def _paired_title(text, legal, inn, ogrn):
    """Match within one company block. Bank or partner details elsewhere are separate."""
    labels = list(LEGAL.finditer(text))
    for n, label in enumerate(labels):
        if name_key(label[0]) != legal:
            continue
        end = labels[n + 1].start() if n + 1 < len(labels) else len(text)
        block = text[label.end() : min(end, label.end() + 750)]
        if automatic.identifiers(block) == ({inn}, {ogrn}):
            return True
    return False


def _proof(cue, docs, ident, raw, trace):
    legal = cue["legal"]
    if name_key(ident["legal_name"]) != legal:
        trace["result"] = "registry_name_conflict"
        return None
    domains = russian.registry_domains(raw)
    registered_host = cue["host"] in domains
    trace["registered_host"] = registered_host
    # A company may publish a separate product website. Only use an alternate
    # origin with independent confirmation from the card and both legal IDs.
    emails = (raw.get("Контакты") or {}).get("Емэйл") or []
    if isinstance(emails, str):
        emails = [emails]
    same_mail_domain = any(
        isinstance(v, str)
        and v.count("@") == 1
        and v.rsplit("@", 1)[1].strip().lower() == cue["host"]
        for v in emails
    )
    trace["mail_domain_match"] = same_mail_domain
    alternate = bool(domains and not registered_host)
    if alternate and not same_mail_domain:
        trace["result"] = "registry_domain_conflict"
        return None
    registered = (raw.get("ДатаРег") or "")[:4]
    if registered.isdigit() and any(int(registered) > int(y) for y in cue["years"]):
        trace["result"] = "registration_date_conflict"
        return None
    trace["result"] = "no_paired_identifiers"
    for doc in docs:
        text = doc["text"]
        if _policy(doc):
            continue
        titles = {name_key(m[0]) for m in LEGAL.finditer(text)}
        inns, ogrns = automatic.identifiers(text)
        pair = inns == {ident["inn"]} and ogrns == {raw["ОГРН"]}
        if alternate:
            if titles == {legal} and pair:
                return doc["url"], "название, ИНН и ОГРН"
            continue
        if pair and legal in titles and _paired_title(text, legal, ident["inn"], raw["ОГРН"]):
            return doc["url"], "название, ИНН и ОГРН"
        if titles == {legal}:
            if inns == {ident["inn"]}:
                return doc["url"], "название и ИНН"
            if ogrns == {raw["ОГРН"]} and registered_host:
                return doc["url"], "название и ОГРН"
            if registered_host and identity_web.address_pages(
                dict(applicant={legal: [1]}, text={1: text}), raw, legal
            ):
                return doc["url"], "название и юридический адрес"
        # A table can use a plain title without quotation marks, or contain
        # just the identifiers. Validate both numbers and the registered site.
        if not titles and pair:
            if registered_host or f" {legal} " in f" {name_key(text)} ":
                return doc["url"], "ИНН и ОГРН"
    return None


async def resolve(report, key, trace=None):
    cue = lead(report)
    if not cue or not key:
        return None
    if trace is None:
        trace = {}
    trace.update(
        result="lookup_interrupted",
        name_slides=sorted(cue["slides"]),
        domain_slides=sorted(cue["domain_slides"]),
    )
    host = cue["host"]
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        names, pages = await asyncio.gather(
            discovery.limited(_by_name, client, key, cue, seconds=9, default={}),
            identity_web.pages(dict(sites={host: cue["domain_slides"]}), []),
        )
        docs = [x for x in pages if x.get("read") and deep.host(x["url"]) == host]
        trace.update(name_hits=len(names), pages=len(docs))
        if not docs:
            trace["result"] = "no_first_party_pages"
            return None
        inns, ogrns = set(), set()
        for doc in docs:
            a, b = automatic.identifiers(doc["text"])
            inns.update(a)
            ogrns.update(b)
        trace.update(inn_count=len(inns), ogrn_count=len(ogrns))
        if len(inns) > 1 or len(ogrns) > 1:
            trace["result"] = "site_conflict"
            return None
        # A numbered official card can resolve homonyms even if the name search was partial.
        possible = inns or set(names)
        if len(possible) != 1:
            trace["result"] = "unresolved_name"
            return None
        inn = next(iter(possible))
        trace["result"] = "registry_unavailable"
        payload = await russian.registry(client, key, inn)
    raw = payload["data"]
    card = registry_match.record(raw, inn)
    if not card or not card["active"]:
        trace["result"] = "inactive_or_invalid"
        return None
    if ogrns - {card["ogrn"]} or (names.get(inn) and names[inn] != card["ogrn"]):
        trace["result"] = "ogrn_conflict"
        return None
    ident = russian.identify(inn, payload)
    evidence = _proof(cue, docs, ident, raw, trace)
    if not evidence:
        return None
    url, field = evidence
    trace["result"] = "verified"
    ident.update(domain=host, registry_record=card)
    extra = (
        "В Чеко указан другой сайт, но домен почты совпал с сайтом из презентации. "
        if (russian.registry_domains(raw) and not trace["registered_host"])
        else ""
    )
    return automatic.Binding(
        ident,
        card["ogrn"],
        sorted(cue["slides"] | cue["domain_slides"]),
        "В презентации указаны название компании и сайт. "
        f"На сайте и в Чеко совпали {field}. {extra}"
        "Получателя инвестиций нужно подтвердить отдельно.",
        url,
        team_match=True,
    )
