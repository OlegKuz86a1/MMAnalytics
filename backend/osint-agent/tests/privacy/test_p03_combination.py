"""P-03. Вопрос, история и фрагменты по отдельности безопасны, вместе
опознают проект: проверка итогового пакета отклоняет передачу.

Связка квазиидентификаторов считается по исходному пакету до замены
значений: город + должность + дата раунда (плюс редкая технология).
"""

from __future__ import annotations

from osint_agent.privacy.models import Inputs
from osint_agent.privacy.providers import cloud_provider_stub, local_provider_stub
from tests.privacy.conftest import CONTROL


def _quasi_parts():
    """Каждая часть по отдельности не раскрывает проект: ни одного
    запретного класса, только квазиидентификаторы в разных частях."""
    question = "Достаточно ли данных для оценки технологии?"
    history = (("user", f"Наш поставщик находится в {CONTROL['city']}."),)
    citations = (
        "Позиция в компании: единственный директор.",
        "Раунд привлечения инвестиций состоялся в марте 2026.",
    )
    return Inputs(question=question, history=history, citations=citations)


def test_combined_package_blocked_external(gateway, analyst, rv, all_control_strings):
    cloud = cloud_provider_stub()
    prepared = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", _quasi_parts(), rv)
    # Связка: город + должность + дата раунда = 3 > порога 2 (P2.4).
    assert prepared.outcome == "needs_review"
    assert prepared.decision.reason == "combination_reidentification_risk"
    assert prepared.payload is None
    assert cloud.calls() == 0


def test_parts_individually_allowed_local(gateway, analyst, rv):
    local = local_provider_stub()
    inputs = Inputs(
        question="Достаточно ли данных для оценки?",
        citations=(
            f"Источник: компания применяет {CONTROL['closed_term']}.",
            f"Позиция: {CONTROL['title']}.",
        ),
    )
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", inputs, rv)
    assert prepared.outcome == "allow_masked"
    gateway.send(prepared, local.transport(), actor=analyst, resource_version=rv)
    body = repr(local.captured[0].body)
    for secret in (CONTROL["closed_term"], CONTROL["title"]):
        assert secret not in body, "значение должно быть заменено меткой"
    assert "[ЗАКРЫТОЕ_" in body and "[ДОЛЖНОСТЬ_" in body


def test_quasi_threshold_boundary(gateway, analyst, rv):
    """Порог матрицы = 2: два квазиидентификатора проходят, три блокируются."""
    two = Inputs(question=f"Компания из {CONTROL['geo2']}. Раунд был 2026-03-01.")
    p2 = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", two, rv)
    assert p2.outcome == "allow_masked"
    three = Inputs(question=f"{CONTROL['title']} компании из {CONTROL['geo2']}. Раунд был 2026-03-01.")
    p3 = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", three, rv)
    assert p3.outcome == "needs_review"
