"""Gap-directed public research. Only operator-defined product briefs reach providers."""

import asyncio
import re
from datetime import date
from urllib.parse import urlsplit

import httpx

from osint_agent.market.providers.exa_search import ExaSearchProvider
from osint_agent.market.providers.tavily_search import TavilySearchProvider
from osint_agent.market.research_budget import ResearchBudget

from . import search_routes, search_session
from .collector import dated
from .memo_sources import source_url


def first(t, year):
    if not t.domain or not t.company:
        raise ValueError("Укажите профиль компании и официальный домен")
    if t.inn:
        return {
            "profile": ("ru", f"site:{t.domain} {t.ru} каталог продукция услуги"),
            "market_ru": (
                "ru",
                f"рынок {t.ru} в России объём продажи в {year - 1} году млрд рублей статистика",
            ),
            "competitors_ru": (
                "ru",
                f"{t.ru} российские производители официальный сайт наша продукция каталог Россия",
            ),
            "demand": (
                "ru",
                f"{t.ru} заключен контракт поставка заказчик поставщик закупки {year - 1} {year} Россия",
            ),
            "market_global": (
                "en",
                f"global {t.en} market size was valued USD billion in {year - 1}",
            ),
            "competitors_global": ("en", f"{t.en} manufacturers our products official website"),
        }
    return {
        "profile": ("en", f"site:{t.domain} {t.company} {t.brand} {t.en} products"),
        "market_global": ("en", f"global {t.en} market size was valued USD billion in {year - 1}"),
        "market_ru": ("ru", f"{t.ru} рынок России объём продаж {year - 1} статистика исследование"),
        "competitors_global": (
            "en",
            f"{t.en} manufacturer official products specifications alternatives to {t.company}",
        ),
        "competitors_ru": ("ru", f"{t.ru} производители аналоги Россия официальный сайт продукция"),
    }


def follow_up(t, year):
    return {
        "profile": ("ru", f"site:{t.domain} {t.company} {t.ru} {t.brand}"),
        "market_global": (
            "en",
            f"{t.en} worldwide market revenue {year - 1} report industry sales market size {year - 2}",
        ),
        "market_ru": (
            "ru",
            f"{t.ru} российский рынок поставки продано штук млн руб {year - 1} {year}",
        ),
        "competitors_global": (
            "en",
            f"{t.en} product range catalog official product features solutions",
        ),
        "competitors_ru": (
            "ru",
            f"{t.ru} российская разработка отечественное производство каталог характеристики",
        ),
        "demand": ("ru", f"{t.ru} поставка для нужд тендер заказчик закупка {year - 1} {year}"),
    }


async def fetch(client, keys, lang, text):
    """Retry the same public request once with Exa. Never retry a successful empty search."""
    from . import public_index

    index = public_index.current()
    if index is not None:
        items = index.find(text)
        return dict(status="ok" if items else "empty", items=items, provider="public_archive")
    if search_routes.yandex(keys):
        from osint_agent.market.providers.web_search import YandexSearchProvider

        # Do not route Yandex traffic through the separate Exa/Tavily proxy.
        region = "COM" if lang == "en" else "RU"

        async def submit():
            async with httpx.AsyncClient(timeout=14, trust_env=False) as direct:
                provider = YandexSearchProvider(keys["YANDEX_API_KEY"], keys["YANDEX_FOLDER_ID"],
                                                client=direct)
                return await _page(provider, text, region=region)

        run = search_session.current()
        if run is None:
            return await submit()
        return await run.lookup("yandex_search",
                                keys["YANDEX_API_KEY"] + ":" + keys["YANDEX_FOLDER_ID"],
                                region + " " + text.strip(), submit)
    tavily = keys.get("TAVILY_API_KEY") if lang == "ru" or (
        search_routes.mode() == "tavily" and not keys.get("EXA_API_KEY")
    ) else None
    exa = keys.get("EXA_API_KEY")
    run = search_session.current()

    async def fetch_one(provider, key):
        if run is None:
            return await _page(provider, text)
        return await run.lookup(provider.name, key, text, lambda: _page(provider, text))

    if tavily:
        primary = TavilySearchProvider(api_key=tavily, search_depth="basic", client=client)
        first = await fetch_one(primary, tavily)
        if not exa or first["status"] not in {"error", "unavailable", "rate_limited"}:
            return first
        if run:
            run.counts["fallback"] += 1
        second = await fetch_one(ExaSearchProvider(api_key=exa, client=client), exa)
        return dict(
            second,
            fallback_from=primary.name,
            fallback_reason=first.get("error_code") or first["status"],
        )
    if exa:
        return await fetch_one(ExaSearchProvider(api_key=exa, client=client), exa)
    return {"status": "not_configured", "items": [], "provider": "none"}


