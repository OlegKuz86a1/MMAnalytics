"""Read self-identification for registry identification, independently of the LLM."""

from __future__ import annotations

import re

_FORMS = {
    "общество с ограниченной ответственностью": "ооо",
    "публичное акционерное общество": "пао",
    "открытое акционерное общество": "оао",
    "закрытое акционерное общество": "зао",
    "акционерное общество": "ао",
}
_FORM = "|".join([*_FORMS, *_FORMS.values()])
_ALIASES = {**_FORMS, "научно-производственное предприятие": "нпп"}
LEGAL = re.compile(
    rf'\b(?P<form>{_FORM})\s*[«"“„]\s*'
    r'(?:(?P<prefix>[а-яёa-z][а-яёa-z -]{1,53})\s+[«"“„])?'
    r'(?P<brand>[а-яёa-z0-9][а-яёa-z0-9 .&-]{1,59})[®™]?[»"”“]',
    re.I,
)
_SELF = re.compile(
    r"специализир|производит|разрабатыва|предлагает|российск\w+ компан|"
    r"созда[её]т|занимается|оказывает|выпускает|собственное производство",
    re.I,
)
_OTHER = re.compile(
    r"(?:инвестор|партн[её]р|покупатель|клиент|заказчик|конкурент|фонд|"
    r"поставщик|дилер|консультант)\w*[ :–—-]*$",
    re.I,
)
_LABEL = re.compile(
    r"(?:заявитель|наименование компании|инициатор проекта|юрлицо)\W*(?:проекта\W*)?$", re.I
)


def normalized(text):
    return " ".join(text.replace("", " ").split())


def name_key(text):
    value = normalized(text).casefold().replace("ё", "е")
    for long, short in _ALIASES.items():
        value = re.sub(r"\b" + re.escape(long) + r"\b", short, value)
    return " ".join(re.findall(r"[а-яa-z0-9]+", value))


def introductions(report):
    """Select the applicant, not clients or partners named elsewhere in the deck."""
    names = {}
    for slide in report["slides"]:
        n = slide["number"]
        text = normalized(slide["text"])
        for match in LEGAL.finditer(text[:2200]):
            prefix = text[max(0, match.start() - 75) : match.start()]
            desc = text[match.end() : match.end() + 155]
            if _OTHER.search(prefix):
                continue
            if not (
                _LABEL.search(prefix)
                or (
                    n <= 4
                    and match.start() < 350
                    and (_SELF.search(desc) or (n == 1 and not prefix.strip()))
                )
            ):
                continue
            brand = match["brand"].strip()
            if len(brand) < 4 or re.search(r"\d{6}|@|https|www\.", brand, re.I):
                continue
            key = name_key(match[0])
            entry = names.setdefault(key, dict(query=brand, slides=set()))
            entry["slides"].add(n)
    return names
