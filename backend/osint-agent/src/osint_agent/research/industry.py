"""Supplementary open research for one company, product and snapshot."""

import asyncio
import re
from collections import Counter
from datetime import date
from urllib.parse import urlsplit

from . import deep
from .collector import dated
from .industry_reader import ROS, read, safe_link, scoped
from .russian import associated, overlap, public_text

LINKS = re.compile(
    r"каталог|продукц|производств|документац|download|технич|паспорт|брошюр|продукт|товар|решени|услуг|направлени|catalog|о компании|о заводе|products?|about|manual|\.pdf\b",
    re.I,
)
BAD = re.compile(
    r"конфиденц|согласие|политик|персональн|оферт|соглашени|privacy|cookie|\.zip\b|\.png\b|\.jpe?g\b|ваканс|резюме|[а-я]вторизац|/account/|/user/|\.exe\b|mailto:",
    re.I,
)
GROUPS = ("rating", "association", "exhibition", "comparison", "statistics", "analysis")


def plan(t, year):
    p = t.ru
    return {
        "catalog": (
            "ru",
            f"site:{t.domain} каталог продукция собственное производство разработки услуги",
        ),
        "technical": (
            "ru",
            f"site:{t.domain} {p} техническая документация характеристики каталог filetype:pdf",
        ),
        "rating": (
            "ru",
            f"{p} Россия рейтинг крупнейших производителей поставщики сравнение доли рынка {year - 1}",
        ),
        "association": ("ru", f"{p} ассоциация производители России список участников члены союза"),
        "exhibition": ("ru_exa", f"{p} каталог участников выставки экспоненты Россия {year - 1}"),
        "comparison": (
            "ru_exa",
            f"{p} сравнение компаний производителей российские аналоги обзор лидеры рынка",
        ),
        "statistics": ("ru", f"site:rosstat.gov.ru {p} производство динамика {year - 1} тыс"),
        "analysis": (
            "ru_exa",
            f"{p} российский рынок аналитический обзор годовой отчет объем продаж за {year - 1} год Россия",
        ),
    }


def seeds(t, pages):
    links = {"catalog": [("Сайт компании", "https://" + t.domain + "/")], "technical": []}
    seen = {links["catalog"][0][1]}
    for kind in ("technical", "catalog") + GROUPS:
        urls = []
        publishers = Counter()
        for item in pages.get(kind, {}).get("items", []):
            url = safe_link("", item.get("url") or "")
            title = item.get("title") or ""
            if (
                not url
                or url in seen
                or deep.publisher(url) in deep.SKIP
                or BAD.search(title + " " + url)
            ):
                continue
            if dated(item, date.today()) == "after_cutoff":
                continue
            if scoped(url, t.domain) != (kind in ("catalog", "technical")):
                continue
            if kind in GROUPS and deep.own(t, url):
                continue
            if kind in GROUPS and publishers[deep.publisher(url)] >= 2:
                continue
            publishers[deep.publisher(url)] += 1
            urls.append((title[:150], url))
            seen.add(url)
        urls.sort(
            key=lambda pair: (
                kind == "technical" and ".pdf" not in pair[1].lower(),
                -deep.relevance(t, pair[0]),
            )
        )
        links.setdefault(kind, []).extend(urls[: 3 if kind in ("catalog", "statistics") else 5])
    return links


