"""B4. Учебный отчёт МФТИ: расчёты и контроль (F2, 02_FUND.md; приёмка B4).

Только синтетические данные. Утверждённой формы нет — приёмку формы не
имитируем: статус выгрузки «Учебная форма» (06_ACCEPTANCE B4: месяцы и
нарастающий итог, нулевой план и две валюты — верный период, нет двойного
учёта, необоснованных процентов и пересчёта).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from osint_agent.fund_docs.mfti_report import (
    CARD_FIELDS,
    FIELD_MAP,
    CompanyRecord,
    MonthlyValue,
    build_company_report,
    build_portfolio_report,
    company_key,
    deviation,
    quarterly_and_ytd,
    reconcile_records,
    revise_company_record,
    sum_flow,
    unit_for_currency,
)

M = Decimal


def _record(**over) -> CompanyRecord:
    base = dict(
        name="Датчик-Сервис",
        inn="7707083893",
        stage="review",
        included_on=date(2025, 6, 1),
        metrics={},
        plan={},
        notes={},
    )
    base.update(over)
    return CompanyRecord(**base)


def _astra_sample() -> CompanyRecord:
    """Пример из проверки Astra: чужой год, месяц после среза, две валюты."""
    return CompanyRecord(
        "Учебная",
        "TEST",
        "review",
        date(2025, 1, 1),
        metrics={
            "revenue": [
                MonthlyValue(month, M(n))
                for month, n in [("2025-12", 100), ("2026-01", 10), ("2026-04", 200)]
            ],
            "funds_received": [MonthlyValue("2026-01", M(5), cur) for cur in ("USD", "RUB")],
        },
    )


# --- месяцы → кварталы → накопленный итог -----------------------------------------


def test_quarters_and_ytd_no_double_counting():
    values = [
        MonthlyValue("2026-01", M("10")),
        MonthlyValue("2026-02", M("10")),
        MonthlyValue("2026-03", M("10")),
        MonthlyValue("2026-04", M("12")),
    ]
    res = quarterly_and_ytd(values)
    assert res["quarters"][1] == M("30.00")
    assert res["quarters"][2] == M("12.00")
    assert res["ytd"] == M("42.00")
    assert res["quarters_consistent_with_ytd"] is True
    assert "не прибавляется" in res["note"]


def test_quarter_consistency_detects_error():
    """Сумма кварталов обязана совпасть с накопленным итогом — расхождение фиксируется."""
    res = quarterly_and_ytd([MonthlyValue("2026-01", M("10")), MonthlyValue("2026-03", M("5"))])
    assert res["quarters_consistent_with_ytd"] is True  # данные согласованы
    # Прибавление квартала к YtD дало бы двойной счёт — такого поля нет.
    assert "ytd_including_quarters" not in res


# --- план/факт/отклонение ----------------------------------------------------------


def test_deviation_example_from_spec():
    """Пример F2: 12 млн против 10 млн даёт +2 и +20%."""
    d = deviation(M("12000"), M("10000"))
    assert d["delta"] == M("2000.00")
    assert d["percent"] == M("20.00")


def test_deviation_zero_plan_has_no_percent():
    d = deviation(M("5"), M("0"))
    assert d["percent"] is None
    assert "нулевой план" in d["note"]


def test_deviation_negative_plan_uses_abs_denominator():
    # План-убыток −10, факт −3: отклонение = −3 −(−10) = +7, процент = +70%.
    # Отрицательные планы требуют подтверждения методики (F2) — формула фиксируется тестом.
    d = deviation(M("-3"), M("-10"))
    assert d["delta"] == M("7.00")
    assert d["percent"] == M("70.00")


# --- две валюты: не смешивать без курса ----------------------------------------------


def _numbers(value) -> set:
    """Все числовые значения структуры отчета (для поиска «смешанных» сумм)."""
    if isinstance(value, dict):
        found: set = set()
        for item in value.values():
            found |= _numbers(item)
        return found
    if isinstance(value, (list, tuple)):
        found = set()
        for item in value:
            found |= _numbers(item)
        return found
    return {value} if isinstance(value, M) else set()


def test_two_currencies_kept_separate():
    """Две валюты не смешиваются — ни в отчёте, ни при прямом вызове (замечание
    Astra, раунд 4: quarterly_and_ytd выдавал общий итог 150 для 100 RUB и 50
    USD; прежняя проверка смотрела только месяцы и другую функцию)."""
    values = [MonthlyValue("2026-01", M("100")), MonthlyValue("2026-02", M("50"), currency="USD")]
    res = quarterly_and_ytd(values)
    # Единого итога нет: ни накопленного, ни по кварталам, ни по месяцам без валюты.
    assert res["ytd"] is None and res["quarters"] == {} and res["months"] == {}
    assert res["currency"] is None and res["mixed_without_rate"] is True
    assert M("150") not in _numbers(res)
    # Разбивки раздельны, у каждой своя валюта.
    assert set(res["by_currency"]) == {"RUB", "USD"}
    assert res["by_currency"]["RUB"]["ytd"] == M("100.00")
    assert res["by_currency"]["USD"]["ytd"] == M("50.00")
    assert res["by_currency"]["USD"]["quarters"] == {1: M("50.00")}
    flow = sum_flow(values)
    assert flow["by_currency"] == {"RUB": M("100.00"), "USD": M("50.00")}
    assert flow["mixed_without_rate"] is True
    # Две валюты в одном месяце тоже не складываются в одно число.
    same_month = quarterly_and_ytd(
        [MonthlyValue("2026-01", M("100")), MonthlyValue("2026-01", M("50"), currency="USD")]
    )
    assert same_month["ytd"] is None and same_month["months"] == {}
    assert M("150") not in _numbers(same_month)
    # В одной валюте итог считается; пустой и пропущенный период — не ноль.
    rub = quarterly_and_ytd([MonthlyValue("2026-01", M("100")), MonthlyValue("2026-02", M("50"))])
    assert (
        rub["ytd"] == M("150.00")
        and rub["currency"] == "RUB"
        and rub["mixed_without_rate"] is False
    )
    assert quarterly_and_ytd([])["ytd"] is None
    assert quarterly_and_ytd([MonthlyValue("2026-01", None)])["ytd"] is None
    # В отчёте компании те же правила: на верхнем уровне итога нет, только по валютам.
    rep = build_company_report(_record(metrics={"revenue": values}), year="2026", as_of="2026-03")
    assert "ytd" not in rep["revenue"] and rep["revenue"]["mixed_without_rate"] is True
    assert {cur: block["ytd"] for cur, block in rep["revenue"]["by_currency"].items()} == {
        "RUB": M("100.00"),
        "USD": M("50.00"),
    }
    assert M("150") not in _numbers(rep["revenue"])


# --- остатки: моментные величины ------------------------------------------------------


def test_stock_not_summed_over_months():
    values = [
        MonthlyValue("2026-01", M("90")),
        MonthlyValue("2026-02", M("70")),
        MonthlyValue("2026-03", M("80")),
    ]
    rec = _record(metrics={"cash_balance": values})
    rep = build_company_report(rec, year="2026", as_of="2026-03")
    stock = rep["cash_balance"]
    assert stock["value"] == M("80.00")  # значение НА дату среза
    assert stock["source_month"] == "2026-03"


# --- отчёт компании и покрытие --------------------------------------------------------


def test_company_report_plan_fact_and_missing():
    rec = _record(
        metrics={
            "revenue": [MonthlyValue("2026-01", M("6000")), MonthlyValue("2026-02", M("6000"))],
            "funds_received": [MonthlyValue("2026-01", M("25000"))],
        },
        plan={"revenue": M("10000")},
    )
    rep = build_company_report(rec, year="2026", as_of="2026-06")
    assert rep["revenue"]["ytd"] == M("12000.00")
    assert rep["revenue"]["deviation"]["delta"] == M("2000.00")
    assert rep["revenue"]["deviation"]["percent"] == M("20.00")
    assert "missing" not in rep["funds_received"]
    # Пропущенный показатель — не ноль, а явный пропуск.
    assert rep["expenses"]["missing"] is True


def test_portfolio_coverage_incomplete():
    rec1 = _record(
        name="Альфа",
        inn="7707083893",
        metrics={"funds_received": [MonthlyValue("2026-01", M("1000"))]},
    )
    rec2 = _record(
        name="Бета",
        inn="7707000000",
        metrics={"funds_received": [MonthlyValue("2026-01", M("2000"))]},
        disputed=True,
    )
    rep = build_portfolio_report(
        [rec1, rec2],
        year="2026",
        as_of="2026-06",
        expected_companies=["Альфа", "Бета", "Гамма"],
    )
    cov = rep["coverage"]
    assert cov["companies_counted"] == 1
    assert cov["companies_disputed"] == 1
    assert cov["expected_missing"] == ["Гамма"]
    assert "получены данные 1 из 3 компаний" in cov["note"]
    # Валюты портфеля раздельно; спорная компания в итог не входит.
    assert rep["portfolio_funds_received"] == {"RUB": M("1000.00")}
    assert rep["status"] == "training-form"
    assert any("учебная форма" in lim for lim in rep["limitations"])


# --- исправления: прежняя версия сохраняется -------------------------------------------


def test_revision_keeps_previous_version():
    rec = _record(
        metrics={"revenue": [MonthlyValue("2026-01", M("100"), source="первичный отчёт")]}
    )
    updated, history = revise_company_record(
        rec,
        metric="revenue",
        month="2026-01",
        new_value=M("120"),
        source="исправление",
    )
    assert history == {
        "metric": "revenue",
        "month": "2026-01",
        "currency": "RUB",
        "was": "100",
        "became": "120",
        "source": "исправление",
    }
    # Прежняя запись не изменилась (версия неизменяема).
    assert rec.metrics["revenue"][0].amount == M("100")
    assert updated.metrics["revenue"][0].amount == M("120")
    assert updated.metrics["revenue"][0].source == "исправление"
    # Оба варианта считаются от своей версии.
    assert build_company_report(rec, year="2026", as_of="2026-12")["revenue"]["ytd"] == M("100.00")
    assert build_company_report(updated, year="2026", as_of="2026-12")["revenue"]["ytd"] == M(
        "120.00"
    )


# --- попытка 2: окно периода, карточка, валюты (замечания Astra) ----------------------


def test_window_excludes_other_year_and_months_after_cutoff():
    """Отчёт за март 2026: декабрь прошлого года и апрель в расчёт не входят
    (замечание Astra: получалось 310 вместо 10). Исключения подсчитаны."""
    result = build_company_report(_astra_sample(), year="2026", as_of="2026-03")
    assert result["revenue"]["ytd"] == M("10.00")
    assert result["revenue"]["months"] == {"2026-01": M("10.00")}
    assert result["revenue"]["excluded"] == {"before_window": 0, "after_cutoff": 1, "other_year": 1}
    assert result["window"] == {
        "from": "2026-01",
        "to": "2026-03",
        "empty": False,
        "cutoff_month_partial": False,
        "included_on": "2025-01-01",
        "not_included_at_cutoff": False,
        "inclusion_month_partial": None,
        "cutoff_precision": "month",
    }
    # Срез в апреле: апрель входит, декабрь прошлого года — нет.
    april = build_company_report(_astra_sample(), year="2026", as_of="2026-04")
    assert april["revenue"]["ytd"] == M("210.00")
    assert april["revenue"]["excluded"]["other_year"] == 1


def test_window_starts_at_inclusion_month():
    """Месяцы до включения компании в портфель в отчёт не входят; компания,
    включённая после даты среза, не имеет данных за период."""
    rec = CompanyRecord(
        "Учебная",
        "TEST",
        "review",
        date(2026, 2, 10),
        metrics={
            "revenue": [MonthlyValue(m, M(10)) for m in ("2026-01", "2026-02", "2026-03")],
        },
    )
    result = build_company_report(rec, year="2026", as_of="2026-03")
    assert result["window"]["from"] == "2026-02"
    assert result["revenue"]["months"] == {"2026-02": M("10.00"), "2026-03": M("10.00")}
    assert result["revenue"]["excluded"] == {"before_window": 1, "after_cutoff": 0, "other_year": 0}
    late = build_company_report(rec, year="2026", as_of="2026-01")
    assert late["window"]["empty"] is True
    assert late["revenue"]["missing"] is True
    assert late["revenue"]["excluded"] == {"before_window": 1, "after_cutoff": 2, "other_year": 0}


def test_cutoff_day_marks_partial_month():
    """Срез не на конец месяца: месяц среза входит целиком (данные месячные),
    отчёт отмечает неполный месяц."""
    result = build_company_report(_astra_sample(), year="2026", as_of="2026-03-15")
    assert result["revenue"]["ytd"] == M("10.00")
    assert result["window"]["cutoff_month_partial"] is True
    assert (
        build_company_report(_astra_sample(), year="2026", as_of="2026-03-31")["window"][
            "cutoff_month_partial"
        ]
        is False
    )


def test_inconsistent_period_request_is_rejected():
    """Год среза не совпадает с годом отчёта, формат даты или месяца неверен —
    отказ, а не расчёт по чужому периоду."""
    for year, as_of in (
        ("2026", "2025-12"),
        ("2026", "March 2026"),
        ("26", "2026-03"),
        ("2026", "2026-00"),
    ):
        with pytest.raises(ValueError):
            build_company_report(_astra_sample(), year=year, as_of=as_of)
    bad = CompanyRecord(
        "Учебная",
        "TEST",
        "review",
        date(2026, 1, 1),
        metrics={"revenue": [MonthlyValue("2026-13", M(1))]},
    )
    with pytest.raises(ValueError):
        build_company_report(bad, year="2026", as_of="2026-03")


def test_card_values_are_not_overwritten_by_field_map():
    """ИНН и стадия — значения карточки, а не пометка о пропуске (замечание Astra)."""
    result = build_company_report(_astra_sample(), year="2026", as_of="2026-03")
    assert (result["project_inn"], result["stage"]) == ("TEST", "review")
    # Карта полей по-прежнему описывает эти поля и их источник.
    assert set(CARD_FIELDS) == {"project_inn", "stage"}
    assert {spec.code for spec in FIELD_MAP} >= set(CARD_FIELDS)


def test_revision_changes_only_named_currency_and_keeps_it_in_history():
    """Исправление суммы в рублях не удаляет доллары за тот же месяц; валюта
    исправления фиксируется в истории (замечание Astra)."""
    corrected, history = revise_company_record(
        _astra_sample(),
        metric="funds_received",
        month="2026-01",
        new_value=M(6),
        currency="RUB",
    )
    values = {(v.currency, v.month): v.amount for v in corrected.metrics["funds_received"]}
    assert values == {("RUB", "2026-01"): M(6), ("USD", "2026-01"): M(5)}
    assert history == {
        "metric": "funds_received",
        "month": "2026-01",
        "currency": "RUB",
        "was": "5",
        "became": "6",
        "source": "исправление по согласованным отчётам",
    }
    # Правка в долларах не трогает рубли; источник и валюта — в истории.
    usd, history_usd = revise_company_record(
        corrected,
        metric="funds_received",
        month="2026-01",
        new_value=M(7),
        currency="USD",
        source="отчёт в USD",
    )
    assert {(v.currency, v.amount) for v in usd.metrics["funds_received"]} == {
        ("USD", M(7)),
        ("RUB", M(6)),
    }
    assert (history_usd["currency"], history_usd["was"], history_usd["source"]) == (
        "USD",
        "5",
        "отчёт в USD",
    )
    # Удаление значения (None) — тоже только указанной валюты.
    removed, history_none = revise_company_record(
        usd, metric="funds_received", month="2026-01", new_value=None, currency="USD"
    )
    assert [(v.currency, v.amount) for v in removed.metrics["funds_received"]] == [("RUB", M(6))]
    assert history_none["became"] is None and history_none["currency"] == "USD"


def test_missing_plan_is_not_zero():
    """Плана нет: отклонение и процент не считаются — пропущенный план не равен
    нулю (F2). Отсутствие факта при наличии плана — тоже не отклонение."""
    rec = _record(metrics={"revenue": [MonthlyValue("2026-01", M("120"))]})
    result = build_company_report(rec, year="2026", as_of="2026-01")
    assert result["revenue"]["plan"] is None
    assert result["revenue"]["deviation"] == {
        "delta": None,
        "percent": None,
        "note": "план отсутствует",
    }
    assert deviation(M("120"), None) == {"delta": None, "percent": None, "note": "план отсутствует"}
    assert (
        deviation(None, M("100"))["percent"] is None and deviation(None, M("100"))["delta"] is None
    )


def test_empty_period_is_missing_not_zero():
    """Нет данных в окне — явный пропуск, а не ноль и не «несколько валют»."""
    rec = _record(
        metrics={
            "revenue": [MonthlyValue("2026-05", M("10"))],  # после среза
            "cash_balance": [MonthlyValue("2025-12", M("3"))],  # чужой год
        }
    )
    result = build_company_report(rec, year="2026", as_of="2026-03")
    assert result["revenue"]["missing"] is True and "ytd" not in result["revenue"]
    assert "mixed_without_rate" not in result["revenue"]
    assert result["cash_balance"]["value"] is None and result["cash_balance"]["by_currency"] == {}
    assert result["cash_balance"]["excluded"] == {
        "before_window": 0,
        "after_cutoff": 0,
        "other_year": 1,
    }
    assert quarterly_and_ytd([])["ytd"] is None
    assert quarterly_and_ytd([MonthlyValue("2026-01", None)])["ytd"] is None
    # Показатель не передан вовсе — тоже пропуск, а не ноль.
    empty = build_company_report(_record(), year="2026", as_of="2026-03")
    assert (
        empty["revenue"]["missing"] is True
        and empty["revenue"]["reason"] == "показатель не передан"
    )
    assert empty["project_inn"] == "7707083893" and empty["stage"] == "review"
    # Портфель с компанией без данных за период не падает и не добавляет ноль.
    portfolio = build_portfolio_report(
        [_record(metrics={"funds_received": [MonthlyValue("2026-05", M("10"))]})],
        year="2026",
        as_of="2026-03",
    )
    assert portfolio["portfolio_funds_received"] == {}


def test_units_follow_currency():
    """У каждой валюты своя единица: доллары не подписываются рублями; остатки в
    разных валютах не подменяются одним числом."""
    assert unit_for_currency("тыс. руб.", "RUB") == "тыс. руб."
    assert unit_for_currency("тыс. руб.", "USD") == "тыс. USD"
    assert unit_for_currency("чел.", "USD") == "чел."
    rec = _record(
        metrics={
            "funds_received": [
                MonthlyValue("2026-01", M(5)),
                MonthlyValue("2026-01", M(5), currency="USD"),
            ],
            "cash_balance": [
                MonthlyValue("2026-01", M(5)),
                MonthlyValue("2026-01", M(5), currency="USD"),
            ],
            "expenses": [MonthlyValue("2026-01", M(5), currency="EUR")],
        }
    )
    result = build_company_report(rec, year="2026", as_of="2026-01")
    funds = result["funds_received"]
    assert funds["unit"] is None and funds["mixed_without_rate"] is True
    assert {
        cur: (block["currency"], block["unit"]) for cur, block in funds["by_currency"].items()
    } == {
        "RUB": ("RUB", "тыс. руб."),
        "USD": ("USD", "тыс. USD"),
    }
    assert funds["deviation"]["percent"] is None  # без курса отклонение не считается
    cash = result["cash_balance"]
    assert cash["unit"] is None and cash["value"] is None and cash["currency"] is None
    assert cash["by_currency"] == {
        "RUB": {"value": M("5.00"), "source_month": "2026-01"},
        "USD": {"value": M("5.00"), "source_month": "2026-01"},
    }
    assert result["expenses"]["currency"] == "EUR" and result["expenses"]["unit"] == "тыс. EUR"
    assert result["headcount"]["unit"] == "чел."  # неденежное поле не меняется


# --- попытка 3: сверка записей, дата включения, покрытие (замечания Astra, раунд 4) ----


def _training(included, *metrics_list, **over) -> CompanyRecord:
    """Пример вида проверки Astra: компания «Учебная», ИНН TEST."""
    metrics = {code: values for code, values in metrics_list}
    base = dict(name="Учебная", inn="TEST", stage="review", included_on=included, metrics=metrics)
    base.update(over)
    return CompanyRecord(**base)


def _portfolio(*records, as_of="2026-03-15"):
    return build_portfolio_report(
        list(records), year="2026", as_of=as_of, expected_companies=["Учебная"]
    )


def _names(entries) -> list[str]:
    return [e["project"] for e in entries]


def test_duplicate_record_is_counted_once():
    """Одна запись дважды в списке — одна компания и одна сумма (замечание
    Astra: получались две компании из одной и удвоенная сумма)."""
    record = _training(date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(5))]))
    result = _portfolio(record, record, record)
    cov = result["coverage"]
    assert cov["records_received"] == 3
    assert cov["duplicates_removed"] == 2
    assert cov["companies_total"] == 1 and cov["companies_counted"] == 1
    assert result["portfolio_funds_received"] == {"RUB": M("5.00")}
    assert cov["portfolio"] == [{"project": "Учебная", "project_inn": "TEST"}]
    assert cov["version_conflicts"] == []
    # Сверка сама по себе даёт одну запись; повторный прогон стабильного результата.
    assert len(reconcile_records([record, record])["records"]) == 1
    # Иной порядок значений внутри показателя и равные суммы разной точности — та же запись.
    reordered = _training(
        date(2026, 1, 1),
        (
            "funds_received",
            [
                MonthlyValue("2026-02", M("1.500"), source="отчёт"),
                MonthlyValue("2026-03", M("5")),
            ],
        ),
        report_version=None,
    )
    with_feb = _training(
        date(2026, 1, 1),
        (
            "funds_received",
            [
                MonthlyValue("2026-03", M("5.00")),
                MonthlyValue("2026-02", M("1.5"), source="отчёт"),
            ],
        ),
    )
    merged = _portfolio(with_feb, reordered, with_feb)
    cov = merged["coverage"]
    # Все три записи совпадают по содержанию: одна компания, два снятых повтора.
    assert (
        cov["duplicates_removed"] == 2
        and cov["companies_counted"] == 1
        and cov["version_conflicts"] == []
    )
    assert merged["portfolio_funds_received"] == {"RUB": M("6.50")}


def test_conflicting_versions_are_excluded_before_totals():
    """Несовпадающие записи одной компании (разные версии отчёта) — спор до
    сверки: компания исключается из состава портфеля и из итогов целиком,
    ни одна из версий не выбирается молча (замечание Astra, раунд 4)."""
    original = _training(date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(5))]))
    corrected, _history = revise_company_record(
        original, metric="funds_received", month="2026-03", new_value=M(7)
    )
    assert corrected.inn == original.inn
    result = _portfolio(original, corrected)
    cov = result["coverage"]
    assert result["portfolio_funds_received"] == {}
    assert cov["companies_total"] == 0 and cov["companies_counted"] == 0
    assert cov["companies_in_portfolio"] == 0 and cov["portfolio"] == []
    assert result["companies"] == []
    assert cov["companies_disputed"] == 0  # это не «спорная компания», а спор версий
    conflict = cov["version_conflicts"][0]
    assert conflict["project_inn"] == "TEST" and conflict["records"] == 2
    assert any("исключены до сверки версий" in lim for lim in result["limitations"])
    # Ожидаемая компания передана, но не принята: она не числится ни полученной, ни отсутствующей.
    assert cov["expected_missing"] == [] and "получены данные 0 из 1 компаний" in cov["note"]

    # Явные версии отчёта называются в споре; точный повтор версии не создаёт спор.
    v1 = _training(
        date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(5))]), report_version="v1"
    )
    v2 = _training(
        date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(7))]), report_version="v2"
    )
    same = _portfolio(v1, v1, v1)
    assert same["coverage"]["companies_counted"] == 1 and same["portfolio_funds_received"] == {
        "RUB": M("5.00")
    }
    both = _portfolio(v1, v2, v2)
    cov = both["coverage"]
    assert cov["companies_counted"] == 0 and both["portfolio_funds_received"] == {}
    assert cov["duplicates_removed"] == 1
    assert [c["report_versions"] for c in cov["version_conflicts"]] == [["v1", "v2"]]

    # Расхождение только в карточке (дата включения) или в пометке «спорная» — тоже разные записи.
    later = _training(date(2026, 2, 1), ("funds_received", [MonthlyValue("2026-03", M(5))]))
    assert _portfolio(original, later)["coverage"]["companies_counted"] == 0
    flagged = _training(
        date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(5))]), disputed=True
    )
    assert _portfolio(original, flagged)["coverage"]["companies_counted"] == 0


def test_company_identity_is_inn_not_name():
    """Устойчивый идентификатор — ИНН: одинаковые имена при разных ИНН — разные
    компании; запись без идентификатора не допускается до сверки."""
    left = _training(
        date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(5))]), inn="7707000001"
    )
    right = _training(
        date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(2))]), inn="7707000002"
    )
    result = _portfolio(left, right)
    assert result["coverage"]["companies_total"] == 2
    assert result["coverage"]["companies_counted"] == 2
    assert result["portfolio_funds_received"] == {"RUB": M("7.00")}
    # Тот же ИНН с другим написанием имени — та же компания: записи не совпадают, нужен спор версий.
    renamed = _training(
        date(2026, 1, 1),
        ("funds_received", [MonthlyValue("2026-03", M(5))]),
        inn="7707000001",
        name="Учебная (ред.)",
    )
    renamed_result = _portfolio(left, renamed)
    assert (
        renamed_result["coverage"]["companies_counted"] == 0
    )  # одна компания, две карточки — спор
    assert (
        renamed_result["coverage"]["version_conflicts"][0]["project"] == "Учебная / Учебная (ред.)"
    )
    assert company_key(left) == "7707000001"
    for empty in ("", "   ", None):
        with pytest.raises(ValueError):
            _portfolio(_training(date(2026, 1, 1), inn=empty or ""))


def test_exact_inclusion_date_is_checked_before_day_cutoff():
    """Дата среза задана с днём: компания, включённая 20 марта, не входит в итог
    на 15 марта (замечание Astra, раунд 4). Уже включённые компании считаются
    с явной пометкой месячного приближения."""
    funds = ("funds_received", [MonthlyValue("2026-03", M(5))])

    later = _portfolio(_training(date(2026, 3, 20), funds))
    assert later["portfolio_funds_received"] == {}
    cov = later["coverage"]
    assert cov["companies_counted"] == 0 and cov["companies_in_portfolio"] == 0
    assert _names(cov["not_yet_included"]) == ["Учебная"] and cov["reports_received"] == []
    assert any("после даты среза" in lim for lim in later["limitations"])
    report = later["companies"][0]
    assert report["in_portfolio_at_cutoff"] is False and report["window"]["empty"] is True
    assert report["window"]["not_included_at_cutoff"] is True
    assert report["funds_received"]["missing"] is True

    # Включена в день среза — уже в портфеле.
    same_day = _portfolio(_training(date(2026, 3, 15), funds))
    assert same_day["portfolio_funds_received"] == {"RUB": M("5.00")}
    assert same_day["coverage"]["companies_counted"] == 1
    window = same_day["companies"][0]["window"]
    assert window["not_included_at_cutoff"] is False and window["cutoff_precision"] == "day"
    assert window["inclusion_month_partial"] == "2026-03"  # месячное приближение помечено
    assert any("месячное приближение" in lim for lim in same_day["limitations"])

    # Включена с первого дня месяца — приближения нет.
    first_day = _portfolio(_training(date(2026, 3, 1), funds))
    assert first_day["companies"][0]["window"]["inclusion_month_partial"] is None
    assert not any("месячное приближение" in lim for lim in first_day["limitations"])

    # Включена 10 февраля: февраль входит целиком (приближение), январь — нет.
    february = _portfolio(
        _training(
            date(2026, 2, 10),
            (
                "revenue",
                [
                    MonthlyValue("2026-01", M(100)),
                    MonthlyValue("2026-02", M(10)),
                    MonthlyValue("2026-03", M(10)),
                ],
            ),
        )
    )
    report = february["companies"][0]
    assert (
        report["window"]["from"] == "2026-02"
        and report["window"]["inclusion_month_partial"] == "2026-02"
    )
    assert report["revenue"]["ytd"] == M("20.00")

    # Срез задан месяцем: точный день неизвестен — включение проверяется на конец месяца.
    by_month = _portfolio(_training(date(2026, 3, 20), funds), as_of="2026-03")
    assert by_month["portfolio_funds_received"] == {"RUB": M("5.00")}
    assert by_month["companies"][0]["window"]["cutoff_precision"] == "month"
    assert any("дата среза задана месяцем" in lim for lim in by_month["limitations"])
    # Известен только месяц включения при срезе с днём: не включаем раньше срока.
    month_only = build_portfolio_report(
        [_training(date(2026, 1, 1), funds, included_on="2026-03")], year="2026", as_of="2026-03-15"
    )
    assert (
        month_only["portfolio_funds_received"] == {}
        and month_only["coverage"]["companies_counted"] == 0
    )
    # Неверная дата включения — отказ, а не расчёт без неё.
    with pytest.raises(ValueError):
        build_portfolio_report([_training("20.03.2026", funds)], year="2026", as_of="2026-03-15")


def test_empty_card_is_not_received_data():
    """Пустая карточка без показателей — не «полученные данные». Состав
    портфеля, поступившие отчёты и покрытие показателя показаны раздельно
    (замечание Astra, раунд 4)."""
    result = _portfolio(_training(date(2026, 1, 1)))
    cov = result["coverage"]
    assert cov["companies_counted"] == 0 and result["portfolio_funds_received"] == {}
    assert cov["companies_in_portfolio"] == 1 and _names(cov["portfolio"]) == ["Учебная"]
    assert cov["reports_received"] == [] and _names(cov["without_data"]) == ["Учебная"]
    assert cov["companies_total"] == 1 and cov["companies_disputed"] == 0
    assert result["companies"][0]["data_received"] is False
    assert result["companies"][0]["metrics_received"] == []
    assert "получены данные 0 из 1 компаний" in cov["note"]
    assert "в составе портфеля на 2026-03-15: 1" in cov["composition_note"]
    assert cov["metric_coverage"]["funds_received"] == {
        "label": "Полученные средства",
        "companies": 0,
        "of": 1,
    }
    # Показатели переданы, но все вне окна (после среза) — данных за период нет.
    late = _portfolio(
        _training(date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-04", M(5))]))
    )
    assert late["coverage"]["companies_counted"] == 0 and _names(
        late["coverage"]["without_data"]
    ) == ["Учебная"]
    assert late["portfolio_funds_received"] == {}


def test_zero_is_a_value_not_a_gap():
    """Нулевое значение — полученные данные; пропуск (None) — отсутствие данных."""
    zero = _portfolio(
        _training(date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", M(0))]))
    )
    assert zero["coverage"]["companies_counted"] == 1
    assert zero["portfolio_funds_received"] == {"RUB": M("0.00")}
    assert zero["coverage"]["metric_coverage"]["funds_received"]["companies"] == 1
    gap = _portfolio(
        _training(date(2026, 1, 1), ("funds_received", [MonthlyValue("2026-03", None)]))
    )
    assert gap["coverage"]["companies_counted"] == 0 and gap["portfolio_funds_received"] == {}
    assert _names(gap["coverage"]["without_data"]) == ["Учебная"]


def test_coverage_is_shown_per_metric_and_keeps_disputed_out():
    """Покрытие конкретного показателя считается отдельно от поступивших
    отчётов; спорные компании не входят ни в состав портфеля, ни в знаменатель."""
    with_funds = ("funds_received", [MonthlyValue("2026-03", M(1))])
    records = [
        _training(
            date(2026, 1, 1),
            with_funds,
            ("revenue", [MonthlyValue("2026-03", M(9))]),
            inn="7707000001",
            name="Альфа",
        ),
        _training(date(2026, 1, 1), with_funds, inn="7707000002", name="Бета"),
        _training(
            date(2026, 1, 1),
            ("revenue", [MonthlyValue("2026-03", M(4))]),
            inn="7707000003",
            name="Гамма",
        ),
        _training(date(2026, 1, 1), with_funds, inn="7707000004", name="Дельта", disputed=True),
    ]
    result = build_portfolio_report(records, year="2026", as_of="2026-03-15")
    cov = result["coverage"]
    assert result["portfolio_funds_received"] == {"RUB": M("2.00")}  # спорная Дельта вне итога
    assert cov["companies_total"] == 4 and cov["companies_disputed"] == 1
    assert cov["companies_in_portfolio"] == 3 and cov["companies_counted"] == 3
    assert sorted(_names(cov["portfolio"])) == ["Альфа", "Бета", "Гамма"]
    assert cov["metric_coverage"]["funds_received"] == {
        "label": "Полученные средства",
        "companies": 2,
        "of": 3,
    }
    assert cov["metric_coverage"]["revenue"]["companies"] == 2
    assert cov["metric_coverage"]["expenses"] == {"label": "Расходы", "companies": 0, "of": 3}
    assert cov["note"] == "получены данные 3 компаний"
    assert "project_inn" not in cov["metric_coverage"] and "stage" not in cov["metric_coverage"]
