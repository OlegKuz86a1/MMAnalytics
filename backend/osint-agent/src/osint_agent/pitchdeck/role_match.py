"""Registry corroboration. A project company and a recipient of funds are separate facts."""

from __future__ import annotations

import asyncio
import re
from collections import Counter

import httpx

from ..connectors.checko import CheckoConnector
from ..research import russian
from . import (
    automatic,
    identity_probe,
    identity_roles,
    identity_search,
    identity_web,
    registry_match,
    team_search,
)
from .identity_web import mark, root
from .intro import name_key

MAX_CARDS = 10
NEGATIVE = (*identity_roles.EXTERNAL, "conflict")
OFFICER = re.compile(
    r"основател|соучредител|учредител|директор|\bCEO\b|гендиректор|лидер проекта|руководитель", re.I
)


def negative(roles, company):
    title = root(company)
    for x in roles["mentions"]:
        if not title or root(x["name"]) != title:
            continue
        if x["role"] in NEGATIVE:
            return True
        if x["role"] == "applicant":
            prefix = x.get("context", "").partition(x["name"])[0]
            if identity_probe.OTHER.search(prefix):
                return True
    return False


def unsafe_binding(roles, title):
    # A legacy, weaker name-only fallback must not undo an exclusion.
    return negative(roles, title) or any(
        x["role"] in ("parent", "owner") and root(x["name"]) == root(title)
        for x in roles["mentions"]
    )


def labels(roles):
    # The model nominates IDs. Only literal strings at the referenced positions survive.
    found = []
    for item in roles["mentions"]:
        if item["role"] == "applicant":
            found.append(item)
    for k in ("logo", "brand"):
        if k in roles:
            found.append(dict(roles[k], role=k))
    return [
        x
        for x in found
        if len(root(x["name"])) >= 3
        and not negative(roles, x["name"])
        and not re.search(r"[@/:]|\d{6}|\.\w{2,6}$", x["name"])
    ]


def representatives(roles, report):
    people = []
    pages = identity_search.pages(report)
    for item in roles["mentions"]:
        if item["role"] != "team":
            continue
        page = pages[item["slide"]]
        if (
            item["slide"] != 1
            and not team_search.TEAM.search(page)
            and not OFFICER.search(item["context"])
            and not re.search("ключевые (лица|специалисты)", page, re.I)
        ):
            continue
        if team_search.OUTSIDE.search(page[:55]):
            continue
        people.append(item)
    return people


def leads(report, roles):
    people = representatives(roles, report)
    orgs = labels(roles)
    terms = []
    official = [x for x in orgs if identity_roles.FORM.match(x["name"])]
    for item in official or orgs:
        title = root(item["name"])
        if title:
            word = max(title.split(), key=len)
            # Punctuation can carry information in a short trade name.
            term = next(
                (
                    x
                    for x in re.findall(
                        r"[а-яёa-z0-9]+(?:-[а-яёa-z0-9]+)+", item["name"].casefold()
                    )
                    if word in name_key(x).split()
                ),
                word,
            )
            terms.append(term)
    # A product can provide a search term, never evidence of a legal identity.
    if not terms:
        marks = Counter(
            re.findall(
                r"\b[A-Z][a-z]+[A-Z][a-zA-Z]+\b", " ".join(x["text"] for x in report["slides"])
            )
        )
        terms.extend(k for k, n in marks.most_common(3) if n > 1)
        terms.extend(root(e["name"]) for e in roles["mentions"] if e["role"] == "product")
    if not official:
        terms.extend(
            d.split(".")[0]
            for d in sorted(automatic.domains(report))
            if d.split(".")[-1] in {"ru", "рф", "com", "io", "pro", "tech", "net", "xyz"}
        )
    # Conflicting roles can prompt a registry lookup, but never a binding.
    if not official:
        terms.extend(
            root(e["name"])
            for e in roles["mentions"]
            if e["role"] in ("parent", "conflict") and len(root(e["name"]).split()) == 1
        )
    names = list(
        dict.fromkeys(
            t.casefold()
            for t in terms
            if 4 <= len(t) <= 45
            and not re.search(r"\d{6}", t)
            and name_key(t) not in team_search.GENERIC
            and not any(
                x["role"] in identity_roles.EXTERNAL and root(x["name"]) == root(t)
                for x in roles["mentions"]
            )
        )
    )[:4]
    # Latin names can be written in Cyrillic in Чеко. An alias only expands recall.
    for term in names[:2] if not official else []:
        if re.fullmatch("[a-z]{4,}", term):
            mapping = {v: chr(k) for k, v in team_search.CYR.items() if len(v) == 1 and v != "_"}
            mapping.update(e="е", y="й", c="к", x="кс", w="в")
            if all(c in mapping for c in term):
                names.append("".join(mapping[c] for c in term))
    searches = [("name", t) for t in dict.fromkeys(names)]
    full = [
        x["name"]
        for x in people
        if not official
        and re.fullmatch(
            r"[а-яё-]{2,40} [а-яё-]{2,40} [а-яё-]{2,35}(?:вич|вна|ична|ич)", x["name"], re.I
        )
    ]
    for person in list(dict.fromkeys(full))[:2]:
        searches.extend((kind, person) for kind in ("leader-name", "founder-name"))
    return searches


