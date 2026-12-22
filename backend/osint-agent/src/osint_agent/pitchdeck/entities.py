"""Names, mentions and registration numbers with sources in the slide text."""

from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache
from typing import Any

from osint_agent.connectors.egrul import validate_inn
from osint_agent.pitchdeck.intro import LEGAL, name_key
from osint_agent.pitchdeck.models import DeckEntity, FlagKind, RedFlag, Severity, Slide

_INN = re.compile(r"\b(?:ИНН(?:\s*/\s*КПП)?|INN|Tax ID)\s*[:№-]?\s*(\d{10}|\d{12})(?!\d)", re.I)
_OGRN = re.compile(r"(?<!\d)([0-9]{13})(?!\d)")
_LEGAL = re.compile(r'\b(ООО|АО|ПАО|ЗАО|ОАО|АНО|НКО|Фонд)\s*[«"“„]([^«»"“”„]{1,120})[»"”“]', re.I)
_FOLLOWING_OGRN = re.compile(r"\s*[(,]?\s*ОГРН\s*[:№]?\s*([0-9]{13})(?!\d)", re.I)
_LABELLED_OGRN = re.compile(r"\bОГРН\s*[:№]?\s*([0-9]{10,15})(?!\d)", re.I)
_WORD = r"[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?"
_PAIR = re.compile(rf"({_WORD})\s+({_WORD})(?:\s+({_WORD}))?")
_INITIALS = re.compile(rf"\b({_WORD})[ \t]+([А-ЯЁ])\.\s?([А-ЯЁ])\.?(?!\w)")
_ROLE = re.compile(
    r"^(?:компани[яиюей]+|инвестор\w*|фонд\w*|обществ[оаеу]\w*|заказчик\w*|"
    r"участник\w*|проект\w*|основател\w*|предприятие|директор\w*|зам|сделк\w*|"
    r"промышленные|здания|оборудование|структурирование|предпосылки|совет директоров|"
    r"отрасли применения|системного оператора|(?:финансовая|юридическая) экспертиза|"
    r"due diligence|rev|ртк|лвм|тэс|тэц|опк|ооо|пао|ано)\b",
    re.I,
)
_ABBR = re.compile(r"(.+)\s+\(([А-ЯЁA-Z]{3,12})\)$")
_BILINGUAL = re.compile(r"\b([А-ЯЁа-яё]{5,})[ \t(]+([a-zA-Z]{5,})\b")


@lru_cache(maxsize=1)
def _load_tagger() -> tuple[Any, Any, type]:
    from natasha import Doc, NewsEmbedding, NewsNERTagger, Segmenter

    return Segmenter(), NewsNERTagger(NewsEmbedding()), Doc


@lru_cache(maxsize=1)
def _vocab():
    from pymorphy3 import MorphAnalyzer

    return MorphAnalyzer()


@lru_cache(maxsize=4096)
def _has_tag(word: str, tag: str) -> bool:
    return any(tag in p.tag and "nomn" in p.tag for p in _vocab().parse(word))


def valid_ogrn(value: str) -> bool:
    return (
        bool(re.fullmatch(r"[15][0-9]{12}", value)) and int(value[-1]) == int(value[:-1]) % 11 % 10
    )


def _key(text: str) -> str:
    return re.sub(r'[\s«»"“”]+', " ", text).strip().casefold().replace("ё", "е")


def _legal_name(match: re.Match) -> str:
    form, name = match.groups()
    form = "Фонд" if form.lower() == "фонд" else form.upper()
    return f"{form} «{' '.join(name.split())}»"


def registration_flags(slides: list[Slide]) -> list[RedFlag]:
    """Only direct name–number pairs count. Different companies on one page are normal."""
    pairs = defaultdict(lambda: defaultdict(set))
    invalid = defaultdict(set)
    names = {}
    for slide in slides:
        for value in _LABELLED_OGRN.findall(slide.text):
            if not valid_ogrn(value):
                invalid[value].add(slide.number)
        for company in _LEGAL.finditer(slide.text):
            number = _FOLLOWING_OGRN.match(slide.text, company.end())
            if number and valid_ogrn(number[1]):
                key = _key(_legal_name(company))
                names.setdefault(key, _legal_name(company))
                pairs[key][number[1]].add(slide.number)
    flags = []
    for key, numbers in pairs.items():
        if len(numbers) > 1:
            flags.append(
                RedFlag(
                    rule="ogrn_conflict",
                    kind=FlagKind.claim,
                    severity=Severity.high,
                    title="У одного названия разные ОГРН",
                    detail=f"Рядом с {names[key]} указаны {', '.join(numbers)}. "
                    "Контрольные цифры верны. Сверьте принадлежность номеров по реквизитам.",
                    slides=sorted(set().union(*numbers.values())),
                )
            )
    for value, pages in invalid.items():
        flags.append(
            RedFlag(
                rule="ogrn_invalid",
                kind=FlagKind.claim,
                severity=Severity.high,
                title="ОГРН не прошёл проверку",
                detail=f"Номер {value}. Ошибка в формате или контрольной цифре.",
                slides=sorted(pages),
            )
        )
    return flags


def _person(text: str, *, tagged: bool) -> str | None:
    if "\n" in text or any(_ROLE.match(w) for w in text.split()):
        return None
    if tagged and re.fullmatch(r"[A-Z][a-z]+(?: [A-Z][a-z]+){1,2}", text):
        return text
    parts = _PAIR.fullmatch(text)
    if not parts:
        return None
    first, second, third = parts.groups()
    for name, surname in ((first, second), (second, first)):
        if not _has_tag(name, "Name"):
            continue
        if (
            tagged
            or _has_tag(surname, "Surn")
            or re.search(r"(?:ов|ев|ин|ын|ский|ская|ова|ева|ина|енко)$", surname)
        ):
            if not third or tagged or _has_tag(third, "Patr"):
                return text
    return None


