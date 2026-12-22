"""Cross-check a product's explicit owner on a group site, then verify the entity."""

import asyncio
import re
from urllib.parse import urlsplit

from ..research import industry_reader as reader
from . import automatic as auto
from .intro import LEGAL, name_key, normalized

ROLE = re.compile(r"(?:лицензионные условия\s+)?правообладател[ья]\s*[:—-]?\s*$", re.I)
ABOUT = re.compile(r"^(?:о компании|о нас|about(?: us)?|наша компания|группа компаний)$", re.I)
SKIP = re.compile(r"инвестор|партн[её]р|наши клиенты|конкурент|сравнени|рейтинг|источник", re.I)


def links(doc, domain):
    for label, url in doc.get("links", []):
        if (
            reader.scoped(url, domain)
            and url.startswith("https://")
            and not urlsplit(url).query
            and len(url) <= 350
        ):
            yield normalized(label), url


def contains(label, text):
    return " " + name_key(label) + " " in " " + name_key(text) + " "


def products(report, home, domain):
    cover = report["slides"][0]["text"] + " " + (report.get("_cover_ocr") or "")
    seen = {}
    for label, url in links(home, domain):
        if (
            not 4 <= len(label) <= 62
            or not contains(label, cover)
            or SKIP.search(label)
            or ABOUT.fullmatch(label)
            or not any(c.isalpha() for c in label)
        ):
            continue
        if not any(
            contains(label, page["text"]) and not SKIP.search(page["text"][:150])
            for page in report["slides"][1:]
        ):
            continue
        seen.setdefault(url, label)
    return dict(sorted(seen.items(), key=lambda x: -len(x[1]))[:3])


def rightsholders(doc, product):
    for text in [*doc.get("pages", []), *(p[0] for p in doc.get("links", []))]:
        for line in text.splitlines():
            line = normalized(line)
            for match in LEGAL.finditer(line):
                before, after = line[: match.start()], line[match.end() :]
                if (
                    ROLE.search(before)
                    and contains(product, after[:90])
                    and not re.search(r"\b(?:не|бывший|предыдущий|возможный)\b", before, re.I)
                ):
                    yield name_key(match[0])


async def product_owner(client, key, report, domain, pages, home):
    offers = products(report, home, domain)
    if not offers:
        return None

    async def read(url):
        return await auto.read_site(url, domain)

    candidates = {}
    docs = await asyncio.gather(*(read(u) for u in offers))
    for url, doc in zip(offers, docs, strict=True):
        for name in rightsholders(doc, offers[url]):
            candidates[name] = (offers[url], doc["url"])
    if not candidates:
        if any(
            doc.get("status") in {"unavailable", "http_502", "http_503", "http_504"} for doc in docs
        ):
            raise auto.UnresolvedError(
                "Страница продукта временно недоступна. Правообладатель требует сверки."
            )
        return None
    if len(candidates) != 1:
        raise auto.UnresolvedError("Для продукта указаны разные правообладатели.")
    name, (product, source) = next(iter(candidates.items()))
    about = dict.fromkeys(u for label, u in links(home, domain) if ABOUT.fullmatch(label))
    parents = [home, *await asyncio.gather(*(read(u) for u in list(about)[:2]))]
    urls = dict.fromkeys(
        u for doc in parents for label, u in links(doc, domain) if name_key(label) == name
    )
    records = {}
    for doc in await asyncio.gather(*(read(u) for u in list(urls)[:3])):
        text = "\n".join(doc.get("pages", []))
        if not contains(product, text) or not any(
            name_key(x[0]) == name for x in LEGAL.finditer(text)
        ):
            continue
        inns, _ = auto.identifiers(text)
        for inn in inns:
            records[inn] = doc["url"]
    if len(records) == 1:
        inn, page = next(iter(records.items()))
        pair = await auto.lookup(client, key, "inn", inn)
        if pair:
            entity, ogrn = pair
            if name_key(entity["legal_name"]) == name and entity.get("inn") == inn:
                entity.update(
                    product_owner=dict(product=product, source=source, details=page), domain=domain
                )
                return auto.Binding(
                    entity,
                    ogrn,
                    sorted({1, *pages}),
                    f"Правообладатель {product} по лицензии на сайте. "
                    "Название и ИНН сверены с Чеко. Получатель инвестиций не установлен.",
                    source,
                    home,
                )
    raise auto.UnresolvedError("На сайте указан правообладатель. Его реквизиты требуют сверки.")
