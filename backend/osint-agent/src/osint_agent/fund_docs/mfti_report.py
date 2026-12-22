"""B4. Портфельный отчёт МФТИ — учебная реализация (F2, 02_FUND.md).

Утверждённой формы нет: расчёты и структура — учебные, статус выгрузки —
«Учебная форма». Проверяемая математика (приёмка B4):

- период: месяцы → квартал → накопленный итог с начала года; квартал не
  прибавляется к накопленному итогу (двойной счёт запрещён);
- окно отчёта: с начала года (или с месяца включения компании в портфель)
  по месяц среза включительно; чужой год и месяцы после среза в расчёт не
  входят и считаются отдельно (ничто не отбрасывается молча);
- отклонение = факт − план; процент = (факт − план)/|план|×100 при
  ненулевом плане; без плана отклонение не считается — пропущенный план
  не равен нулю;
- валюты не смешиваются без явного курса: итог считается раздельно, у
  каждой валюты своя единица; исправление меняет только указанную валюту;
- остатки — моментные величины на дату среза, не суммируются по месяцам;
- сверка записей до расчёта: устойчивый идентификатор компании — ИНН; точный
  повтор учитывается один раз; несовпадающие записи одной компании (разные
  версии отчёта) — спор до сверки человеком, компания исключается из состава
  портфеля и из итогов целиком;
- состав портфеля — на точную дату среза: компания, включённая после даты
  среза, в итог не входит; месячное приближение помечается явно;
- покрытие раздельно: состав портфеля, поступившие отчёты, покрытие каждого
  показателя; пустая карточка — не «полученные данные», ноль — не пропуск;
- исправления сохраняют прежнюю версию (версия отчёта неизменяема).

Каждое поле несёт период, единицы, способ агрегации и источник —
учебная карта полей из F2. ИНН и стадия берутся из карточки записи.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any

REPORT_STATUS = "training-form"  # «Учебная форма» до получения утверждённого шаблона

BASE_CURRENCY = "RUB"


class Aggregation(str, Enum):
    FLOW = "flow"  # потоки за период: суммируются
    STOCK = "stock"  # остатки на дату: не суммируются
    FACT_PLAN = "fact_plan"  # план/факт/отклонение


@dataclass(frozen=True)
class FieldSpec:
    """Учебная карта поля: код, подпись, тип, источник по умолчанию, агрегация."""

    code: str
    label: str
    kind: Aggregation
    unit: str = "тыс. руб."
    source: str = "согласованные отчёты компании"
    in_form: str = ""


FIELD_MAP: tuple[FieldSpec, ...] = (
    FieldSpec("project_inn", "ИНН проекта", Aggregation.STOCK, "-", "карточка проекта"),
    FieldSpec("stage", "Стадия", Aggregation.STOCK, "-", "документы сделки"),
    FieldSpec("revenue", "Выручка", Aggregation.FACT_PLAN),
    FieldSpec("expenses", "Расходы", Aggregation.FACT_PLAN),
    FieldSpec("funds_received", "Полученные средства", Aggregation.FLOW),
    FieldSpec("cash_balance", "Остаток средств", Aggregation.STOCK),
    FieldSpec("headcount", "Численность", Aggregation.STOCK, "чел."),
    FieldSpec("achievements", "Достижения", Aggregation.STOCK, "-", "отчёты компании"),
    FieldSpec("delays", "Задержки", Aggregation.STOCK, "-", "протоколы встреч"),
    FieldSpec("risks", "Риски", Aggregation.STOCK, "-", "отчёты и протоколы"),
    FieldSpec("next_steps", "Следующие шаги", Aggregation.STOCK, "-", "утверждённое решение"),
)

# Поля карточки: код показателя → атрибут CompanyRecord. В отчёт идут значения
# записи, а не пометка о пропуске из-за отсутствия показателя с таким кодом.
CARD_FIELDS: Mapping[str, str] = {"project_inn": "inn", "stage": "stage"}

_MONTHS = ("01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12")


@dataclass(frozen=True)
class MonthlyValue:
    """Значение показателя компании за месяц. Валюта хранится отдельно."""

    month: str  # "YYYY-MM"
    amount: Decimal | None
    currency: str = BASE_CURRENCY
    source: str = ""


@dataclass
class CompanyRecord:
    """Учебная запись компании портфеля."""

    name: str
    inn: str
    stage: str
    included_on: date
    metrics: dict[str, list[MonthlyValue]] = field(default_factory=dict)
    plan: dict[str, Decimal] = field(default_factory=dict)  # код показателя → план периода
    notes: dict[str, str] = field(default_factory=dict)
    disputed: bool = False  # спорная компания: данные противоречивы, требуется решение
    # Версия отчётности компании (изменённые версии учитываются, F2). Записи
    # одной компании с несовпадающими данными — спор о версии до сверки.
    report_version: str | None = None


def _q2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def unit_for_currency(base_unit: str, currency: str) -> str:
    """Единица для конкретной валюты. Базовая единица денежного поля («тыс. руб.»)
    относится к рублям; для прочей валюты рубли заменяются её кодом."""
    if currency != BASE_CURRENCY and base_unit.endswith("руб."):
        return base_unit[: -len("руб.")] + currency
    return base_unit


def month_of(value: str, what: str = "month") -> str:
    """«YYYY-MM» или «YYYY-MM-DD» → «YYYY-MM». Иной формат — ошибка, а не
    молчаливое исключение значения из периода."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}", text):
        month = int(text[5:7])
        if 1 <= month <= 12:
            return text
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        month_of(text[:7], what)  # проверка месяца и дня календарём ниже
        year, month, day = (int(p) for p in text.split("-"))
        if 1 <= day <= calendar.monthrange(year, month)[1]:
            return text[:7]
    raise ValueError(f"{what} must be YYYY-MM or YYYY-MM-DD, got {value!r}")


