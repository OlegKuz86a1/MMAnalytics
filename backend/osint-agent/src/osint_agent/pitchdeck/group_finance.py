"""Registry edges and standalone accounts. Never bind a group to a deal or consolidate sales."""

import asyncio
import math
import re
from datetime import date

import httpx

from ..research import russian
from . import registry_match
from . import verification as v

LIMIT = 40
ERRORS = (ValueError, KeyError, TypeError, AttributeError, OverflowError, httpx.HTTPError)
FNS = re.compile(r"https://bo\.nalog\.gov\.ru/download/bfo/pdf/\d+")
# Only accept events about another identified legal entity, never free text or personal names.
EVENT = re.compile(
    r" (становится учредителем|выходит из состава учредителей) \(участник(?:ом|ов)\)"
    r".+ /ОГРН (\d{13})/\.?$",
    re.I,
)


def day(raw):
    try:
        return date.fromisoformat(raw).isoformat()
    except (TypeError, ValueError):
        return ""


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def accounts(data, registered, as_of):
    years = {}
    for raw in data["years"]:
        year = raw["year"]
        if not int(registered[:4] or 1900) <= year < int(as_of[:4]):
            continue
        revenue, profit = number(raw["revenue"]), number(raw["net_profit"])
        if revenue is None and profit is None:
            continue
        url = data["report_links"].get(str(year))
        years[year] = dict(
            year=year,
            revenue=revenue,
            net_profit=profit,
            url=url if isinstance(url, str) and FNS.fullmatch(url) else None,
        )
    for year, row in years.items():
        prev = years.get(year - 1, {}).get("revenue")
        row["growth"] = (
            round((row["revenue"] - prev) / prev * 100, 1)
            if prev is not None and prev > 0 and row["revenue"] is not None
            else None
        )
    return [years[y] for y in sorted(years, reverse=True)]


def links(raw, companies):
    by_code = {c["ogrn"]: c for c in companies.values()}
    result = {}
    for ref in (raw.get("Учред") or {}).get("РосОрг") or []:
        if not isinstance(ref, dict) or ref.get("Недост"):
            continue
        owner = by_code.get(ref.get("ОГРН"))
        if (
            not owner
            or owner["inn"] == raw["ИНН"]
            or (ref.get("ИНН") and ref["ИНН"] != owner["inn"])
        ):
            continue
        share = number((ref.get("Доля") or {}).get("Процент"))
        result[owner["inn"]] = dict(
            parent=owner["inn"], share=share if share is not None and 0 <= share <= 100 else None
        )
    return list(result.values())


async def timeline(client, key, company, codes, as_of):
    resp = await client.post(
        v.CheckoConnector.BASE_URL + "/timeline", json=dict(key=key, inn=company["inn"])
    )
    resp.raise_for_status()
    payload = resp.json()
    org = payload["company"]
    if (
        payload["meta"]["status"] != "ok"
        or org["ИНН"] != company["inn"]
        or org["ОГРН"] != company["ogrn"]
        or not isinstance(payload["data"], list)
    ):
        raise ValueError("Чеко не подтвердил историю компании")
    events = []
    for item in payload["data"]:
        when = day(item.get("Дата"))
        match = EVENT.search(item.get("Событие") or "")
        if not match or not when or not company["registered"] <= when <= as_of:
            continue
        child = codes.get(match[2])
        if not child or child["inn"] == company["inn"] or when < child["registered"]:
            continue
        events.append(
            dict(
                date=when,
                parent=company["inn"],
                child=child["inn"],
                joined=match[1].lower().startswith("становится"),
            )
        )
    return events


