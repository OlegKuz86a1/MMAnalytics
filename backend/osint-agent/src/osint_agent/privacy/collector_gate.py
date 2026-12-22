"""Функция допуска для research.collector агента А (задание B0, п. «Передать А»).

Требования задания: проверять конечного поставщика, задачу (цель),
обезличенный текст и разрешённые открытые термины. Для изменённого текста
нужен новый план и новая проверка. Безусловного разрешения не существует —
каждый вызов перепроверяется, а одноразовый план не переиспользуется.

Интеграция со стороны А (после приёмки):

    from osint_agent.privacy.collector_gate import make_collector_gate

    gate = make_collector_gate(policy, store, config)
    decision = gate(actor, plan_id="run-1", text=prepared_public_text,
                    provider_id="cloud-public", purpose="external_public_research")
    if decision.outcome not in ("allow_minimal", "allow_masked"):
        ...  # отказ: отправлять нельзя
"""

from __future__ import annotations

from typing import Callable

from osint_agent.privacy.gateway import GatewayConfig, PrivacyGateway
from osint_agent.privacy.journal import AuditJournal
from osint_agent.privacy.masking import MaskMapStore
from osint_agent.privacy.models import Actor, Decision
from osint_agent.privacy.policy import Policy


def make_collector_gate(
    policy: Policy,
    store: MaskMapStore,
    config: GatewayConfig | None = None,
    journal: AuditJournal | None = None,
) -> Callable[..., Decision]:
    """Возвращает функцию допуска: (actor, plan_id, text, provider_id, purpose) -> Decision."""
    gateway = PrivacyGateway(policy=policy, store=store, journal=journal, config=config or GatewayConfig())
    return gateway.check_collector_request