_NON_COMPANY = re.compile(
    r"^(?:рф(?:-\d+)?|европа|сша|ес|ближний восток|латинская америка|азия|россия|"
    r"москва|санкт[- ]петербург|russia|russian federation|moscow|saint[- ]petersburg|"
    r"выводы?|деньги|деньги и инвестиции|манометр[ы]?|ниокр|кол-во|итог[и]?|прибыль|"
    r"middle east|europe|asia|usa|human resources|ltv|gmv|cac|crm|сто|пакет|"
    r"b2[bc]|[а-яa-z] .+|[A-Z]{1,3} [A-Z]{1,3})$",
    re.I,
)


def _organization(text: str) -> bool:
    if _NON_COMPANY.fullmatch(text) or "/" in text:
        return False
    if " " not in text and any("Geox" in p.tag for p in _vocab().parse(text)):
        return False
    if len(text) < 3 or _ROLE.match(text) or not text[0].isupper():
        return False
    if "\n" in text or re.search(r'[«»"]', text):
        return False
    return bool(_ABBR.fullmatch(text) or all(w[0].isupper() for w in text.split()))


def _aliases(slides: list[Slide], candidates: list[tuple[str, str, int]]) -> dict[str, str]:
    # Only merge a short name if it has exactly one expansion in this document.
    names = defaultdict(set)
    for kind, text, _ in candidates:
        if kind != "organization":
            continue
        if match := _LEGAL.fullmatch(text):
            names[_key(match[2])].add(_key(text))
        elif match := _ABBR.fullmatch(text):
            names[_key(match[2])].add(_key(text))
    # A transliteration alone is not evidence. Require both spellings side by side.
    latin = str.maketrans("абвгдезиклмнопрстуфх", "abvgdeziklmnoprstufh")
    for slide in slides:
        for ru, en in _BILINGUAL.findall(slide.text):
            if _key(ru).translate(latin) == en.lower().replace("ch", "h"):
                names[_key(en)].update(names.get(_key(ru), ()))
    return {short: next(iter(long)) for short, long in names.items() if len(long) == 1}


def extract_entities(slides: list[Slide]) -> list[DeckEntity]:
    candidates = []
    initials = []
    segmenter, tagger, doc_class = _load_tagger()
    for slide in slides:
        text, page = slide.text, slide.number
        if not text.strip():
            continue
        for match in _INN.findall(text):
            if validate_inn(match):
                candidates.append(("inn", match, page))
        for match in _OGRN.findall(text):
            if valid_ogrn(match):
                candidates.append(("ogrn", match, page))

        legal = list(_LEGAL.finditer(text))
        for name in LEGAL.finditer(text):
            if name["prefix"]:
                form, *middle = (
                    name_key(name[0][: name.start("brand") - name.start()]).upper().split()
                )
                label = f"{form} «{' '.join(middle)} „{name['brand']}“»"
                candidates.append(("organization", label, page))
                legal.append(name)
        for match in legal:
            if match.re is LEGAL:
                continue
            candidates.append(("organization", _legal_name(match), page))
        initials.extend((m.groups(), page) for m in _INITIALS.finditer(text))
        # On team slides a title in the next row often becomes part of a name.
        people = set()
        for line in text.splitlines():
            if name := _person(line.strip(), tagged=False):
                people.add(name)
        doc = doc_class(text)
        doc.segment(segmenter)
        doc.tag_ner(tagger)
        for span in doc.spans:
            if any(m.start() < span.stop and span.start < m.end() for m in legal):
                continue
            label = span.text.strip(" ,.;:")
            if span.type == "PER":
                if name := _person(label, tagged=True):
                    people.add(name)
            elif span.type == "ORG":
                rows = label.splitlines()
                # A column of customers can be returned as a single organization.
                if len(rows) >= 3 and all(_organization(row.strip()) for row in rows):
                    candidates.extend(("organization", row.strip(), page) for row in rows)
                elif _organization(label):
                    candidates.append(("organization", label, page))
        candidates.extend(("person", name, page) for name in sorted(people))

    people = {text for kind, text, _ in candidates if kind == "person"}
    for (surname, first, middle), page in initials:
        matches = [
            p
            for p in people
            if p.startswith(f"{surname} {first}")
            and (len(p.split()) == 2 or p.split()[2].startswith(middle))
        ]
        name = matches[0] if len(matches) == 1 else f"{surname} {first}.{middle}."
        candidates.append(("person", name, page))

    aliases = _aliases(slides, candidates)
    canonical = {_key(text): text for _, text, _ in reversed(candidates)}
    found = {}
    for kind, text, page in candidates:
        key = _key(text)
        if kind == "organization" and key in aliases:
            key = aliases[key]
            text = canonical[key]
        item = found.setdefault((kind, key), DeckEntity(kind=kind, text=text))
        if page not in item.slides:
            item.slides.append(page)
        item.mentions += 1
    # Recover exact short mentions missed by the statistical recognizer.
    for short, long in aliases.items():
        if len(short) < 4 or " " in short:
            continue
        item = found["organization", long]
        pattern = re.compile(rf"(?<![\w-]){re.escape(short)}(?![\w-])", re.I)
        for slide in slides:
            if slide.number not in item.slides and pattern.search(slide.text):
                item.slides.append(slide.number)
                item.mentions += 1
    for item in found.values():
        item.slides.sort()
    return sorted(found.values(), key=lambda e: (-len(e.slides), -e.mentions, e.kind, e.text))
