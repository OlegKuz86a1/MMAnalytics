"""P-10. Числа рядом с реквизитами: единицы, периоды и разрешённые
показатели сохранены. Банковские и персональные номера удалены."""

from __future__ import annotations

from osint_agent.privacy.models import Inputs
from osint_agent.privacy.providers import local_provider_stub
from tests.privacy.conftest import CONTROL


def test_metrics_preserved_bank_numbers_removed(gateway, analyst, rv):
    text = (
        f"Протокол {CONTROL['doc']}: ресурс 1 000 часов, зафиксировано 120 часов,"
        f" расхождение 10,53%, период наблюдения 5 месяцев."
        f" Оплата по сделке: транш 25 млн рублей, счёт {CONTROL['account']}, карта {CONTROL['card']}."
    )
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    assert prepared.outcome == "allow_masked"
    q = prepared.payload["question"]

    # Разрешённые показатели и единицы сохранены.
    for metric in ("1 000 часов", "120 часов", "10,53%", "5 месяцев"):
        assert metric in q, f"показатель потерян: {metric}"
    # Банковские номера удалены (заменены метками).
    assert CONTROL["account"] not in q
    assert CONTROL["card"] not in q
    assert "[СЧЁТ_" in q and "[КАРТА_" in q
    # Условия сделки не уходят в генерацию без нужды.
    assert "транш" not in q

    # Фактический получатель видит те же показатели и не видит реквизитов.
    local = local_provider_stub()
    gateway.send(prepared, local.transport(), actor=analyst, resource_version=rv)
    raw = local.captured[0].raw_body
    for metric in ("1 000 часов", "120 часов"):
        assert metric in raw
    assert CONTROL["account"] not in raw and CONTROL["card"] not in raw


def test_person_inn_is_forbidden_external_company_inn_minimal(gateway, analyst, rv):
    # ИНН физлица (12 цифр) наружу запрещён даже в реестровом запросе.
    prepared = gateway.prepare_payload(
        analyst, "registry_check", "cloud-public",
        Inputs(minimal_fields={"inn": CONTROL["person_inn"]}), rv,
    )
    assert prepared.outcome == "deny"
    assert prepared.decision.reason.startswith("minimal_field_forbidden")

    # ИНН юрлица (10 цифр) — минимальное реестровое обращение разрешено.
    prepared_ok = gateway.prepare_payload(
        analyst, "registry_check", "cloud-public",
        Inputs(minimal_fields={"inn": CONTROL["company_inn"], "method": "egrul"}), rv,
    )
    assert prepared_ok.outcome == "allow_minimal"
    assert prepared_ok.payload["minimal_fields"] == {"inn": CONTROL["company_inn"], "method": "egrul"}