def quarter_of(month: str) -> int:
    return (int(month[5:7]) - 1) // 3 + 1


def _cutoff_day(as_of: str) -> date | None:
    """Дата среза, если она задана с днём; для «YYYY-MM» точный день неизвестен."""
    text = str(as_of or "").strip()
    return date.fromisoformat(text) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else None


def _included_day(included_on: date | str | None) -> date | None:
    """Точная дата включения. Известен только месяц — считаем последним днём
    месяца: не включаем компанию в портфель раньше фактического срока."""
    if isinstance(included_on, date):
        return included_on
    text = str(included_on or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}", text):
        year, month = int(text[:4]), int(text[5:7])
        return date(year, month, calendar.monthrange(year, month)[1])
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    raise ValueError(f"included_on must be a date, YYYY-MM-DD or YYYY-MM, got {included_on!r}")


def period_window(*, year: str, as_of: str, included_on: date | None) -> dict[str, Any]:
    """Окно отчёта компании: [начало года или месяц включения, месяц среза].

    Учитываются год отчёта, дата среза и дата включения компании (F2:
    изменения состава в течение периода фиксируются). Дата среза задана с
    днём — включение проверяется по точной дате: компания, включённая после
    неё, на дату среза в портфеле отсутствует и окно пусто. Для уже
    включённых компаний данные месячные, поэтому месяц включения входит
    целиком — это месячное приближение, оно помечается явно.
    Окно может быть пустым и без даты включения — если она не попадает в год."""
    if not re.fullmatch(r"\d{4}", str(year)):
        raise ValueError(f"year must be YYYY, got {year!r}")
    cutoff = month_of(as_of, "as_of")
    if cutoff[:4] != str(year):
        raise ValueError(f"as_of must be within the report year {year}, got {as_of!r}")
    start = f"{year}-01"
    included = _included_day(included_on)
    if included is not None:
        start = max(start, included.strftime("%Y-%m"))
    # Данные месячные: месяц среза входит целиком. Отмечаем, если срез не на
    # конец месяца — месяц в отчёте неполный по факту.
    cutoff_text = str(as_of).strip()
    partial = (
        len(cutoff_text) == 10
        and int(cutoff_text[8:10]) < calendar.monthrange(int(cutoff[:4]), int(cutoff[5:7]))[1]
    )
    cutoff_day = _cutoff_day(as_of)
    not_yet = included is not None and cutoff_day is not None and included > cutoff_day
    # Компания включена не с первого дня месяца: первый месяц окна для неё
    # неполный (включён целиком — месячное приближение).
    mid_month = None
    if included is not None and not not_yet and included.day > 1:
        mid_month = included.strftime("%Y-%m")
    return {
        "from": start,
        "to": cutoff,
        "empty": start > cutoff or not_yet,
        "cutoff_month_partial": partial,
        # включение и его точность
        "included_on": included.isoformat() if included is not None else None,
        "not_included_at_cutoff": not_yet,
        "inclusion_month_partial": mid_month,
        "cutoff_precision": "day" if cutoff_day is not None else "month",
    }