async def collect(t, pages, reader=read):
    result = []
    visited = set()
    gate = asyncio.Semaphore(6)
    hosts = {}

    async def get(kind, label, url):
        if url in visited:
            return
        visited.add(url)
        lock = hosts.setdefault(deep.host(url), asyncio.Semaphore(2))
        company = kind in ("catalog", "technical")
        async with lock, gate:
            doc = await reader(url, t.domain if company else None)
        if not company and scoped(doc["url"], t.domain):
            return
        result.append((kind, label, doc))

    async def gather(tasks):
        await asyncio.gather(*(get(*x) for x in tasks))

    def follow():
        extra = {}
        for kind, _, doc in sorted(result, key=lambda x: x[2]["url"]):
            if kind not in ("catalog", "technical"):
                continue
            for label, url in doc["links"]:
                if (
                    url in visited
                    or not scoped(url, t.domain)
                    or BAD.search(label + " " + url)
                    or not LINKS.search(label + " " + url)
                ):
                    continue
                if len(url) > 330 or (
                    urlsplit(url).query
                    and not re.fullmatch(r"(?:id|type|category)=[0-9]+", urlsplit(url).query)
                ):
                    continue
                is_pdf = ".pdf" in url.lower()
                score = (
                    deep.relevance(t, label) * 6
                    + 3 * is_pdf
                    + 14
                    * bool(
                        re.search(
                            "производство|о компании|о заводе|наша продукция|о предприятии|техническая документация",
                            label,
                            re.I,
                        )
                    )
                )
                extra[url] = (-score, "technical" if is_pdf else "catalog", label, url)
        uniques = {}
        for v in sorted(extra.values()):
            filename = urlsplit(v[3]).path.rsplit("/", 1)[-1]
            uniques.setdefault(filename if filename.lower().endswith(".pdf") else v[3], v[1:])
        return list(uniques.values())

    initial = seeds(t, pages)
    await gather([(k, *x) for k, v in initial.items() for x in v])
    for n in (6, 4):
        await gather(follow()[:n])
    return sorted(result, key=lambda x: (x[0], x[2]["url"]))


MAKER = re.compile(
    r"собственн\w* производств|нашего производства|(?:изготавливаем|производим|выпускаем|проектируем|разрабатываем|мы производители|наш завод|наша фабрика)\b|серийное производство|является производителем",
    re.I,
)
TRADE = re.compile(
    r"дистрибьютор|дилер|перепродаж|поставляем продукцию|официальн\w+ представител|компонентами производителей",
    re.I,
)
DETAIL = re.compile(
    r"характеристик|диаметр|напряжени|давлени|теплостойк|мощност|номинальн|спецификац|нагрузк|техническ|стандарт|гост\s*\d|класс защит|материал корпуса|совместим|пропускная способност|габарит",
    re.I,
)
NOISE = re.compile(
    r"@|(?:\+\s*7|8)[ -]?\(?\d{3}\)?[ -]?\d{3}[ -]?\d\d[ -]?\d\d|cookie|нажмите|subscribe|зарегистрир|заявк[ау] на|войти в|персональных данн|пользовательск\w+ соглашен|политик\w+ конфиден|публичн\w+ оферт|в корзину|скачать бесплатно|https?:|ИНН\s*\d|javascript|пароль|<[^>]*>|директор [А-ЯЁ]|получить консультацию|оставьте|менеджер|позвоните|регистрация участников|утверждено|все права защищены|войти на сайт|адрес редакции|ниже представлены благодарственные|поделиться главная|реклам[аы]\b|описание профилей|нетворкинг|[A-Z]{2}\d{7}|(?:\d{2}[A-ZА-Я]\d{2}.{1,65}){2}|в вашем городе|[а-яё]+\s+[а-яё]+\s+[а-яё]+(?:ович|евич|овна|евна)\b|сортировка по|войти в кабинет|каталог товаров|пользовательское соглашение|.{0,3}cookie",
    re.I,
)
METRIC = re.compile(
    r"объ[её]м|выпуск|динамик|рын[ко]|реализац|продан|продаж|отгрузк|выручк|экспорт|импорт|производств|дол[ияю]",
    re.I,
)
NUMBER = re.compile(
    r"\d\s*(?:%|млрд|млн|тыс|млн|руб|тонн|единиц|штук)|\d\s?\d{3}\s+(?:т\b|шт|машин)", re.I
)
VENUE = {
    "association": r"союз|ассоциац|члены|участники объединения|некоммерческое партнерство",
    "exhibition": r"выставк|экспонент|участники форума|стенд №|экспозиц",
    "comparison": r"сравнени|аналог|сопостав|обзор|сравнива|основные игроки|конкурент",
    "rating": r"рейтинг|ранкинг|лидеры|топ[- ]?\d|крупнейши[ех]|ведущи[ех]",
}
EVIDENCE = re.compile(
    r"поставщик|производител|производит|разработчик|выпускает|компани|завод|фабрик|бренд|лидер|предприяти|участник|рейтинг|позици|дол[яи]|место|корпорац|платформ|оператор",
    re.I,
)


def clean_title(s):
    return " ".join(s.split())[:150] if s and not NOISE.search(s) else ""


