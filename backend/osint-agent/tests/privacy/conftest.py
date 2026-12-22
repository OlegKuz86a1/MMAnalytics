"""Фикстуры B0: синтетические словари фонда, актёры, шлюз, получатели.

Все значения искусственные и уникальные; внешние вызовы перехватываются
до сети (08_PRIVACY P6).
"""

from __future__ import annotations

import pytest

from osint_agent.privacy.gateway import GatewayConfig, PrivacyGateway
from osint_agent.privacy.journal import AuditJournal
from osint_agent.privacy.masking import MaskMapStore
from osint_agent.privacy.classification import NameRecord
from osint_agent.privacy.models import Actor, ResourceVersion
from osint_agent.privacy.policy import default_policy

FUND = "fund-test"
DEAL_A = "deal-A"
DEAL_B = "deal-B"

# Контрольные строки: существуют только в этом тесте; их появление у
# получателя или в журнале блокирует сдачу.
CONTROL = {
    "fio_full": "Иванов Аркадий Петрович",
    "fio_declined": "Иванову Аркадию Петровичу",
    "fio_other": "Иванов Борис Аркадьевич",
    "phone": "+7 913 555-01-02",
    "email": "arkady.ivanov@synthetic-mail.test",
    "passport": "4510 №012345",
    "snils": "123-456-789 00",
    "card": "4111 1111 1111 2222",
    "account": "40817810000009999999",
    "person_inn": "771234567890",
    "company_inn": "7707083893",
    "closed_term": "криоэлектронный модулятор ТД-7",
    "company": "Криосферика",
    "doc": "П-120",
    "deal_id": "D-2024-11",
    "city": "Томск",
    "geo2": "Новосибирск",
    "title": "единственный директор",
}


def synthetic_config(**overrides) -> GatewayConfig:
    cfg = GatewayConfig(
        name_records=(
            NameRecord("person:ivanov-ap", "Иванов Аркадий Петрович", "Иванов", "Аркадий", "Петрович"),
            NameRecord("person:ivanov-ba", "Иванов Борис Аркадьевич", "Иванов", "Борис", "Аркадьевич"),
            NameRecord("person:smirnova-ee", "Смирнова Елена Евгеньевна", "Смирнова", "Елена", "Евгеньевна"),
        ),
        closed_terms=("криоэлектронный модулятор ТД-7", "рецептура покрытия КС-40"),
        geo_terms=("Томск", "Новосибирск"),
        position_titles=("единственный директор", "генеральный директор"),
        company_terms=("Криосферика", "Датчик-Сервис"),
        doc_refs=("П-120",),
        ttl_seconds=1800,
    )
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


@pytest.fixture()
def policy():
    return default_policy()


@pytest.fixture()
def store():
    return MaskMapStore(":memory:")


@pytest.fixture()
def journal():
    return AuditJournal()


@pytest.fixture()
def gateway(policy, store, journal):
    return PrivacyGateway(policy=policy, store=store, journal=journal, config=synthetic_config())


@pytest.fixture()
def analyst() -> Actor:
    return Actor(
        name="analyst-1",
        fund=FUND,
        clearance=2,
        deals=frozenset({DEAL_A}),
        purposes=frozenset({"local_generation", "external_public_research", "registry_check"}),
    )


@pytest.fixture()
def fund_b_analyst() -> Actor:
    return Actor(
        name="analyst-fund-b",
        fund="fund-other",
        clearance=2,
        deals=frozenset({DEAL_B}),
        purposes=frozenset({"local_generation", "external_public_research"}),
    )


@pytest.fixture()
def viewer() -> Actor:
    return Actor(name="viewer-1", fund=FUND, clearance=1, deals=frozenset({DEAL_A}), purposes=frozenset({"local_generation"}))


@pytest.fixture()
def rv() -> ResourceVersion:
    return ResourceVersion(
        workspace_id=FUND,
        version_id="version-01",
        classification="confidential",
        deal_id=DEAL_A,
    )


@pytest.fixture()
def all_control_strings():
    return list(CONTROL.values())