async def collect(snapshot, records, key, bound=None):
    """Expand one level from proven founders. Recheck every new edge in the child's card."""
    as_of = date.today().isoformat()
    seeds = {c["inn"]: c["ogrn"] for c in snapshot["candidates"]}
    roots = {c["inn"] for c in snapshot["candidates"] if c.get("members")}
    if bound:
        seeds[bound["bound"]] = bound["ogrn"]
        roots.add(bound["bound"])
    companies, registry, events = {}, {}, []
    partial = len(seeds) > LIMIT or snapshot.get("incomplete", False)
    slots = asyncio.Semaphore(3)

    async def lookup(inn, code):
        nonlocal partial
        try:
            if inn in records:
                data = records[inn][1]
            else:
                async with slots:
                    data = (await russian.registry(client, key, inn))["data"]
            card = registry_match.record(data, inn)
            if not card or not card["active"] or card["ogrn"] != code or not card["company"]:
                partial = True
                return
            if inn not in seeds and not any(
                ref["parent"] in roots for ref in links(data, companies)
            ):
                partial = True
                return
            registry[inn] = data
            companies[inn] = dict(
                inn=inn,
                ogrn=code,
                company=card["company"],
                url=card["url"],
                registered=day(data.get("ДатаРег")),
                years=[],
                state="error",
            )
        except ERRORS:
            partial = True

    async def financial(c):
        nonlocal partial
        try:
            async with slots:
                data = await v.finances(client, key, v.RegistryOnly(inn=c["inn"]), c["ogrn"])
            c["years"] = accounts(data, c["registered"], as_of)
            c["state"] = "ok" if c["years"] else "empty"
        except ERRORS:
            partial = True

    async def history(c):
        nonlocal partial
        try:
            async with slots:
                events.extend(await timeline(client, key, c, codes, as_of))
        except ERRORS:
            partial = True

    async def fetch():
        nonlocal partial, codes
        await asyncio.gather(*(lookup(i, n) for i, n in list(seeds.items())[:LIMIT]))
        extra = {}
        for inn in sorted(roots):
            for ref in registry.get(inn, {}).get("СвязУчред") or []:
                if not isinstance(ref, dict) or ref.get("Недост"):
                    continue
                other = ref.get("ИНН")
                if other not in seeds and russian.legal(other) and ref.get("ОГРН"):
                    extra[other] = ref["ОГРН"]
        budget = max(0, LIMIT - len(seeds))
        partial |= len(extra) > budget
        await asyncio.gather(*(lookup(i, extra[i]) for i in sorted(extra)[:budget]))
        codes = {c["ogrn"]: c for c in companies.values()}
        await asyncio.gather(
            *(financial(c) for c in companies.values()),
            *(history(c) for c in companies.values()),
        )

    codes = {}
    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
        try:
            await asyncio.wait_for(fetch(), timeout=32)
        except asyncio.TimeoutError:
            partial = True

    for inn, c in companies.items():
        c["links"] = links(registry[inn], companies)
    parents = {link["parent"] for c in companies.values() for link in c["links"]}
    for inn, c in companies.items():
        c["connected"] = bool(c["links"] or inn in parents)
    unique = {(e["date"], e["parent"], e["child"], e["joined"]): e for e in events}
    events = [unique[k] for k in sorted(unique, reverse=True)]
    return dict(checked=as_of, partial=partial, companies=companies, events=events)


def rub(value):
    if value is None:
        return "Нет данных"
    return f"{value:,.0f}".replace(",", " ").replace("-", "−") + " ₽"


def change(value):
    if value is None:
        return "—"
    text = f"{value:+.1f}" if value else "0"
    return text.removesuffix(".0").replace(".", ",").replace("-", "−") + " %"


def stamp(value):
    return ".".join(reversed(value.split("-")))