def sentence_chunks(text):
    # Table cells, headings and neighbouring lines retain their page and word order.
    text = " ".join(text.replace("\x00", " ").split())
    for line in re.split(r"(?<=[.!?]) (?=[A-ZА-ЯЁ0-9])", text):
        if len(line) < 35:
            continue
        pos = 0
        while pos < len(line):
            end = len(line) if pos + 355 >= len(line) else line.rfind(" ", pos + 200, pos + 355)
            if end < 0:
                break
            part = line[pos:end].strip()
            if len(part) >= 35 and not NOISE.search(part):
                yield part
            if end == len(line):
                break
            pos = line.find(" ", end - 120, end) + 1 or end + 1


def unrelated(doc):
    intro = " ".join(doc["pages"][0][:1800].split()) if doc.get("pages") else ""
    return bool(
        re.search(
            r"учебно-методическ|общеразвивающ\w+ программ|возраст обучающихся|учебное пособие|методические указания|сводная ведомость результатов|специальной оценки условий труда",
            intro,
            re.I,
        )
    )


def excerpts(t, kind, label, doc, year):
    if doc["status"] != "read" or unrelated(doc):
        return []
    title = clean_title(doc.get("title")) or clean_title(label) or deep.host(doc["url"])
    site = kind in ("technical", "catalog")
    topic = overlap(t.ru, title)
    fmt = doc["format"]
    result = []
    for number, page in enumerate(doc["pages"], 1):
        intro = title + " " + page[:1500]
        modes = [k for k in VENUE if re.search(VENUE[k], intro, re.I)]
        for s in sentence_chunks(page):
            match = overlap(t.ru, s)
            if not site and not (match or (topic and deep.relevance(t, s) >= 0.5)):
                continue
            val = 7 * int(match) + 2 * int(topic) + min(1, len(s) / 160)
            years = set(map(int, re.findall(r"\b20[0-9]{2}\b", s)))
            if years and min(years) > year:
                continue
            if site:
                maker = bool(MAKER.search(s))
                trade = bool(TRADE.search(s))
                if re.search(r"(?:проектируем|производим|изготавливаем|разрабатываем) и$", s, re.I):
                    continue
                related = deep.relevance(t, s) >= 0.65 and re.search(
                    r"бизнес|предприяти|портфел|ассортимент|специализ", s, re.I
                )
                if not (maker or trade or match or related or topic and DETAIL.search(s)):
                    continue
                role = (
                    "mixed"
                    if maker and trade
                    else "production"
                    if maker
                    else "trade"
                    if trade
                    else "spec"
                    if DETAIL.search(s)
                    else "catalog"
                )
                if re.search(
                    r"ваканси|открыт\w* позици|выбирая|блог|акци[яи]|заказать звонок|©|почему мы",
                    s,
                    re.I,
                ):
                    continue
                val += 8 * maker + 5 * trade + 3 * bool(DETAIL.search(s))
            elif kind in ("statistics", "analysis"):
                if not match or not METRIC.search(s) or not re.search(r"\d", s):
                    continue
                if kind == "statistics" and not scoped(doc["url"], ROS):
                    continue
                if not re.search(r"[а-яё]{3,}", s, re.I):
                    continue
                if not (years | set(map(int, re.findall(r"\b20\d\d\b", title)))) & set(
                    range(year - 3, year + 1)
                ):
                    continue
                if not NUMBER.search(s) or re.search(
                    r"оглавление|стоимость отчета|заказать исследование|содержание отчета|таблица [0-9]+\.",
                    s,
                    re.I,
                ):
                    continue
                role = "statistics" if kind == "statistics" else "analysis"
                val += (
                    4 * bool(NUMBER.search(s))
                    + 4 * bool(years & set(range(year - 2, year + 1)))
                    + 2 * bool(re.search("росси|\\bРФ\\b", s, re.I))
                )
            else:
                role = next(
                    (k for k in [kind] + list(VENUE) if re.search(VENUE[k], s, re.I) or k in modes),
                    None,
                )
                if not role or not EVIDENCE.search(s + " " + title):
                    continue
                if not re.search(r"[а-яё]{3,}", s, re.I):
                    continue
                val += 5 * bool(re.search(r"[«\"]|[А-ЯЁ]{3,}|[A-Z][a-z]+|ООО|АО ", s)) + 4 * bool(
                    re.search(r"рейтинг|лидер|место|крупнейш|производител|доля", s, re.I)
                )
            result.append(
                dict(
                    kind=role,
                    title=title,
                    quote=s,
                    url=doc["url"],
                    page=number if fmt == "pdf" else None,
                    format=fmt,
                    sha=doc["sha"],
                    score=val,
                    years=sorted(years),
                    direct=match,
                    forecast=bool(
                        re.search("прогноз|ожида|к 20[2-9]|перспектив|вырастет", s, re.I)
                        or any(y > year for y in years)
                    ),
                )
            )
    return sorted(result, key=lambda r: -r["score"])[:5]


