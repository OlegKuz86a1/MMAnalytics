"""Separate a documented investment beneficiary from the maker or project team."""

import re

import httpx

from ..research import russian
from . import registry_match
from .automatic import OGRN, Binding, UnresolvedError
from .entities import _INN
from .intro import LEGAL, name_key, normalized

ROLE = re.compile(
    r"\b(?:получатель (?:инвестиций|финансирования|инвестиционных средств)|"
    r"компания,? привлекающая инвестиции|за[её]мщик по инвестиционному займу|"
    r"инвестиции в уставный капитал|инвестиции привлекает|инвестиции получит|"
    r"финансирование получает|средства раунда получит)\b[\s:—–=-]*$",
    re.I,
)
ACTION = re.compile(
    r"^\s*(?:[—–-]\s*)?(?:привлекает инвестиции|получит инвестиции|"
    r"получатель инвестиций|получит средства раунда)\b",
    re.I,
)
ROLE_ONLY = re.compile(
    r"(?:получатель инвестиций|получатель финансирования|инвестиции привлекает)"
    r"\s*[:—–=-]?\s*ИНН\s*[:№-]?\s*(\d{10})(?!\d)",
    re.I,
)
PARTNER = re.compile(
    r"ожидания от партн[её]рства|преимущества сотрудничества|"
    r"технологическ\w+ партн[её]р|предложение о сотрудничестве",
    re.I,
)
DOUBT = re.compile(
    r"\b(?:не|возможн\w*|пример\w*|потенциальн\w*|если|предполож\w*|"
    r"прошл\w*|вариант\w*|ранее|отказ\w*|грант\w*)\b|\?",
    re.I,
)


def signals(docs):
    hits, partnership = [], []
    for doc in docs:
        for page in doc["pages"]:
            text = normalized(page.get("text") or "")
            ref = dict(file=doc["name"], part=page["number"], place=f"Стр. {page['number']}")
            if match := PARTNER.search(text):
                partnership.append(dict(ref, quote=match[0]))
            for line in re.split(r"(?<=[.!?;])\s+|[•➢]", text):
                if DOUBT.search(LEGAL.sub(" ", line)):
                    continue
                names = list(LEGAL.finditer(line))
                explicit = ROLE_ONLY.search(line)
                chosen = [
                    n
                    for n in names
                    if ROLE.search(line[: n.start()]) or ACTION.search(line[n.end() :])
                ]
                if not chosen and not explicit:
                    continue
                inns, ogrns = set(_INN.findall(line)), set(OGRN.findall(line))
                # Never borrow the identifiers of a neighbouring legal entity.
                uncertain = (
                    len(names) > 1 or len(inns) > 1 or len(ogrns) > 1 or (names and not chosen)
                )
                start = (chosen[0] if chosen else explicit).start()
                hits.append(
                    dict(
                        name=chosen[0][0] if chosen else "",
                        query=chosen[0]["brand"] if chosen else "",
                        inn=next(iter(inns), ""),
                        ogrn=next(iter(ogrns), ""),
                        uncertain=bool(uncertain),
                        ref=dict(ref, quote=line[max(0, start - 65) : start + 140]),
                    )
                )
    return hits, partnership


async def match(client, key, hits):
    if not hits or len(hits) > 12 or any(x["uncertain"] for x in hits):
        return None
    ids = {x["inn"] for x in hits if x["inn"]}
    names = {name_key(x["name"]) for x in hits if x["name"]}
    codes = {x["ogrn"] for x in hits if x["ogrn"]}
    if max(map(len, [ids, names, codes])) > 1:
        return None
    if not ids and names:
        query = next(x["query"] for x in hits if x["name"])
        found = await registry_match.search(client, key, "name", query)
        ids = {i for i, n in (found or {}).items() if name_key(n or "") in names}
    if len(ids) != 1 or not russian.legal(inn := next(iter(ids))):
        return None
    payload = await russian.registry(client, key, inn)
    data = payload["data"]
    info = registry_match.record(data, inn)
    if (
        not info
        or not info["company"]
        or (codes and info["ogrn"] not in codes)
        or (names and name_key(info["company"]) not in names)
    ):
        return None
    return info, payload


