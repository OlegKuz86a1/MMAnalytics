"""Cross-check literal project mentions against registry cards. No model-only matches."""

import re
from collections import defaultdict

from ..research import deep, russian
from . import automatic
from .identity_web import root, site_names
from .intro import LEGAL, name_key

CITY = re.compile(r"\b(?:г\.|город\s+)\s*([А-ЯЁ][а-яёА-ЯЁ]{2,}(?:-[А-ЯЁ][а-яёА-ЯЁ]+)*)\b")
PROFILE = re.compile(r"о компании\b|заявитель проекта|инициатор проекта|наша компания", re.I)
OTHER = re.compile(
    r"клиент|конкурент|сравнени|заказчик|партн[её]р|поставщик|инвестор|"
    r"бывш\w+ работодател|при поддержке|логотипы|источник:|competitor|customer",
    re.I,
)


def locations(f):
    """Only explicit cities alongside an applicant or on its own contact page."""
    cities = defaultdict(set)
    if len(f.get("applicant", {})) != 1 or f["group"]:
        return {}
    legal, pages = next(iter(f["applicant"].items()))
    contacts = {p for numbers in f["sites"].values() for p in numbers}
    for n in pages | contacts:
        line = f["text"][n]
        if OTHER.search(line) or {name_key(m[0]) for m in LEGAL.finditer(line)} - {legal}:
            continue
        if n not in contacts and n != 1 and not PROFILE.search(line):
            continue
        for match in CITY.finditer(line):
            cities[name_key(match[1])].add(n)
    return dict(cities) if len(cities) == 1 else {}


def city_match(f, address):
    if not isinstance(address, str):
        return set()
    for city, pages in f.get("cities", {}).items():
        if f" {city} " in f" {name_key(address)} ":
            return pages
    return set()


def local_profile(f, legal, row, activity):
    """The city narrows a long list. Only show a lead with a separate activity match."""
    address = row.get("ЮрАдрес") or {}
    if not isinstance(address, dict) or address.get("Недост") or not f.get("cities"):
        return set()
    city = city_match(f, address.get("НасПункт") or address.get("АдресРФ"))
    if not city or legal not in f["applicant"]:
        return set()
    terms = russian.significant(activity) - {"деяте", "проча", "прочи", "други", "специ"}
    for n in sorted(f["applicant"][legal]):
        line = f["text"][n]
        if n != 1 and not PROFILE.search(line):
            continue
        if OTHER.search(line) or {name_key(m[0]) for m in LEGAL.finditer(line)} != {legal}:
            continue
        if len(terms & russian.significant(line)) >= 2:
            return city | {n}
    return set()


def product_link(ident, sources):
    """Find an official product mention outside the URL, tied to the same INN."""
    host = ident.get("domain") or ""
    stem = host.split(".")[0].replace("-", "")
    if not stem or not stem.isascii() or not stem.isalnum():
        return ""
    spelling = r"[\s-]*".join(stem)
    for s in sources:
        if (
            s.get("read")
            and deep.host(s["url"]) == host
            and automatic.identifiers(s["text"])[0] == {ident["inn"]}
            and re.search(rf"(?<![\w@./-]){spelling}(?![\w-]|\.\w)", s["text"], re.I)
        ):
            return s["url"]
    return ""


def owner_pages(f, ident, url, sources):
    """Require the registry host, its own details, a named product and its maker in the deck."""
    domain = ident.get("domain")
    if not url or not domain or domain != deep.host(url) or domain not in site_names(f):
        return set()
    if f.get("group") or f.get("applicant") or f.get("names"):
        return set()
    # Do not add a vote for each variant of the same domain. Different stems veto.
    stem = domain.split(".")[0].replace("-", "")
    if len(stem) < 6 or not stem.isascii() or not stem.isalnum() or not stem[0].isalpha():
        return set()
    if len(f["sites"]) > 2 or any(
        d not in site_names(f) or d.split(".")[0].replace("-", "") != stem for d in f["sites"]
    ):
        return set()
    legal = name_key(ident["legal_name"])
    title = root(legal)
    if len(title.replace(" ", "")) < 6:
        return set()
    contacts = set(f["sites"][domain])
    for source in sources:
        if source.get("read") and deep.host(source["url"]) in f["sites"]:
            inns, numbers = automatic.identifiers(source["text"])
            if inns - {ident["inn"]} or numbers - {ident["registry"].rsplit("/", 1)[-1]}:
                return set()
    if not any(
        (
            automatic.CONTACT.search(f["text"][p])
            or re.search(
                r"спасибо за внимание|для связи|напишите нам|свяжитесь|thank you|reach us",
                f["text"][p],
                re.I,
            )
        )
        and not OTHER.search(f["text"][p])
        for p in contacts
    ):
        return set()
    # Select a page identifying one business, excluding terms listing several operators.
    if not any(
        s.get("read")
        and s["url"] == url
        and {name_key(m[0]) for m in LEGAL.finditer(s["text"])} == {legal}
        and automatic.identifiers(s["text"])[0] == {ident["inn"]}
        for s in sources
    ):
        return set()
    makers, products, development = set(), set(), set()
    spelling = r"[\s-]*".join(map(re.escape, stem))
    for n, line in f["text"].items():
        # A project CEO is not necessarily the registered head of the manufacturer.
        # An explicit corporate officer must be handled by the stricter officer path.
        if re.search(r"\b(?:генеральный директор|гендиректор)\b", line, re.I) or (
            re.search(r"\bCEO\b", line, re.I)
            and (LEGAL.search(line) or n == 1 or n in contacts or PROFILE.search(line))
        ):
            return set()
        others = [x for x in LEGAL.finditer(line) if name_key(x[0]) != legal]
        if others and (
            n == 1
            or n in contacts
            or PROFILE.search(line)
            or any(
                re.search(
                    r"(?:разработчик|правообладатель|изготовитель|"
                    r"производитель|заявитель|инициатор)\W*$",
                    line[: x.start()],
                    re.I,
                )
                for x in others
            )
        ):
            return set()
        if n in contacts or OTHER.search(line):
            continue
        if re.search(rf"(?<![\w@./-]){spelling}(?![\w-]|\.\w)", line, re.I):
            products.add(n)
        for match in re.finditer(r'[«“"]([^»”"«“]{3,70})[»”"]', line):
            if name_key(match[1]) == title:
                makers.add(n)
                if not others and re.match(
                    r"\s+(?:разработал|разрабатыва|создал|произв[её]л|производит|выпускает)",
                    line[match.end() :],
                    re.I,
                ):
                    development.add(n)
    if not development or len(makers) < 2 or not products - makers:
        return set()
    return makers | products | contacts
