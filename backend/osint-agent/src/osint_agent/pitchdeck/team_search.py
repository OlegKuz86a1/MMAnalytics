"""Checko fallback for presentations that use a project brand instead of a legal name."""

import asyncio
import re
from collections import defaultdict

from ..connectors.checko import CheckoConnector
from ..research import russian
from . import automatic as auto
from .entities import valid_ogrn
from .intro import name_key, normalized

TEAM = re.compile(
    r"команд[аы]|ключевые участники|основател|учредител|руководител|"
    r"генеральный директор|founders?|our team|\bCEO\b",
    re.I,
)
OUTSIDE = re.compile(r"отзыв|конкурент|наши клиенты|партн[её]ры|инвестор[ыа]|заказчик[иа]", re.I)
WORD = r"[А-ЯЁ](?:[а-яё]{1,34}|[А-ЯЁ]{1,34})(?:-[А-ЯЁ][а-яёА-ЯЁ]{1,30})?"
# Overlap matches so that the heading in “Команда Иванов Иван Иванович”
# cannot consume the first two parts of the name.
FULL = re.compile(rf"(?<![\w-])(?=({WORD} {WORD} {WORD})(?![\w-]))")
LABEL = re.compile(
    r"(?:проект|бренд|компания|название проекта|платформа|project)"
    r"\s*[:—-]\s*[«\"“]?([a-zа-яё][a-zа-яё-]{3,30})\b",
    re.I,
)
GENERIC = {
    "copyright",
    "проект",
    "платформа",
    "компания",
    "инвестиции",
    "решение",
    "презентация",
    "инвестиционная",
    "система",
    "сервис",
    "производство",
    "технологии",
    "продукт",
    "project",
    "software",
    "group",
    "россия",
    "разработка",
    "групп",
    "российская",
}
CYR = str.maketrans(
    dict(
        zip(
            "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
            "a b v g d e e zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya".split(),
            strict=True,
        )
    )
)


def latin(text):
    return name_key(text).translate(CYR).replace("_", "")


def brand_hint(report):
    """Prefer a repeated mark corroborated by a group heading, domain, or logo."""
    slides = report.get("slides") or []
    if not slides:
        return ""
    cover = slides[0]["text"][:450]
    pictures = report.get("_images", {})
    logo = " ".join(pictures.get("1", {}).get("text", [])) + " " + report.get("_cover_ocr", "")
    domains = {d.split(".")[0] for p in pictures.values() for d in p.get("domains", [])}
    group = set()
    for s in slides:
        group.update(
            x.casefold()
            for x in re.findall(
                r'(?i)\b(?:гк|группа компаний|команда(?: гк)?|бренд)\s+[«“"]?'
                r"([a-zа-яё][a-zа-яё-]{3,30})\b",
                s["text"],
            )
        )
    scores = {}
    for token in re.findall(r"(?i)\b[a-zа-яё][a-zа-яё-]{3,30}\b", cover + " " + logo[:180]):
        key = token.casefold()
        if key in GENERIC:
            continue
        pattern = re.compile(r"(?<!\w)" + re.escape(key) + r"(?!\w)", re.I)
        count = sum(bool(pattern.search(x["text"])) for x in slides[1:])
        if not count:
            continue
        strength = 4 * (key in group) + 4 * (key in domains) + 2 * bool(pattern.search(logo))
        if strength and (key in group or key in domains or count >= 3):
            scores[key] = (strength, min(count, 5))
    if not scores:
        return ""
    keys = [key for key, v in scores.items() if v == max(scores.values())]
    return keys[0] if len(keys) == 1 else ""


def signals(report, legal_brand=""):
    """Use only the applicant's cover brand and full names on team pages."""
    slides = report.get("slides") or []
    if not slides:
        return "", {}
    cover = slides[0]["text"][:450]
    # PDF text order often places a repeated rights notice ahead of the title.
    copyright_brand = re.search(
        r"(?im)^(?:copyright\s*)?©\s*(?:\d{4}\s*)?([a-zа-яё][a-zа-яё-]{2,30})\b", cover
    )
    cover = re.sub(r"(?im)^\s*(?:copyright\b|©).*$", "", cover).strip()
    if not legal_brand and copyright_brand:
        owner = copyright_brand[1]
        if any(
            re.search(
                r"(?:группа компаний|компания|group)\s+" + re.escape(owner) + r"\b", s["text"], re.I
            )
            for s in slides[1:]
        ):
            legal_brand = owner
    label = LABEL.search(cover)
    first = re.match(r'^\s*[«"“]?([a-zа-яё][a-zа-яё-]{3,30})\b', cover, re.I)
    quoted = re.search(r'(?m)^\s*[«"“]([a-zа-яё][a-zа-яё-]{3,30})[»"”]\s*$', cover, re.I)
    if first and re.match(
        r"\s+[А-ЯЁ][а-яё-]+\s+(?:генеральный |исполнительный )?директор", cover[first.end() :], re.I
    ):
        first = None
    hint = brand_hint(report)
    if not (legal_brand or label or quoted or hint or first):
        return "", {}
    brand = legal_brand or ((label or quoted)[1] if label or quoted else hint or first[1])
    if brand.casefold() in GENERIC or (
        not legal_brand
        and not any(
            re.search(r"\b" + re.escape(brand) + r"\b", s["text"], re.I) for s in slides[1:]
        )
    ):
        return "", {}
    people = {}
    for s in slides:
        text = normalized(s["text"])
        if not TEAM.search(text) or OUTSIDE.search(text[:65]):
            continue
        for match in FULL.finditer(text):
            person = match[1].title()
            if not re.search(r"(?:вич|вна|ична|ич)$", person, re.I):
                continue
            if OUTSIDE.search(text[max(0, match.start() - 35) : match.start()]):
                continue
            people.setdefault(person, s["number"])
            if len(people) == 3:
                return brand, people
    return brand, people