def relation(title, items):
    """Preserve the legal form when available. Transliteration and partial brands are leads."""
    legal = name_key(title)
    exact = [
        x for x in items if identity_roles.FORM.match(x["name"]) and name_key(x["name"]) == legal
    ]
    direct = [
        x
        for x in items
        if root(x["name"]) == root(title) and not identity_roles.FORM.match(x["name"])
    ]
    tokens = {mark(t) for t in root(title).split() if len(t) >= 4}
    related = [
        x
        for x in items
        if len(mark(x["name"])) >= 4
        and (
            mark(x["name"]) in tokens | {mark(title)}
            or mark(title) in {mark(w) for w in root(x["name"]).split() if len(w) >= 4}
        )
    ]
    return exact, direct, related


async def search(client, key, queries, items):
    # Bound the cost of long result sets. A partial response cannot establish uniqueness.
    hits = {}
    formal = {name_key(e["name"]) for e in items if identity_roles.FORM.match(e["name"])}
    incomplete = False
    for by, term in queries:
        result = await CheckoConnector()._search(
            key, dict(obj="org", query=term, by=by, active=True, limit=100, page=1), client=client
        )
        if not result.success:
            incomplete = True
            continue
        data = result.data
        rows = data["results"]
        partial = int(data.get("total_pages") or 1) > 1 or int(
            data.get("total_records") or 0
        ) > len(rows)
        incomplete |= partial
        for row in rows:
            inn = row.get("inn")
            if not russian.legal(inn):
                continue
            title = row.get("name") or ""
            exact, direct, related = relation(title, items)
            # A fragment of a stated multi-word company name is not an alias.
            # Do not spend the card budget on names missing part of the title.
            if (
                by == "name"
                and len(formal) == 1
                and not (exact or direct)
                and all(
                    len(root(e["name"]).split()) > 1
                    for e in items
                    if identity_roles.FORM.match(e["name"])
                )
            ):
                continue
            if not (exact or direct or related or by != "name"):
                continue
            rec = hits.setdefault(inn, dict(hit=row, priority=0))
            rec["priority"] = max(
                rec["priority"],
                8 * bool(exact) + 4 * bool(direct) + 2 * bool(related) + int(by != "name"),
            )
            if row.get("ogrn") != rec["hit"].get("ogrn"):
                incomplete = True
    ranked = sorted(hits.items(), key=lambda x: -x[1]["priority"])
    return [x[1]["hit"] for x in ranked[:MAX_CARDS]], incomplete or len(ranked) > MAX_CARDS


