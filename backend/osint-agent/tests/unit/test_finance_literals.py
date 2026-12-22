from decimal import Decimal

import pytest

from osint_agent.pitchdeck.finance_literals import extract_literals
from osint_agent.pitchdeck.finance_math import derive


def extract(text):
    return extract_literals([dict(name="test.pdf", pages=[dict(number=3, text=text, ocr=False)])])


def test_market_share_is_not_revenue_without_explicit_income():
    assert not extract("TAM 60 млрд ₽\nSOM 8 млн ₽\nCAGR 7%")
    text = "TAM 6 млрд ₽.\nSAM 500 млн ₽.\n7,2 млн ₽.\nSOM\nДоход в первый год (2024)"
    (r,) = extract(text)
    assert r["metric"] == "revenue" and r["period"] == "2024" and r["status"] == "forecast"
    assert r["amount"] == Decimal("7200000")
    assert r["sources"][0]["part"] == 3 and r["sources"][0]["quote"] == text


def test_capacity_approximation_preserves_original_units():
    rows = extract(
        "Цена: ≈ 9 000 руб./т в Год 2 (без НДС).\n"
        "На проектной мощности (Год 4, загрузка 80%) — выручка ≈ 800 млн руб./год, "
        "EBITDA ≈ 90 млн руб./год."
    )
    values = {r["metric"]: r for r in rows}
    assert values["revenue"]["amount"] == Decimal(800000000)
    assert values["revenue"]["value"].startswith("≈")
    assert values["ebitda"]["status"] == "forecast"
    assert values["price"]["amount"] == Decimal(9000)
    assert values["price"]["period"] == "Год 2" and "без НДС" in values["price"]["detail"]
    assert derive(rows)[0]["value"] == "11,25%"


def test_proposed_equity_and_currency():
    text = "Предполагаемая доля фонда – 25%\n▪ Инвестиции фонда «Искра» — 12 млн рублей"
    rows = extract(text)
    assert all(r["status"] == "assumption" for r in rows)
    assert [r["value"] for r in derive(rows)] == ["48 000 000 ₽", "36 000 000 ₽"]
    assert not extract(text + " — 26 млн рублей")
    assert not extract("Конвертируемый заём. " + text)


def test_different_pricing_scopes():
    rows = extract(
        "Лицензия On-premises – 18 000,00 руб./чел. год\n"
        "Техническая поддержка – 2 000,00 руб./чел. год\n"
        "Cloud лицензия – 650,00 руб./чел. год"
    )
    assert [r["amount"] for r in rows] == [18000, 2000, 650]
    assert len({r["scope"] for r in rows}) == 3 and not derive(rows)


def test_funding_breakdown_requires_matching_total():
    text = (
        "ЗАПРОС:\n80 млн руб. - запрашиваемая сумма инвестиций, из которых:\n"
        "• 80 млн руб. – на финансирование оборотного капитала предприятия:\n"
        "• 60 млн руб. затраты на процессинг (на 3 квартала)\n"
        "• 20 млн руб. – ФОТ и аренда"
    )
    rows = extract(text)
    assert [r["metric"] for r in rows] == ["ask", "working_capital"]
    assert "процессинг" in rows[0]["detail"] and "ФОТ" in rows[0]["detail"]
    assert "совпадает" not in extract(text.replace("60 млн", "61 млн"))[0]["detail"]


def test_debt_terms_are_not_equity():
    rows = extract(
        "РАУНД 40 млн ₽ Финансирование от венчурного фонда УСЛОВИЯ "
        "CAPEX — 30 млн руб.: 12% годовых, тело погашается в конце года. "
        "Оборотный капитал — 10 млн руб.: фиксированный лимит, 11% годовых, "
        "погашение — 65% от денежного потока."
    )
    assert {r["metric"] for r in rows} == {"ask", "capex", "working_capital", "interest"}
    assert [r["amount"] for r in rows if r["metric"] == "interest"] == [12, 11]
    assert not derive(rows)


def test_payback_is_forecast_even_when_in_the_past():
    rows = extract("3 года Простая окупаемость от начала монтажа (дисконтированная — 3,6 года)")
    assert [r["scope"] for r in rows] == ["простая", "дисконтированная"]
    assert all(r["status"] == "forecast" and r["currency"] == "time" for r in rows)


@pytest.mark.parametrize(
    "text",
    [
        "от 6 до 10 млн ₽. SOM Доход в первый год (2022)",
        "Сумма рынка 40 млн ₽. SOM Доля в первый год (2026)",
        "Цена: до 15 000 руб./т в год 1",
        "Цена: 4–5 млн ₽/т в год 1",
        "Предполагаемая доля рынка – 12% ▪ Инвестиции фонда – 30 млн ₽",
        "Лицензия On-premises – от 8 000 руб./чел. год",
        "На проектной мощности (Год 3, загрузка 70%) — выручка более 100 млн руб./год, "
        "EBITDA ≈ 25 млн руб./год",
    ],
)
def test_unqualified_or_bounded_values_not_computable(text):
    assert extract(text) == []