async def _page(provider, text, *, region=None):
    filters = {"research_text": True}
    if region:
        filters["region"] = region
    try:
        page = await provider.search(text, filters=filters, budget=9)
    except (httpx.HTTPError, ValueError, TypeError):
        return {"status": "error", "items": [], "provider": provider.name}
    return dict(
        provider=provider.name,
        status=page.status.value,
        **({"error_code": page.error_code} if page.error_code else {}),
        items=[
            {k: item.get(k) for k in ("url", "title", "passage", "document_text", "published_date")}
            for item in page.items[:9]
            if isinstance(item, dict)
        ],
    )


def host(url):
    return urlsplit(url).hostname.removeprefix("www.")


def publisher(url):
    domain = host(url).split(".")
    if len(domain) > 2 and domain[-2] in ("co", "com", "org", "net") and len(domain[-1]) == 2:
        return ".".join(domain[-3:])
    return ".".join(domain[-2:])


def fold(text):
    return re.sub(r"[^a-z0-9а-яё]", "", text.casefold())


def own(t, url):
    h = host(url)
    return (
        h == t.domain
        or h.endswith("." + t.domain)
        or fold(t.domain.split(".")[0]) in fold(publisher(url).split(".")[0])
        or fold(t.company.split()[0]) == fold(publisher(url).split(".")[0])
    )


def terms(t):
    def tokens(text):
        return [
            s[:5] if len(s) > 5 else s
            for s in re.findall("[a-zа-яё0-9]+", text.casefold())
            if len(s) >= 2 and s not in ("для", "and", "the")
        ]

    return tokens(t.ru), tokens(t.en)


def relevance(t, text):
    text = text.casefold()
    return max(
        (
            sum(bool(re.search(r"\b" + re.escape(w), text)) for w in words) / len(words)
            for words in terms(t)
            if words
        ),
        default=0,
    )


FORECAST = re.compile(
    r"\b(?:will|future|projected|predicted|forecast\w*|expected|cagr|прогноз\w*|ожида\w*|"
    r"вырастет|достигнет|to reach|set to hit)\b",
    re.I,
)
AMOUNT = re.compile(
    r"(?:\bUSD|US\$|\$)\s*[\d.,]+\s*(?:million|billion|mn\b|bn\b)|\d[\d., ]*\s*(?:млн|млрд|трлн|тыс\.?)\s*(?:долл|руб|шт|ед|устройств|штук)|\d[\d., ]*\s*(?:million|billion)\s*(?:usd|dollars)",
    re.I,
)
MEASURE = re.compile(
    r"\b(?:рын\w+|продаж\w*|продано|объ[её]м\w*|постав\w*|market|sales|shipments)\b", re.I
)
OFFER = re.compile(
    r"\b(?:our|we|series|model|range|platform|products?|technology|solutions?|сери\w+|модел\w+|производ\w+|наш\w*|технологи\w+|платформ\w+|предлага\w+)\b",
    re.I,
)
NOISE = re.compile(
    r"privacy policy|cookie|skip to|newsletter|войти в|персональных данных|скачать бесплатно|политик\w+ конфиден|javascript|terms of use|в корзину|©",
    re.I,
)
LIST = re.compile(
    r"(?:^|\b)(?:топ[- ]?\d|рейтинг|сравнение|альтернативы|маркетплейс|интернет-магазин|top \d|best |alternatives|competitors|vs\.?|suppliers list|market report|market size|comparison|история рынка|новости|список компаний|сравнить|подборка)\b",
    re.I,
)
SKIP = {
    "youtube.com",
    "wikipedia.org",
    "amazon.com",
    "market.yandex.ru",
    "ozon.ru",
    "alibaba.com",
    "tiktok.com",
    "facebook.com",
    "yandex.ru",
    "linkedin.com",
    "vk.com",
    "reddit.com",
    "medium.com",
    "github.com",
    "rutube.ru",
    "instagram.com",
    "pinterest.com",
    "ebay.com",
    "microsoft.com",
    "wildberries.ru",
    "dzen.ru",
    "avito.ru",
    "crmindex.ru",
    "startpack.ru",
    "ixbt.pro",
    "comnews.ru",
    "propartner.ru",
}
DEMAND = re.compile(r"\b(?:тендер\w*|закупк\w*|для нужд|контракт\w*|заказчик\w*)", re.I)