def present(data):
    """One view for browser and Word. Keep the comparison year fixed even for missing filers."""
    companies = data["companies"]
    linked = [c for c in companies.values() if c["connected"]]
    year = max(
        (a["year"] for c in linked for a in c["years"]),
        default=int(data["checked"][:4]) - 1,
    )
    rows, comparable = [], []

    def order(c):
        current = next((a for a in c["years"] if a["year"] == year), {})
        value = current.get("revenue")
        return (not c["connected"], bool(c["links"]), value is None, -(value or 0), c["inn"])

    for c in sorted(companies.values(), key=order):
        card = dict(url=c["url"], place="Чеко")
        basis = []
        for edge in c["links"]:
            parent = companies[edge["parent"]]
            percent = edge["share"]
            part = (
                f"{percent:g}".replace(".", ",") + " %"
                if percent is not None
                else "доля не указана"
            )
            basis.append(f"Учредитель {parent['company']} · {part}")
        if not basis:
            basis.append("Учредитель" if c["connected"] else "Связь по учредителям не подтверждена")
        history = []
        for a in c["years"]:
            refs = [dict(url=a["url"], place=str(a["year"]))] if a["url"] else [card]
            history.append(
                dict(
                    year=a["year"],
                    revenue=rub(a["revenue"]),
                    profit=rub(a["net_profit"]),
                    change=change(a["growth"]),
                    sources=refs,
                )
            )
            if c["connected"] and a["year"] == year and a["revenue"] is not None:
                comparable.append((c, a, refs))
        note = ""
        if c["state"] == "error":
            note = "Не удалось получить или проверить отчётность в Чеко."
        elif not history:
            note = "В Чеко нет годовых показателей выручки и прибыли."
            if c["registered"][:4] == data["checked"][:4]:
                note = f"Регистрация {stamp(c['registered'])}. Первый год ещё не завершён."
        elif history[0]["year"] < year:
            note = f"За {year} год данных нет. Последний отчёт за {history[0]['year']} год."
        rows.append(
            dict(
                company=c["company"],
                inn=c["inn"],
                connected=c["connected"],
                basis=". ".join(basis),
                note=note,
                sources=[card],
                years=history,
            )
        )

    insights = []
    if linked:
        count = len(comparable)
        text = f"Выручка за {year} год известна у {count} из {len(linked)} связанных компаний."
        refs = []
        if count:
            best, account, best_refs = max(comparable, key=lambda x: x[1]["revenue"])
            amount = account["revenue"]
            if all(a["revenue"] == 0 for _, a, _ in comparable):
                text += " Все они указали нулевую выручку."
            elif amount > 0 and sum(a["revenue"] == amount for _, a, _ in comparable) == 1:
                refs = list(best_refs)
                text += (
                    f" Наибольшая выручка у {best['company']} — {rub(amount)}."
                    if count > 1
                    else (f" {best['company']} указала {rub(amount)}.")
                )
                previous = next((a for a in best["years"] if a["year"] == year - 1), None)
                if account["growth"] is not None:
                    text += f" Изменение за год {change(account['growth'])}."
                if account["net_profit"] is not None:
                    profit = account["net_profit"]
                    tag = "Чистый убыток" if profit < 0 else "Чистая прибыль"
                    text += f" {tag} — {rub(abs(profit))}."
                    if previous and previous["net_profit"] is not None:
                        last = previous["net_profit"]
                        label = "убыток" if last < 0 else "прибыль"
                        text += f" За {year - 1} год {label} — {rub(abs(last))}."
                if previous and previous["url"]:
                    refs.append(dict(url=previous["url"], place=str(year - 1)))
                if count < len(linked):
                    text += " Где сосредоточены продажи всей группы, по этим данным неясно."
        insights.append(dict(text=text, sources=refs))
        for owner in linked:
            children = {
                c["inn"]
                for c in linked
                if any(edge["parent"] == owner["inn"] for edge in c["links"])
            }
            if not children or owner["registered"][:4] <= str(year):
                continue
            noun = "компании" if len(children) % 10 == 1 and len(children) != 11 else "компаний"
            insights.append(
                dict(
                    text=f"Дата регистрации {owner['company']} — {stamp(owner['registered'])}. "
                    f"Сейчас Чеко указывает его среди учредителей {len(children)} {noun}. "
                    f"Их показатели за {year} год относятся к периоду до его регистрации.",
                    sources=[dict(url=owner["url"], place="Чеко")],
                )
            )
        insights.append(
            dict(
                text="Связи и названия указаны на дату проверки. У каждого юрлица свои показатели. "
                "Выручку не суммируем, чтобы дважды не учесть продажи внутри группы.",
                sources=[],
            )
        )
    if data["partial"]:
        insights.append(
            dict(
                text="Проверка неполная. Часть связей, событий или отчётов нужно сверить повторно.",
                sources=[],
            )
        )
    changes = []
    for event in data["events"]:
        parent, child = companies[event["parent"]], companies[event["child"]]
        action = (
            "входит в состав учредителей" if event["joined"] else "выходит из состава учредителей"
        )
        changes.append(
            dict(
                text=f"{stamp(event['date'])} · {parent['company']} {action} {child['company']}.",
                sources=[dict(url=parent["url"], place="История Чеко")],
            )
        )
    return dict(
        checked=data["checked"], year=year, insights=insights, companies=rows, changes=changes
    )
