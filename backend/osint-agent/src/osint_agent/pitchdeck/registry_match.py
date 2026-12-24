"""Corroborate an explicit maker or a cover logo using registry officers and founders."""

import re

from ..connectors.checko import CheckoConnector
from ..research import russian
from . import automatic, team_search
from .entities import valid_ogrn
from .intro import LEGAL, name_key, normalized

MAKER = re.compile(
    r"(?:производитель|разработчик|изготовитель|правообладатель)"
    r"(?:\s+(?:продукта|компания,? страна|решения|системы))?[\s:—-]*$",
    re.I,
)
OFFICER = re.compile(r"\b(?:директор|руководитель|CEO)\b", re.I)


def company_hints(report):
    result = {}
    for page in report["slides"]:
        text = normalized(page["text"])
        for match in LEGAL.finditer(text):
            preceding = text[max(0, match.start() - 85) : match.start()]
            if (
                MAKER.search(preceding)
                and not team_search.OUTSIDE.search(text[:80])
                and not re.search("аналог|сравнени", text[:80], re.I)
            ):
                result[name_key(match[0])] = (match["brand"], page["number"])
    return result


def leaders(cover):
    for line in cover.splitlines():
        if OFFICER.search(line) and not team_search.OUTSIDE.search(line):
            for hit in team_search.FULL.finditer(line):
                if re.search(r"(?:вич|вна|ична|ич)$", hit[1], re.I):
                    yield hit[1].title()


def names(d):
    managers = {name_key(m.get("ФИО") or "") for m in d.get("Руковод") or []}
    founders = {name_key(m.get("ФИО") or "") for m in (d.get("Учред") or {}).get("ФЛ") or []}
    return managers, founders


def record(d, inn):
    status = d.get("Статус") or {}
    ogrn = d.get("ОГРН") or ""
    if not valid_ogrn(ogrn) or inn != d.get("ИНН") or not status.get("Код"):
        return None
    return dict(
        inn=inn,
        ogrn=ogrn,
        company=d.get("НаимСокр") or d.get("НаимПолн"),
        status=status.get("Наим"),
        status_date=status.get("ДатаЗаписи"),
        active=status["Код"] == "001",
        url="https://checko.ru/company/" + ogrn,
    )


async def search(client, key, by, text):
    response = await CheckoConnector()._search(
        key, dict(by=by, obj="org", query=text, limit=25), client=client
    )
    if not response.success:
        return None
    data = response.data
    rows = data["results"]
    if int(data.get("total_pages") or 1) > 1 or int(data.get("total_records") or 0) > len(rows):
        # Multiword queries can return the union of terms. A complete subset for
        # any mandatory token still contains every exact name match.
        if by == "name" and len(text.split()) > 1:
            for word in sorted(set(text.split()), key=lambda x: (-len(x), x))[:2]:
                if len(word) < 4:
                    continue
                batch = await search(client, key, by, word)
                if batch is not None and batch:
                    return batch
        return None
    return {h["inn"]: h.get("name") for h in rows if russian.legal(h.get("inn"))}


async def corroborate(client, key, report):
    slides = report.get("slides") or []
    if not slides:
        return None
    hints = company_hints(report)
    if len(hints) > 1:
        raise automatic.UnresolvedError(
            "В документе несколько производителей. Нужен ИНН заявителя."
        )
    cover = slides[0]["text"] + "\n" + report.get("_cover_ocr", "")
    directors = set(leaders(cover))
    if not hints and len(directors) != 1:
        return None
    if hints:
        expected, (query, slide) = next(iter(hints.items()))
        _, people = team_search.signals(report, query)
        # Match an explicit maker with a person on the team. A brand on its own is insufficient.
        if not people and not directors:
            return None
        found = await search(client, key, "name", query)
        if found is None:
            raise automatic.UnresolvedError("Чеко не вернул полный список производителей.")
        hits = {
            inn: title
            for inn, title in found.items()
            if name_key(title or "") == expected or name_key(query) in name_key(title or "").split()
        }
    else:
        people = {}
        slide = 1
        hits = await search(client, key, "leader-name", next(iter(directors)))
        if not hits:
            return None
    if len(hits) > 10:
        raise automatic.UnresolvedError("Слишком много совпадений в реестре. Уточните заявителя.")
    selected, related = [], []
    for inn, title in hits.items():
        payload = await russian.registry(client, key, inn)
        d = payload["data"]
        info = record(d, inn)
        if not info or not title or name_key(info["company"] or "") != name_key(title):
            continue
        managers, founders = names(d)
        team = {p: n for p, n in people.items() if name_key(p) in managers | founders}
        chief = any(name_key(p) in managers for p in directors)
        if not team and not chief:
            continue
        if hints:
            if name_key(title) != expected:
                related.append(info)
                continue
            basis = "Название производителя совпало с реестром. В команде указан " + (
                "руководитель."
                if chief or any(name_key(p) in managers for p in team)
                else "учредитель."
            )
        else:
            brand = re.sub(r"^(?:ооо|ао|зао|оао|пао) ", "", name_key(title))
            words = [
                x for x in name_key(cover).split() if len(x) >= 3 and x not in ("ооо", "пао", "зао")
            ]
            if (
                not chief
                or len(brand) < 4
                or brand in team_search.GENERIC
                or " " + brand + " " not in " " + " ".join(words) + " "
            ):
                continue
            basis = "Название на обложке и ФИО директора совпали с данными Чеко."
        if info["active"]:
            identity = russian.identify(inn, payload)
        else:
            # Keep the actual registry status. Do not mark the company as active.
            identity = dict(
                inn=inn, legal_name=title, company=title, domain="", registry=info["url"]
            )
        identity["registry_record"] = info
        selected.append(
            automatic.Binding(
                identity, info["ogrn"], sorted({slide, *team.values()}), basis, info["url"]
            )
        )
    if len(selected) != 1:
        if hints or selected:
            raise automatic.UnresolvedError("Связь команды с одним юрлицом не подтверждена.")
        return None
    result = selected[0]
    if not hints:
        result.identity["cover_director_verified"] = True
    result.identity["related_entities"] = related
    return result
