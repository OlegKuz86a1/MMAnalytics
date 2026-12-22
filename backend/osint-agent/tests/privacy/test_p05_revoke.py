"""P-05. Сотруднику отозвали доступ во время генерации: нет восстановления
имён, текста, источников, файла и результата в кеше."""

from __future__ import annotations

import pytest

from osint_agent.privacy.gateway import AuthorizationDenied
from osint_agent.privacy.models import Actor, Inputs
from osint_agent.privacy.providers import local_provider_stub
from tests.privacy.conftest import CONTROL, DEAL_A, FUND


def _text():
    return f"Согласование с {CONTROL['fio_full']} ({CONTROL['phone']}) по документу {CONTROL['doc']}."


def test_revoked_actor_loses_cache_and_restore(gateway, analyst, rv):
    local = local_provider_stub()
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=_text()), rv)
    assert prepared.outcome == "allow_masked"
    response = gateway.send(prepared, local.transport(), actor=analyst, resource_version=rv)

    # Генерация завершена, результат в кеше.
    assert gateway.cached_response(prepared, analyst, rv) == response

    # Отзыв доступа во время использования результата.
    revoked = Actor(name="analyst-1", fund=FUND, clearance=2, deals=frozenset({DEAL_A}), disabled=True)
    assert gateway.cached_response(prepared, revoked, rv) is None
    # Кеш-запись снята: даже возврат флага не resurrectит результат.
    restored_flag = Actor(name="analyst-1", fund=FUND, clearance=2, deals=frozenset({DEAL_A}))
    assert gateway.cached_response(prepared, restored_flag, rv) is None

    with pytest.raises(AuthorizationDenied) as e:
        gateway.restore_for_viewer(revoked, prepared.payload["question"], prepared.mask_map_ref, rv)
    assert e.value.reason == "actor_revoked"
    # Имена не возвращаются и после снятия отзыва: карта сессии аннулирована.
    with pytest.raises(AuthorizationDenied):
        gateway.restore_for_viewer(analyst, prepared.payload["question"], prepared.mask_map_ref, rv)


def test_no_restore_of_sources_and_text_after_revoke(gateway, analyst, rv):
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=_text()), rv)
    masked = prepared.payload["question"]
    revoked = Actor(name="analyst-1", fund=FUND, clearance=2, deals=frozenset({DEAL_A}), disabled=True)
    with pytest.raises(AuthorizationDenied):
        gateway.restore_for_viewer(revoked, masked, prepared.mask_map_ref, rv)
    # Метки в тексте остаются метками: текст без прав не восстанавливается.
    assert "[ФИО_" in masked
    assert CONTROL["fio_full"] not in masked
