"""Add new offers and external references without changing the prior supplier assessment."""

import asyncio
from datetime import date

from ..research import search_routes
from . import discovery, verification
from .independent_review import (
    accepted,
    check_cases,
    crosscheck,
    customers,
    external_proof,
    gaps,
    reconcile,
    verdict,
    verify,
)
from .independent_sources import (
    exclusion,
    existing,
    extract,
    gather,
    group,
    locate,
    mentions,
    queries,
    retry_links,
    study,
    vendors,
)
from .intelligence import domain, reference


def baseline(intel):
    # Rebuild from the primary pass. Never use our own previous output as corroboration.
    original = {k: v for k, v in intel.items() if k not in ("outside", "outside_error")}
    original["rivals"] = [
        {k: v for k, v in r.items() if k != "external"}
        for r in intel.get("rivals", [])
        if not r.get("from_outside")
    ]
    return original


def combine(rec, intel, pages, groups, items):
    from . import diligence as d

    result = baseline(intel)
    rows = result["rivals"]
    before = len(rows)
    previous = sum(bool(r["probable"]) for r in rows)
    # Check that every source link and quotation is one we actually read.
    originals = {
        (q["url"], q["quote"]) for data in pages for doc in data["docs"] for q in doc["rows"]
    }

    def verified_publications(x):
        return [r for r in external_proof(x, rec) if (r["url"], r["quote"]) in originals]

    for lead in groups:
        known = existing(lead, result)
        if known:
            refs = verified_publications(dict(lead, domain=known))
            if refs:
                next(r for r in rows if r["domain"] == known)["external"] = refs
    initial = exclusion(rec, result)
    raw = (rec.get("verification") or {}).get("competitor", [])
    blocked = {
        group(domain(x.get("url")))
        for x in raw
        if any(f.get("state") == "different" for f in (x.get("fit") or {}).get("axes", {}).values())
    }
    for x in items:
        host = x["domain"]
        refs = verified_publications(x)
        if not refs or group(host) in initial or existing(x, result) or not x["read"]:
            continue
        proof, match = accepted(x)
        if not proof.get("product"):
            continue
        if not mentions(x["name"], x["label"]) or not x.get("assessment", {}).get("product"):
            continue
        decision = x.get("verdict", {})
        probable = (
            set(proof) == set(d.LABELS)
            and len(match) >= 3
            and "product" in match
            and group(host) not in blocked
            and all(decision.get(k) is True for k in d.LABELS)
        )
        if probable:
            match = set(discovery.AXES)
        missing = [
            d.LABELS[k].lower() if k != "business" else "модель продаж"
            for k in discovery.AXES
            if k not in match
        ]
        gap = (
            "Совпали четыре признака. Участие в одной закупке не установлено."
            if probable
            else "Нужно проверить совпадение — " + ", ".join(missing) + "."
            if missing
            else "Не хватает сведений для вывода о прямой конкуренции."
        )
        if "deployment" not in proof:
            gap += " Нет проверенного примера внедрения."
        links = list(dict.fromkeys(x["read"] + [r["url"].split("#")[0] for r in proof.values()]))
        primary = proof["product"]
        sources = [reference(primary["url"], "Предложение поставщика")]
        sources.extend(reference(r["url"], r["place"]) for r in refs)
        if probable:
            target = d.subject(rec, result)
            if isinstance(target, list):
                sources.extend(reference(t["url"], "Продукт проекта") for t in target)
        rows.append(
            dict(
                name=x["name"],
                domain=host,
                from_outside=True,
                external=refs,
                probable=probable,
                values={k: "Совпадает" for k in discovery.AXES if k in match},
                detail=primary["quote"],
                gap=gap,
                proof={},
                basis="Публикация и предложение поставщика",
                sources=sources,
                secondary=False,
                study=dict(
                    pages=len(links),
                    findings=proof,
                    checked=True,
                    urls=links,
                    matched=sorted(match),
                ),
            )
        )
        initial.add(group(host))
    rows.sort(
        key=lambda r: (
            not r["probable"],
            r.get("secondary", False),
            not r.get("from_outside"),
            -len(r["values"]),
        )
    )
    if rows and (result.get("issue") or "").startswith(
        ("Новые источники не прошли", "Не удалось прочитать подходящие")
    ):
        result.pop("issue")
    result["outside"] = dict(
        checked=date.today().isoformat(),
        pages=len({doc["url"] for data in pages for doc in data["docs"]}),
        queries=sum(data["queries"] for data in pages),
        ok=sum(data["ok"] for data in pages),
        sources=len({q["url"] for r in rows for q in r.get("external", [])}),
        known=sum(1 for r in rows if r.get("external") and not r.get("from_outside")),
        before=before,
        after=len(rows),
        prior=previous,
        now=sum(bool(r["probable"]) for r in rows),
        examined=len(items),
        added=len(rows) - before,
    )
    return result


async def run(rec, intel, model, progress, keys):
    intel = baseline(intel)
    progress("Ищу обзоры, реестры, закупки, выставки и опыт заказчиков")
    pages = await asyncio.gather(gather(rec, intel, keys), gather(rec, intel, keys, True))
    if not any(data["ok"] and data["docs"] for data in pages):
        raise ValueError("No accessible outside sources")
    from . import report_schedule

    if report_schedule.compact():
        names_main, extra = await report_schedule.joined(
            *(extract(page, rec, intel, model, progress) for page in pages)
        )
    else:
        names_main = await extract(pages[0], rec, intel, model, progress)
        extra = await extract(pages[1], rec, intel, model, progress)
    progress("Ищу сайты поставщиков по названиям из публикаций")
    groups = await locate(rec, intel, extra + names_main, keys)
    await retry_links(rec, intel, groups, keys)
    items = await vendors(intel, groups)
    progress("Проверяю предложения новых кандидатов")
    studied = await study(intel, items)
    await verify(studied, rec, intel, model, progress)
    progress("Ищу недостающие данные о поставках и покупателях")
    await gaps(studied, intel, keys)
    await reconcile(studied, rec, intel, model, progress)
    await crosscheck(studied, rec, intel, model, progress)
    await customers(studied, rec, intel, keys)
    await check_cases(studied, rec, intel, model, progress)
    await verdict(studied, rec, intel, model, progress)
    return combine(rec, intel, pages, groups, studied)


async def enrich(rec, intel, model, progress):
    keys = verification.credentials()
    if (
        not search_routes.web(keys)
        or not intel.get("topic")
        or not queries(intel)
    ):
        return intel
    new = await discovery.limited(run, rec, intel, model, progress, keys, seconds=540)
    if new is not None:
        return new
    return dict(
        intel,
        outside_error="Поиск по сторонним источникам не завершён. Проверка сайтов сохранена.",
    )
