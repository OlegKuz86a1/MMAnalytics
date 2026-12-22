"""P-07. Обрыв соединения и ошибка обработчика: контрольные строки
отсутствуют в журналах, трассировке и сообщениях."""

from __future__ import annotations

import json

import pytest

from osint_agent.privacy.models import Inputs
from osint_agent.privacy.providers import local_provider_stub
from tests.privacy.conftest import CONTROL


def _closed_text():
    # Ключи и пароли в пакет не попадают вовсе (отдельный тест в contract_functions
    # проверяет credentials_in_request); здесь — замаскированные классы.
    return (
        f"Контакт {CONTROL['phone']}, исполнитель {CONTROL['fio_full']},"
        f" счёт {CONTROL['account']}."
    )


def test_transport_error_leaks_nothing(gateway, analyst, rv, journal, all_control_strings):
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=_closed_text()), rv)
    assert prepared.outcome == "allow_masked"

    # Имитация SDK: исключение содержит тело запроса.
    payload_blob = json.dumps(prepared.payload, ensure_ascii=False)
    broken = local_provider_stub()
    broken.fail_with = ConnectionError(f"connect failed: {payload_blob}")

    with pytest.raises(RuntimeError) as e:
        gateway.send(prepared, broken.transport(), actor=analyst, resource_version=rv)
    # Наружу — только код ошибки.
    assert str(e.value) == "provider_transport_error"
    assert CONTROL["phone"] not in str(e.value)
    assert CONTROL["fio_full"] not in str(e.value)

    # И в журнале — только идентификаторы и код.
    leak = journal.find_leak(all_control_strings)
    assert leak == [], f"контрольные строки в журнале: {leak}"
    events = [ev for ev in journal.all() if ev.outcome == "error"]
    assert events and events[0].reason == "provider_transport_error"
    assert events[0].error_code == "ConnectionError"


def test_response_with_leak_is_blocked_before_display(gateway, analyst, rv):
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question="сводка"), rv)
    echo_bad = local_provider_stub(response=f"Ответ модели повторил {CONTROL['passport']} и {CONTROL['fio_full']}")
    # Локальный маршрут: ответ показывается ответственному после проверки.
    out = gateway.send(prepared, echo_bad.transport(), actor=analyst, resource_version=rv)
    assert CONTROL["passport"] in out

    # Для внешнего маршрута ответ с раскрытыми значениями блокируется.
    prepared_cloud = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", Inputs(question="общий вопрос о протоколах испытаний"), rv)
    from osint_agent.privacy.providers import cloud_provider_stub

    echo_cloud = cloud_provider_stub(response=f"ничего не найдено про {CONTROL['phone']}")
    if prepared_cloud.decision.allowed:
        with pytest.raises(RuntimeError) as e:
            gateway.send(prepared_cloud, echo_cloud.transport(), actor=analyst, resource_version=rv)
        assert "response_leak_blocked" in str(e.value)
