"""Классификация текста: поиск защищаемых полей (08_PRIVACY P2.3–P2.4).

Регулярные выражения для структурированных реквизитов + словарь имён
фонда. Словарная запись несёт ключ сущности: однофамильцы имеют разные
ключи и не склеиваются (P-01). Склонения и инициалы сводятся к записи
только после подтверждения соседним именем/инициалом; при неоднозначности
объединения нет — упоминание получает отдельную метку (P2.5).

Интерфейс допускает подключение Natasha/GLiNER позже. Единственная
модель не может подтвердить отсутствие утечки, поэтому неоднозначность
блокирует внешний маршрут.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from osint_agent.privacy.models import FieldClass, SensitiveSpan


@dataclass(frozen=True)
class NameRecord:
    """Человек из словаря фонда. Ключ — не значение и не хеш значения."""

    entity_key: str
    canonical: str  # "Иванов Аркадий Петрович"
    surname: str  # "Иванов"
    first_name: str = ""  # "Аркадий"
    middle_name: str = ""  # "Петрович"
    extra_variants: tuple[str, ...] = ()  # подтверждённые псевдонимы

    @property
    def first_initial(self) -> str:
        return self.first_name[:1] if self.first_name else ""

    @property
    def middle_initial(self) -> str:
        return self.middle_name[:1] if self.middle_name else ""


# --- структурированные реквизиты -------------------------------------------------

_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RE_PHONE = re.compile(
    r"(?:\+7|8)[\s\-(]*\d{3}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}"
    r"|\b\d{3}[\s-]\d{3}[\s-]\d{4}\b"
)
# ИНН: 10 цифр — юрлицо, 12 — физлицо/ИП (P1: ИНН физлица запрещён наружу).
_RE_INN = re.compile(r"(?<![\dА-Яа-яA-Za-z])(\d{10}|\d{12})(?![\dА-Яа-яA-Za-z])")
_RE_SNILS = re.compile(r"\b\d{3}[\s-]\d{3}[\s-]\d{3}[\s-]\d{2}\b")
_RE_PASSPORT = re.compile(r"\b\d{2}\s?\d{2}\s?№\s?\d{6}\b|\b\d{4}\s№\s?\d{6}\b")
_RE_CARD = re.compile(r"\b(?:\d{4}[\s-]){3}\d{4}\b|\b\d{16}\b")
_RE_ACCOUNT = re.compile(
    r"(?:сч[её]т\w*|account)[^0-9]{0,30}\d{20}\b|\b408\d{17}\b", re.IGNORECASE
)
_RE_CREDENTIALS = re.compile(
    r"(?i:(?:пароль|password|passwd|pwd)\s*[:=]\s*\S+)"
    r"|(?i:(?:токен|token|api[_-]?key|apikey|секретный ключ|secret)\s*[:=]\s*\S+)"
    r"|(?i:bearer\s+[A-Za-z0-9._\-]{12,})"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?i:(?:postgres(?:ql)?|mysql|redis|amqp)://[^\s:@]+:[^\s@]+@)"
)
_RE_ROUND_DATE = re.compile(
    r"\b\d{1,2}[./]\d{1,2}[./]\d{4}\b|\b\d{4}-\d{2}-\d{2}\b"
    r"|раунд[^.]{0,30}?\b(?:20\d{2}|\d{1,2}\s(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*\s20\d{2})"
    r"|(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*\s+\d{4}\b"
)
_RE_HEALTH = re.compile(
    r"(?i:диагноз|болезн\w*|инвалид\w*|беременн\w*|\bВИЧ\b|онколог\w*|психиатри\w*|реабилитац\w*|медицинская карта)"
)
_RE_BIOMETRY = re.compile(
    r"(?i:скан отпечатк\w*|отпечаток пальц\w*|фотографи\w лица|радужк\w глаз|голосовой шаблон)"
)
_RE_SIGNATURE = re.compile(r"(?i:подпис\w* руководител\w*|электронная подпис\w*|факсимиле)")
_RE_DEAL_TERMS = re.compile(
    r"(?i:транш\w*|доля в уставном капитал\w*|оценка раунда|пул опционов|ликвидационная преференц\w*"
    r"|протокол собрани\w*|голосов? (?:за|против|воздержал\w*)|условия сделки|платеж\w* по сделке)"
)
# Идентификатор закрытой сделки — внутренняя ссылка, наружу не передаётся.
_RE_DEAL_ID = re.compile(r"\bD-\d{4}-\d{2}\b")


def _find_structured(text: str) -> list[SensitiveSpan]:
    out: list[SensitiveSpan] = []
    for m in _RE_EMAIL.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.EMAIL, f"email:{m.group(0).lower()}"))
    for m in _RE_PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.PHONE, f"phone:{digits[-10:]}"))
    for m in _RE_CARD.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.BANK_CARD, "card:masked"))
    for m in _RE_ACCOUNT.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.BANK_ACCOUNT, "account:masked"))
    for m in _RE_SNILS.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.SNILS, "snils:masked"))
    for m in _RE_PASSPORT.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.PASSPORT, "passport:masked"))
    for m in _RE_DEAL_ID.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.DOC_REF, f"deal_id:{m.group(0)}"))
    covered = [(s.start, s.end) for s in out]

    def _covered(a: int, b: int) -> bool:
        return any(a < e and s < b for s, e in covered)

    for m in _RE_INN.finditer(text):
        if _covered(m.start(), m.end()):
            continue
        cls = FieldClass.PERSON_INN if len(m.group(1)) == 12 else FieldClass.COMPANY_INN
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), cls, f"inn:{m.group(1)}"))
    for m in _RE_CREDENTIALS.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.CREDENTIALS, "credentials:masked"))
    for m in _RE_HEALTH.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.SPECIAL_CATEGORY, "special:health", 0.8))
    for m in _RE_BIOMETRY.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.BIOMETRY, "biometry:marker", 0.8))
    for m in _RE_SIGNATURE.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.SIGNATURE, "signature:marker", 0.8))
    for m in _RE_DEAL_TERMS.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.DEAL_TERMS, "deal_terms:marker", 0.7))
    for m in _RE_ROUND_DATE.finditer(text):
        out.append(SensitiveSpan(m.start(), m.end(), m.group(0), FieldClass.ROUND_DATE, f"round_date:{m.group(0)}", 0.7))
    return out


# --- имена, компании, документы ---------------------------------------------------

def _surname_stem(surname: str) -> str:
    """Основа фамилии: «Иванова» → «иванов», «Ильина» → «ильин».

    Склонения одной фамилии дают одну основу; слияние людей определяет
    словарный ключ, а не основа.
    """
    s = surname.strip().lower()
    for suffix in ("ович", "евич", "овна", "евна", "ин", "ина", "ын", "ына", "ский", "ская", "ов", "ев", "ёва", "ова"):
        if s.endswith(suffix) and len(s) - len(suffix) >= 3:
            return s[: -len(suffix)]
    return s


def _match_stem(text_lower: str, stem: str) -> Iterable[tuple[int, int]]:
    """Вхождения основы фамилии на границах слов, включая падежные окончания."""
    if not stem:
        return
    start = 0
    while True:
        i = text_lower.find(stem, start)
        if i < 0:
            return
        before_ok = i == 0 or not text_lower[i - 1].isalpha()
        j = i + len(stem)
        while j < len(text_lower) and text_lower[j].islower():
            j += 1  # падежное окончание из строчных букв
        after_ok = j >= len(text_lower) or not text_lower[j].isupper()
        if before_ok and after_ok and (j - i) <= len(stem) + 3:
            yield i, j
        start = j


_INITIAL_RE = re.compile(r"(?:[А-Я]\.\s?){1,2}")


@dataclass
class ClassificationResult:
    spans: list[SensitiveSpan]
    ambiguous_mentions: int

    @property
    def field_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for s in self.spans:
            counts[s.field_class.value] = counts.get(s.field_class.value, 0) + 1
        return counts

    def classes(self) -> frozenset[FieldClass]:
        return frozenset(s.field_class for s in self.spans)


class Classifier:
    """Совмещает правила реквизитов со словарями фонда (имена, компании,
    закрытые термины, география, должности, номера документов)."""

    def __init__(
        self,
        name_records: Sequence[NameRecord] = (),
        closed_terms: Sequence[str] = (),
        geo_terms: Sequence[str] = (),
        position_titles: Sequence[str] = (),
        company_terms: Sequence[str] = (),
        doc_refs: Sequence[str] = (),
    ) -> None:
        self._records = list(name_records)
        self._closed = [t.lower() for t in closed_terms]
        self._geo = sorted((t.lower() for t in geo_terms), key=len, reverse=True)
        self._titles = sorted((t.lower() for t in position_titles), key=len, reverse=True)
        self._companies = sorted((t.lower() for t in company_terms), key=len, reverse=True)
        self._docs = sorted((t for t in doc_refs), key=len, reverse=True)

    # Служебное: вхождения термина с границами слов и падежным хвостом.
    @staticmethod
    def _term_occurrences(lower: str, term: str) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        i = lower.find(term)
        while i >= 0:
            before_ok = i == 0 or not lower[i - 1].isalpha()
            j = i + len(term)
            while j < len(lower) and lower[j].islower() and lower[j] not in "ьъ":
                j += 1
            after_ok = j >= len(lower) or not lower[j].isalpha()
            if before_ok and after_ok:
                out.append((i, j))
            i = lower.find(term, i + 1)
        return out

    def classify(self, text: str) -> ClassificationResult:
        spans = _find_structured(text)
        lower = text.lower()

        def _add(a: int, b: int, cls: FieldClass, key: str, conf: float = 1.0) -> None:
            spans.append(SensitiveSpan(a, b, text[a:b], cls, key, conf))

        for term in self._closed:
            for a, b in self._term_occurrences(lower, term):
                _add(a, b, FieldClass.TRADE_SECRET, f"closed:{term}")
        for term in self._geo:
            for a, b in self._term_occurrences(lower, term):
                _add(a, b, FieldClass.GEO, f"geo:{term}")
        for term in self._titles:
            for a, b in self._term_occurrences(lower, term):
                _add(a, b, FieldClass.POSITION, "position:marker", 0.7)
        for term in self._companies:
            for a, b in self._term_occurrences(lower, term):
                _add(a, b, FieldClass.COMPANY_NAME, f"company:{term}")
        for term in self._docs:
            for a, b in self._term_occurrences(lower, term.lower()):
                _add(a, b, FieldClass.DOC_REF, f"doc:{term}")

        ambiguous = self._match_names(text, lower, spans)
        spans.sort(key=lambda s: (s.start, -(s.end - s.start)))
        return ClassificationResult(spans=spans, ambiguous_mentions=ambiguous)

    # Внутреннее: сопоставление упоминаний фамилий записям словаря.
    @staticmethod
    def _initial_in(text: str, initial: str) -> bool:
        if not initial:
            return False
        return re.search(rf"(?:^|[\s(]){re.escape(initial.lower())}\.", text.lower()) is not None

    # Внутреннее: расширить отрезок фамилии до полной фразы имени.
    @staticmethod
    def _expand_phrase(lower: str, a: int, b: int, rec: NameRecord) -> tuple[int, int]:
        """Захватывает соседние имя/отчество/инициалы того же человека:
        «Иванову Аркадию Петровичу», «Иванов А. П.», «А. П. Иванов»."""
        prefixes = [p for p in (rec.first_name[:3].lower(), rec.middle_name[:3].lower()) if p]

        def _initial(tok: str) -> bool:
            return bool(re.fullmatch(r"(?:[а-яa-z]\.)+", tok))

        def _name_word(tok: str) -> bool:
            return len(tok) >= 3 and any(tok.startswith(p) for p in prefixes)

        start, end = a, b
        for _ in range(3):
            if end < len(lower) and lower[end] == " ":
                k = end + 1
                while k < len(lower) and (lower[k].isalpha() or lower[k] == "."):
                    k += 1
                tok = lower[end + 1 : k]
                if tok and _initial(tok):
                    end = k
                    continue
                # Слово имени: точка предложения в отрезок не входит.
                while k > end + 1 and lower[k - 1] == ".":
                    k -= 1
                tok = lower[end + 1 : k]
                if tok and _name_word(tok):
                    end = k
                    continue
            break
        for _ in range(3):
            if start >= 2 and lower[start - 1] == " ":
                k = start - 2
                while k >= 0 and (lower[k].isalpha() or lower[k] == "."):
                    k -= 1
                tok = lower[k + 1 : start - 1]
                if tok and _initial(tok):
                    start = k + 1
                    continue
            break
        return start, end

    # Внутреннее: слова фразы имени после фамилии («Аркадий Петрович», «А. П.»).
    @staticmethod
    def _phrase_words_after(lower: str, b: int) -> list[str]:
        after: list[str] = []
        j = b
        for _ in range(2):
            if j < len(lower) and lower[j] == " ":
                k = j + 1
                while k < len(lower) and (lower[k].isalpha() or lower[k] == "."):
                    k += 1
                tok = lower[j + 1 : k]
                if not tok.strip("."):
                    break
                after.append(tok)
                j = k
            else:
                break
        return after

    @staticmethod
    def _candidate_score(rec: NameRecord, after: list[str]) -> int:
        """Совпадение фразы с записью: имя+отчество или инициалы."""
        score = 0
        if not after:
            return 0
        t1 = after[0].lower()
        if "." in t1:
            inits = [p for p in t1.split(".") if p]
            if inits and rec.first_initial and inits[0] == rec.first_initial.lower():
                score += 1
            if len(inits) > 1 and rec.middle_initial and inits[1] == rec.middle_initial.lower():
                score += 1
        else:
            if rec.first_name and t1.startswith(rec.first_name[:3].lower()):
                score += 1
            if len(after) > 1 and rec.middle_name:
                t2 = after[1].lower()
                if t2.startswith(rec.middle_name[:3].lower()):
                    score += 1
        return score

    def _match_names(self, text: str, lower: str, spans: list[SensitiveSpan]) -> int:
        occupied = [(s.start, s.end) for s in spans]

        def _free(a: int, b: int) -> bool:
            return not any(a < e and s < b for s, e in occupied)

        candidates_by_stem: dict[str, list[NameRecord]] = {}
        for rec in self._records:
            candidates_by_stem.setdefault(_surname_stem(rec.surname), []).append(rec)

        ambiguous = 0
        for stem, candidates in candidates_by_stem.items():
            for a, b in _match_stem(lower, stem):
                if not _free(a, b):
                    continue
                tail = lower[b : b + 24]
                head = lower[max(0, a - 24) : a]
                chosen: NameRecord | None = None
                if len(candidates) == 1:
                    chosen = candidates[0]
                else:
                    # Однофамильцы: слово после фамилии должно указывать на
                    # одну запись (полное имя или инициал). «Аркадий» не
                    # доказывает «Аркадьевич» — считаем фразу целиком.
                    after = self._phrase_words_after(lower, b)
                    scores = {r.entity_key: self._candidate_score(r, after) for r in candidates}
                    best = max(scores.values())
                    leaders = [r for r, s in scores.items() if s == best and s > 0]
                    if len(leaders) == 1:
                        chosen = next(r for r in candidates if r.entity_key == leaders[0])
                    else:
                        init_matches = [
                            r
                            for r in candidates
                            if self._initial_in(head, r.first_initial)
                        ]
                        if len(init_matches) == 1:
                            chosen = init_matches[0]
                if chosen is None:
                    # Неоднозначно: не объединять, у каждого упоминания своя метка.
                    ambiguous += 1
                    key = f"ambiguous:{stem}:{a}"
                    spans.append(SensitiveSpan(a, b, text[a:b], FieldClass.PERSON_NAME, key, 0.5, ambiguous=True))
                    occupied.append((a, b))
                else:
                    a2, b2 = self._expand_phrase(lower, a, b, chosen)
                    spans.append(SensitiveSpan(a2, b2, text[a2:b2], FieldClass.PERSON_NAME, chosen.entity_key))
                    occupied.append((a2, b2))
        return ambiguous
