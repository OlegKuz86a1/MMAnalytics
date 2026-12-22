import json
from decimal import Decimal

import pytest

from osint_agent.pitchdeck import finance as f
from osint_agent.pitchdeck import finance_reader as reader


def deck(t="План выручки", ocr=False):
    return [dict(name="file.pdf", sha="123", size=5, pages=[dict(text=t, number=1, ocr=ocr)])]


def fact(metric, n, *, scope="проект", status="forecast", period="2027", currency="RUB"):
    return dict(
        metric=metric,
        amount=Decimal(n),
        currency=currency,
        value=str(n),
        scope=scope,
        status=status,
        period=period,
        sources=reader.relevant(deck()),
    )


def test_revenue_stress_and_actual_are_separate():
    data = f.assemble(
        deck(),
        [fact("revenue", 100), fact("expenses", 50), fact("revenue", 25, status="reported")],
        [],
        {},
    )
    assert "25%" in data["summary"]
    assert "30 ₽" in data["scenarios"][0]["result"]
    assert "120 ₽" in data["scenarios"][2]["result"]
    assert all(x["sources"] for x in data["scenarios"])
    assert "дата" in data["summary"].lower() or "дату" in data["summary"].lower()
    json.dumps(data)


@pytest.mark.parametrize(
    "change",
    [dict(period="2028"), dict(scope="партнёр"), dict(status="reported"), dict(currency="EUR")],
)
def test_unrelated_expenses_excluded(change):
    rows = [fact("revenue", 100), fact("expenses", 20, **change)]
    data = f.assemble(deck(), rows, [], {})
    assert "расходах" not in data["scenarios"][0]["result"]
    assert "общую прибыль" not in data["summary"]


def test_multiple_attachments_are_isolated():
    docs = deck() + [dict(deck()[0], name="other.pdf", sha="999")]
    b = fact("expenses", 10)
    b["sources"][0]["file"] = "other.pdf"
    data = f.assemble(docs, [fact("revenue", 120), b], [], {})
    assert "расходах" not in data["scenarios"][0]["result"]


def funding(metric, n, unit="RUB", scope="раунд"):
    return fact(metric, n, currency=unit, period="", scope=scope, status="assumption")


def test_equity_costs_and_return():
    data = f.assemble(deck(), [funding("stake", 20, "%"), funding("ask", 100)], [], {})
    assert "500 ₽" in data["scenarios"][0]["result"]
    assert "1 500 ₽" in data["scenarios"][2]["result"]


def test_loan_cost_is_based_on_drawn_balance():
    rows = [
        funding("ask", 100),
        funding("capex", 50),
        funding("working_capital", 50),
        funding("interest", 10, "%", "оборудование"),
        funding("interest", 10, "%", "оборотка"),
    ]
    data = f.assemble(deck(), rows, [], {})
    assert "7,5 ₽" in data["scenarios"][1]["result"]
    assert "10 ₽" in data["scenarios"][2]["result"]


def test_pre_money_is_conditional():
    doc = deck("Прямые инвестиции 10 000 Инвестиции руб. 30 000 Оценка pre-money руб.")
    report = f.assemble(doc, [], [], {})
    assert "25%" in report["scenarios"][1]["result"]


def test_operating_budget():
    rows = [funding("ask", 100), funding("working_capital", 100)]
    assert "Дефицит 20 ₽" in f.assemble(deck(), rows, [], {})["scenarios"][2]["result"]


def test_cost_comparison_verifies_sign():
    doc = deck(
        "руб./км Собственные силы руб./км Эффективность\\nЕжегодный 120,00 100,00 15,0".replace(
            "\\n", "\n"
        )
    )
    item = f.assemble(doc, [], [], {})["blocks"][1]["items"][0]
    assert item["value"] == "Дороже на 20%" and item["status"] == "conflict"


def test_reject_synthetic_share_from_spending_pie():
    row = funding("stake", 25, "%")
    row["sources"][0]["quote"] = "План расходов на персонал 25%"
    result = f.assemble(deck(), [funding("ask", 100)], [row], {})
    assert "Оценка после вложения" not in str(result)


def test_no_fabricated_claims_or_ocr_numbers(tmp_path):
    doc = deck("Инвестиционный запрос — 50 млн руб.", True)
    result = f.assemble(
        doc,
        [],
        [],
        {"unit": dict(observation="Команда зарабатывает", question="Каков прогноз в 300 рублей?")},
    )
    assert not result["scenarios"]
    assert "300" not in str(result) and "зарабатывает" not in str(result)
    fake = tmp_path / "file.pdf"
    fake.write_bytes(b"bad")
    assert not f.tables([fake], doc)
    with pytest.raises(ValueError):
        f.comparison(result, doc, dict(source_sha256="wrong"))


@pytest.mark.parametrize("value", ["5 млн руб.", "25 млн долл.", "25 тыс. руб.", "-25 млн руб."])
def test_source_is_required_for_amount_currency_and_scale(value):
    row = dict(
        metric="revenue", value=value, ref=1, scope="проект", status="forecast", period="2025"
    )
    assert reader.candidate(row, reader.relevant(deck("План 2025 25 млн руб."))) is None


def test_ambiguity_and_missing_amount():
    doc = deck(
        "Целевые показатели 2024–2025. Выручка суммарно 2025–2026. "
        "Запрашиваемый объем инвестиций: Предлагаемый формат: заём."
    )
    out = f.assemble(doc, [], [], {})
    assert out["blocks"][0]["items"][0]["status"] == "conflict"
    assert out["blocks"][2]["items"][0]["status"] == "missing"


def test_cannot_infer_return_when_terms_conflict():
    rows = [funding("ask", 100), funding("ask", 110), funding("stake", 20, "%")]
    report = f.assemble(deck(), rows, [], {})
    assert not any("Вернуть" in x["title"] for x in report["scenarios"])


def test_orders_required_for_target_are_conditional():
    report = f.assemble(deck("12 млн ₽ SOM Доход в первый год (2024)"), [], [], {})
    row = report["blocks"][1]["items"][0]
    assert "10 заказов — 1 200 000 ₽" in row["value"]
    assert row["status"] == "calculated" and "условное" in row["detail"]


def test_service_payback_is_not_fund_return():
    doc = deck("Целевой горизонт окупаемости единицы парка в сервисной модели 1,5 года")
    out = f.assemble(doc, [], [], {})
    assert "5,56%" in out["scenarios"][0]["result"]
    assert "8,33%" in out["scenarios"][2]["result"]
    assert "без оценки дохода фонда" in out["scenarios"][1]["check"]


def test_previous_investment_does_not_determine_new_round():
    doc = deck("• 10 млн руб. вложено в проект\n• Выручка по проекту — 2 млн руб.")
    report = f.assemble(doc, [], [], {})
    assert "10 млн" in report["blocks"][0]["items"][0]["value"]
    assert not report["blocks"][2]["items"]
    assert not any("Вернуть" in x["title"] for x in report["scenarios"])


def test_separate_multiyear_sales_channels():
    doc = deck(
        "Выручка\n3 млн руб. - от продаж в СНГ\n5 млн руб. - от продаж на внешнем рынке\n"
        "Расчет произведен на период 2024-2027. С учетом целей роста."
    )
    report = f.assemble(doc, [], [], {})
    first, second = report["blocks"][0]["items"][:2]
    assert "СНГ" in first["label"] and first["status"] == second["status"] == "forecast"
    assert "2024–2027" in first["detail"]
    assert not any("8 млн" in x["value"] for x in report["blocks"][0]["items"])