def match_card(report, roles, hit, raw):
    inn = hit["inn"]
    d = raw["data"]
    info = registry_match.record(d, inn)
    if not info or not info["company"] or not hit.get("ogrn") or info["ogrn"] != hit["ogrn"]:
        raise ValueError("Registry card mismatch")
    title = info["company"]
    if name_key(hit.get("name") or "") not in {name_key(title), name_key(d.get("НаимПолн") or "")}:
        raise ValueError("Registry name mismatch")
    if negative(roles, title):
        return None
    items = labels(roles)
    exact, direct, related = relation(title, items)
    if not info["active"]:
        return None
    identity = russian.identify(inn, raw)
    identity["registry_record"] = info
    people = representatives(roles, report)

    def matching(entries):
        return [
            p
            for p in people
            if any(
                not m.get("Недост")
                and identity_search.officer_matches(p["name"], m.get("ФИО") or "")
                for m in entries or []
            )
        ]

    officers = matching(d.get("Руковод"))
    founders = matching((d.get("Учред") or {}).get("ФЛ"))
    sites = automatic.domains(report)
    domain = identity_probe.contact_domain(identity, d, sites)
    matched_domain = next(iter(sites), "") if domain else ""
    if not domain and exact and identity["domain"] in sites:
        # Distinguish the explicitly printed website from a different mail domain.
        address = identity["domain"]
        printed = any(
            re.search(
                r"(?<![\w.@-])(?:https?://|www\.|сайт[ :]+)(?:www\.)?"
                + re.escape(address)
                + r"(?![\w.-])",
                p["text"],
                re.I,
            )
            for p in report["slides"]
            if p["number"] in sites[address] and not team_search.OUTSIDE.search(p["text"][:100])
        )
        if printed:
            domain = "site"
            matched_domain = address
    contradictory = bool(sites and identity["domain"] and identity["domain"] not in sites)
    if not (
        exact or (direct or related) and (domain or officers or founders) or (domain and officers)
    ):
        return None
    slides = {x["slide"] for x in exact + direct + related + officers + founders}
    reasons = []
    if exact:
        reasons.append("Полное название с формой регистрации совпало с Чеко.")
    elif direct or related:
        reasons.append(
            "Название на слайдах совпало с названием в реестре."
            if direct
            else "Часть названия или написание бренда совпадает с данными Чеко."
        )
    if officers:
        reasons.append("В команде указан руководитель из Чеко.")
    if founders:
        reasons.append("В команде указан учредитель из Чеко.")
    if domain:
        slides.update(sites[matched_domain])
        reasons.append(
            "Совпал домен сайта." if domain == "site" else "Совпал домен корпоративной почты."
        )
    if contradictory:
        reasons.append("Сайт из реестра отличается от контактов на слайдах.")
    full = any(len(p["name"].split()) == 3 for p in officers)
    executive = any(OFFICER.search(p["context"]) for p in officers)
    anchor = any(
        x["slide"] == 1
        or identity_roles.PROFILE.search(x.get("context", ""))
        or name_key(x["name"]) in automatic.introductions(report)
        for x in exact + direct
    )
    # Check the literal year of formation, never a forecast or sales year.
    years = set()
    for x in exact:
        line = x.get("context", "").partition(x["name"])[2]
        if y := identity_probe.YEAR.search(line[:60]):
            years.add(y[1])
    year_match = bool(years and years == {(d.get("ДатаРег") or "")[:4]})
    if years:
        reasons.append(
            "Год регистрации совпадает."
            if year_match
            else "Год регистрации и сведения из презентации расходятся."
        )
    anchor |= year_match
    # A brand in a logo and a full officer name can corroborate each other. A partial
    # brand, a single surname, an investor's logo or a group name cannot do so.
    independent = bool(
        (exact and (domain or (officers and (full or executive or anchor))))
        or (direct and anchor and full and executive)
        or (direct and domain and officers)
        or (
            direct
            and officers
            and executive
            and any(p in founders for p in officers)
            and any(mark(x["name"]) == mark(site.split(".")[0]) for x in items for site in sites)
            and any(p["slide"] in pages for p in officers for pages in sites.values())
        )
    )
    forbidden = any(
        x["role"] in ("parent", "owner") and root(x["name"]) == root(title)
        for x in roles["mentions"]
    )
    strong = independent and not contradictory and not forbidden and (not years or year_match)
    if any(
        identity_roles.FORM.match(e["name"])
        and (
            team_search.OUTSIDE.search(e.get("context", "")[:55])
            or identity_probe.OTHER.search(e.get("context", "").partition(e["name"])[0])
        )
        for e in exact
    ):
        strong = False
    candidate = dict(
        inn=inn,
        ogrn=info["ogrn"],
        company=title,
        registered=d.get("ДатаРег") or "",
        activity=identity["activity"],
        members=[],
        reasons=reasons,
        slides=sorted(slides),
        sources=[dict(url=identity["registry"], place="Чеко")],
        later=False,
        direct=bool(direct or exact),
        director=bool(officers),
        domain_match=bool(domain),
        contradiction=bool(contradictory or (years and not year_match)),
        public_id=False,
        activity_match=False,
        applicant=bool(exact),
        rank=5 * bool(exact) + 3 * bool(officers) + 2 * bool(domain) + bool(founders),
    )
    return candidate, identity, strong