def split_by_window(
    values: Sequence[MonthlyValue], window: Mapping[str, Any]
) -> tuple[list[MonthlyValue], dict[str, int]]:
    """Значения внутри окна отчёта и счётчики исключённых с причинами."""
    inside: list[MonthlyValue] = []
    excluded = {"before_window": 0, "after_cutoff": 0, "other_year": 0}
    empty = bool(window.get("empty"))
    for v in values:
        month = month_of(v.month)
        if month[:4] != window["from"][:4]:
            excluded["other_year"] += 1
        elif month < window["from"]:
            excluded["before_window"] += 1
        elif month > window["to"] or empty:
            # Пустое окно (компания включена после среза): значения месяца
            # среза для портфеля ещё не наступили.
            excluded["after_cutoff"] += 1
        else:
            inside.append(v)
    return inside, excluded


def sum_flow(values: Sequence[MonthlyValue]) -> dict[str, Any]:
    """Потоковый показатель: сумма по месяцам, раздельно по валютам."""
    totals: dict[str, Decimal] = {}
    for v in values:
        if v.amount is None:
            continue
        totals[v.currency] = totals.get(v.currency, Decimal("0")) + v.amount
    return {
        "aggregation": Aggregation.FLOW.value,
        "by_currency": {cur: _q2(total) for cur, total in sorted(totals.items())},
        "mixed_without_rate": len(totals) > 1,
    }


def last_stock(values: Sequence[MonthlyValue], as_of: str) -> dict[str, Any]:
    """Моментный показатель: значение НА дату среза, не сумма по месяцам.

    Раздельно по валютам: остаток в рублях и остаток в долларах — разные
    величины, одна не заменяет другую. Поля value/currency/source_month
    заполняются, когда валюта одна."""
    cutoff = month_of(as_of, "as_of")
    latest: dict[str, MonthlyValue] = {}
    for v in sorted(values, key=lambda x: month_of(x.month)):
        if month_of(v.month) <= cutoff and v.amount is not None:
            latest[v.currency] = v
    by_currency = {
        cur: {"value": _q2(v.amount), "source_month": month_of(v.month)}
        for cur, v in sorted(latest.items())
    }
    single = len(by_currency) == 1
    return {
        "aggregation": Aggregation.STOCK.value,
        "as_of": as_of,
        "by_currency": by_currency,
        "value": next(iter(by_currency.values()))["value"] if single else None,
        "currency": next(iter(latest)) if single else None,
        "source_month": next(iter(by_currency.values()))["source_month"] if single else None,
    }


def deviation(fact: Decimal | None, plan: Decimal | None) -> dict[str, Any]:
    """Отклонение = факт − план; процент только при ненулевом плане (F2).

    Без плана отклонение не считается: пропущенный план не равен нулю."""
    if plan is None:
        return {"delta": None, "percent": None, "note": "план отсутствует"}
    if fact is None:
        return {"delta": None, "percent": None, "note": "факт за период отсутствует"}
    delta = _q2(fact - plan)
    if plan == 0:
        return {"delta": delta, "percent": None, "note": "нулевой план — процент не рассчитывается"}
    percent = _q2((fact - plan) / abs(plan) * Decimal("100"))
    return {"delta": delta, "percent": percent, "note": ""}


