"""Find registry numbers, then independently check the source contract in EIS."""

import asyncio
import os
import re
from datetime import date
from urllib.parse import parse_qs, urlsplit

import httpx

from osint_agent.connectors.checko import CheckoConnector
from osint_agent.pitchdeck.intelligence import domain
from osint_agent.research import russian

from . import automatic, eis_client, verification


def clean(s):
    without_form = re.sub(r"^(ООО|АО|ОАО|ПАО|ЗАО) ", "", s.upper())
    return re.sub("[^а-яa-z0-9]", "", without_form.casefold().replace("ё", "е"))


async def by_name(client, key, row, budget):
    name = row["name"]
    if not re.fullmatch(r"[А-Яа-яЁё -]{4,60}", name):
        return
    response = await CheckoConnector()._search(
        key, dict(by="name", obj="org", query=name, active=True, limit=25), client=client
    )
    if not response.success:
        return
    data = response.data
    hits = data["results"]
    if int(data.get("total_records") or 0) > len(hits) or int(data.get("total_pages") or 1) > 1:
        return
    ids = {
        x["inn"]
        for x in hits
        if russian.legal(x.get("inn")) and clean(x.get("name") or "") == clean(name)
    }
    if not ids or len(ids) > min(16, len(budget)):
        return
    del budget[: len(ids)]
    options = []
    for inn in sorted(ids):
        result = await automatic.lookup(client, key, "inn", inn)
        if result and result[0]["domain"] == row["domain"]:
            options.append(result[0])
    if len(options) == 1:
        info = options[0]
        return dict(name=name, inn=info["inn"], url=info["registry"], company=info["legal_name"])


async def identity(client, key, row, budget):
    host = row["domain"]
    inns, ogrns, links, _ = await asyncio.wait_for(automatic.site_identity(host), 30)
    if len(inns) > 1 or len(ogrns) > 1:
        return
    if not inns and not ogrns:
        return await by_name(client, key, row, budget)
    code = next(iter(inns or ogrns))
    if domain(links[code]) != host:
        return
    if inns and ogrns:
        payload = await russian.registry(client, key, code)
        details = payload.get("data") or {}
        if details.get("ИНН") != code or details.get("ОГРН") not in ogrns:
            return
        if (details.get("Статус") or {}).get("Код") == "000":
            return dict(
                inactive=True,
                host=host,
                inn=code,
                company=details.get("НаимСокр"),
                url="https://checko.ru/company/" + details["ОГРН"],
                site=links[code],
            )
        pair = russian.identify(code, payload), details["ОГРН"]
    else:
        pair = await automatic.lookup(client, key, "inn" if inns else "ogrn", code)
    if not pair or (ogrns and pair[1] not in ogrns):
        return
    profile = pair[0]
    registered = profile["domain"]
    same = len(clean(row["name"])) >= 4 and clean(profile["company"]) == clean(row["name"])
    # A company can own multiple sites. Require both identifiers on a single
    # contact page and a matching brand if the registered site is different.
    both = (
        inns
        and ogrns
        and links[code] == links[pair[1]]
        and re.search(r"contact|kontakt|rekviz|requis", urlsplit(links[code]).path, re.I)
    )
    if registered and registered != host and not (same and both):
        return
    if not registered and not (same or both):
        return
    return dict(
        name=row["name"], inn=profile["inn"], url=links[code], company=profile["legal_name"]
    )


def pointers(person, law, payload):
    inn = person["inn"]
    if (payload.get("company") or {}).get("ИНН") != inn:
        raise ValueError("company")
    records = payload["data"]["Записи"]
    if not isinstance(records, list):
        raise ValueError("records")
    for x in records[:50]:
        number = x.get("РегНомер")
        if not eis_client.valid_number(law, number):
            continue
        url = x.get("СтрЕИС") or ""
        link = urlsplit(url)
        if link.netloc != "zakupki.gov.ru" or link.scheme != "https":
            continue
        params = parse_qs(link.query)
        if law == "44" and (
            not link.path.startswith("/epz/contract/") or params.get("reestrNumber") != [number]
        ):
            continue
        if law == "223" and (
            not link.path.startswith("/epz/contractfz223/")
            or not params.get("id", [""])[0].isdigit()
        ):
            continue
        buyer = (x.get("Заказ") or {}).get("ИНН")
        if (
            buyer == inn
            or not russian.legal(buyer)
            or not any(t.get("ИНН") == inn for t in (x.get("Постав") or []))
        ):
            continue
        try:
            when = date.fromisoformat(x.get("Дата") or "")
        except ValueError:
            continue
        if when > date.today():
            continue
        products = [o["Наим"] for o in (x.get("Объекты") or []) if o.get("Наим")]
        yield dict(
            inn=inn,
            name=person["name"],
            reg=number,
            law=law,
            url=url,
            buyer=buyer,
            date=when.isoformat(),
            product=" · ".join(products)[:260],
            status="pointer",
        )


