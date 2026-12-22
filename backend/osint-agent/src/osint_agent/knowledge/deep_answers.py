"""B7. Ответы по версиям глубоких исследований: три уровня свидетельства.

Ответ собирается кодом из карточек версии после актуальной проверки
сборщика. Модель и внешние запросы не участвуют.

- подтверждение из страницы (page_confirmation): фрагмент обнаружен на странице
  по поддерживаемой категории (профиль, рынок, аналог, спрос);
- поисковая подсказка (search_hint): страница не проверена или недоступна —
  долю, лидерство, продажи, заменяемость и заказ она не подтверждает;
- гипотеза (hypothesis): вывод по правилам кода из подтверждённых фрагментов;
  требует проверки и фактом не является.

Ссылками ответа служат только подтверждения из страницы. Подсказки и гипотезы
названы в тексте с пометкой уровня. Карточки разных сегментов, валют, единиц
и периодов не объединяются; для сопоставления версий указываются обе ссылки.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from osint_agent.knowledge.deep_research import (
    HYPOTHESIS,
    KINDS,
    PAGE_CONFIRMATION,
    SEARCH_HINT,
    evidence_level,
    presented,
)

HINT_LIMITATION = (
    "поисковая подсказка не подтверждает долю, лидерство, продажи, заменяемость или заказ"
)

GAP_TEXT = {
    "profile": "подтверждённого страницей описания продукта самой компанией",
    "market_global": "двух независимых подтверждённых оценок мирового рынка",
    "market_ru": "двух независимых подтверждённых оценок рынка России",
    "competitors_global": "трёх подтверждённых производителей аналогов в мире",
    "competitors_ru": "трёх подтверждённых производителей аналогов в России",
    "comparison": "упоминания аналога на втором независимом сайте",
    "demand": "подтверждённого страницей упоминания закупки",
}

LEVEL_LABEL = {
    PAGE_CONFIRMATION: "Подтверждение из страницы",
    SEARCH_HINT: "Поисковая подсказка (страница не проверена)",
    HYPOTHESIS: "Гипотеза (требует проверки)",
}

_USD = re.compile(
    r"(?:US\$|USD|\$)\s*(\d{1,3}(?:[ ,]\d{3})+|\d+)(?:\.(\d+))?\s+(million|billion|млн|млрд)\b",
    re.I,
)
_RUB = re.compile(r"(\d[\d., ]*)\s*(млн|млрд)\s*(?:руб|руб\.|р\.)", re.I)
_YEAR = re.compile(r"\b(20\d{2})\b")


@dataclass(frozen=True)
class Estimate:
    """Оценка из цитаты: сумма в миллионах, валюта, год и сегмент."""

    millions: Decimal
    currency: str
    year: int
    scope: str

    @property
    def unit(self) -> str:
        return f"млн {self.currency}"

    def show(self) -> str:
        return f"{_show(self.millions)} млн {self.currency} за {self.year} год"

    def key(self) -> tuple[str, str, int, str]:
        """Признаки, при совпадении которых оценки можно сопоставить."""
        return (self.currency, self.unit, self.year, self.scope)


def _show(value: Decimal) -> str:
    """Число для текста ответа: группы тысяч через пробел, запятая — десятичная."""
    if value == value.to_integral_value():
        return f"{int(value):,}".replace(",", " ")
    return format(value.normalize(), "f").replace(".", ",")


@dataclass
class SourceNote:
    document_id: str
    report_id: str
    ref: str
    level: str
    quote: str
    title: str

    def locator(self) -> str:
        return f"version:{self.report_id};ref:{self.ref}"


@dataclass
class Draft:
    text: str
    support: str
    sufficiency: str
    sources: list[SourceNote] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


def extract_estimate(quote: str) -> Estimate | None:
    """Оценка рынка из текста страницы. Валюты и единицы не смешиваются:
    всё приводится к миллионам, рубли и доллары остаются разными величинами."""
    year = _YEAR.search(quote)
    if not year:
        return None
    usd = _USD.search(quote)
    if usd:
        # Группы тысяч («1,200», «1 200») убираются, десятичная часть — после точки.
        amount = Decimal(usd[1].replace(" ", "").replace(",", ""))
        if usd[2]:
            amount += Decimal("0." + usd[2])
        if usd[3].lower() in ("billion", "млрд"):
            amount *= 1000
        return Estimate(amount, "USD", int(year[1]), _scope(quote))
    rub = _RUB.search(quote)
    if rub:
        amount = Decimal(rub[1].replace(" ", "").replace(",", "."))
        if rub[2].lower() == "млрд":
            amount *= 1000
        return Estimate(amount, "RUB", int(year[1]), _scope(quote))
    return None


def _scope(quote: str) -> str:
    from osint_agent.research.memo_sources import scope

    return scope(quote) or ""


def _checked(package: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Карточки с уровнями и блок deep после актуальной проверки сборщика.

    Карточка с упоминанием на втором сайте, прошедшая проверку, даёт
    отдельное подтверждение со ссылкой «код+»."""
    deep = presented(package)["deep"]
    cards = []
    for card in deep["sources"]:
        level = evidence_level(card)
        cards.append({**card, "level": level})
        mention = card.get("corroboration")
        if level == PAGE_CONFIRMATION and mention and mention.get("status") == "matched":
            cards.append(
                {
                    **card,
                    **mention,
                    "ref": f"{card['ref']}+",
                    "kind": "corroboration",
                    "level": PAGE_CONFIRMATION,
                }
            )
    return cards, deep