async def resolve(client, key, report):
    hits, _ = signals([dict(name="", pages=report["slides"])])
    if not hits:
        return None
    pair = await match(client, key, hits)
    if not pair:
        raise UnresolvedError(
            "Реквизиты получателя инвестиций требуют сверки с документами сделки."
        )
    info, payload = pair
    if not info["active"]:
        raise UnresolvedError("Проверьте статус получателя инвестиций в Чеко.")
    identity = russian.identify(info["inn"], payload)
    identity["registry_record"] = info
    return Binding(
        identity,
        info["ogrn"],
        sorted({x["ref"]["part"] for x in hits}),
        "В презентации прямо назван получатель инвестиций. Реквизиты сверены с Чеко.",
        info["url"],
    )


async def assess(docs, verification, key, cover=""):
    hits, partner = signals(docs)
    if not hits:
        note = (
            "Команда предлагает партнёрство. Получатель инвестиций в документах не указан."
            if partner
            else "В документах нет однозначного указания, какое юрлицо получит инвестиции."
        )
        from .discovery import limited

        lead = await limited(candidate, docs, verification, key, cover, seconds=22)
        return dict(state="unknown", text=note, sources=partner[:1], candidate=lead)
    refs = [h["ref"] for h in hits[:4]]
    if key:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            pair = await match(client, key, hits)
        if pair:
            info = pair[0]
            primary = ((verification or {}).get("profile") or {}).get("inn")
            note = f"В документах получателем указано {info['company']}, ИНН {info['inn']}."
            if primary and primary != info["inn"]:
                note += " В Чеко проверено другое юрлицо. Их показатели нельзя объединять."
            if not info["active"]:
                note += " Проверьте статус компании в Чеко."
            return dict(
                state="named" if info["active"] and primary == info["inn"] else "review",
                text=note,
                inn=info["inn"],
                sources=[*refs, dict(url=info["url"], place="Чеко")],
            )
    return dict(
        state="review",
        text="Однозначно сверить получателя инвестиций с Чеко не удалось.",
        sources=refs,
    )


async def candidate(docs, verification, key, cover):
    """Suggest a party to ask, never infer an investment recipient from ownership."""
    check = verification or {}
    company = check.get("company")
    if not company or not key or not docs:
        return None
    primary = (check.get("profile") or {}).get("inn")
    pages = docs[0]["pages"]
    if not pages:
        return None
    team = registry_match.team_search.signals(dict(slides=pages), company)[1]
    people = {name_key(n): p for n, p in team.items()}
    for n in registry_match.leaders(pages[0]["text"] + "\n" + cover):
        people[name_key(n)] = pages[0]["number"]
    if not people:
        return None
    participants = [dict(inn=primary, company=company), *(check.get("related_entities") or [])]
    if len(participants) > 6:
        return None
    selected = {}
    async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
        for entry in participants:
            inn = entry.get("inn")
            if not russian.legal(inn):
                return None
            data = (await russian.registry(client, key, inn))["data"]
            info = registry_match.record(data, inn)
            if not info or name_key(info.get("company") or "") != name_key(
                entry.get("company") or ""
            ):
                return None
            if not info["active"]:
                continue
            managers, _ = registry_match.names(data)
            common = managers & people.keys()
            if not common:
                continue
            if inn != primary:
                # A director can manage unrelated firms. Require a shared brand as well.
                root = re.sub(r"^(ооо|ао|пао|оао|зао) ", "", name_key(company))
                if len(root) < 4 or (" " + root + " ") not in " " + name_key(info["company"]) + " ":
                    continue
            page = min(people[n] for n in common)
            selected[inn] = dict(
                company=info["company"],
                inn=inn,
                text="Компания действует. ФИО руководителя совпадает с ФИО участника команды.",
                sources=[
                    dict(file=docs[0]["name"], part=page, place=f"Стр. {page}"),
                    dict(url=info["url"], place="Чеко"),
                ],
            )
    return next(iter(selected.values())) if len(selected) == 1 else None