async def investigate(report, roles, key):
    queries = leads(report, roles)
    if not queries:
        return [], None, False
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        hits, partial = await search(client, key, queries, labels(roles))
        sem = asyncio.Semaphore(3)

        async def fetch(hit):
            async with sem:
                try:
                    raw = await russian.registry(client, key, hit["inn"])
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    # Retry only a failed connection, never a quota or registry refusal.
                    await asyncio.sleep(0.3)
                    raw = await russian.registry(client, key, hit["inn"])
                return match_card(report, roles, hit, raw)

        found = await asyncio.gather(*(fetch(h) for h in hits), return_exceptions=True)
    partial |= any(isinstance(row, BaseException) for row in found)
    matches = [m for m in found if isinstance(m, tuple)]
    # Do not flood the analyst with ten identical names from an incomplete result.
    # Discarded homonyms still prevent automatic selection.
    options = sorted(
        [
            c
            for c, _, _ in matches
            if (len(matches) == 1 and not partial)
            or c["director"]
            or c["domain_match"]
            or (not c["contradiction"] and len(c["reasons"]) > 1)
        ],
        key=lambda c: (-c["rank"], c["inn"]),
    )
    selected = None
    explicit = {name_key(e["name"]) for e in labels(roles) if identity_roles.FORM.match(e["name"])}
    if not partial and len(matches) == 1:
        c, ident, strong = matches[0]
        if (
            strong
            and not (explicit | set(automatic.introductions(report))) - {name_key(c["company"])}
            and identity_probe.eligible(report)
            and not identity_web.foreign_name(dict(brand="", text=identity_search.pages(report)))
        ):
            selected = automatic.Binding(
                ident,
                c["ogrn"],
                c["slides"],
                " ".join(c["reasons"]),
                ident["registry"],
                team_match=True,
            )
    return options, selected, partial


def corroborated_cover(report, identity):
    """A complete director search can resolve a truncated name search independently."""
    record = identity.get("registry_record") or {}
    site = identity.get("domain")
    title = name_key(identity["legal_name"])
    domains = automatic.domains(report)
    return bool(
        record.get("active")
        and record.get("inn") == identity["inn"]
        and name_key(record["company"]) == title
        and site
        and set(domains) == {site}
        and 1 in domains[site]
        and any(
            name_key(m[0]) == title
            for m in identity_roles.LEGAL.finditer(identity_search.pages(report).get(1, ""))
        )
        and len(set(registry_match.leaders(report["slides"][0]["text"]))) == 1
        and identity.get("cover_director_verified")
    )
