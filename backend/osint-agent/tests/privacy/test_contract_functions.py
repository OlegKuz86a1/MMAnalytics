"""Контракт B0: authorize / prepare_payload / restore_for_viewer и отказные случаи."""

from __future__ import annotations

import pytest

from osint_agent.privacy.gateway import AuthorizationDenied, GatewayConfig, PrivacyGateway
from osint_agent.privacy.providers import cloud_provider_stub, local_provider_stub
from osint_agent.privacy.masking import MaskMapStore
from osint_agent.privacy.models import Actor, Inputs, ResourceVersion
from osint_agent.privacy.policy import Policy, PolicyUnavailableError, ProviderRoute
from tests.privacy.conftest import CONTROL, DEAL_A, FUND, synthetic_config


def _broken_policy_loader():
    def _load():
        raise RuntimeError("policy storage unavailable")
    return _load()


def test_authorize_returns_verified_scope(gateway, analyst, rv):
    scope = gateway.authorize(analyst, "chat", rv)
    assert scope.workspace_id == FUND
    assert scope.deal_id == DEAL_A
    assert scope.version_id == "version-01"


def test_authorize_denies_foreign_workspace(gateway, fund_b_analyst, rv):
    with pytest.raises(AuthorizationDenied) as e:
        gateway.authorize(fund_b_analyst, "chat", rv)
    assert e.value.reason == "workspace_mismatch"


def test_authorize_deal_not_assigned(gateway, analyst):
    rv_other = ResourceVersion(workspace_id=FUND, version_id="v-2", classification="confidential", deal_id="deal-XX")
    with pytest.raises(AuthorizationDenied) as e:
        gateway.authorize(analyst, "read", rv_other)
    assert e.value.reason == "deal_not_assigned"


def test_authorize_denies_low_clearance(gateway, viewer):
    rv_rest = ResourceVersion(workspace_id=FUND, version_id="v-3", classification="restricted", deal_id=DEAL_A)
    with pytest.raises(AuthorizationDenied) as e:
        gateway.authorize(viewer, "read", rv_rest)
    assert e.value.reason == "clearance_low"


def test_authorize_denies_revoked_and_unknown_action(gateway, analyst, rv):
    revoked = Actor(name="analyst-1", fund=FUND, clearance=2, deals=frozenset({DEAL_A}), disabled=True)
    with pytest.raises(AuthorizationDenied) as e:
        gateway.authorize(revoked, "read", rv)
    assert e.value.reason == "actor_revoked"
    with pytest.raises(AuthorizationDenied):
        gateway.authorize(analyst, "drop-table", rv)


def test_prepare_denies_unknown_provider(gateway, analyst, rv):
    prepared = gateway.prepare_payload(analyst, "local_generation", "mystery-cloud", Inputs(question="вопрос"), rv)
    assert prepared.outcome == "deny"
    assert prepared.decision.reason == "unknown_or_unapproved_provider"
    assert prepared.payload is None


def test_prepare_denies_when_policy_unavailable(store, analyst, rv):
    gateway = PrivacyGateway(policy=_broken_policy_loader, store=store, config=synthetic_config())
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question="вопрос"), rv)
    assert prepared.outcome == "deny"
    assert prepared.decision.reason == "policy_unavailable"
    with pytest.raises(PolicyUnavailableError):
        _ = gateway.policy


def test_prepare_denies_unverified_attachment(gateway, analyst, rv):
    from osint_agent.privacy.models import Attachment

    inputs = Inputs(
        question="Что в отчёте?",
        attachments=(Attachment(name="scan.pdf", mime_type="application/pdf", verified=False, channels={}),),
    )
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", inputs, rv)
    assert prepared.outcome == "deny"
    assert prepared.decision.reason == "unverified_attachment"


def test_prepare_denies_purpose_not_granted_to_actor(gateway, viewer, rv):
    prepared = gateway.prepare_payload(viewer, "external_public_research", "cloud-public", Inputs(question="вопрос"), rv)
    assert prepared.outcome == "deny"
    assert prepared.decision.reason == "purpose_not_granted_to_actor"


def test_prepare_denies_purpose_not_allowed_for_provider(gateway, analyst, rv):
    # Локальная модель не зарегистрирована для анализа изображений.
    prepared = gateway.prepare_payload(analyst, "image_analysis", "local-main", Inputs(question="вопрос"), rv)
    assert prepared.outcome == "deny"
    assert prepared.decision.reason == "purpose_not_allowed_for_provider"


def test_restore_requires_current_rights(gateway, analyst, viewer, rv):
    text = f"Контакт: {CONTROL['phone']} у {CONTROL['fio_full']}"
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    assert prepared.outcome == "allow_masked"
    ref = prepared.mask_map_ref
    masked = prepared.payload["question"]

    restored = gateway.restore_for_viewer(analyst, masked, ref, rv)
    assert CONTROL["phone"] in restored

    # Второй пользователь с меньшим допуском к той же сделке — восстанавливает тоже,
    # но чужой фонд не восстанавливает никогда.
    with pytest.raises(AuthorizationDenied):
        gateway.restore_for_viewer(
            Actor(name="x", fund="fund-other", clearance=3, deals=frozenset({DEAL_A}), purposes=frozenset({"local_generation"})),
            masked,
            ref,
            rv,
        )


def test_allow_masked_returns_payload_and_map_ref(gateway, analyst, rv):
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question="Сводка по рынку"), rv)
    assert prepared.outcome == "allow_masked"
    assert prepared.payload["question"] == "Сводка по рынку"
    assert prepared.mask_map_ref.startswith(FUND + "|" + DEAL_A + "|")
    assert prepared.policy.version == "b0-pilot-1"


def test_credentials_are_never_sent(policy, store, analyst, rv):
    """P1: пароли, ключи, токены, строки подключения — удалить из запроса."""
    gateway = PrivacyGateway(policy=policy, store=store, config=synthetic_config())
    local = local_provider_stub()
    cloud = cloud_provider_stub()
    inputs = Inputs(
        question="Проверь соединение.",
        tool_results=("api_key=SYNTH-KEY-abcdef123456; postgres://admin:p4ss@10.0.0.9/osint",),
    )
    pl = gateway.prepare_payload(analyst, "local_generation", "local-main", inputs, rv)
    assert pl.outcome == "deny"
    assert pl.decision.reason == "credentials_in_request"
    pc = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", inputs, rv)
    assert pc.outcome == "deny"
    with pytest.raises(Exception):
        gateway.send(pl, local.transport(), actor=analyst, resource_version=rv)
    with pytest.raises(Exception):
        gateway.send(pc, cloud.transport(), actor=analyst, resource_version=rv)
    assert local.calls() == 0 and cloud.calls() == 0


def test_policy_unavailable_blocks_external_call(store, analyst, rv):
    def broken_loader():
        raise RuntimeError("db down")
    gateway = PrivacyGateway(policy=broken_loader, store=store, config=synthetic_config())
    cloud = cloud_provider_stub()
    prepared = gateway.prepare_payload(
        analyst, "external_public_research", "cloud-public",
        Inputs(question="публичная статистика отрасли"), rv,
    )
    assert prepared.outcome == "deny"
    with pytest.raises(Exception):
        gateway.send(prepared, cloud.transport(), actor=analyst, resource_version=rv)
    assert cloud.calls() == 0