async def search_pages(client, key, by, term):
    """Scan all registry pages within the quota. Never treat a partial list as unique."""
    connector = CheckoConnector()
    results = {}
    for page in range(1, 11):
        response = await connector._search(
            key,
            dict(by=by, obj="org", query=term, active=True, limit=100, page=page),
            client=client,
        )
        if not response.success:
            break
        data = response.data
        previous = len(results)
        for hit in data["results"]:
            if russian.legal(hit.get("inn") or ""):
                results[hit["inn"]] = hit
        total = int(data.get("total_records") or 0)
        if page >= int(data.get("total_pages") or 1) and len(results) >= total:
            return results, False
        if previous == len(results):
            break
    return results, True


async def find_candidates(client, key, brand, people, allowed=None):
    queries = [] if allowed else [("name", brand)]
    for person in people:
        queries.extend([("leader-name", person), ("founder-name", person)])
    candidates = defaultdict(set)
    incomplete = False
    for by, term in queries:
        hits, partial = await search_pages(client, key, by, term)
        incomplete |= partial
        for inn in hits:
            if not allowed or inn in allowed:
                candidates[inn].add((by, term))
    # If people are mandatory, a company outside all complete person lists cannot match.
    if people and not incomplete:
        candidates = {i: q for i, q in candidates.items() if any(t != "name" for t, _ in q)}
    return sorted(candidates, key=lambda x: -len(candidates[x])), incomplete


async def match(client, key, report, sites, *, exact=None, entry=None):
    brand, people = signals(report, entry["query"] if entry else "")
    if not brand or (exact and not people):
        return None
    inns, incomplete = await find_candidates(client, key, brand, people, exact)
    if len(inns) > 40:
        # Broad names need evidence ranking across all hits before detail requests.
        raise auto.UnresolvedError("Много одноимённых организаций. Сопоставляем источники.")
    domains = {}
    confirmed = []
    plausible = []
    for inn in inns:
        try:
            payload = await russian.registry(client, key, inn)
            identity = russian.identify(inn, payload)
        except russian.IdentityError:
            incomplete = True
            continue
        d = payload["data"]
        ogrn = d["ОГРН"]
        if exact and (
            exact[inn].get("ОГРН") not in (None, "", ogrn)
            or name_key(identity["legal_name"])
            not in {name_key(exact[inn].get(k) or "") for k in ("НаимСокр", "НаимПолн")}
        ):
            continue
        domain = identity["domain"]
        if not valid_ogrn(ogrn) or not domain or (sites and domain not in sites):
            continue
        name_match = (" " + latin(brand) + " ") in (" " + latin(identity["legal_name"]) + " ")
        domain_match = latin(brand) == domain.split(".")[0].replace("-", "")
        if not (name_match or domain_match):
            continue
        managers = {name_key(i.get("ФИО") or "") for i in d.get("Руковод") or []}
        founders = {name_key(i.get("ФИО") or "") for i in (d.get("Учред") or {}).get("ФЛ") or []}
        matches = [n for n in people if name_key(n) in managers | founders]
        if not matches and (people or not (domain_match and name_match)):
            continue
        if domain not in domains:
            if len(domains) >= 3:
                incomplete = True
                continue
            try:
                domains[domain] = await asyncio.wait_for(auto.site_identity(domain), 32)
            except TimeoutError:
                domains[domain] = (set(), set(), {}, None)
        ids, regs, links, home = domains[domain]
        if (ids and ids != {inn}) or (regs and regs != {ogrn}):
            continue
        official = links.get(inn) or links.get(ogrn)
        manager = any(name_key(n) in managers for n in matches)
        cover = entry["slides"] if entry else [report["slides"][0]["number"]]
        slides = sorted({*cover, *(people[n] for n in matches)})
        reason = f"Бренд «{brand}» совпал с " + (
            "доменом и названием в Чеко."
            if domain_match and name_match
            else "доменом в Чеко."
            if domain_match
            else "названием в Чеко."
        )
        if matches:
            reason += " Участников команды в реестре — " + str(len(matches)) + "."
            if manager:
                reason += " Среди них действующий руководитель."
        if official:
            reason += " Реквизиты на сайте совпали с Чеко."
        binding = auto.Binding(
            identity, ogrn, slides, reason, official or identity["registry"], home, team_match=True
        )
        if official:
            confirmed.append(binding)
        elif manager and len(matches) >= 2 and name_match and domain_match:
            plausible.append(binding)
    if len(confirmed) == 1 and not incomplete:
        return confirmed[0]
    if not confirmed and len(plausible) == 1 and not incomplete and len(inns) == 1:
        return plausible[0]
    if incomplete or inns:
        raise auto.UnresolvedError(
            "Проверили бренд и команду в Чеко. "
            "Для однозначного выбора юрлица нужны реквизиты заявителя."
        )
    return None
