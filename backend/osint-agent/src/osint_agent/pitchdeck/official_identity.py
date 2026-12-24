"""Cross-check a presentation against first-party disclosures and active registry cards."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from ..research import industry_reader as reader
from ..research import russian
from . import (
    automatic,
    identity_probe,
    identity_roles,
    identity_search,
    official_documents,
    registry_match,
    role_match,
)
from . import official_sources as sites
from .entities import _INN
from .identity_web import root
from .intro import LEGAL, name_key, normalized

PRODUCER = re.compile(r"производитель\b|разработчик\b|разрабатыва[ею]т|производит\b", re.I)
SERVICE = re.compile(r"пользовательское соглашение|лицензионное соглашение|публичная оферта", re.I)


@dataclass
class Page:
    url: str
    text: str
    sha: str
    title: str = ""
    scanned: bool = False

    @property
    def policy(self):
        return bool(
            sites.POLICY.search(urlsplit(self.url).path + " " + self.title + " " + self.text[:85])
        )

    def cite(self, place):
        return dict(url=self.url, place=place, sha=self.sha, scanned=self.scanned)


async def pages(docs, hosts):
    rows = []
    scans = 0
    for doc in sorted(docs, key=lambda x: x["url"]):
        url = doc["url"]
        host = next((h for h in hosts if reader.scoped(url, h)), None)
        if not host:
            continue
        scanned = doc.get("status") == "needs_ocr"
        pdf = doc.get("format") == "pdf"
        if scanned:
            if scans >= 2 or not pdf:
                continue
            scans += 1
            content = await official_documents.scan(doc, host)
        elif pdf:
            content = enumerate(doc["pages"], 1)
        else:
            content = [(1, " ".join([*doc["pages"], *doc.get("legal_labels", [])]))]
        for n, text in content:
            rows.append(
                Page(
                    url + (f"#page={n}" if pdf else ""),
                    normalized(text),
                    doc.get("sha", ""),
                    doc.get("title") or "",
                    scanned,
                )
            )
    return rows


def contains(text, name):
    return bool(name and f" {name_key(name)} " in f" {name_key(text)} ")


def maker_mentions(pages, words):
    # A product listed beside a partner logo is not a production statement.
    for p in pages:
        if p.policy:
            continue
        for match in LEGAL.finditer(p.text[:1600]):
            window = p.text[match.end() : match.end() + 275]
            if not PRODUCER.search(window[:80]) or LEGAL.search(window):
                continue
            if re.search(
                r"клиент|партн[её]р|заказчик|дилер|не\s+(является|производит)",
                p.text[max(0, match.start() - 45) : match.end() + 70],
                re.I,
            ):
                continue
            for brand in words:
                if len(brand) >= 5 and contains(window, brand):
                    yield match[0], brand, p


def topic_phrases(text):
    # Require multiword overlaps outside contact details, including technical vocabulary.
    tokens = name_key(text).split()
    return {
        (a, b)
        for a, b in zip(tokens, tokens[1:], strict=False)
        if a.isalpha() and b.isalpha() and min(len(a), len(b)) >= 5 and max(len(a), len(b)) >= 10
    }


def contacts_match(report, roles, raw, rows, host, brand):
    # No website in the registry. Require two different people and a branded contact
    # page with the same corporate mail domain as the presentation and registry.
    people = role_match.representatives(roles, report)

    def matches(entries):
        return [
            (p, x["ФИО"])
            for x in entries or []
            if not x.get("Недост")
            for p in people
            if identity_search.officer_matches(p["name"], x.get("ФИО") or "")
        ]

    managers = matches(raw.get("Руковод"))
    founders = matches((raw.get("Учред") or {}).get("ФЛ"))
    pair = next(
        (
            {lead["slide"], other["slide"]}
            for lead, chief in managers
            for other, owner in founders
            if name_key(owner) != name_key(chief)
            and not identity_search.officer_matches(other["name"], chief)
            and not identity_search.officer_matches(lead["name"], owner)
        ),
        None,
    )
    if pair:
        for page in rows:
            if (
                not page.policy
                and contains(page.text[:200], brand)
                and re.search("@" + re.escape(host) + r"(?![.\w-])", page.text, re.I)
            ):
                return page, pair
    return None


def classify(report, roles, review, host, printed, words, rows, ident, raw, numbered):
    """Each admissible path needs both deck evidence and an independent registry check."""
    title = ident["legal_name"]
    if role_match.unsafe_binding(roles, title) or any(
        name_key(m["name"]) != name_key(title)
        for m in roles["mentions"]
        if m["role"] == "applicant"
        and identity_roles.FORM.match(m["name"])
        and any(
            s["number"] == m["slide"] and contains(s["text"], m["name"]) for s in report["slides"]
        )
    ):
        return
    if ident["domain"] and ident["domain"] != host:
        return
    if any(
        c.get("contradiction") or c.get("later") or c["ogrn"] != raw["ОГРН"]
        for c in review["candidates"]
        if c["inn"] == ident["inn"]
    ):
        return
    names = [title, raw.get("НаимПолн") or ""]
    own = [p for p in rows if not p.policy and any(contains(p.text, x) for x in names)]
    # The legal name and identifier must occur together on a non-privacy page.
    proof = next((p for p in own if p in numbered), None)
    if numbered and not proof:
        return
    registered = ident["domain"] == host
    exact = {
        m["slide"]
        for m in roles["mentions"]
        if m["role"] == "applicant" and name_key(m["name"]) == name_key(title)
    }
    directors = {
        m["slide"]
        for m in role_match.representatives(roles, report)
        if any(
            not x.get("Недост") and identity_search.officer_matches(m["name"], x.get("ФИО") or "")
            for x in raw.get("Руковод") or []
        )
    }
    brand = next((w for w in words if sites.equivalent(w, host)), "")
    contact = printed.get(host, set())
    record = ident["registry_record"]
    dec = " Получатель инвестиций требует отдельной проверки."

    def accept(role, reason, slides, primary, *extra):
        refs = list({x["url"]: x for x in [primary, *extra]}.values())
        company = dict(ident)
        company["official_role"] = role
        if not proof or ident["inn"] not in automatic.identifiers(proof.text)[0]:
            company["profile_only"] = True
        if role == "maker":
            company["maker"] = dict(brand=brand, source=extra[-1]["url"])
        if not company["domain"] and contact:
            company["domain"] = host
        evidence = dict(role=role, sources=refs, domain=host, numbered=bool(proof))
        return automatic.Binding(
            company,
            record["ogrn"],
            sorted(slides),
            reason + dec,
            primary["url"],
            team_match=role != "maker",
        ), evidence

    if (
        not review.get("group")
        and contact
        and brand
        and not registered
        and (
            identity_probe.contact_domain(ident, raw, printed) == "mail"
            and not any(
                identity_roles.FORM.match(m["name"]) and m["role"] == "applicant"
                for m in roles["mentions"]
            )
        )
    ):
        matched = contacts_match(report, roles, raw, rows, host, brand)
        if matched:
            page, team = matched
            return accept(
                "company",
                "В Чеко и презентации совпали руководитель, учредитель "
                "и домен почты. Сайт подтвердил контакт бренда.",
                team | contact | words[brand],
                page.cite("Контакты компании"),
            )
    if not own:
        return
    if registered and brand and (not printed or contact):
        by_profile = sorted(own, key=lambda p: not sites.ABOUT.search(urlsplit(p.url).path))
        for subject, label, page in maker_mentions(by_profile, words):
            if name_key(subject) == name_key(title) and label == brand:
                return accept(
                    "maker",
                    "Производитель указал бренд и юридическое название. Сайт совпал с Чеко.",
                    words[brand],
                    (proof or page).cite("О компании"),
                    page.cite("Производитель"),
                )
        # A distinctive mark in a product heading and in the developer's own portfolio.
        if proof and re.search(r"[a-z][A-Z]", brand) and len(brand) >= 7:
            pattern = (
                r"(?<!\w)"
                + r"\s*".join(map(re.escape, re.split("(?<=[a-z])(?=[A-Z])", brand)))
                + r"(?!\w)"
            )
            product = next(
                (p for p in rows if not p.policy and re.search(pattern, p.title, re.I)), None
            )
            portfolio = next(
                (
                    p
                    for p in own
                    if re.search(pattern, p.text, re.I)
                    and re.search(r"разработк|разработчик", p.text[:800], re.I)
                ),
                None,
            )
            if portfolio and product:
                return accept(
                    "maker",
                    "Продукт указан в портфеле разработчика. Сайт и ИНН совпали с Чеко.",
                    words[brand],
                    proof.cite("Реквизиты"),
                    product.cite("Продукт"),
                    portfolio.cite("Разработчик"),
                )
    if review.get("group") or not report["slides"]:
        return
    applicants = {
        name_key(x["name"])
        for x in roles["mentions"]
        if x["role"] == "applicant" and identity_roles.FORM.match(x["name"])
    }
    if applicants and not exact:
        return
    # A second OCR reading may misspell a cover name. Keep the embedded spelling
    # only when the officer, domain and published number all corroborate it.
    if len(applicants) > 1 and not (
        1 in exact
        and contact
        and proof
        and registered
        and directors
        and contains(report["slides"][0]["text"], title)
    ):
        return
    if (
        proof
        and registered
        and exact
        and contact
        and not sites.CONTRACT.search(urlsplit(proof.url).path)
    ):
        return accept(
            "company",
            "Название и сайт из презентации совпали с Чеко. Сайт подтвердил реквизиты.",
            contact | exact,
            proof.cite("Реквизиты компании"),
        )
    if proof and registered and directors and brand and (not printed or contact):
        return accept(
            "company",
            "Бренд связан с сайтом из Чеко. Совпали руководитель и реквизиты компании.",
            directors | words[brand],
            proof.cite("Реквизиты компании"),
        )
    if proof and registered and contact and SERVICE.search(proof.text[:250]):
        # A specific named service with the printed domain in the same clause.
        for m in roles["mentions"]:
            if m["role"] not in ("applicant", "product") or m["slide"] != 1:
                continue
            phrase = " ".join(name_key(m["name"]).split()[:3])
            if (
                len(phrase) >= 22
                and len(phrase.split()) == 3
                and re.search(
                    re.escape(phrase)
                    + r"\s*[—–:-]\s*https?://(?:www\.)?"
                    + re.escape(host)
                    + r"(?=[ /]|$)",
                    proof.text,
                    re.I,
                )
            ):
                return accept(
                    "service",
                    "Соглашение связывает сервис с компанией. Домен и ИНН совпали с Чеко.",
                    contact | {1},
                    proof.cite("Условия использования сервиса"),
                )
    if (
        not numbered
        and exact & contact
        and directors
        and len(printed) == 1
        and not review.get("incomplete")
    ):
        # A name without its tax ID needs additional independent proof.
        same = [c for c in review["candidates"] if name_key(c["company"]) == name_key(title)]
        if len(same) != 1 or not same[0].get("applicant"):
            return
        text = " ".join(s["text"] for s in report["slides"] if s["number"] not in contact)
        for p in own:
            if (
                contains(p.text[:165], title)
                and len(topic_phrases(p.text) & topic_phrases(text)) >= 3
            ):
                return accept(
                    "company",
                    "На сайте совпали полное название и профиль. Чеко подтвердил название "
                    "и руководителя. В изученных материалах сайта ИНН не найден.",
                    exact | directors | contact,
                    p.cite("Профиль компании"),
                )


async def research(report, roles, review, state, keys):
    hosts, printed, words = await sites.origins(report, roles, review, state, keys)
    if not hosts:
        return
    docs = await sites.crawl(hosts, state, words)
    rows = await pages(docs, hosts)
    audit = dict(
        domains=hosts,
        documents=len(docs),
        scans=len({p.url.split("#")[0] for p in rows if p.scanned}),
        conflicts=[],
        sources=[],
    )
    review["official"] = audit
    found = {}
    remaining = 4
    key = keys["CHECKO_API_KEY"]
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        for host in hosts:
            local = [p for p in rows if reader.scoped(p.url, host)]
            numbered = {}
            inns, ogrns = set(), set()
            invalid = False
            for page in local:
                if page.policy:
                    continue
                a, b = automatic.identifiers(page.text)
                # A misread check digit must not turn a numbered disclosure
                # into an apparently clean, name-only profile.
                invalid |= any(n not in a for n in _INN.findall(page.text) if len(n) == 10)
                invalid |= bool(set(automatic.OGRN.findall(page.text)) - b)
                if a or b:
                    numbered[page.url] = page
                    inns.update(a)
                    ogrns.update(b)
            if invalid or len(inns) > 1 or len(ogrns) > 1:
                audit["conflicts"].append(host)
                continue
            options = set(inns)
            if not options and ogrns:
                out = await automatic.lookup(client, key, "ogrn", next(iter(ogrns)))
                if out:
                    options.add(out[0]["inn"])
            if not numbered:
                makers = list(maker_mentions(local, words))
                if len({name_key(title) for title, _, _ in makers}) > 1:
                    audit["conflicts"].append(host)
                    continue
                for title, _, _ in makers[:1]:
                    matches = await registry_match.search(client, key, "name", root(title))
                    options.update(
                        inn
                        for inn, name in (matches or {}).items()
                        if name_key(name or "") == name_key(title)
                    )
                if host in printed:
                    options.update(
                        inn
                        for inn, (ident, raw) in state.records.items()
                        if identity_probe.contact_domain(ident, raw, printed) == "mail"
                    )
                    options.update(
                        c["inn"]
                        for c in review["candidates"]
                        if c.get("applicant")
                        and any(contains(p.text[:180], c["company"]) for p in local if not p.policy)
                    )
            if len(options) > remaining:
                audit["conflicts"].append(host)
                continue
            for inn in sorted(options):
                remaining -= 1
                if inn in state.records:
                    raw = state.records[inn][1]
                else:
                    raw = (await russian.registry(client, key, inn))["data"]
                record = registry_match.record(raw, inn)
                if not record or not record["active"] or not record["company"]:
                    continue
                if ogrns and record["ogrn"] not in ogrns:
                    audit["conflicts"].append(host)
                    continue
                ident = russian.identify(inn, dict(data=raw))
                ident["registry_record"] = record
                match = classify(
                    report,
                    roles,
                    review,
                    host,
                    printed,
                    words,
                    local,
                    ident,
                    raw,
                    list(numbered.values()),
                )
                if match:
                    found[inn] = match
                elif numbered:
                    for c in review["candidates"]:
                        if (
                            c["inn"] == inn
                            and c["ogrn"] == record["ogrn"]
                            and ident["domain"] == host
                        ):
                            page = next(
                                (
                                    x
                                    for x in numbered.values()
                                    if contains(x.text, record["company"])
                                ),
                                None,
                            )
                            if page and page.url not in {x["url"] for x in c["sources"]}:
                                c["sources"].append(dict(url=page.url, place="Реквизиты на сайте"))
                                c["reasons"].append(
                                    "Сайт подтвердил реквизиты. Связь со сделкой требует проверки."
                                )
    if len(found) == 1 and not audit["conflicts"]:
        binding, evidence = next(iter(found.values()))
        return binding, {**audit, **evidence}
    if len(found) > 1:
        audit["conflicts"] = sorted(found)