async def collect(rec, intel, key):
    v = rec.get("verification") or {}
    p = v.get("profile") or {}
    people = {}
    inactive = {}
    if russian.legal(p.get("inn")) and not v.get("from_cache"):
        people[p["inn"]] = dict(
            name="Компания проекта",
            inn=p["inn"],
            url=v.get("registry") or "",
            company=v.get("company") or "",
        )
    ranks = ["direct", "likely", "indirect", "technical"]
    eligible = sorted(
        [row for row in intel.get("rivals", []) if row.get("category") in ranks],
        key=lambda r: ranks.index(r["category"]),
    )
    sem = asyncio.Semaphore(4)
    budget = list(range(30))
    seen = set()
    found = []
    errors = 0
    async with httpx.AsyncClient(trust_env=False, timeout=12) as client:

        async def lookup(row):
            async with sem:
                return await identity(client, key, row, budget)

        results = await asyncio.gather(
            *(lookup(row) for row in eligible[:10]), return_exceptions=True
        )
        for record in results:
            if isinstance(record, dict) and record.get("inactive"):
                inactive[record["host"]] = record
            elif isinstance(record, dict):
                people.setdefault(record["inn"], record)
        for person in people.values():
            for law in eis_client.SERVICES:
                try:
                    data = await russian.registry(client, key, person["inn"], law)
                    for item in pointers(person, law, data):
                        if item["reg"] not in seen:
                            seen.add(item["reg"])
                            found.append(item)
                except (KeyError, ValueError, TypeError, httpx.HTTPError):
                    errors += 1
    return list(people.values()), found, errors, len(eligible) - len(inactive), inactive


def summarize(people, items, errors, total, token, topic):
    confirmed = sum(i["status"] == "verified" for i in items)
    if not token:
        message = "ЕИС не проверена. Для доступа нужен ключ сервиса getDocsIP."
    elif not items:
        message = "Чеко не дал подходящих номеров. Запрос в ЕИС не отправляли."
    else:
        message = f"ЕИС подтвердила реквизиты контрактов · {confirmed} из {len(items)}."
        if any(x["status"] == "unavailable" for x in items):
            message += " Часть запросов в ЕИС завершилась ошибкой."
    if errors:
        message += " Часть запросов в Чеко не дала ответа."
    for item in items:
        item["related"] = bool(item["product"] and russian.overlap(topic, item["product"]))
        item["recent"] = (date.today() - date.fromisoformat(item["date"])).days <= 730
    return dict(
        checked=date.today().isoformat(),
        people=people,
        items=items,
        verified=confirmed,
        eligible=total,
        errors=errors,
        message=message,
        note="Чеко даёт номера контрактов по 44-ФЗ и 223-ФЗ. Сверяем до 12 записей. "
        "Контракт не доказывает исполнение или участие двух компаний в одном конкурсе.",
    )


async def run(rec, intel):
    key = verification.credentials()["CHECKO_API_KEY"]
    token = (os.getenv("MMA_DECK_EIS_TOKEN") or os.getenv("EIS_TOKEN") or "").strip()
    if not key:
        return dict(
            message="Чеко не подключено. Номера контрактов для сверки с ЕИС не получены.",
            people=[],
            items=[],
            verified=0,
            note="",
        )
    try:
        people, found, errors, total, inactive = await asyncio.wait_for(
            collect(rec, intel, key), 90
        )
        topic = intel.get("topic") or ""
        found.sort(key=lambda i: (russian.overlap(topic, i["product"]), i["date"]), reverse=True)
        # One record per supplier before filling the remaining slots by relevance.
        first = {}
        for i in found:
            first.setdefault(i["inn"], i)
        items = (list(first.values()) + [i for i in found if i != first[i["inn"]]])[:12]
        if token and items:
            try:
                await asyncio.wait_for(eis_client.verify(token, items), 65)
            except (asyncio.TimeoutError, httpx.HTTPError, ValueError, OSError):
                for i in items:
                    if i["status"] == "pointer":
                        i["status"] = "unavailable"
        return dict(summarize(people, items, errors, total, token, topic), inactive=inactive)
    except Exception:
        return dict(
            message="Не удалось завершить сверку закупок. Попробуйте обновить проверку.",
            people=[],
            items=[],
            verified=0,
            note="",
        )
