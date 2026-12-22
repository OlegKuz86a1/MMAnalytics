import json
from copy import deepcopy
from decimal import Decimal

import pytest

from osint_agent.pitchdeck.finance_math import derive


def fact(metric, amount, part=1, **changes):
    return (
        dict(
            metric=metric,
            amount=Decimal(amount),
            currency={"stake": "%", "units": "count"}.get(metric, "RUB"),
            period="2025",
            scope="проект",
            status="reported",
            sources=[{"file": "А.pdf", "part": part, "quote": str(amount)}],
        )
        | changes
    )


def values(rows):
    return {r["label"]: r["value"] for r in rows}


def test_margins_and_sources_are_independent():
    data = [
        fact("revenue", "100.25"),
        fact("profit", "-10.025", 2),
        fact("gross_profit", "40.10", 3),
        fact("ebitda", "0", 4),
        fact("expenses", 101, 5),
    ]
    before = deepcopy(data)
    rows = derive(data)
    assert data == before
    assert values(rows) == {
        "Валовая маржа": "40%",
        "Рентабельность продаж": "-10%",
        "Маржа EBITDA": "0%",
        "Выручка за вычетом указанных расходов": "-0,75 ₽",
    }
    assert all(r["block"] == "finance" and r["status"] == "calculated" for r in rows)
    assert {s["part"] for s in rows[0]["sources"]} == {1, 3}
    json.dumps(rows)


@pytest.mark.parametrize(
    "patch",
    [
        dict(scope="другой продукт"),
        dict(status="forecast"),
        dict(period="2024"),
        dict(currency="USD"),
        dict(currency="%"),
        dict(sources=[]),
        dict(amount=Decimal("NaN")),
        dict(amount=Decimal("Infinity")),
        dict(amount=5.1),
    ],
)
def test_never_mix(patch):
    assert not derive([fact("price", 10), fact("unit_cost", 5) | patch])


def test_duplicates_compatible_vs_conflicting():
    first = fact("revenue", "100")
    second = fact("revenue", "100.0", 2)
    profit = fact("profit", 20, 3)
    result = derive([first, second, first, profit])
    assert len(result) == 1 and len(result[0]["sources"]) == 3
    result = derive(
        [first, second, profit, fact("revenue", 101, 4), fact("revenue", 110, 5, period="2026")]
    )
    assert len(result) == 1 and result[0]["status"] == "conflict"
    assert {r["part"] for r in result[0]["sources"]} == {1, 2, 4}
    assert result[0]["value"] == "100 ₽ или 101 ₽"


def test_revenue_growth_only_for_consecutive_calendar_years():
    data = [fact("revenue", 100, period="2023"), fact("revenue", 50, period="2024")]
    (row,) = derive(data)
    assert row["value"] == "-50%" and all(year in row["detail"] for year in ["2023", "2024"])
    for patch in [
        dict(period="2025"),
        dict(period="I квартал 2024"),
        dict(scope="компания"),
        dict(status="forecast"),
        dict(currency="EUR"),
    ]:
        assert not derive([data[0], data[1] | patch])
    assert not derive([data[0] | dict(amount=Decimal(0)), data[1]])
    assert not derive([fact("revenue", 0), fact("profit", 0)])


def test_unit_economics_rounds_break_even_up_and_traces_only_inputs():
    rows = derive(
        [
            fact("price", "1.15", 1),
            fact("unit_cost", "0.85", 2),
            fact("fixed_cost", "1.21", 3),
            fact("units", 21, 4),
        ]
    )
    assert values(rows) == {
        "Маржа на единицу": "0,3 ₽",
        "Маржа в процентах от цены": "26,09%",
        "Маржа со всего объёма": "6,3 ₽",
        "Точка безубыточности": "5 ед.",
    }
    assert all(r["block"] == "unit" for r in rows)
    assert {s["part"] for s in rows[-1]["sources"]} == {1, 2, 3}
    assert "1,15 ₽" in rows[-1]["detail"]
    assert (
        values(derive([fact("price", 1), fact("unit_cost", 1), fact("fixed_cost", 1)]))[
            "Точка безубыточности"
        ]
        == "Недостижима"
    )
    assert not derive([fact("price", 1), fact("fixed_cost", 1)])
    assert not derive([fact("price", 1, period=""), fact("unit_cost", 1, period="")])


def test_cost_precision_is_visible():
    rows = derive([fact("price", "1.0031"), fact("unit_cost", "1.0029")])
    assert rows[0]["value"] == "0,0002 ₽"
    assert "1,0031" in rows[0]["detail"] and "1,0029" in rows[0]["detail"]


def test_primary_capital_and_proportional_sale():
    rows = derive(
        [
            fact("ask", 1000000, 1, status="assumption"),
            fact("stake", "12.5", 2, status="assumption"),
            fact("exit_value", 24000000, 3, status="assumption"),
        ]
    )
    assert values(rows) == {
        "Оценка после вложения": "8 000 000 ₽",
        "Оценка до вложения": "7 000 000 ₽",
        "Возврат при продаже доли": "3 ×",
    }
    assert all(r["block"] == "investment" and "Допущение" in r["detail"] for r in rows)
    assert "3 000 000 ₽" in rows[-1]["detail"]
    assert len(rows[-1]["sources"]) == 3
    assert len(rows[0]["sources"]) == 2


def test_undated_deal_requires_shared_page_and_round():
    ask = fact("ask", 100, scope="раунд", period="")
    stake = fact("stake", 20, scope="раунд", period="")
    assert len(derive([ask, stake])) == 2
    assert not derive([ask, stake | dict(sources=[{"file": "А.pdf", "part": 2}])])
    assert not derive([ask, stake | dict(sources=[{"file": "Б.pdf", "part": 1}])])
    assert not derive([ask, stake, ask | dict(currency="USD")])
    assert not derive([ask | dict(scope="проект"), stake | dict(scope="проект")])


@pytest.mark.parametrize("stake", ["-1", "0", "100.01"])
def test_bad_stake(stake):
    assert not derive([fact("ask", 20), fact("stake", stake)])


def test_no_cross_period_exit_return():
    rows = derive([fact("ask", 200), fact("stake", 10), fact("exit_value", 4000, period="2029")])
    assert len(rows) == 2


def test_balance_and_monthly_consumption_only_with_positive_burn():
    cash = fact("cash", 120, currency="EUR", period="май 2025")
    burn = fact("net_burn", 50, currency="EUR", period="май 2025")
    (row,) = derive([cash, burn])
    assert row["value"] == "2,4 мес." and "50 €" in row["detail"]
    assert not derive([cash, burn | dict(amount=Decimal(0))])
    assert not derive([cash, burn | dict(period="апрель 2025")])


def test_profit_is_not_a_cash_flow():
    rows = derive([fact("capex", 100), fact("working_capital", 20), fact("profit", 50)])
    assert len(rows) == 1 and rows[0]["value"] == "120 ₽"
    assert not derive([fact("capex", 100), fact("profit", 50)])
    (row,) = derive([fact("ltv", 100), fact("cac", 50)])
    assert row["value"] == "2 ×"
    assert not derive([fact("ltv", 100), fact("cac", 0)])
