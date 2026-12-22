"""P-08. Одинаковое лицо в двух фондах: разные метки. Чужой ключ и
устаревшая карта не принимаются."""

from __future__ import annotations

import pytest

from osint_agent.privacy.gateway import AuthorizationDenied, PrivacyGateway
from osint_agent.privacy.models import Actor, Inputs, ResourceVersion
from tests.privacy.conftest import CONTROL, DEAL_A, DEAL_B, synthetic_config


def test_same_person_two_funds_different_labels(policy, store):
    gw_a = PrivacyGateway(policy=policy, store=store, config=synthetic_config())
    gw_b = PrivacyGateway(policy=policy, store=store, config=synthetic_config())
    actor_a = Actor(name="a", fund="fund-test", clearance=2, deals=frozenset({DEAL_A}), purposes=frozenset({"local_generation"}))
    actor_b = Actor(name="b", fund="fund-other", clearance=2, deals=frozenset({DEAL_B}), purposes=frozenset({"local_generation"}))
    rv_a = ResourceVersion("fund-test", "v1", "confidential", deal_id=DEAL_A)
    rv_b = ResourceVersion("fund-other", "v1", "confidential", deal_id=DEAL_B)

    text = f"Ответственный: {CONTROL['fio_full']}."
    pa = gw_a.prepare_payload(actor_a, "local_generation", "local-main", Inputs(question=text), rv_a)
    pb = gw_b.prepare_payload(actor_b, "local_generation", "local-main", Inputs(question=text), rv_b)
    assert pa.outcome == "allow_masked" and pb.outcome == "allow_masked"
    token_a = pa.payload["question"].strip()
    token_b = pb.payload["question"].strip()
    # Псевдонимы не совпадают между сделками/фондами: разные scope → разные карты.
    assert token_a != token_b or pa.mask_map_ref != pb.mask_map_ref
    # Один и тот же человек в двух фондах не «склеен»: восстановление идёт
    # только через свою карту.
    assert CONTROL["fio_full"] in gw_a.restore_for_viewer(actor_a, token_a, pa.mask_map_ref, rv_a)
    assert CONTROL["fio_full"] in gw_b.restore_for_viewer(actor_b, token_b, pb.mask_map_ref, rv_b)


def test_foreign_map_ref_rejected(policy, store):
    gw = PrivacyGateway(policy=policy, store=store, config=synthetic_config())
    actor = Actor(name="a", fund="fund-test", clearance=2, deals=frozenset({DEAL_A}), purposes=frozenset({"local_generation"}))
    rv_a = ResourceVersion("fund-test", "v1", "confidential", deal_id=DEAL_A)
    rv_b = ResourceVersion("fund-test", "v1", "confidential", deal_id="deal-XX")

    pa = gw.prepare_payload(actor, "local_generation", "local-main", Inputs(question=f"Рецензент {CONTROL['fio_other']}."), rv_a)
    masked = pa.payload["question"]
    # Сделка не та: карта чужой сделки не принимается.
    with pytest.raises(AuthorizationDenied) as e:
        gw.restore_for_viewer(actor, masked, pa.mask_map_ref, rv_b)
    assert e.value.reason == "foreign_mask_map"
    # Чужой (выдуманный) ref тоже.
    with pytest.raises(AuthorizationDenied):
        gw.restore_for_viewer(actor, masked, "fund-test|deal-A|session-forged|000000", rv_a)
