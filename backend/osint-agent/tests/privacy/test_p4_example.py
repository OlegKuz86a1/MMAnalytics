"""Пример P4 приложения 08: учебное сообщение с именем руководителя,
телефоном, траншем, номером закрытой сделки и техническим результатом.

Локальная модель получает замаскированный пакет с сохранёнными
показателями; внешняя модель пакет не получает.
"""

from __future__ import annotations

from osint_agent.privacy.models import Inputs
from osint_agent.privacy.providers import cloud_provider_stub, local_provider_stub
from tests.privacy.conftest import CONTROL


def _p4_text():
    return (
        f"Руководитель проекта {CONTROL['fio_full']} (тел. {CONTROL['phone']}) сообщил:"
        f" компания {CONTROL['company']} заявляет ресурс 1 000 часов, транш 25 млн рублей,"
        f" сделка {CONTROL['deal_id']}; протокол {CONTROL['doc']} фиксирует 120 часов."
        f" Какое ограничение по ресурсу осталось?"
    )


def test_local_model_gets_masked_example(gateway, analyst, rv):
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=_p4_text()), rv)
    assert prepared.outcome == "allow_masked"
    q = prepared.payload["question"]
    # Имена, телефон и транш для цели лишние — заменены.
    assert CONTROL["fio_full"] not in q and CONTROL["phone"] not in q
    assert "транш" not in q and CONTROL["deal_id"] not in q and CONTROL["company"] not in q
    assert "[ФИО_" in q and "[ТЕЛЕФОН_" in q and "[КОМПАНИЯ_" in q and "[ДОК_" in q
    # Проверку конкретных чисел выполняем локально: показатели сохранены.
    assert "1 000 часов" in q and "120 часов" in q

    local = local_provider_stub()
    gateway.send(prepared, local.transport(), actor=analyst, resource_version=rv)
    assert local.calls() == 1


def test_external_model_does_not_receive_this_package(gateway, analyst, rv):
    cloud = cloud_provider_stub()
    prepared = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", Inputs(question=_p4_text()), rv)
    # Пакет содержит классы, запрещённые наружу (условия сделки) и ссылки
    # на закрытую сделку — передача не состоялась.
    assert prepared.outcome in ("deny", "needs_review")
    assert prepared.payload is None
    assert cloud.calls() == 0

    # При отдельном разрешении наружу уходит только общий публичный вопрос.
    public = Inputs(question="Какие данные обычно включают в протокол ресурсных испытаний?")
    prepared_public = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", public, rv)
    assert prepared_public.outcome == "allow_masked"
    gateway.send(prepared_public, cloud.transport(), actor=analyst, resource_version=rv)
    assert cloud.calls() == 1
    assert CONTROL["company"] not in cloud.captured[0].raw_body