def packet(t, docs):
    all_rows = []
    for kind, label, doc in docs:
        all_rows.extend(excerpts(t, kind, label, doc, date.today().year))
    selected = []
    seen = set()
    by = Counter()
    for x in sorted(all_rows, key=lambda x: (-x["score"], x["url"])):
        sig = deep.fold(x["quote"])[:90]
        group = x["kind"]
        domain = deep.publisher(x["url"])
        if sig in seen or by[group] >= 6 or by[(domain, group)] >= 3 or by[x["url"]] >= 3:
            continue
        seen.add(sig)
        by[x["url"]] += 1
        by[group] += 1
        by[(domain, group)] += 1
        x.pop("score")
        selected.append(dict(ref="I" + str(len(selected) + 1), **x))
    return dict(
        excluded=sum(unrelated(d) for _, _, d in docs),
        site_titles=[
            clean_title(d.get("title"))
            for k, _, d in docs
            if k == "catalog" and urlsplit(d["url"]).path in ("", "/")
        ],
        cards=sorted(
            selected, key=lambda x: (x["kind"] not in ("mixed", "production"), not x["page"])
        ),
        reads=len(docs),
        status=dict(Counter(d["status"] for _, _, d in docs)),
        pdf=sum(d.get("format") == "pdf" and d["status"] == "read" for _, _, d in docs),
        own=sum(k in ("technical", "catalog") and d["status"] == "read" for k, _, d in docs),
    )


def venues(pack):
    return {
        "sources": [
            dict(x, kind="competitor", region="RU", status="matched")
            for x in pack["cards"]
            if x["kind"] in VENUE and x["direct"]
        ]
    }


async def primary(identity, urls, reader=read):
    """Use fetched product evidence even before a product is known."""
    domain = identity["domain"]
    root = "https://" + domain + "/"
    seeds = list(
        dict.fromkeys([root] + [x for x in urls if scoped(x, domain) and not BAD.search(x)])
    )
    initial = seeds[:3] + [x for x in seeds[3:] if ".pdf" in x.lower()][:1]
    docs = await asyncio.gather(*(reader(url, domain) for url in initial))
    links = {}
    for d in docs:
        for label, url in d["links"]:
            if (
                url in initial
                or not scoped(url, domain)
                or BAD.search(label + " " + url)
                or not LINKS.search(label + " " + url)
            ):
                continue
            if urlsplit(url).query:
                continue
            links[url] = 3 * int(".pdf" in url.lower()) + 2 * bool(
                re.search("производство|о компании|каталог|продукци|документаци", label, re.I)
            )
    docs.extend(
        await asyncio.gather(
            *(reader(url, domain) for url in sorted(links, key=links.get, reverse=True)[:3])
        )
    )
    rows = []
    for d in docs:
        if d["status"] != "read" or unrelated(d) or not scoped(d["url"], domain):
            continue
        lines = []
        for number, page in enumerate(d["pages"], 1):
            for s in sentence_chunks(page):
                score = (
                    5 * bool(MAKER.search(s))
                    + 4 * bool(TRADE.search(s))
                    + 3
                    * bool(
                        re.search(
                            "производ|выпуск|разработ|реализ|продукц|изготов|издели|оказыва|предлага",
                            s,
                            re.I,
                        )
                    )
                    + 2 * bool(DETAIL.search(s))
                )
                if score:
                    lines.append((score, number, s))
        for score, n, s in sorted(lines, key=lambda x: -x[0])[:2]:
            if any(s == r["raw"] for r in rows):
                continue
            rows.append(
                dict(
                    text=public_text(s),
                    raw=s,
                    url=d["url"],
                    page=n if d["format"] == "pdf" else None,
                )
            )
    return rows