def _flow_of_one_currency(months: dict[str, Decimal]) -> dict[str, Any]:
    """Месяцы → кварталы → накопленный итог для значений в одной валюте."""
    quarters: dict[int, Decimal] = {}
    for month, amount in months.items():
        q = quarter_of(month)
        quarters[q] = quarters.get(q, Decimal("0")) + amount
    ytd = sum(months.values()) if months else None
    # Контрольное равенство: сумма кварталов равна YtD (без двойного счёта).
    consistent = ytd is not None and sum(quarters.values()) == ytd
    return {
        "months": {m: _q2(a) for m, a in sorted(months.items())},
        "quarters": {q: _q2(a) for q, a in sorted(quarters.items())},
        "ytd": _q2(ytd) if ytd is not None else None,
        "quarters_consistent_with_ytd": consistent,
    }


def quarterly_and_ytd(values: Sequence[MonthlyValue]) -> dict[str, Any]:
    """Разложение потока: месяцы → кварталы → накопленный итог (YtD).

    Квартал = сумма месяцев; YtD = сумма месяцев с начала года.
    Кварталы и YtD хранятся раздельно: прибавлять квартал к YtD нельзя.
    Пустой период — это отсутствие данных (None), а не ноль.

    Общий итог считается только в одной валюте. Валюты без курса не
    складываются: при нескольких валютах ytd, months и quarters на верхнем
    уровне не заполняются (None и пустые словари), полные разбивки — в
    by_currency (замечание Astra, раунд 4: прямой вызов со 100 RUB и 50 USD
    выдавал общий итог 150)."""
    by_month: dict[str, dict[str, Decimal]] = {}
    for v in values:
        if v.amount is None:
            continue
        month = month_of(v.month)
        slot = by_month.setdefault(month, {})
        slot[v.currency] = slot.get(v.currency, Decimal("0")) + v.amount
    currencies = sorted({cur for slot in by_month.values() for cur in slot})
    per_currency = {
        cur: _flow_of_one_currency({m: slot[cur] for m, slot in by_month.items() if cur in slot})
        for cur in currencies
    }
    single = len(currencies) == 1
    top = (
        per_currency[currencies[0]]
        if single
        else {"months": {}, "quarters": {}, "ytd": None, "quarters_consistent_with_ytd": False}
    )
    return {
        "currency": currencies[0] if single else None,
        **top,
        "mixed_without_rate": not single,
        "by_currency": per_currency,
        "note": "кварталы и YtD раздельны; квартал не прибавляется к накопленному итогу",
    }


def _missing(spec: FieldSpec, reason: str, excluded: dict[str, int]) -> dict[str, Any]:
    return {"missing": True, "reason": reason, "unit": spec.unit, "excluded": excluded}


