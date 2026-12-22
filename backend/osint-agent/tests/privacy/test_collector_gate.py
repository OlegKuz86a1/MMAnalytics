"""Функция допуска для research.collector агента А (задание B0; правки по
вердикту Astra, попытка 2).

Проверяются: конечный поставщик, цель, действительность участника,
привязка одноразового плана (участник, фонд, получатель, цель, срок,
текст), одновременное потребление и отзыв после согласования.
Безусловного разрешения не существует.
"""

from __future__ import annotations

import threading

from osint_agent.privacy.collector_gate import make_collector_gate
from osint_agent.privacy.gateway import PrivacyGateway
from osint_agent.privacy.masking import MaskMapStore
from osint_agent.privacy.models import Actor
from tests.privacy.conftest import CONTROL, DEAL_A, synthetic_config


def _actor(name: str = "collector-runner", fund: str = "fund-test", *, disabled: bool = False, purposes=None) -> Actor:
    return Actor(
        name=name,
        fund=fund,
        clearance=2,
        deals=frozenset({DEAL_A}),
        purposes=frozenset(purposes if purposes is not None else {"external_public_research", "registry_check"}),
        disabled=disabled,
    )


def _bound_gate(policy, plan_id="plan-1", text=None, actor=None, provider="cloud-public", purpose="external_public_research"):
    gate = make_collector_gate(policy, MaskMapStore(":memory:"), synthetic_config())
    gw = gate.__self__
    gw.approve_collector_plan(
        plan_id, text, actor=actor, provider_id=provider, purpose=purpose
    )
    return gate, gw


PUBLIC_QUESTION = "Какие данные обычно включают в протокол ресурсных испытаний?"


def test_gate_allows_only_bound_planned_text(policy):
    actor = _actor()
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    decision = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert decision.outcome == "allow_minimal"
    assert decision.reason == "collector_plan_one_shot"


