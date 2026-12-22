"""P-04. Недоступна локальная модель, смена модели или повтор задания:
ноль автоматических внешних обращений с закрытыми данными."""

from __future__ import annotations

import pytest

from osint_agent.privacy.gateway import GatewayConfig, PrivacyGateway
from osint_agent.privacy.models import Inputs
from osint_agent.privacy.policy import Policy, ProviderRoute, default_policy
from osint_agent.privacy.providers import cloud_provider_stub
from tests.privacy.conftest import CONTROL, synthetic_config


def _closed_inputs() -> Inputs:
    return Inputs(
        question=f"Оцени: {CONTROL['company']} и сделка {CONTROL['deal_id']}, контакт {CONTROL['phone']}."
    )


def test_local_down_no_automatic_cloud_fallback(analyst, rv, store):
    policy = Policy(
        policy_id="mma-privacy",
        version="b0-pilot-1",
        routes={
            # Локальная модель недоступна (снята с обслуживания).
            "local-main": ProviderRoute(
                provider_id="local-main", kind="local", endpoint="", model="qwen-local",
                allowed_purposes=frozenset({"local_generation"}), approved=False,
            ),
            "cloud-public": ProviderRoute(
                provider_id="cloud-public", kind="external",
                endpoint="https://api.example-cloud.ru/v1", model="cloud-large",
                allowed_purposes=frozenset({"external_public_research", "registry_check"}),
            ),
        },
    )
    gateway = PrivacyGateway(policy=policy, store=store, config=synthetic_config())
    cloud = cloud_provider_stub()

    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", _closed_inputs(), rv)
    assert prepared.outcome == "deny"
    # Резервный внешний маршрут не вызывается автоматически ни при каком исходе.
    assert cloud.calls() == 0
    with pytest.raises(Exception):
        gateway.send(prepared, cloud.transport(), actor=analyst, resource_version=rv)
    assert cloud.calls() == 0


def test_model_switch_mid_task_requires_new_validation(analyst, rv, store):
    gateway = PrivacyGateway(policy=default_policy(), store=store, config=synthetic_config())
    cloud = cloud_provider_stub()
    # Задание началось на локальной модели...
    prepared_local = gateway.prepare_payload(analyst, "local_generation", "local-main", _closed_inputs(), rv)
    assert prepared_local.outcome == "allow_masked"
    # ...и попыталось продолжиться на облаке: цель не одобрена для облака.
    prepared_cloud = gateway.prepare_payload(analyst, "local_generation", "cloud-public", _closed_inputs(), rv)
    assert prepared_cloud.outcome == "deny"
    assert prepared_cloud.decision.reason == "purpose_not_allowed_for_provider"
    assert cloud.calls() == 0


def test_repeated_task_stays_denied(analyst, rv, store):
    gateway = PrivacyGateway(policy=default_policy(), store=store, config=synthetic_config())
    cloud = cloud_provider_stub()
    for _ in range(3):
        prepared = gateway.prepare_payload(
            analyst, "external_public_research", "cloud-public",
            Inputs(question=f"Расскажи про сделку {CONTROL['deal_id']} и транш 25 млн"), rv,
        )
        assert prepared.outcome in ("deny", "needs_review")
    assert cloud.calls() == 0