def version_cards(package: dict[str, Any]) -> list[dict[str, Any]]:
    """Карточки версии после актуальной проверки сборщика, с указанием уровня."""
    return _checked(package)[0]


def _note(version: dict[str, Any], card: dict[str, Any]) -> SourceNote:
    when = version["cutoff"]
    return SourceNote(
        document_id=version["document_id"],
        report_id=version["report_id"],
        ref=card["ref"],
        level=card["level"],
        quote=card.get("quote") or "",
        title=f"{version['company']} · {version['ru']} · срез {when} · {card.get('status')}",
    )


def _product_label(version: dict[str, Any]) -> str:
    return f"{version['company']} · {version['ru']} (срез {version['cutoff']})"


def _same_product(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (left["domain"], left["ru"].casefold(), left["en"].casefold()) == (
        right["domain"],
        right["ru"].casefold(),
        right["en"].casefold(),
    )


def _gaps_line(gaps: list[str]) -> str:
    if not gaps:
        return "По правилам сбора пробелов нет."
    return (
        "Чего не хватает: "
        + "; ".join(GAP_TEXT.get(g, f"данных по разделу «{g}»") for g in gaps)
        + "."
    )


def _sentence(phrase: str) -> str:
    """Код ограничения тем же текстом, но с заглавной — для предложения в ответе."""
    return phrase[:1].upper() + phrase[1:]


def _quoted(text: str, limit: int = 160) -> str:
    """Цитата в тексте ответа: без перевода строк, с одним завершающим знаком."""
    clipped = " ".join(str(text or "").split())[:limit].rstrip()
    return clipped if clipped.endswith((".", "!", "?", "…")) else clipped + "."


def _hint_lines(cards: list[dict[str, Any]], kind: str) -> list[str]:
    """Поисковые подсказки одной категории — только текст, без ссылки-источника."""
    return [
        f"{LEVEL_LABEL[SEARCH_HINT]}: {card.get('host')} — {_quoted(card['quote'])} "
        f"{_sentence(HINT_LIMITATION)}."
        for card in cards
        if card.get("kind") == kind and card["level"] == SEARCH_HINT
    ]


def answer_comparison(versions: list[dict[str, Any]]) -> Draft:
    """«Кого сравнивали?» — кандидаты последней версии продукта.

    Подтверждение из страницы называет издателя и его продукт. Найденный
    кандидат не считается подтверждённым конкурентом: прямая конкуренция и
    независимость авторов требуют отдельной проверки."""
    version = versions[0]
    cards, deep = _checked(version["package"])
    candidates = [
        c for c in cards if c.get("kind") == "competitor" and c["level"] == PAGE_CONFIRMATION
    ]
    mentions = [c for c in cards if c.get("kind") == "corroboration"]
    named = [n for n in (deep.get("named") or []) if n.get("name")]
    limitations: list[str] = ["candidate_is_not_confirmed_competitor"]
    lines: list[str] = [f"Сравнение по версии {_product_label(version)}."]
    sources: list[SourceNote] = []
    names = sorted({c.get("host") or c["url"] for c in candidates})
    for card in candidates:
        role = card.get("role") or "mention"
        how = "издатель указывает продукт" if role == "product" else "продукт упомянут на странице"
        lines.append(
            f"{LEVEL_LABEL[PAGE_CONFIRMATION]}: {card.get('host')} — {how} ({card['quote'][:160]})."
        )
        sources.append(_note(version, card))
    for card in mentions:
        lines.append(
            f"{LEVEL_LABEL[PAGE_CONFIRMATION]}: на втором сайте {card.get('host')} "
            f"есть упоминание ({card['quote'][:160]})."
        )
        sources.append(_note(version, card))
    if names:
        lines.append(
            f"{LEVEL_LABEL[HYPOTHESIS]}: кандидаты для сравнения — {', '.join(names)}. "
            "Прямая конкуренция и независимость авторов не проверены."
        )
    if named:
        # Кандидаты по названиям — не подтверждённые конкуренты; второе
        # упоминание названо только там, где оно есть.
        twice = [n["name"] for n in named if n.get("second")]
        lines.append(
            f"{LEVEL_LABEL[HYPOTHESIS]}: кандидаты по названиям — "
            + ", ".join(n["name"] for n in named)
            + ". Прямыми конкурентами они не считаются."
            + (
                f" Второе упоминание на другом сайте найдено для: {', '.join(twice)}."
                if twice
                else ""
            )
        )
        limitations.append(f"named_candidates:{len(named)}")
    hints = _hint_lines(cards, "competitor")
    lines.extend(hints)
    if hints:
        limitations.append(HINT_LIMITATION)
        limitations.append(f"search_hints:{len(hints)}")
    if not names and not mentions:
        limitations.append("no_confirmed_candidate")
    lines.append(_gaps_line(list(deep["gaps"])))
    if names or mentions:
        support, sufficiency = PAGE_CONFIRMATION, "partially_supported"
    elif hints or named:
        support, sufficiency = "search_hint_only", "insufficient_confirmations"
    else:
        support, sufficiency = "insufficient_confirmations", "insufficient_confirmations"
    return Draft(" ".join(lines), support, sufficiency, sources, limitations)


def answer_gaps(versions: list[dict[str, Any]]) -> Draft:
    """«Чего не хватает для вывода?» — пробелы версии по правилам сбора."""
    version = versions[0]
    cards, deep = _checked(version["package"])
    gaps = list(deep["gaps"])
    hints = [c for c in cards if c["level"] == SEARCH_HINT]
    limitations = [f"gap:{g}" for g in gaps]
    lines = [f"По версии {_product_label(version)}."]
    if gaps:
        lines.append(
            "Для вывода не хватает: "
            + "; ".join(GAP_TEXT.get(g, f"данных по разделу «{g}»") for g in gaps)
            + "."
        )
    else:
        lines.append("По правилам сбора пробелов нет; выводы всё равно требуют проверки аналитика.")
    if hints:
        lines.append(
            f"Не проверено страницами: {len(hints)} из {len(cards)} фрагментов — "
            f"это поисковые подсказки. {_sentence(HINT_LIMITATION)}."
        )
        limitations.append(HINT_LIMITATION)
        limitations.append(f"search_hints:{len(hints)}")
    if not gaps and not hints:
        return Draft(" ".join(lines), PAGE_CONFIRMATION, "supported", [], limitations)
    return Draft(
        " ".join(lines),
        "insufficient_confirmations",
        "insufficient_confirmations",
        [],
        limitations,
    )


def answer_estimates(versions: list[dict[str, Any]]) -> Draft:
    """«Как изменились оценки?» — версии одного продукта одной компании с
    РАЗНЫМИ датами среза (замечание Astra, B7 попытка 3).

    Для вывода о динамике нужны две разные даты: два отчёта с одним срезом
    динамику не дают. Если по одной дате есть противоречащие оценки —
    произвольно одну выбрать нельзя, дата исключается из сопоставления с
    пометкой. Оценки сопоставляются только при совпадении валюты, единицы,
    года и сегмента; для каждой — своя ссылка на версию. Показатель по
    России (индикатор) оценкой рынка не считается."""
    if len(versions) < 2:
        version = versions[0]
        return Draft(
            f"Для сравнения нужна вторая версия {_product_label(version)} на другую дату. "
            "Имеется одна.",
            "insufficient_confirmations",
            "insufficient_confirmations",
            [],
            ["second_version_required"],
        )
    limitations: list[str] = ["estimates_are_author_estimates"]
    if not _same_product(versions[0], versions[1]):
        return Draft(
            "Версии относятся к разным продуктам; их оценки не сопоставляются.",
            "insufficient_confirmations",
            "insufficient_confirmations",
            [],
            ["product_mismatch"],
        )

    # Оценки группируются по дате среза; версии одной даты — вместе.
    dates: dict[str, dict[str, Any]] = {}
    for version in versions:  # уже отсортированы от позднего среза к раннему
        cards, _deep = _checked(version["package"])
        bucket = dates.setdefault(
            version["cutoff"],
            {"versions": [], "estimates": [], "indicators": [], "hints": []},
        )
        bucket["versions"].append(version)
        bucket["hints"].extend(_hint_lines(cards, "market"))
        for card in cards:
            if card.get("kind") != "market" or card["level"] != PAGE_CONFIRMATION:
                continue
            if card.get("indicator") or card.get("estimate") is False:
                bucket["indicators"].append((version, card))
                continue
            estimate = extract_estimate(card.get("quote") or "")
            if estimate is not None:
                bucket["estimates"].append((version, card, estimate))

    # Конфликтующие оценки одной даты: суммы или признаки различаются —
    # произвольно одну выбрать нельзя, дата исключается из сопоставления.
    conflicting: list[str] = []
    for cutoff, bucket in dates.items():
        estimates = bucket["estimates"]
        if len(estimates) > 1 and (
            len({est.millions for _v, _c, est in estimates}) > 1
            or len({est.key() for _v, _c, est in estimates}) > 1
        ):
            conflicting.append(cutoff)
    usable = [d for d in sorted(dates, reverse=True) if d not in conflicting]

    sources: list[SourceNote] = []
    if len(usable) < 2:
        # Отказ без источников и без цифр: подтверждения страниц при
        # противоречии или нехватке периодов вывод не образуют
        # (проверка Astra: ответ не содержит ссылок).
        dates_note = ", ".join(sorted(dates)) if dates else "дат среза нет"
        lines = [
            "Для вывода о динамике нужен второй период — версия с другой датой "
            f"среза ({dates_note})."
        ]
        for cutoff in sorted(conflicting):
            lines.append(
                f"На дату {cutoff} противоречащие оценки; произвольно одну из них "
                "выбрать нельзя, дата исключена из сопоставления."
            )
        limitations.append("second_period_required")
        if conflicting:
            limitations.append(f"conflicting_estimates_same_date:{len(conflicting)}")
        return Draft(
            " ".join(lines),
            "insufficient_confirmations",
            "insufficient_confirmations",
            [],
            limitations,
        )

    newer_date, older_date = usable[0], usable[1]
    newer, older = dates[newer_date]["versions"][0], dates[older_date]["versions"][0]
    lines = [f"Оценки по продукту «{newer['ru']}» ({newer['company']})."]
    found: list[tuple[dict[str, Any], dict[str, Any], Estimate]] = []
    indicators = 0
    hints: list[str] = []
    for version in (newer, older):
        bucket = dates[version["cutoff"]]
        hints.extend(bucket["hints"])
        for version_row, card in bucket["indicators"]:
            indicators += 1
            lines.append(
                f"{LEVEL_LABEL[PAGE_CONFIRMATION]}: срез {version['cutoff']} — показатель "
                f"«{card['indicator'] or 'производство'}»: {_quoted(card['quote'])} "
                "Это не оценка рынка; географию, период и границы сегмента сверяет аналитик."
            )
            sources.append(_note(version, card))
        for _version_row, card, estimate in bucket["estimates"]:
            found.append((version, card, estimate))
            sources.append(_note(version, card))
            lines.append(
                f"{LEVEL_LABEL[PAGE_CONFIRMATION]}: срез {version['cutoff']} — {estimate.show()}"
                + (f", сегмент «{estimate.scope}»" if estimate.scope else "")
                + "."
            )
    if indicators:
        limitations.append(f"russian_indicators_not_estimates:{indicators}")
    comparable = [
        (new, old)
        for new in found
        if new[0]["cutoff"] == newer_date
        for old in found
        if old[0]["cutoff"] == older_date and new[2].key() == old[2].key()
    ]
    if comparable:
        for new, old in comparable:
            delta = new[2].millions - old[2].millions
            moved = "выросла" if delta > 0 else "снизилась" if delta < 0 else "не изменилась"
            lines.append(
                f"{LEVEL_LABEL[HYPOTHESIS]}: при совпадении валюты, единицы, года "
                f"и сегмента оценка {moved} на {_show(abs(delta))} млн {new[2].currency} "
                f"(срез {old[0]['cutoff']} → {new[0]['cutoff']}). "
                "Совпадение методов авторов не установлено."
            )
            limitations.append(f"estimate_change:{format(delta.normalize(), 'f')}")
    else:
        has_new = any(row[0]["cutoff"] == newer_date for row in found)
        has_old = any(row[0]["cutoff"] == older_date for row in found)
        if not (has_new and has_old):
            # Оценка (не показатель) есть не в каждой из двух дат.
            lines.append(
                "Оценки не сопоставлены: для вывода об изменении нужна оценка рынка "
                "(не показатель) в каждой из двух версий."
            )
        else:
            lines.append("Оценки не сопоставлены: отличаются валюта, единица, период или сегмент.")
        lines.append("Объединять их нельзя; сверьте методики авторов.")
        limitations.append("estimates_not_comparable")
    lines.extend(hints)
    if hints:
        limitations.append(HINT_LIMITATION)
        limitations.append(f"search_hints:{len(hints)}")
    support = PAGE_CONFIRMATION if comparable else "insufficient_confirmations"
    sufficiency = "supported" if comparable else "partially_supported"
    return Draft(" ".join(lines), support, sufficiency, sources, limitations)


def answer_rejection(reason: str) -> Draft:
    """Отказ по правилам приёма: без источников и без чужих данных."""
    text = {
        "product_mismatch": (
            "Выбранные документы относятся к другому продукту. Карточки разных "
            "продуктов не смешиваются: снимите выбор или укажите тот же продукт."
        ),
        "product_not_found": "В этом фонде нет принятых версий по указанному продукту.",
        "version_after_cutoff": (
            "Выбранная версия получена после указанной даты. На эту дату её материалов не было."
        ),
        "no_version_at_cutoff": (
            "На указанную дату в этом фонде нет принятых версий исследований."
        ),
        "single_version": "Для сравнения нужна вторая версия продукта на другую дату.",
        "no_deep_versions": "В этом фонде нет принятых версий исследований.",
        "selection_has_no_research_versions": (
            "Среди выбранных документов нет версий исследований. "
            "Снимите выбор или выберите документ версии."
        ),
        "selection_intersection_empty": (
            "В выбранных документах нет версии, которая одновременно относится "
            "к указанному продукту и существует на указанную дату. Поиск не "
            "расширяется за пределы выбора: снимите выбор или уточните продукт и дату."
        ),
        "company_domain_mismatch": (
            "Одинаковые названия продукта относятся к разным компаниям или доменам. "
            "Сравнение остановлено: карточки разных компаний не сопоставляются; "
            "выберите документы одной компании."
        ),
        "invalid_date": (
            "Некорректная дата среза. Укажите полный календарный день в формате "
            "ГГГГ-ММ-ДД (или месяц ГГГГ-ММ)."
        ),
    }[reason]
    return Draft(text, "insufficient_confirmations", "insufficient_confirmations", [], [reason])


__all__ = [
    "KINDS",
    "Draft",
    "Estimate",
    "SourceNote",
    "answer_comparison",
    "answer_estimates",
    "answer_gaps",
    "answer_rejection",
    "extract_estimate",
    "version_cards",
]