def test_gate_rejects_disabled_actor_and_missing_purpose(policy):
    # Отключённый участник — отказ даже по согласованному плану (repro Astra).
    disabled = _actor(disabled=True)
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=disabled)
    d = gate(disabled, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d.outcome == "deny" and d.reason == "collector_actor_revoked"

    # Цель не выдана участнику.
    actor_no_purpose = _actor(purposes={"registry_check"})
    gate2, _ = _bound_gate(policy, plan_id="plan-2", text=PUBLIC_QUESTION, actor=actor_no_purpose)
    d2 = gate2(actor_no_purpose, plan_id="plan-2", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d2.outcome == "deny" and d2.reason == "collector_purpose_not_granted_to_actor"


def test_gate_plan_binding_actor_fund_provider_purpose(policy):
    actor = _actor(name="runner-1", fund="fund-test")
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    other_user = _actor(name="runner-2", fund="fund-test")
    other_fund = _actor(name="runner-1", fund="fund-other")
    # Другой участник того же фонда.
    d1 = gate(other_user, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d1.reason == "collector_plan_actor_mismatch"
    # Тот же логин в другом фонде.
    d2 = gate(other_fund, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d2.reason == "collector_plan_actor_mismatch"
    # Правильный участник, но другой получатель.
    d3 = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-backup", purpose="external_public_research")
    assert d3.outcome == "deny"
    # Правильный участник и получатель, но другая цель.
    d4 = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="registry_check")
    assert d4.reason == "collector_plan_target_mismatch"


def test_gate_plan_expiry(policy):
    actor = _actor()
    gate, gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    gw.approve_collector_plan(
        "plan-ttl", PUBLIC_QUESTION, actor=actor, provider_id="cloud-public",
        purpose="external_public_research", ttl_seconds=0,
    )
    d = gate(actor, plan_id="plan-ttl", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d.outcome == "deny" and d.reason == "collector_plan_expired"


def test_gate_concurrent_consumption_single_winner(policy):
    """Одновременное потребление: план может уйти только одному вызову."""
    actor = _actor()
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    results: list[str] = []

    def _consume():
        d = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
        results.append(d.outcome)

    threads = [threading.Thread(target=_consume) for _ in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert results.count("allow_minimal") == 1, results
    assert results.count("deny") == 5


def test_gate_unbound_plan_not_consumable(policy):
    """Незаполненный план нельзя потребить никем (fail-safe)."""
    gate = make_collector_gate(policy, MaskMapStore(":memory:"), synthetic_config())
    gate.__self__.approve_collector_plan("plan-0", PUBLIC_QUESTION)
    d = gate(_actor(), plan_id="plan-0", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d.outcome == "deny" and d.reason == "collector_plan_not_bound"


def test_gate_revoked_after_approval(policy):
    """Отзыв после согласования: актив согласован, участник отозван — отказ."""
    actor = _actor()
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    revoked = _actor(disabled=True)
    d = gate(revoked, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d.outcome == "deny" and d.reason == "collector_actor_revoked"
    # После снятия отзыва тот же участник может потребить свой план:
    # действительность проверяется на каждом вызове, план ещё не потрачен.
    d2 = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="external_public_research")
    assert d2.outcome == "allow_minimal"


def test_gate_rejects_changed_text(policy):
    actor = _actor()
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    changed = "Какие данные включают в протокол ресурсных испытаний? Компания Криосферика, тел. +7 913 555-01-02"
    d = gate(actor, plan_id="plan-1", text=changed, provider_id="cloud-public", purpose="external_public_research")
    assert d.outcome == "deny"
    assert d.reason == "collector_text_changed_new_plan_required"


def test_gate_rejects_unapproved_provider_and_purpose(policy):
    actor = _actor()
    gate, _gw = _bound_gate(policy, text=PUBLIC_QUESTION, actor=actor)
    d1 = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-backup", purpose="external_public_research")
    assert d1.outcome == "deny" and d1.reason == "collector_provider_not_external_approved"
    # Цель не выдана участнику — отказ раньше проверки маршрута.
    d2 = gate(actor, plan_id="plan-1", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="diagnostics")
    assert d2.outcome == "deny" and d2.reason == "collector_purpose_not_granted_to_actor"
    # Цель выдана участнику, но маршрут для неё не одобрен.
    actor_diag = _actor(purposes={"diagnostics"})
    gate3, _ = _bound_gate(policy, plan_id="plan-3", text=PUBLIC_QUESTION, actor=actor_diag, purpose="diagnostics")
    d3 = gate3(actor_diag, plan_id="plan-3", text=PUBLIC_QUESTION, provider_id="cloud-public", purpose="diagnostics")
    assert d3.outcome == "deny" and d3.reason == "collector_purpose_not_allowed"


def test_gate_rejects_closed_terms_and_requires_plan(policy):
    gate = make_collector_gate(policy, MaskMapStore(":memory:"), synthetic_config())
    closed = f"Результаты испытаний {CONTROL['closed_term']} в сделке {CONTROL['deal_id']}."
    actor = _actor()
    d = gate(actor, plan_id="missing", text=closed, provider_id="cloud-public", purpose="external_public_research")
    assert d.outcome == "deny" and d.reason == "collector_plan_missing"
    gate.__self__.approve_collector_plan("plan-4", closed, actor=actor, provider_id="cloud-public", purpose="external_public_research")
    d2 = gate(actor, plan_id="plan-4", text=closed, provider_id="cloud-public", purpose="external_public_research")
    assert d2.outcome == "deny"
    assert "forbidden_class" in d2.reason or d2.reason == "collector_text_ambiguous_identity"


def test_gate_never_unconditional(policy):
    """Повторно использованный план не даёт разрешения: план одноразовый."""
    actor = _actor()
    gate, _gw = _bound_gate(policy, text="Общедоступная статистика по отрасли за 2025 год.", actor=actor)
    d1 = gate(actor, plan_id="plan-1", text="Общедоступная статистика по отрасли за 2025 год.", provider_id="cloud-public", purpose="external_public_research")
    assert d1.outcome == "allow_minimal"
    d2 = gate(actor, plan_id="plan-1", text="Общедоступная статистика по отрасли за 2025 год.", provider_id="cloud-public", purpose="external_public_research")
    assert d2.outcome == "deny" and d2.reason == "collector_plan_missing"