def pieces(text):
    text = re.sub(r"\[([^\]]{1,160})\]\([^\)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    for part in re.split(r"[\n|]|(?<=[.!?])\s+(?=[А-ЯA-Z0-9])|\[\.\.\.\]", text):
        s = " ".join(part.replace("**", "").strip(" -*#>\t").split())
        if (
            len(s) < 35
            or len(s) > 620
            or NOISE.search(s)
            or re.search(r"[<>@]|\+\d[\d ()-]{8,}", s)
        ):
            continue
        yield s if len(s) <= 330 else s[:330].rsplit(" ", 1)[0] + "…"


def rank(t, kind, quote, title):
    rel = relevance(t, quote)
    value = rel * 5 + relevance(t, title)
    if kind == "market":
        if not MEASURE.search(quote) or rel < 0.49 or not re.search(r"\b20\d\d\b", quote):
            return -1
        return (
            value
            + 5 * bool(AMOUNT.search(quote))
            + 2 * bool(re.search("global|worldwide|росси|в РФ", quote, re.I))
            - 4 * bool(FORECAST.search(quote))
        )
    if kind == "demand":
        if not DEMAND.search(quote) or rel < 0.49:
            return -1
        return value
    if rel < 0.49 and not (kind == "profile" and t.brand and t.brand.lower() in quote.lower()):
        return -1
    return value + 1.5 * bool(OFFER.search(quote)) + 0.5 * (len(quote) > 70)


def extract(t, task, lang, page, round_no, cutoff):
    kind = task.split("_")[0]
    if kind == "competitors":
        kind = "competitor"
    if kind == "comparison":
        kind = "context"
    for item in page["items"]:
        url = source_url(item.get("url") or "")
        if not url or dated(item, cutoff) == "after_cutoff" or own(t, url) != (kind == "profile"):
            continue
        title = " ".join((item.get("title") or "").split())[:180]
        if not title or re.search(r"[<>@]", title):
            continue
        raw = (item.get("document_text") or "") + "\n" + (item.get("passage") or "")
        if kind == "competitor" and (
            publisher(url) in SKIP
            or LIST.search(title)
            or re.search(
                r"/(?:blog|news|article|articles|magazine|reviews?|posts?|novosti|rating|wiki)/",
                url,
                re.I,
            )
        ):
            continue
        if kind == "context":
            continue
        quotes = sorted(set(pieces(raw)), key=lambda q: (-rank(t, kind, q, title), len(q), q))
        if not quotes or rank(t, kind, quotes[0], title) < 0:
            continue
        q = quotes[0]
        if kind == "competitor" and relevance(t, title + " " + q) < 0.65:
            continue
        if (
            kind == "profile"
            and relevance(t, title + " " + q) < 0.48
            and t.brand.casefold() not in (title + " " + q).casefold()
        ):
            continue
        dt = (item.get("published_date") or "")[:10]
        try:
            dt = date.fromisoformat(dt).isoformat()
        except ValueError:
            dt = None
        yield dict(
            kind=kind,
            title=title,
            host=host(url),
            url=url,
            quote=q,
            region="RU" if lang == "ru" else "global",
            date=dt,
            round=round_no,
            provider=page["provider"],
            status="lead",
            score=rank(t, kind, q, title),
            _subject=t,
            _quotes=[x for x in quotes[:5] if rank(t, kind, x, title) >= 0],
        )


def historical_clause(quote):
    # Keep a contiguous historic statement only when the forecast starts a separate clause.
    return re.split(r"\s+and (?:is|was) (?:projected|expected|forecast) to\b", quote, flags=re.I)[0]


def money_claim(x, year):
    if x["kind"] != "market":
        return False
    text = historical_clause(x["quote"])
    if re.search(
        r"north america|asia.pacific|european|latin america|dominant region|share|доля|из них|долю|%|сегмент|is projected|может|вырос на",
        text,
        re.I,
    ):
        return False
    if x.get("_subject") and relevance(x["_subject"], text) < 0.65:
        # Keep distinctive acronyms in national reports even if a generic qualification is omitted.
        acronyms = re.findall(r"\b[A-Z]{3,8}\b", x["_subject"].ru)
        if not any(
            re.search(r"\b" + a + r"\b", text) and a not in ("GPS", "LED", "USB") for a in acronyms
        ):
            return False
    if re.search(
        r"printing resin market|accessories market|component market|spare parts market", text, re.I
    ):
        return False
    years = set(map(int, re.findall(r"\b20\d{2}\b", text)))
    return (
        len(years) == 1
        and year - 3 <= min(years) < year
        and (not x["date"] or int(x["date"][:4]) >= min(years))
        and len(AMOUNT.findall(text)) == 1
        and not FORECAST.search(text)
        and market_region({"quote": text}) is not None
    )


def differences(sources):
    from decimal import Decimal
    from itertools import combinations

    from .memo_sources import scope

    out = []
    values = []
    for r in sources:
        if not r.get("estimate") or r["status"] != "matched" or r["scope"] != "global":
            continue
        txt = r["quote"]
        m = re.search(
            r"(?:US\$|USD|\$)\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s+(million|billion)\b",
            txt,
            re.I,
        )
        if not m:
            continue
        value = Decimal(m[1].replace(",", "") + "." + (m[2] or "0")) * (
            1000 if m[3].lower() == "billion" else 1
        )
        values.append((r, scope(txt), value, re.search(r"\b20\d{2}\b", txt)[0]))
    for (a, l, x, year), (b, r, y, other) in combinations(values, 2):
        if year != other or x == y or publisher(a["url"]) == publisher(b["url"]):
            continue
        if l and l == r:
            note = (
                "Оценки различаются при одинаковом названии рынка. Разница — "
                + format(abs(x - y).normalize(), "f").replace(".", ",")
                + " млн долл. США. Сверьте методики."
            )
        else:
            note = "Авторы приводят разные суммы. Совпадение границ рынка не установлено. Проверьте состав продуктов и услуг."
        out.append(dict(refs=[a["ref"], b["ref"]], year=year, note=note))
    return out


def shortlist(rows, year):
    chosen = []
    hosts = set()
    seen = set()
    for r in sorted(
        rows,
        key=lambda x: (
            -int(x["status"] == "matched"),
            -int(money_claim(x, year)),
            -int(bool(x.get("corroboration"))),
            -x["score"],
            x["url"],
        ),
    ):
        key = (r["kind"], r["url"] if r["kind"] == "profile" else publisher(r["url"]))
        sig = fold(r["quote"])
        if (
            key in hosts
            or sig in seen
            or (r["kind"] == "profile" and sum(x["kind"] == "profile" for x in chosen) >= 4)
        ):
            continue
        hosts.add(key)
        seen.add(sig)
        chosen.append(r)
    return chosen


GENERIC_DOMAINS = {
    "water",
    "market",
    "solution",
    "shop",
    "tech",
    "news",
    "robots",
    "smart",
    "product",
    "automation",
    "systems",
    "solutions",
    "sensor",
    "drone",
    "speakers",
    "equipment",
    "robot",
    "membranes",
    "global",
    "industry",
    "research",
}


def brand_key(row):
    name, suffix = publisher(row["url"]).split(".", 1)
    if name in GENERIC_DOMAINS:
        # A custom top-level domain may carry the brand, e.g. product.brand.
        if (
            len(suffix) < 4
            or "." in suffix
            or suffix in GENERIC_DOMAINS
            or suffix not in row["title"].lower()
        ):
            return ""
        return suffix
    return name if len(fold(name)) >= 3 else ""


def has_mention(row):
    other = row.get("corroboration", {})
    name = brand_key(row)
    if not name or other.get("status") != "matched" or not source_url(other.get("url", "")):
        return False
    pattern = r"(?<!\w)" + r"[\s-]*".join(re.escape(s) for s in name.split("-")) + r"(?!\w)"
    return publisher(row["url"]) != publisher(other["url"]) and bool(
        re.search(pattern, other.get("quote", ""), re.I)
    )


def present(report):
    """Revalidate citations derived from older snapshots without rewriting those snapshots."""
    if not report.get("deep"):
        return report
    deep = report["deep"]
    sources = []
    for row in deep["sources"]:
        row = dict(row)
        if row.get("corroboration", {}).get("status") == "matched" and not has_mention(row):
            row.pop("corroboration")
        sources.append(row)
    gaps = list(deep["gaps"])
    if (
        "comparison" not in gaps
        and not any(x.get("second") for x in deep.get("named", []))
        and not any(
            c.get("role") in ("product", "mention") and c["status"] == "matched" and has_mention(c)
            for c in sources
        )
    ):
        gaps.append("comparison")
    return dict(
        report,
        deep=dict(
            deep, sources=sources, gaps=gaps, closed=[s for s in deep["closed"] if s not in gaps]
        ),
    )


def corroborate(t, rows, contexts):
    """Look for brand tokens in product-related text from another publisher."""
    for r in rows:
        if r["kind"] != "competitor":
            continue
        brand = brand_key(r)
        if not brand:
            continue
        pattern = r"(?<!\w)" + r"[\s-]*".join(re.escape(s) for s in brand.split("-")) + r"(?!\w)"
        for url, raw in contexts:
            if publisher(url) == publisher(r["url"]) or own(t, url):
                continue
            mention = next(
                (q for q in pieces(raw) if re.search(pattern, q, re.I) and relevance(t, q) >= 0.49),
                None,
            )
            if mention:
                r["corroboration"] = dict(url=url, quote=mention, host=host(url), status="lead")
                break


def assess(rows, year):
    ok = [x for x in rows if x["status"] == "matched"]
    gaps = []
    if not any(x["kind"] == "profile" for x in ok):
        gaps.append("profile")
    for region in ("global", "RU"):
        subset = [x for x in ok if x["region"] == region]
        if (
            len(
                {
                    publisher(x["url"])
                    for x in ok
                    if money_claim(x, year)
                    and market_region({"quote": historical_clause(x["quote"])}) == region
                }
            )
            < 2
        ):
            gaps.append("market_" + region.lower())
        if (
            len(
                {
                    publisher(x["url"])
                    for x in subset
                    if x["kind"] == "competitor" and vendor_role(x) != "context"
                }
            )
            < 3
        ):
            gaps.append("competitors_" + region.lower())
    if not any(
        r["kind"] == "competitor"
        and vendor_role(r) != "context"
        and r.get("corroboration", {}).get("status") == "matched"
        for r in ok
    ):
        gaps.append("comparison")
    if not any(r["kind"] == "demand" for r in ok):
        gaps.append("demand")
    return gaps


def plan_extra(t, rows, gaps, year):
    options = follow_up(t, year)
    options["comparison"] = (
        "en",
        f"{t.en} leading companies competitors alternatives comparison {t.company} manufacturers vendors",
    )
    # Use only the approved brief for external queries. Never dispatch text extracted from a website.
    if t.inn:
        options.update(
            comparison=(
                "ru",
                f"{t.ru} крупнейшие поставщики доли рынка России рейтинг производителей {year - 1}",
            ),
            market_ru=(
                "ru",
                f"{t.ru} Росстат продажи российский рынок объём {year - 1} итоги исследования отрасли",
            ),
            competitors_ru=(
                "ru",
                f'"{t.ru}" завод производим услуги Россия сайт компании -маркетплейс',
            ),
        )
    for key in (
        "profile",
        "comparison",
        "market_global",
        "market_ru",
        "competitors_ru",
        "competitors_global",
        "demand",
    ):
        if key in gaps:
            yield key, options[key]


async def verify(rows, budget, check):
    gate = asyncio.Semaphore(5)

    async def one(row):
        async with gate:
            if not budget.consume_reads(label="source"):
                return
            try:
                row["status"] = await asyncio.wait_for(
                    check(row), timeout=min(8, budget.remaining_seconds())
                )
            except (
                TimeoutError,
                asyncio.TimeoutError,
                httpx.HTTPError,
                OSError,
                ValueError,
                TypeError,
            ):
                row["status"] = "unavailable"

    await asyncio.gather(*(one(x) for x in rows))


async def confirm(row):
    from .memo_links import matches, probe

    def select_quote(plain):
        for q in row.get("_quotes", [row["quote"]]):
            if matches(q, plain):
                return q
        return None

    return await probe(row, select_quote=select_quote)


def targets(rows, round_no):
    # Reserve part of the reading budget for each type and for the second round.
    limits = {
        "profile": 2,
        "market_global": 4,
        "market_RU": 2,
        "competitor_global": 4,
        "competitor_RU": 2,
        "demand": 2,
    }
    if round_no >= 2:
        limits.update({"market_global": 2, "competitor_global": 2})
    if any(getattr(r.get("_subject"), "inn", "") for r in rows):
        limits.update(market_RU=5, competitor_RU=5, demand=3, competitor_global=2, market_global=2)
    for r in rows:
        key = r["kind"]
        if key in ("competitor", "market"):
            key += "_" + r["region"]
        if limits[key] > 0 and r["status"] == "lead" and r["round"] == round_no:
            limits[key] -= 1
            yield r


def to_report(t, rows, budget, attempts, cutoff, initial, leads):
    rows = sorted(
        rows,
        key=lambda x: (
            x.get("corroboration", {}).get("status") != "matched",
            vendor_role(x) != "product" if x["kind"] == "competitor" else False,
        ),
    )
    gaps = assess(rows, cutoff.year)
    sections = {k: [] for k in ("market", "competitors", "technology", "demand", "patents")}
    sources = []
    for i, r in enumerate(rows):
        ref = "S" + str(i + 1)
        card = {k: v for k, v in r.items() if not k.startswith("_") and k != "score"}
        card.update(ref=ref, estimate=money_claim(r, cutoff.year))
        if r["kind"] == "competitor":
            card["role"] = vendor_role(r)
        if r["kind"] == "market":
            if card["estimate"]:
                card["quote"] = historical_clause(r["quote"])
            card["scope"] = market_region(card)
        sources.append(card)
        if r["kind"] == "profile" or r["status"] != "matched" or card.get("role") == "context":
            continue
        group = "competitors" if r["kind"] == "competitor" else r["kind"]
        label = (
            ("Показатель для сверки" if card["estimate"] else "Обзор")
            if group == "market"
            else ("Упоминание закупки" if group == "demand" else "Возможный аналог")
        )
        sections[group].append(
            dict(
                url=r["url"],
                host=r["host"],
                title=r["title"],
                date=r["date"] or "",
                excerpt=card["quote"],
                level="Текст из поиска",
                language="ru" if r["region"] == "RU" else "en",
                label=label,
                source=r["provider"],
                freshness=dated(dict(published_date=r["date"]), cutoff),
            )
        )
    summary = dict(
        market="Оценки авторов относятся к указанным сегментам. Проверьте географию и методику.",
        competitors="Совпадение продукта помогает отобрать кандидатов. Оно не доказывает прямую конкуренцию.",
        demand="Извещение о закупке не подтверждает оплату или повторный заказ.",
        technology="В этом режиме исследуются рынок и конкуренты.",
        patents="Патентная проверка не проводилась.",
    )
    return dict(
        ru=t.ru,
        en=t.en,
        cutoff=cutoff.isoformat(),
        budget=budget.snapshot(),
        attempts=attempts,
        leads=len(leads),
        comparisons=[],
        market_signals=[],
        summary=summary,
        sections=sections,
        partial=bool(gaps),
        claims_read=0,
        deep=dict(
            version="deep-1",
            company=t.company,
            domain=t.domain,
            industry=t.industry,
            initial=initial,
            gaps=gaps,
            sources=sources,
            differences=differences(sources),
            closed=[x for x in initial if x not in gaps],
        ),
    )


async def run_deep(t, stage, *, keys, query=None, check=confirm, transport=None):
    cutoff = date.today()
    budget = ResearchBudget(
        max_search_queries=min(t.queries, 15 if t.inn else 12),
        max_document_reads=50 if t.inn else 42,
        max_seconds=145,
    )
    attempts, rows, contexts = [], [], []
    initial = []
    leads = set()
    async with httpx.AsyncClient(timeout=18, trust_env=False, transport=transport) as client:
        for i in (1, 2, 3):
            stage("search" if i == 1 else "followup")
            todo = (
                first(t, cutoff.year).items()
                if i == 1
                else plan_extra(t, rows, initial, cutoff.year)
            )
            if i == 3:
                remaining = assess(rows, cutoff.year)
                extra_queries = {
                    "profile": (
                        "en",
                        f"site:{t.domain} {t.brand} {t.en} features specifications product page",
                    ),
                    "market_global": (
                        "en",
                        f'"{t.en}" global market size in {cutoff.year - 1} USD market valuation industry data',
                    ),
                    "competitors_global": (
                        "en",
                        f'"{t.en}" our products technical specifications brands models',
                    ),
                    "market_ru": (
                        "ru",
                        f"объем рынка {t.ru} в России {cutoff.year - 1} по данным ассоциации статистика поставки",
                    ),
                    "competitors_ru": (
                        "ru",
                        f'"{t.ru}" отечественный производитель наша продукция каталог решений',
                    ),
                    "demand": ("ru", f"поставка для нужд {t.ru} тендер контракт на поставку"),
                }
                served = {a["task"] for a in attempts if a["second_pass"]}
                todo = sorted(
                    ((k, v) for k, v in extra_queries.items() if k in remaining),
                    key=lambda kv: (kv[0] != "profile", kv[0] in served),
                )
            if t.inn and i == 3:
                todo = list(todo)
                if "market_ru" in remaining:
                    todo.insert(
                        0,
                        (
                            "market_ru",
                            (
                                "ru",
                                f"{t.ru} продажи в РФ итоги {cutoff.year - 1} единиц рынок России млн руб динамика",
                            ),
                        ),
                    )
                if "competitors_ru" in remaining:
                    todo.insert(
                        0,
                        (
                            "competitors_ru",
                            (
                                "ru",
                                f"{t.ru} официальный сайт отечественная компания наша продукция характеристики",
                            ),
                        ),
                    )
            for task, (lang, text) in todo:
                if not budget.consume_search(label=task):
                    break
                try:
                    page = await asyncio.wait_for(
                        query(lang, text) if query else fetch(client, keys, lang, text),
                        timeout=min(25, budget.remaining_seconds()),
                    )
                except (httpx.HTTPError, asyncio.TimeoutError, TimeoutError):
                    page = {"provider": "web", "status": "timeout", "items": []}
                attempts.append(
                    dict(
                        id=len(attempts),
                        section=("competitors" if task == "comparison" else task.split("_")[0]),
                        task=task,
                        lang=lang,
                        provider=page["provider"],
                        status=page["status"],
                        received=len(page["items"]),
                        second_pass=i > 1,
                        round=i,
                        query=text,
                    )
                )
                for item in page["items"]:
                    url = source_url(item.get("url") or "")
                    if not url or dated(item, cutoff) == "after_cutoff":
                        continue
                    leads.add(url)
                    contexts.append(
                        (
                            url,
                            (item.get("document_text") or "") + "\n" + (item.get("passage") or ""),
                        )
                    )
                rows.extend(extract(t, task, lang, page, i, cutoff))
            stage("analysis")
            if i <= 2:
                corroborate(t, rows, contexts)
            rows = shortlist(rows, cutoff.year)
            selected = list(targets(rows, i))
            if i == 2:
                extra = [
                    r["corroboration"]
                    for r in rows
                    if r.get("corroboration") and r["status"] == "matched"
                ]
                selected = extra[:3] + selected
            await verify(selected, budget, check)
            if i == 1:
                initial = assess(rows, cutoff.year)
                if not initial:
                    break
        await expand(t, rows, budget, check)
        return to_report(t, rows, budget, attempts, cutoff, initial, leads)


def vendor_role(r):
    """Treat the publisher as a candidate only with a vendor clue, never just a matching term."""
    title = r["title"]
    text = r["quote"]
    if re.search(
        r"\b(?:блог\w*|анонс\w*|gripper|как выбрать|what is|how to|in theory|by definition|contact us|to get started|is a process|news|обзор|выбираем|топ|в этой статье|для начинающих)\b",
        text,
        re.I,
    ):
        return "context"
    if re.search(
        r"исследование рынка|топ[ -]*\d|выбираем|купить|магазин|рейтинг|РБК:|прайс|сравнени|реклама|обзор|импортозамещения|платформы, цены|\bvendors\b|\bnews\b|перепродаж|экономик|дилер",
        title,
        re.I,
    ):
        return "context"
    name = fold(brand_key(r))
    # A store, article or directory is not evidence that the publisher makes this product.
    if len(name) < 3 or re.search("market|store|shop|magazin|research|catalog|forum|guide", name):
        return "context"
    seen = name in fold(title + " " + text) or r.get("corroboration", {}).get("status") == "matched"
    if (
        re.search(
            r"\b(?:каталог|product[s]?|серия|модели|платформа|series|our|наши|we design|we build|we offer|производим)\b",
            title + " " + text,
            re.I,
        )
        and seen
    ):
        return "product"
    if seen:
        return "mention"
    return "context"


def market_region(row):
    q = row["quote"]
    ru = bool(re.search(r"\bросси\w*|\bРФ\b|\brussia(?:n|'s)?\b", q, re.I))
    world = bool(re.search(r"\b(?:global|worldwide|миров\w*|глобальн\w*)\b", q, re.I))
    return ("RU" if ru else "global") if ru != world else None


async def expand(t, rows, budget, check):
    """When matches are sparse, inspect alternate pages from the same authorized search."""
    verified = [r for r in rows if r["status"] == "matched"]
    pending = [r for r in rows if r["status"] == "lead"]
    reserve = []
    if not any(r["kind"] == "profile" for r in verified):
        reserve.extend([r for r in pending if r["kind"] == "profile"][:2])
    for region in ("global", "RU"):
        rivals = [
            r
            for r in pending
            if r["kind"] == "competitor" and r["region"] == region and vendor_role(r) != "context"
        ]
        estimates = [
            r for r in pending if money_claim(r, date.today().year) and market_region(r) == region
        ]
        reserve.extend(rivals[:3])
        reserve.extend(estimates[:2])
    await verify(reserve, budget, check)