def build_company_report(record: CompanyRecord, *, year: str, as_of: str) -> dict[str, Any]:
    """Отчёт по одной компании за период года с даты среза."""
    window = period_window(year=year, as_of=as_of, included_on=record.included_on)
    out: dict[str, Any] = {
        "project": record.name,
        "project_inn": record.inn,
        "stage": record.stage,
        "included_on": window["included_on"],
        "report_version": record.report_version,
        "period_year": year,
        "as_of": as_of,
        "window": window,
        # в составе портфеля на точную дату среза (компания, включённая
        # позже, в портфель на дату среза не входит)
        "in_portfolio_at_cutoff": not window["not_included_at_cutoff"],
        "disputed": record.disputed,
    }
    received: list[str] = []  # показатели, по которым в окне есть значение (ноль — значение)
    for spec in FIELD_MAP:
        code = spec.code
        if code in CARD_FIELDS:
            continue  # значение карточки уже в отчёте
        values = record.metrics.get(code)
        if values is None:
            out[code] = _missing(
                spec,
                "показатель не передан",
                {"before_window": 0, "after_cutoff": 0, "other_year": 0},
            )
        elif spec.kind is Aggregation.STOCK:
            inside, excluded = split_by_window(values, window)
            stock = last_stock(inside, window["to"])
            currencies = sorted(stock["by_currency"])
            stock["unit"] = (
                unit_for_currency(spec.unit, currencies[0])
                if len(currencies) == 1
                else None
                if currencies
                else spec.unit
            )
            stock["excluded"] = excluded
            out[code] = stock
        else:
            # Потоки считаются раздельно по валютам: смешивание без курса запрещено.
            inside, excluded = split_by_window(values, window)
            currencies = sorted({v.currency for v in inside if v.amount is not None})
            if not currencies:
                out[code] = _missing(spec, "нет данных за период", excluded)
            else:
                per_currency = {
                    cur: {
                        **_flow_of_one_currency(
                            {
                                month_of(v.month): v.amount
                                for v in inside
                                if v.currency == cur and v.amount is not None
                            }
                        ),
                        "currency": cur,
                        "unit": unit_for_currency(spec.unit, cur),
                    }
                    for cur in currencies
                }
                entry: dict[str, Any] = {
                    "aggregation": Aggregation.FLOW.value,
                    "unit": None if len(currencies) > 1 else per_currency[currencies[0]]["unit"],
                    "by_currency": per_currency,
                    "mixed_without_rate": len(currencies) > 1,
                    "excluded": excluded,
                }
                plan = record.plan.get(code)
                if len(currencies) == 1:
                    cur = currencies[0]
                    entry["currency"] = cur
                    entry["months"] = per_currency[cur]["months"]
                    entry["quarters"] = per_currency[cur]["quarters"]
                    entry["ytd"] = per_currency[cur]["ytd"]
                    entry["plan"] = _q2(plan) if plan is not None else None
                    entry["deviation"] = deviation(entry["ytd"], plan)
                else:
                    entry["deviation"] = {
                        "delta": None,
                        "percent": None,
                        "note": "несколько валют: отклонение считается после выбора курса",
                    }
                out[code] = entry
        if values is not None and any(v.amount is not None for v in inside):
            received.append(code)
        if code in record.notes:
            out[code]["note_from_team_or_analyst"] = record.notes[code]
    # Поступление данных: карточка без единого значения — не «полученные данные».
    out["metrics_received"] = received
    out["data_received"] = bool(received)
    return out


def company_key(record: CompanyRecord) -> str:
    """Устойчивый идентификатор компании для сверки — ИНН карточки."""
    key = str(record.inn or "").strip()
    if not key:
        raise ValueError("company identifier (inn) is required to reconcile portfolio records")
    return key


def _fingerprint(record: CompanyRecord) -> tuple:
    """Содержимое записи для сверки повторов: карточка, версия отчёта, показатели."""
    metrics = tuple(
        sorted(
            (
                code,
                tuple(
                    sorted(
                        ((month_of(v.month), v.currency, v.amount, v.source) for v in rows),
                        key=lambda t: (t[0], t[1], t[3]),
                    )
                ),
            )
            for code, rows in record.metrics.items()
        )
    )
    return (
        record.name,
        record.stage,
        record.included_on,
        record.report_version,
        metrics,
        tuple(sorted(record.plan.items())),
        tuple(sorted(record.notes.items())),
        record.disputed,
    )


