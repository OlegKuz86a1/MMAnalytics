"""Local second pass over already masked evidence. Never a permission to send it."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import lru_cache

from pymorphy3 import MorphAnalyzer

# Only common language survives the projection. Unrecognised words (including
# brand names) get opaque, case-local aliases. No person/alias dictionary on disk.
# Keep the vocabulary compact and auditable by category.
_PUBLIC_WORDS = """
с в и а к у о от во под без раз рубл год на до на для по за или при из между нет тексты данные которого
ооо пао оао зао ао ип нпп нпо нтц ооо гк рф оквэд огрн инн кпп учр рук юр
руб млн млрд тыс долл шт кг км кв г м л га ч т сут ед гг мес атм мпа бар вт мвт
план факт прогноз договор патент лицензия пилот продажи дата доля директор
датчик штат помещение всего производство канал решение показатель компания
проект разработчик зарегистрирован клиент скважина руководитель площадка внедрение
цифровой сервис технология инженер оборудование автор право основатель участник
учредитель владелец покупатель заказчик оператор партнер инвестор поставщик
ндс ниокр по вуз кпд ии ндс грп мгрп опи опр скв рд рф тз цод
tam sam som usd eur cagr ebitda irr npv b2b b2c mrr arr capex opex roi rd
"""
PUBLIC = frozenset(_PUBLIC_WORDS.split())
PERSON = re.compile(
    r"(?i)(?:[а-яё]{2,}(?:ских|цких|чных|ович|евич|овна|евна|ична|енко|швили|янц))$"
)
WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+")
TOKEN = re.compile(r"\b[PX]\d+\b|[A-Za-zА-Яа-яЁё]+|\d+|[^\w\s]|\s+|.", re.DOTALL)
DOMAIN = re.compile(
    r"(?i)(?<![\w@])(?:https?://|www\.)?(?:[a-zа-яё0-9-]+\.)+"
    r"(?:ru|рф|com|net|org|io|su|pro|tech|ai|co|us|kz|by|de|info|dev|biz)\b(?:/[^\s]*)?"
)
# Do not match entire chart axes as phones. Preserve grouped financial quantities.
CONTACT = re.compile(
    r"(?i)\b[\w.+%-]+\s*(?:@|\[at\]|\(at\)|\sсобака\s)\s*[\w.\-]+"
    r"|(?:https?://)?(?:t\.me|wa\.me|vk\.com|linkedin\.com)/\S+|@\S+"
    r"|(?:https?://\S+|\b(?:telegram|телеграм|whatsapp|skype|скайп)\s*[:= ]\s*\S+)"
    r"|(?:тел(?:ефон)?|моб|phone|fax|факс|контактный телефон)\.?\s*[:.]?\s*\+?[\d ().-]{6,28}"
    r"|(?<!\d)(?:(?:\+7|8)[ (.-]*\d{3}|\(?9\d{2})[ ).-]*\d{3}[ .-]*\d{2}[ .-]*\d{2}(?!\d)"
    r"|\+\d(?:[ ()-]*\d){7,14}(?!\d)"
    r"|(?<!\d)\d{3}[- ]\d{2}[- ]\d{2}(?!\d)"
    r"|\b(?:снилс|паспорт|дата рождения|место жительства|р/с|сч[её]т №|инн физлица)\b.{0,64}"
    r"|\b(?:ул\.|улица\b|проспект\b|переулок\b|д\.\s*\d|офис\s*\d|квартира\b)(?:(?!\b(?:инн|огрн)\b|\|).){0,85}"
    r"|\b(?:api[_-]?key|токен|пароль|secret|password|bearer)\s*[:= ]\s*\S+"
    r"|\b(?:\d{4}[- ]){3}\d{4}\b|\b\d{3}[- ]\d{3}[- ]\d{3}[- ]\d{2}\b"
    r"|\b\d{2}\s?\d{2}\s*№?\s+\d{6}\b"
    r"|\[(?:скрыто|контакт|почта|тел\.|ссылка)\]"
)
CONTACT_GROUP = re.compile(r"(?:\s*\[скрыто\]\s*)+")
NOISE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")
INITIALS = re.compile(r"(?<!\w)(?:[А-ЯЁA-Z]\s*\.\s*){2}")
NAME_TOKEN = r"[А-ЯЁA-Z][а-яёA-Za-z-]{2,}"
NEAR_INITIALS = re.compile(
    rf"\b({NAME_TOKEN})\s+{INITIALS.pattern}|{INITIALS.pattern}({NAME_TOKEN})\b"
)
OWN_NAME = re.compile(
    r"\b(?:ООО|АО|ОАО|ПАО|ЗАО|НПП|НПО)\s*[«\x22]([^»\x22\n|]{2,85})[»\x22]"
)
_TAGS = {"Name", "Surn", "Patr", "Geox", "Orgn", "Trad", "Abbr", "Init"}


def normalize(s):
    return (
        NOISE.sub("", unicodedata.normalize("NFKC", s))
        .replace("ё", "е")
        .replace("Ё", "Е")
    )


@lru_cache(maxsize=1)
def morph():
    return MorphAnalyzer()


@lru_cache(maxsize=50000)
def common(word: str) -> bool:
    if word in PUBLIC:
        return True
    if not re.fullmatch("[а-я]{2,}", word) or PERSON.fullmatch(word):
        return False
    if not morph().word_is_known(word):
        return False
    return not any(p.tag.grammemes & _TAGS for p in morph().parse(word))


class Projection:
    """One instance per project. No identifiers shared between projects."""

    def __init__(self, rows: dict[str, str]):
        self.counts = Counter()
        self.tokens = {}
        self.cards = {}
        self.brands = set()
        for key, text in rows.items():
            name = normalize(text)
            self._surname_hints(name)
            if key.startswith("R"):
                fields = name.split(" | ")
                if len(fields) < 3 or not re.fullmatch(r"[0-9]{10}", fields[1]):
                    raise ValueError("Карточка организации не прошла проверку")
                if fields[1] in self.cards:
                    raise ValueError("Повтор карточки")
                self.cards[fields[1]] = key
                self.brands.update(WORD.findall(fields[0].lower()))
            for company in OWN_NAME.findall(name):
                self.brands.update(WORD.findall(company.lower()))
        self.brands -= {"ооо", "ао", "оао", "пао", "нпо", "нпп", "зао", "и", "гк"}

    def alias(self, group, value):
        key = group, value.casefold()
        if key not in self.tokens:
            self.counts[group] += 1
            self.tokens[key] = group + str(self.counts[group])
        return self.tokens[key]

    def _surname_hints(self, text):
        # A family name such as a common noun may be missed by morphology.
        for pair in NEAR_INITIALS.finditer(text):
            self.brands.update(t.lower() for t in pair.groups() if t)

    def render(self, line):
        self._surname_hints(normalize(line))
        text = INITIALS.sub(" [скрыто] ", normalize(line))
        text = text.replace(" ://", " ").replace(":// ", " ")
        text = re.sub(
            r"(?<!\d)(?:\+\d{1,3}[- .(]*)?\d{3}[-.) ]+\d{3}[- .]\d{4}(?!\d)",
            " [скрыто] ",
            text,
        )
        text = re.sub(r"(?<!\d)\d-\d{2}-\d{4}(?!\d)", " [скрыто] ", text)
        text = re.sub(
            r"(?i)(?:дата рождения|родил(?:ся|ась)|год рождения|паспорт|резюме сотрудника).{0,88}",
            " [скрыто] ",
            text,
        )
        text = CONTACT.sub(lambda m: m[0] if m[0] in self.cards else " [скрыто] ", text)
        # Match domains before words without passing URL paths, addresses or query strings.
        parts = []
        end = 0
        for match in DOMAIN.finditer(text):
            parts.append(self.words(text[end : match.start()]))
            parts.append(
                " "
                + self.alias("D", match.group().split("/")[0].removeprefix("www."))
                + " "
            )
            end = match.end()
        parts.append(self.words(text[end:]))
        line = CONTACT_GROUP.sub(" [скрыто] ", "".join(parts).replace("://", " "))
        return " ".join(line.split()) or "[нет текста]"

    def words(self, line):
        out = []
        for m in TOKEN.finditer(line):
            word = m[0]
            key = word.lower()
            if word == "скрыто":
                out.append(word)
            elif re.fullmatch(r"[PX]\d+", word):
                out.append(" " + self.alias("P" if word[0] == "P" else "X", word) + " ")
            elif WORD.fullmatch(word):
                if key in self.brands or not common(key):
                    out.append(" " + self.alias("T", key) + " ")
                else:
                    out.append(key)
            elif word.isdecimal():
                if word in self.cards:
                    out.append(" " + self.cards[word] + " ")
                elif len(word) >= 7:
                    out.append(" [скрыто] ")
                else:
                    out.append(word)
            elif word in ".,:;!?/()[]«»—–-+%№₽$€=<>|×*°²³" or word.isspace():
                out.append(word)
            else:
                out.append(" ")
        return "".join(out)


def inspect(rows):
    """Independent constraints on exported tokens. Only reason codes, never payloads."""
    issues = []
    for key, text in rows.items():
        bare = re.sub(r"\b[RTDPX][1-9]\d{0,4}\b", " ", text)
        if re.search(
            r"@|(?:\d[().-]*){10}|\d{7}|://|[a-z]+\.[a-z]{2,}", bare, re.IGNORECASE
        ):
            issues.append((key, "контакт или идентификатор"))
        if any(
            not common(w) and w not in {"скрыто", "нет", "текста"}
            for w in WORD.findall(bare)
        ):
            issues.append((key, "слово вне допустимого словаря"))
    return issues