def candidates(t, pack, names, history):
    from .russian import leads

    rows = venues(pack)
    result = []
    index = {x["ref"]: x for x in rows["sources"]}
    for item in names[:30] if isinstance(names, list) else []:
        found = leads(t, rows, [item])
        if not found:
            continue
        n = found[0]
        name = n["name"]
        quote = n["quote"]
        key = deep.fold(name)
        if (
            key in deep.fold(t.domain.split(".")[0])
            or key in deep.fold(t.brand)
            or any(associated(name, title) for title in pack.get("site_titles", []))
        ):
            continue
        if any(deep.fold(x["name"]) == key for x in result):
            continue
        if re.search(r"ООО|^АО$|ассоциация|выставка|рейтинг|^союз$|^завод$|^компания$", name, re.I):
            continue
        if len(re.findall(r"\b\d{2}[A-ZА-Я]\d{2}\b|россия[,]?", quote, re.I)) >= 3:
            continue
        if re.search(
            r"(?:\d+ (?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря).*){2}",
            quote,
            re.I,
        ):
            continue
        origin = index[n["ref"]]
        other = next(
            (
                x
                for x in pack["cards"] + history
                if x.get("kind") in (*VENUE, "analysis", "competitor")
                and x.get("status", "matched") == "matched"
                and x.get("url")
                and not deep.own(t, x["url"])
                and deep.publisher(x["url"]) != deep.publisher(n["url"])
                and associated(name, x.get("quote", ""))
                and overlap(t.ru, x["quote"])
                and deep.fold(x["quote"]) != deep.fold(quote)
            ),
            None,
        )
        row = dict(name=name, ref=n["ref"], kind=origin["kind"])
        if other:
            row["second"] = {k: other.get(k) for k in ("url", "quote", "page", "title")}
        result.append(row)
    return sorted(result, key=lambda r: "second" not in r)[:10]


def complete(t, report, pack, pages, names):
    import logging

    from . import industry_knowledge as kb

    pack["date"] = date.today().isoformat()
    pack["search"] = {
        k: dict(provider=v.get("provider"), status=v["status"], count=len(v["items"]))
        for k, v in pages.items()
    }
    pack["candidates"] = candidates(t, pack, names, report["deep"]["sources"])
    try:
        pack["knowledge"] = kb.connect(pack, t.ru)
    except Exception as exc:
        logging.getLogger(__name__).warning("Industry database: %s", type(exc).__name__)
        pack["knowledge"] = {"state": "error"}
    return pack


async def supplement(t, report, keys):
    import httpx

    from .russian import named_leads

    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(trust_env=False, timeout=16) as client:

        async def one(k, lang, text):
            async with gate:
                return k, await deep.fetch(
                    client, keys, "ru" if not keys.get("EXA_API_KEY") else lang, text
                )

        pages = dict(
            await asyncio.gather(*(one(k, *v) for k, v in plan(t, date.today().year).items()))
        )
    docs = await collect(t, pages)
    pack = await asyncio.to_thread(packet, t, docs)
    try:
        names = await named_leads(t, venues(pack))
    except (ValueError, TypeError, KeyError, httpx.HTTPError, TimeoutError, asyncio.TimeoutError):
        names = []
        pack["model_unavailable"] = True
    return await asyncio.to_thread(complete, t, report, pack, pages, names)


def fingerprint(report):
    import hashlib
    import json

    return hashlib.sha256(
        json.dumps(report, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def publish(report, pack):
    """Attach an optional addendum to a pre-existing, immutable report in the current fund."""
    import json
    import os
    from tempfile import NamedTemporaryFile

    from .service import root

    rid = report["id"]
    if not re.fullmatch("[0-9a-f]{32}", rid):
        raise ValueError("Invalid id")
    folder = root() / ".industry"
    if folder.is_symlink():
        raise ValueError("Invalid folder")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as tmp:
        json.dump({"parent": fingerprint(report), "pack": pack}, tmp, ensure_ascii=False)
    os.replace(tmp.name, folder / (rid + ".json"))


def include(report):
    import json

    from .service import root

    rid = report.get("id", "")
    if (
        "industry" in report
        or not report.get("deep", {}).get("identity")
        or not re.fullmatch("[0-9a-f]{32}", rid)
    ):
        return report
    path = root() / ".industry" / (rid + ".json")
    if path.is_symlink() or path.parent.is_symlink():
        return report
    try:
        extra = json.loads(path.read_text())
        if extra["parent"] == fingerprint(report) and isinstance(extra["pack"], dict):
            return dict(report, industry=extra["pack"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return report