def reconcile_records(records: Sequence[CompanyRecord]) -> dict[str, Any]:
    """Сверка записей до любого расчёта: одна компания — одна запись.

    Устойчивый идентификатор — ИНН. Точный повтор (та же карточка, те же
    показатели и та же версия отчёта) учитывается один раз. Несовпадающие
    записи одной компании — спор о версии отчёта: до сверки человеком компания
    исключается из состава портфеля и из итогов целиком — не выбирается
    «первая», не суммируются и не берётся последняя (F2: сверка компании, даты
    и версии; замечание Astra, раунд 4)."""
    seen: dict[str, tuple[tuple, CompanyRecord]] = {}
    conflicted: dict[str, list[tuple[tuple, CompanyRecord]]] = {}
    duplicates = 0
    for record in records:
        key = company_key(record)
        fingerprint = _fingerprint(record)
        if key in conflicted:
            rows = conflicted[key]
            if any(known == fingerprint for known, _row in rows):
                duplicates += 1  # точный повтор одной из спорящих версий
            else:
                rows.append((fingerprint, record))
            continue
        known = seen.get(key)
        if known is None:
            seen[key] = (fingerprint, record)
        elif known[0] == fingerprint:
            duplicates += 1
        else:
            conflicted[key] = [known, (fingerprint, record)]
            del seen[key]
    conflicts = [
        {
            "project_inn": key,
            "project": " / ".join(sorted({row.name for _fp, row in rows})),
            "records": len(rows),  # число различающихся записей: повторы сняты
            "report_versions": sorted(
                {row.report_version for _fp, row in rows if row.report_version}
            ),
            "included_on": sorted({str(_included_day(row.included_on)) for _fp, row in rows}),
        }
        for key, rows in sorted(conflicted.items())
    ]
    return {
        "records": [entry[1] for entry in seen.values()],
        "duplicates_removed": duplicates,
        "version_conflicts": conflicts,
    }


