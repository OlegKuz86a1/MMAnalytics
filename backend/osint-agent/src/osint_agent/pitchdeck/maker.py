"""Verify the relationship between a brand and its manufacturer, independently of the deal."""

import re

from . import team_search
from .intro import LEGAL, name_key, normalized


def leads(report):
    from .automatic import DOMAIN, EXCLUDE, deep, source_url

    brand = team_search.brand_hint(report)
    if not brand:
        return {}
    found = {}
    for slide in report["slides"]:
        n = slide["number"]
        urls = [m[1].lower() for m in DOMAIN.finditer(slide["text"])]
        urls += report.get("_images", {}).get(str(n), {}).get("domains", [])
        for d in urls:
            if (
                d.split(".")[0] == brand
                and d not in EXCLUDE | deep.SKIP
                and d.endswith((".ru", ".com", ".org", ".io", ".tech", ".ai", ".net", ".pro"))
                and source_url("https://" + d + "/")
            ):
                found.setdefault(d, set()).add(n)
    return found


def mentions(doc, brand):
    for text in doc.get("pages", []):
        for line in text.splitlines():
            line = normalized(line)
            for match in LEGAL.finditer(line):
                rest = line[match.end() :][:220]
                if (
                    match.start() > 15
                    or re.search(r"бывш|партн|дилер|не\s+явля|возможно|[\?]", line, re.I)
                    or not re.match(
                        r"^\s*[-–—,:]?\s*(?:является\s+)?(?:разработчик|производитель|изготовитель|создатель|разрабатыва|производит)",
                        rest,
                        re.I,
                    )
                    or not re.search(r"(?<!\w)" + re.escape(brand) + r"(?!\w)", rest, re.I)
                ):
                    continue
                yield name_key(match[0]), match["brand"], line[:320]


async def resolve(client, key, report, domain, numbers, home):
    from . import automatic as a
    from . import registry_match
    from .owner_search import ABOUT, links

    brand = team_search.brand_hint(report)
    if not brand or domain.split(".")[0] != brand or not home:
        return None
    pages = [home]
    about = next((url for label, url in links(home, domain) if ABOUT.fullmatch(label)), None)
    if about:
        pages.append(await a.read_site(about, domain))
    claims = {
        name: (query, quote, p.get("url"))
        for p in pages
        for name, query, quote in mentions(p, brand)
    }
    if not claims:
        return None
    if len(claims) != 1:
        raise a.UnresolvedError("На сайте названы разные производители. Нужна проверка.")
    expected, (query, quote, url) = next(iter(claims.items()))
    found = await registry_match.search(client, key, "name", query)
    matches = [inn for inn, name in (found or {}).items() if name_key(name or "") == expected]
    if len(matches) == 1:
        pair = await a.lookup(client, key, "inn", matches[0])
        if pair:
            entity, ogrn = pair
            if (
                entity["domain"] == domain
                and name_key(entity["legal_name"]) == expected
                and url
                and a.industry_reader.scoped(url, domain)
            ):
                entity["maker"] = dict(brand=brand, source=url, quote=quote)
                return a.Binding(
                    entity,
                    ogrn,
                    sorted({1, *numbers}),
                    "На сайте компания указана как разработчик или производитель продукта. "
                    "Название и домен совпали с Чеко. Получатель инвестиций проверяется отдельно.",
                    url,
                    home,
                    team_match=True,
                )
    raise a.UnresolvedError(
        "На сайте указан производитель. Название и домен требуют сверки с Чеко."
    )
