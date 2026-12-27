"""Private comparisons. Only public company identifiers and search terms leave this host."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from osint_agent.connectors.checko import CheckoConnector
from osint_agent.research import competitors, deep, rival_fit, russian
from osint_agent.research.memo_sources import source_url
from osint_agent.research.service import Topic, root

from ..research import search_routes
from .entities import _INN, valid_ogrn
from .intelligence import sector
from .private import secret, workspace_inference


class RegistryOnly(BaseModel):
    inn: str
    domain: str = ""
    ru: str = ""
    en: str = ""


class PublicProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    inn: str = Field(pattern=r"^[0-9]{10}$")
    domain: str
    ru: str
    en: str

    @model_validator(mode="after")
    def check_fields(self):
        if not russian.legal(self.inn):
            raise ValueError("Неверный ИНН")
        t = Topic(**self.model_dump())
        if not t.domain or not source_url("https://" + t.domain + "/"):
            raise ValueError("Нужен открытый домен")
        if any(len(v) < 2 or not re.search("[а-яёa-z]", v, re.I) for v in (t.ru, t.en)):
            raise ValueError("Проверьте название продукта")
        return self


def configured_search():
    return search_routes.configured(secret if workspace_inference() else os.getenv)


def credentials():
    read = secret if workspace_inference() else os.getenv
    return dict(search_routes.credentials(read), CHECKO_API_KEY=read("MMA_DECK_CHECKO_API_KEY") or "")


def digest(report):
    # References can be attached at read time. Bind to original slides and facts.
    body = [report.get(k) for k in ("slides", "facts", "insights")]
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def read_bound(folder: Path, report, filename="verification.json"):
    try:
        stored = json.loads((folder / filename).read_text())
        if isinstance(stored, dict) and stored.get("digest") == digest(report):
            return stored
    except (OSError, ValueError):
        pass
    return None


def write_bound(folder, data):
    with NamedTemporaryFile(mode="w", dir=folder, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False)
    Path(f.name).replace(folder / "verification.json")


def clean_legacy(report):
    # Older reports mistook a ten-digit amount in a scan for a tax identifier.
    labelled = {v for s in report["slides"] for v in _INN.findall(s["text"])}
    report["entities"] = [
        e for e in report["entities"] if e["kind"] != "inn" or e["text"] in labelled
    ]


def slides_for(report, section):
    return sorted({x["slide"] for x in report.get("insights", []) if x["section"] == section})


def anchors(report, p, ogrn=""):
    direct, web = [], []
    site = re.compile(
        r"(?<![\w.-])(?:www\.)?" + re.escape(p.domain.removeprefix("www.")) + r"(?![\w.-])", re.I
    )
    for s in report["slides"]:
        text = s["text"]
        if p.inn in _INN.findall(text) or (
            ogrn and re.search(r"\bОГРН\s*[:№-]?\s*" + re.escape(ogrn) + r"(?!\d)", text, re.I)
        ):
            direct.append(s["number"])
        if site.search(text):
            web.append(s["number"])
    return direct, web


def number(x):
    return f"{x:,.3f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")


def millions(x):
    return number(x / 1_000_000) + " млн ₽"


def row(title, deck, external, note, slides, links, kind="review"):
    return dict(
        title=title,
        deck=deck,
        external=external,
        note=note,
        slides=slides,
        links=[dict(label=k, url=source_url(v)) for k, v in links if source_url(v)],
        kind=kind,
    )


def financial_rows(report, fin, company_url):
    years = {y["year"]: y for y in fin["years"]}
    links = fin.get("report_links", {})

    def source(year):
        return (f"Отчётность {year}", links.get(str(year)) or company_url)

    rows = []
    for f in report.get("facts", []):
        if (
            len(f.get("years", [])) != 1
            or f.get("verdict") != "correct"
            or not f.get("value_in_text")
            or f.get("amount_high") is not None
            or f.get("entity")
            or f.get("amount") is None
            or not math.isfinite(f["amount"])
        ):
            continue
        year = f["years"][0]
        if year not in years or any(int(i) != year for i in re.findall(r"\b20\d\d\b", f["label"])):
            continue
        label = f["label"].strip().casefold()
        amount = f["amount"]
        page = [f["slide"]]
        actual = years[year]["revenue"]
        if (
            f["metric"] == "growth_rate"
            and f["unit_kind"] == "percent"
            and re.fullmatch(r"(?:рост |темп роста )?выручк[аи](?: за \d{4}(?: год)?)?", label)
        ):
            prev = years.get(year - 1, {}).get("revenue")
            if prev is None or prev <= 0 or actual is None:
                continue
            change = round((actual / prev - 1) * 100, 1)
            rows.append(
                row(
                    f"Динамика выручки за {year} год",
                    f"На графике {number(amount)} %. Сверьте базу расчёта.",
                    f"Годовая выручка — с {millions(prev)} до {millions(actual)} "
                    f"({number(change)} %).",
                    "Уточните базу расчёта. Возможны другой период или оборот сервиса.",
                    page,
                    [source(year - 1), source(year)],
                )
            )
            continue
        if (
            f["unit_kind"] != "RUB"
            or f["status"] not in ("forecast", "target", "fact")
            or f.get("needs_review")
            or not re.fullmatch(
                r"(?:за )?" + str(year) + r"(?: г\.?| год)?", f.get("period_raw", "")
            )
            or not re.fullmatch(r"(?:выручка|чистая прибыль)(?: за \d{4}(?: год)?)?", label)
        ):
            continue
        if f["metric"] == "net_profit" and label.startswith("чистая"):
            actual = years[year]["net_profit"]
            name = "Чистая прибыль"
        elif f["metric"] == "revenue" and label.startswith("выручка"):
            name = "Выручка"
        else:
            continue
        if actual is None:
            continue
        delta = actual - amount
        plan = f["status"] != "fact"
        diff = ("выше на " if delta > 0 else "ниже на ") + millions(abs(delta))
        rows.append(
            row(
                f"{name} за {year} год",
                ("План " if plan else "Заявлено ") + millions(amount),
                f"В отчётности {millions(actual)}" + (f", {diff}." if delta else "."),
                (
                    "Отклонение от плана само по себе не означает ошибку."
                    if plan
                    else "Сверьте округление и состав бизнеса."
                    if delta
                    else "Значения совпали."
                ),
                page,
                [source(year)],
                "plan" if plan else "review" if delta else "match",
            )
        )
    return rows


async def registry_data(client, key, p):
    payload = await russian.registry(client, key, p.inn)
    identity = russian.identify(p.inn, payload)
    ogrn = payload["data"]["ОГРН"]
    if not valid_ogrn(ogrn):
        raise ValueError("ОГРН не подтверждён")
    if identity["domain"] and identity["domain"] != p.domain.removeprefix("www."):
        raise ValueError("Сайт отличается от данных Чеко. Проверьте домен.")
    return identity, ogrn


async def finances(client, key, p, ogrn):
    r = await client.post(CheckoConnector.BASE_URL + "/finances", json={"inn": p.inn, "key": key})
    r.raise_for_status()
    j = r.json()
    org = j.get("company") or {}
    if (
        (j.get("meta") or {}).get("status") != "ok"
        or org.get("ИНН") != p.inn
        or org.get("ОГРН") != ogrn
    ):
        raise ValueError("Отчётность юрлица не подтверждена")
    return CheckoConnector._normalize_finances(p.inn, j)


async def verified_accounts(client, key, p, ogrn, report):
    hint = report.get("_identity_hint") or {}
    accounts = hint.get("accounts") or {}
    if accounts.get("inn") == p.inn and accounts.get("ogrn") == ogrn:
        return accounts
    return await finances(client, key, p, ogrn)


async def cross_ids(client, key, report, ogrn, company_url):
    out = []
    for e in report["entities"]:
        if e["kind"] != "ogrn" or e["text"] == ogrn or len(out) >= 2:
            continue
        inn = (e.get("reference") or {}).get("inn")
        if not russian.legal(inn):
            if not valid_ogrn(e["text"]) or not any(
                n in e["slides"] and ogrn in x["text"] and e["text"] in x["text"]
                for x in report["slides"]
                for n in [x["number"]]
            ):
                continue
            r = await client.post(
                CheckoConnector.BASE_URL + "/company", json={"key": key, "ogrn": e["text"]}
            )
            r.raise_for_status()
            payload = r.json()
            if payload.get("meta", {}).get("status") != "ok":
                continue
            d = payload.get("data") or {}
            inn = d.get("ИНН")
            if not russian.legal(inn):
                continue
        else:
            d = (await russian.registry(client, key, inn))["data"]
        if d["ИНН"] != inn or d["ОГРН"] != e["text"]:
            continue
        name = d.get("НаимСокр") or d["НаимПолн"]
        out.append(
            row(
                "Другой ОГРН в документе",
                f"Указан номер {e['text']}.",
                f"Чеко относит его к {name}, ИНН {inn}. ОГРН проверяемого юрлица — {ogrn}.",
                "Проверьте, о каком участнике идёт речь, до подписания документов.",
                e["slides"],
                [
                    ("Чеко · выбранное юрлицо", company_url),
                    ("Чеко · второй номер", "https://checko.ru/company/" + e["text"]),
                ],
            )
        )
    return out


def materials(report, topic, search):
    groups = {"market": [], "competitor": []}
    seen = set()

    def priority(s):
        return (
            not bool(re.search(r"в РФ|российск", s["quote"], re.I)),
            bool(deep.FORECAST.search(s["quote"])),
        )

    for s in sorted(search["deep"]["sources"], key=priority):
        k = s["kind"]
        if (
            k not in groups
            or s["status"] != "matched"
            or not source_url(s["url"])
            or deep.own(topic, s["url"])
            or s["host"] in seen
            or len(groups[k]) >= 4
        ):
            continue
        if k == "competitor" and s.get("role") != "product":
            continue
        if k == "market" and (
            deep.relevance(topic, s["title"] + " " + s["quote"]) < 0.5
            or not re.search(r"\d", s["quote"])
            or deep.FORECAST.search(s["quote"])
        ):
            continue
        seen.add(s["host"])
        brand = s["title"] if s.get("provider") == "review" else s["host"].split(".")[0]
        category = "rivals" if k == "competitor" else "market"
        scoped = slides_for(report, category)
        if k == "market":
            scope = deep.market_region(s)
            if scope:
                scoped = [
                    f["slide"]
                    for f in report.get("facts", [])
                    if f.get("metric") == "market_size"
                    and f.get("verdict") == "correct"
                    and deep.market_region({"quote": f["label"]}) == scope
                ]
        pages = [
            x["number"]
            for x in report.get("slides", [])
            if x["number"] in scoped and deep.relevance(topic, x["text"][:180]) >= 0.5
        ]
        if k == "competitor" and s.get("provider") == "review":
            pages = sorted(
                set(pages)
                | {
                    x["number"]
                    for x in report.get("slides", [])
                    if x["number"] in scoped
                    and re.search(r"\b" + re.escape(brand) + r"\b", x["text"], re.I)
                }
            )
        mention = (
            k == "competitor"
            and len(brand) >= 3
            and any(
                x["number"] in pages
                and re.search(r"\b" + re.escape(brand) + r"\b", x["text"], re.I)
                for x in report["slides"]
            )
        )
        groups[k].append(
            dict(
                url=s["url"],
                label=s["host"],
                quote=s["quote"][:330],
                pages=pages,
                mention=mention,
                selected=s.get("provider") == "review",
            )
        )
    return groups


def search_proxy():
    """Only for the two HTTPS search APIs. Never inherit a system-wide proxy."""
    if search_routes.mode() == "yandex":
        return None
    value = os.getenv("MMA_DECK_SEARCH_PROXY", "").strip()
    if not value:
        return None
    url = httpx.URL(value)
    local = url.host in {"localhost", "127.0.0.1", "::1"}
    if (
        not url.host
        or url.scheme not in ({"http", "https"} if local else {"https"})
        or url.path != "/"
        or url.query
        or url.fragment
    ):
        raise ValueError("Проверьте адрес сервера поиска.")
    return value


async def collect_public(profile, identity, keys, model=None):
    topic = Topic(**profile.model_dump(), company=identity["company"], queries=9)
    # Product discovery defaults to manufacturers. Services need different search wording.
    failures = {}
    providers = {"api.tavily.com": "Tavily", "api.exa.ai": "Exa"}

    async def record(response):
        name = providers.get(response.request.url.host)
        if name and response.status_code in {401, 402, 403, 429, 432, 433}:
            failures[name] = response.status_code

    async with httpx.AsyncClient(
        timeout=18, trust_env=False, proxy=search_proxy(), event_hooks={"response": [record]}
    ) as client:
        pages = {}

        async def public_query(lang, text):
            original = text
            if re.search(r"\b(?:service[s]?|platform|app|software)\b", topic.en, re.I):
                text = text.replace(
                    "российские производители официальный сайт наша продукция каталог Россия",
                    "онлайн заказать услугу приложение условия цена Россия",
                ).replace(
                    "manufacturers our products official website",
                    "online app service pricing official website",
                )
            if search_routes.yandex(keys):
                page = await deep.fetch(client, search_routes.corporate(keys), lang, text)
                pages[original] = page
                return page
            order = ["Tavily", "Exa"] if lang == "ru" else ["Exa", "Tavily"]
            for name in order:
                key = name.upper() + "_API_KEY"
                if not keys.get(key) or name in failures:
                    continue
                page = await deep.fetch(
                    client, {key: keys[key]}, "ru" if name == "Tavily" else lang, text
                )
                if name not in failures:
                    pages[original] = page
                    return page
            return dict(status="blocked", provider="none", items=[])

        output = await deep.run_deep(topic, lambda _: None, keys=keys, query=public_query)
        batches = [
            pages[a["query"]]
            for a in output.get("attempts", [])
            if a.get("task", "").startswith("competitors_") and a.get("query") in pages
        ]
        # Re-read independently curated product pages inside the same search budget.
        # Candidate pages go through the ordinary eligibility, product and fit checks.
        known = sector(profile.model_dump()).get("offers", [])
        if known:
            batches.insert(
                0,
                {
                    "items": [
                        {"url": x["url"], "title": x["name"] + " " + x["product"]} for x in known
                    ]
                },
            )
        if batches or any(p.get("items") for p in pages.values()):
            try:
                extra = await asyncio.wait_for(
                    competitors.discover(topic, batches, public_query, model), 120
                )
                output["attempts"].extend(extra.pop("attempts"))
                output["rivals"] = extra
            except Exception as exc:
                # Supplemental work must not discard the market report or primary search.
                logging.getLogger(__name__).warning(
                    "competitors_unavailable: %s", type(exc).__name__
                )
                output["rivals_error"] = True
        output["failures"] = failures
        return output


async def verify(report, p, keys, review=None, *, binding=None, product=None, model=None):
    started = asyncio.get_running_loop().time()
    if (
        not review
        or review.get("profile") != p.model_dump()
        or review.get("digest") != digest(report)
    ):
        review = {}
    key = keys["CHECKO_API_KEY"]
    alerts = []
    async with httpx.AsyncClient(timeout=16, trust_env=False) as client:
        if binding:
            identity, ogrn = binding.identity, binding.ogrn
            direct, web = binding.slides, []
            if binding.team_match:
                alerts.append(
                    "По бренду найдено юрлицо компании. "
                    "Уточните, кто подаёт заявку и владеет правами на продукт. "
                    "Отчётность относится ко всей компании."
                )
        else:
            identity, ogrn = await registry_data(client, key, p)
            direct, web = anchors(report, p, ogrn)
        if not (direct or web):
            raise ValueError("В документе нет выбранных реквизитов или домена.")
        if review.get("ogrn") != ogrn:
            review = {}
        if not direct and not identity["domain"] and not review:
            raise ValueError("Связь сайта и ИНН не подтверждена. Нужен источник с реквизитами.")
        fin, others, search = await asyncio.gather(
            verified_accounts(client, key, p, ogrn, report),
            cross_ids(client, key, report, ogrn, identity["registry"]),
            collect_public(p, identity, keys, model) if p.ru else asyncio.sleep(0, result=None),
            return_exceptions=True,
        )
    if isinstance(others, Exception):
        alerts.append("Не удалось сверить дополнительные ОГРН.")
        others = []
    years = []
    if isinstance(fin, Exception) or not fin["years"]:
        alerts.append("Нет подтверждённой отчётности Чеко для сравнения.")
    else:
        years = [
            dict(**y, url=source_url(fin["report_links"].get(str(y["year"]), "")))
            for y in fin["years"]
            if y["revenue"] is not None
        ]
        if not (
            identity.get("product_owner") or identity.get("maker")
            or identity.get("official_role") == "service"
        ):
            others += financial_rows(report, fin, identity["registry"])
    groups = {"market": [], "competitor": []}
    attempts = []
    rival_stats = {}
    from_cache = False
    failures = search.get("failures", {}) if isinstance(search, dict) else {}
    if identity.get("product_owner"):
        alerts.append("Проверили правообладателя. Уточните, какое юрлицо получит инвестиции.")
    elif identity.get("maker"):
        alerts.append("Производитель установлен. Для проверки получателя нужны условия сделки.")
    elif search is None:
        alerts.append(
            "Сайт не подтвердил конкретный продукт. Рынок проверяется по презентации отдельно."
        )
    elif isinstance(search, Exception) or not any(a["status"] == "ok" for a in search["attempts"]):
        cached = cached_search(p)
        if cached:
            search = cached
            from_cache = True
            alerts.append("Новый поиск недоступен. Использованы сохранённые цитаты.")
    if isinstance(search, dict):
        attempts = [
            {k: a[k] for k in ("provider", "status", "received")}
            for a in search["attempts"]
            if a["provider"] != "none"
        ]
        groups = materials(report, Topic(**p.model_dump(), company=identity["company"]), search)
        if search.get("rivals") and not from_cache:
            rival_stats = search["rivals"]["stats"]
            groups["competitor"] = competitors.attach(report, search["rivals"]["cards"])
        if search.get("rivals_error"):
            alerts.append("Не завершилась дополнительная проверка страниц конкурентов.")
    if search is not None and not any(a["status"] == "ok" for a in attempts):
        alerts.append("Свежих результатов поиска нет.")
    elif any(a["status"] != "ok" for a in attempts):
        alerts.append("Часть поисковых запросов не выполнена.")
    others += compare_public(report, groups)
    result = dict(
        automatic=bool(binding),
        rival_stats=rival_stats,
        binding_url=binding.source if binding else "",
        product=product,
        failures=failures,
        library=await library_hits(p) if p.ru else [],
        from_cache=from_cache,
        research_date=search["cutoff"] if isinstance(search, dict) and attempts else None,
        digest=digest(report),
        profile=p.model_dump(),
        checked=date.today().isoformat(),
        company=identity["legal_name"],
        ogrn=ogrn,
        registry=identity["registry"],
        slides=direct or web,
        binding=binding.basis
        if binding
        else "Реквизиты на слайде"
        if direct
        else "Связь по сайту оператора",
        years=years,
        rows=others,
        reviewed=review.get("rows", []),
        review_date=review.get("checked"),
        attempts=attempts,
        alerts=alerts,
        **groups,
    )

    if identity.get("profile_only"):
        result["profile_only"] = True
    if identity.get("official_role"):
        result["official_role"] = identity["official_role"]
    if identity.get("product_owner"):
        result["product_owner"] = identity["product_owner"]
    if identity.get("maker"):
        result["maker"] = identity["maker"]
    if identity.get("registry_record"):
        result["registry_record"] = identity["registry_record"]
        result["related_entities"] = identity.get("related_entities", [])
        if not result["registry_record"]["active"]:
            status = result["registry_record"]["status"] or "Требуется проверка статуса."
            result["alerts"].append("Статус юрлица по Чеко. " + status)
    if rival_stats and groups["competitor"]:
        try:
            # The automatic route allows 585s including identity and product discovery.
            # Keep 175s for those earlier operations and the final write. Never discard
            # valid registry/market evidence because a later pair takes too long.
            elapsed = asyncio.get_running_loop().time() - started
            await rival_fit.enrich(
                result, model, timeout=max(0, min(165, 410 - elapsed)), indexed=indexed_subject
            )
            _rival_alert(result)
        except Exception as exc:
            logging.getLogger(__name__).warning("rival_fit_unavailable: %s", type(exc).__name__)
            alerts.append(RIVAL_FAILURE)
    return result


RIVAL_FAILURE = "Не удалось сопоставить четыре признака. Список предложений сохранён."
RIVAL_PARTIAL = "Сравнение конкурентов не завершено."
INDEXED_SUBJECT = (
    "Сайт компании не ответил. Для сравнения использована копия страницы из поисковой выдачи. "
    "Сверьте характеристики продукта с оригиналом."
)


async def indexed_subject(profile):
    """Fetch once, using only the public product and confirmed corporate domain."""
    key = search_routes.corporate(credentials())
    if not key:
        return []
    checked = PublicProfile.model_validate(profile)
    topic = Topic(**checked.model_dump())
    domain = checked.domain.removeprefix("www.")
    async with httpx.AsyncClient(timeout=8, trust_env=False, proxy=search_proxy()) as client:
        result = await deep.fetch(
            client, key, "ru", f"site:{domain} {checked.ru.lower()}"
        )
    pages = {}
    for item in result.get("items", []):
        url = source_url(item.get("url") or "")
        if not url or deep.host(url) != domain or urlsplit(url).query:
            continue
        body = item.get("document_text") or ""
        if len(body) >= 300 and deep.relevance(topic, body) >= 0.5:
            pages[url] = {"url": url, "pages": [body[:14000]], "format": "html"}
    return list(pages.values())[:3]


def _rival_alert(result):
    alerts = result.setdefault("alerts", [])
    alerts[:] = [
        a
        for a in alerts
        if a not in (RIVAL_FAILURE, INDEXED_SUBJECT) and not a.startswith(RIVAL_PARTIAL)
    ]
    stats = result["rival_stats"]["comparison"]
    if stats.get("indexed_subject"):
        alerts.append(INDEXED_SUBJECT)
    if stats.get("partial"):
        remaining = stats["pending"]
        total = len(result["competitor"])
        message = f"{RIVAL_PARTIAL} Осталось проверить {remaining} из {total} предложений."
        if stats["timed_out"]:
            message += " Истекло время проверки."
        if stats["unread"]:
            message += " Часть сайтов не открылась."
        alerts.append(message + " Готовые сравнения сохранены.")


async def retry_rival_fit(verification, model, *, timeout=210, reader=None):
    """Return a new snapshot. The caller owns the report binding and atomic write."""
    if (
        not verification
        or verification.get("from_cache")
        or not verification.get("rival_stats")
        or not verification.get("competitor")
    ):
        raise ValueError("Для сравнения нужны предложения из актуальной проверки.")
    PublicProfile.model_validate(verification["profile"])
    result = deepcopy(verification)
    if all(not rival_fit.pending(item.get("fit") or {}) for item in result["competitor"]):
        return result
    await rival_fit.enrich(
        result,
        model,
        reader,
        timeout=max(0, min(210, timeout)),
        indexed=indexed_subject if reader is None else None,
    )
    _rival_alert(result)
    return result


def retain_sources(old, new):
    """Keep earlier evidence separate from current results, never feed it into comparisons."""
    if (
        not old
        or not new.get("digest")
        or not new.get("ogrn")
        or any(old.get(k) != new.get(k) for k in ("digest", "profile", "ogrn"))
        or new.get("from_cache")
        or not any(a.get("status") == "ok" for a in new.get("attempts", []))
    ):
        return
    history = {}
    for kind, title in (("market", "рынку"), ("competitor", "конкурентам")):
        live = new.get(kind) or []
        seen = {s["url"] for s in live}
        items = []
        previous = [
            dict(s, saved_date=old.get("research_date")) for s in old.get(kind, [])
        ] + old.get("previous_sources", {}).get(kind, [])
        for s in previous:
            try:
                age = (date.today() - date.fromisoformat(s["saved_date"])).days
            except (TypeError, ValueError, KeyError):
                continue
            if not 0 <= age <= 30 or not source_url(s["url"]) or s["url"] in seen:
                continue
            seen.add(s["url"])
            items.append(s)
        if items:
            items.sort(key=lambda s: not s.get("selected"))
            history[kind] = items[:12]
            if not live:
                new["alerts"].append(
                    f"По {title} новых подтверждений нет. Прежние ссылки показаны отдельно."
                )
    if history:
        new["previous_sources"] = history


def lost_sources(old, new):
    return any(
        old.get(k) and not new.get(k) and not new.get("previous_sources", {}).get(k)
        for k in ("market", "competitor")
    )


def cache_name(p):
    data = json.dumps(p.model_dump(), sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest() + ".json"


def public_snapshot(p, search):
    # No deck texts, API credentials, model replies or search queries in this file.
    fields = ("kind", "host", "title", "quote", "url", "role", "status", "date", "provider")
    sources = [
        {k: s.get(k) for k in fields}
        for s in search["deep"]["sources"]
        if s["kind"] in ("competitor", "market")
        and s["status"] == "matched"
        and source_url(s["url"])
    ]
    if not sources:
        raise ValueError("Нет сверенных цитат для сохранения")
    return dict(
        profile=p.model_dump(),
        cutoff=search["cutoff"],
        deep={"sources": sources},
        attempts=[
            {k: a[k] for k in ("provider", "status", "received")}
            for a in search["attempts"]
            if a["provider"] != "none"
        ],
    )


def cached_search(p):
    path = root() / ".pitch-public" / cache_name(p)
    # Fall back to the same fund's public research if all four fields agree.
    if not path.is_file():
        company = root() / russian.key_for(Topic(**p.model_dump()))
        for candidate in sorted(
            company.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True
        )[:5]:
            try:
                raw = json.loads(candidate.read_text())
                d = raw["deep"]
                if (
                    d["identity"]["inn"] == p.inn
                    and d["domain"] == p.domain
                    and raw["ru"] == p.ru
                    and raw["en"] == p.en
                    and 0 <= (date.today() - date.fromisoformat(raw["cutoff"])).days <= 30
                ):
                    return public_snapshot(p, raw)
            except (OSError, ValueError, TypeError, KeyError):
                continue
    try:
        data = json.loads(path.read_text())
        age = (date.today() - date.fromisoformat(data["cutoff"])).days
        if data["profile"] == p.model_dump() and 0 <= age <= 30:
            return public_snapshot(p, data)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def compare_public(report, groups):
    """Report differences in coverage, not inferred competitor status or market shares."""
    comparisons = []
    rivals = groups["competitor"]
    pages = sorted({n for r in rivals if not r.get("selected") for n in r["pages"]})
    if pages and rivals:
        named = [r for r in rivals if r["mention"]]
        absent = [r for r in rivals if not r["mention"] and not r.get("selected")]
        if absent:
            comparisons.append(
                row(
                    "Кого ещё сопоставить",
                    (
                        "Нашли упоминания брендов с сайтов "
                        + ", ".join(x["label"] for x in named)
                        + "."
                        if named
                        else "Не удалось связать бренды со слайда с найденными сайтами."
                    ),
                    "В каталогах есть предложения по теме. Проверьте "
                    + ", ".join(x["label"] for x in absent)
                    + ".",
                    "Сверьте логотип, название, регион и покупателей.",
                    pages,
                    [(x["label"], x["url"]) for x in absent],
                    "scope",
                )
            )
    # A missing year prevents a valid comparison even when an estimate looks plausible.
    for f in report.get("facts", []):
        if (
            f["metric"] != "market_size"
            or f.get("verdict") != "correct"
            or f.get("years")
            or not re.search(r"рын(?:ок|ка)|market", f["label"], re.I)
            or not f.get("value_in_text")
            or f.get("unit_kind") not in {"USD", "RUB"}
            or not f.get("amount")
            or f.get("amount_high") is not None
        ):
            continue
        label = f["label"]
        if re.search(r"\bСША\b", label):
            geo = r"\bСША\b|\bU\.S\.|\bUnited States\b"
        elif re.search(r"\bРФ\b|росси", label, re.I):
            geo = r"\bРФ\b|росси|\bRussia"
        else:
            continue
        currency = r"\$|\bUSD\b" if f["unit_kind"] == "USD" else r"₽|руб"
        source = next(
            (
                x
                for x in groups["market"]
                if f["slide"] in x["pages"]
                and re.search(geo, x["quote"], re.I)
                and re.search(currency, x["quote"], re.I)
                and re.search(r"\b20\d\d\b", x["quote"])
            ),
            None,
        )
        if source:
            estimate = source["quote"]
            us_amount = re.search(
                r"\$([0-9]+(?:[.,][0-9]+)?) billion in (20\d\d)\b", estimate, re.I
            )
            if us_amount and "U.S." in estimate:
                estimate = (
                    f"Оценка для США за {us_amount[2]} год — около "
                    f"{us_amount[1]} млрд долларов. Исходная цитата ниже."
                )
            comparisons.append(
                row(
                    "Для сравнения нужен год оценки",
                    f["quote"],
                    estimate,
                    "Без базового года и состава рынка разницу считать нельзя.",
                    [f["slide"]],
                    [(source["label"], source["url"])],
                    "scope",
                )
            )
            break
    return comparisons


async def library_hits(p):
    from osint_agent.research import industry_knowledge as kb

    if not os.getenv("MMA_INDUSTRY_DATABASE_URL"):
        return []

    def lookup():
        db = kb.repo()
        try:
            docs = kb.search(db, p.ru, include_tables=False)
            result = [
                dict(label=x["title"], url=source_url(x["url"]), quote=x["quote"][:310], pages=[])
                for x in docs
                if source_url(x["url"]) and not x["forecast"]
            ][:3]
            for r in kb.stats(db, p.ru):
                if r["related"] or not r["years"]:
                    continue
                y = r["years"][-1]
                result.append(
                    dict(
                        label="Росстат · выпуск продукции",
                        url=source_url(y["url"]),
                        pages=[],
                        quote=f"{r['product']} · {y['year']} год · {y['value']} {r['unit']}",
                    )
                )
                if len(result) >= 5:
                    break
            return result
        finally:
            db.close()

    try:
        return await asyncio.wait_for(asyncio.to_thread(lookup), 10)
    except Exception:
        return []