def _names(companies: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [{"project": c["project"], "project_inn": c["project_inn"]} for c in companies]


def build_portfolio_report(
    records: Sequence[CompanyRecord],
    *,
    year: str,
    as_of: str,
    expected_companies: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Портфельный отчёт: сверка записей, состав портфеля, поступившие отчёты,
    покрытие показателей, накопленные итоги, статус формы.

    Порядок: (1) сверка записей по ИНН — повторы сняты, несовпадающие версии
    исключены; (2) спорные компании исключены; (3) состав портфеля на точную
    дату среза; (4) из него — компании с поступившими данными; только они
    входят в итоги. «Получены данные N из M»: N — с данными, M — ожидаемые
    компании, а если список не задан — состав портфеля."""
    reconciled = reconcile_records(records)
    companies = [build_company_report(r, year=year, as_of=as_of) for r in reconciled["records"]]
    disputed = [c for c in companies if c["disputed"]]
    candidates = [c for c in companies if not c["disputed"]]
    in_portfolio = [c for c in candidates if c["in_portfolio_at_cutoff"]]
    not_yet = [c for c in candidates if not c["in_portfolio_at_cutoff"]]
    received = [c for c in in_portfolio if c["data_received"]]
    without_data = [c for c in in_portfolio if not c["data_received"]]
    counted = received

    missing = list(expected_companies or [])
    known_names = {c["project"] for c in companies} | {
        c["project"] for r in reconciled["version_conflicts"] for c in [r]
    }
    missing = [name for name in missing if name not in known_names]

    coverage: dict[str, Any] = {
        # (1) сверка записей — до расчёта
        "records_received": len(records),
        "duplicates_removed": reconciled["duplicates_removed"],
        "version_conflicts": reconciled["version_conflicts"],
        "companies_total": len(companies),
        "companies_disputed": len(disputed),
        # (3) состав портфеля на дату среза
        "portfolio": _names(in_portfolio),
        "companies_in_portfolio": len(in_portfolio),
        "not_yet_included": _names(not_yet),
        # (4) поступившие отчёты и данные за период
        "reports_received": _names(received),
        "without_data": _names(without_data),
        "companies_counted": len(counted),
        # покрытие каждого показателя — из числа компаний портфеля
        "metric_coverage": {
            spec.code: {
                "label": spec.label,
                "companies": sum(1 for c in in_portfolio if spec.code in c["metrics_received"]),
                "of": len(in_portfolio),
            }
            for spec in FIELD_MAP
            if spec.code not in CARD_FIELDS
        },
        "expected_missing": missing,
    }
    coverage["note"] = (
        f"получены данные {len(counted)} из {len(expected_companies)} компаний"
        if expected_companies
        else f"получены данные {len(counted)} компаний"
    )
    coverage["composition_note"] = (
        f"в составе портфеля на {as_of}: {len(in_portfolio)}; "
        f"поступили отчёты с данными за период: {len(received)}; без данных: {len(without_data)}"
    )

    # Накопленные итоги портфеля: только компании с поступившими данными, по
    # одноимённым валютам раздельно; спорные, конфликтные и ещё не включённые
    # компании в итог не попадают. Ноль — значение, отсутствие — не ноль.
    portfolio_totals: dict[str, Decimal] = {}
    for c in counted:
        rev = (c.get("funds_received") or {}).get("by_currency") or {}
        for cur, block in rev.items():
            ytd = block.get("ytd")
            if ytd is not None:
                portfolio_totals[cur] = portfolio_totals.get(cur, Decimal("0")) + ytd
    limitations = [
        "учебная форма: утверждённый шаблон МФТИ не получен",
        "валюты не смешиваются; объединение требует курса и обоснования",
        "изменения состава компаний в течение периода фиксируются отдельно",
    ]
    if reconciled["version_conflicts"]:
        limitations.append(
            "компании с несовпадающими записями по одному ИНН исключены до сверки версий: "
            + str(len(reconciled["version_conflicts"]))
        )
    if not_yet:
        limitations.append(
            "компании, включённые после даты среза, в состав портфеля на дату не входят: "
            + str(len(not_yet))
        )
    approx = [c["project"] for c in in_portfolio if c["window"]["inclusion_month_partial"]]
    if approx:
        limitations.append(
            "месячное приближение даты включения: месяц включения взят целиком для "
            + str(len(approx))
            + " компаний"
        )
    if any(c["window"]["cutoff_precision"] == "month" for c in companies):
        limitations.append(
            "дата среза задана месяцем: включение компаний проверено на конец месяца"
        )
    return {
        "status": REPORT_STATUS,
        "period_year": year,
        "as_of": as_of,
        "coverage": coverage,
        "companies": companies,
        "portfolio_funds_received": {
            cur: _q2(total) for cur, total in sorted(portfolio_totals.items())
        },
        "limitations": limitations,
    }


def revise_company_record(
    record: CompanyRecord,
    *,
    metric: str,
    month: str,
    new_value: Decimal | None,
    currency: str = BASE_CURRENCY,
    source: str = "исправление по согласованным отчётам",
) -> tuple[CompanyRecord, dict[str, Any]]:
    """Исправление значения: прежняя версия сохраняется в history записи.

    Меняется только указанная валюта за указанный месяц: значения в прочих
    валютах того же месяца сохраняются. Валюта фиксируется в истории.

    Возвращает новую запись компании и описание изменения (что, откуда,
    куда). Исходная запись не изменяется — версия отчёта неизменяема (F2).
    """
    month = month_of(month)
    old_values = list(record.metrics.get(metric, ()))
    old_entry = next(
        (v for v in old_values if month_of(v.month) == month and v.currency == currency), None
    )
    history = {
        "metric": metric,
        "month": month,
        "currency": currency,
        "was": None if old_entry is None else str(old_entry.amount),
        "became": None if new_value is None else str(new_value),
        "source": source,
    }
    new_values = [
        v for v in old_values if not (month_of(v.month) == month and v.currency == currency)
    ]
    if new_value is not None:
        new_values.append(
            MonthlyValue(month=month, amount=new_value, currency=currency, source=source)
        )
    metrics = dict(record.metrics)
    metrics[metric] = new_values
    updated = CompanyRecord(
        name=record.name,
        inn=record.inn,
        stage=record.stage,
        included_on=record.included_on,
        metrics=metrics,
        plan=dict(record.plan),
        notes=dict(record.notes),
        disputed=record.disputed,
        report_version=record.report_version,
    )
    return updated, history
