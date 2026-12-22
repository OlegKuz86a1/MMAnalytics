"""P-09. Истечение срока, удаление и повторная индексация: ранее закрытые
данные не возвращаются через поиск и резервные копии."""

from __future__ import annotations

import time

import pytest

from osint_agent.privacy.gateway import AuthorizationDenied, GatewayConfig, PrivacyGateway
from osint_agent.privacy.masking import MaskMapStore, restore_text
from osint_agent.privacy.models import Actor, Inputs, ResourceVersion
from tests.privacy.conftest import CONTROL, DEAL_A, synthetic_config


def test_expired_map_blocks_restore(policy, analyst, rv):
    store = MaskMapStore(":memory:")
    gateway = PrivacyGateway(policy=policy, store=store, config=synthetic_config(ttl_seconds=1))
    prepared = gateway.prepare_payload(
        analyst, "local_generation", "local-main",
        Inputs(question=f"Контакт: {CONTROL['phone']}."), rv,
    )
    assert prepared.outcome == "allow_masked"
    masked = prepared.payload["question"]

    # Срок истёк, карта вычищена плановой очисткой.
    assert store.purge_expired(now=time.time() + 10_000) >= 1
    with pytest.raises(AuthorizationDenied) as e:
        gateway.restore_for_viewer(analyst, masked, prepared.mask_map_ref, rv)
    assert e.value.reason == "mask_map_expired"
    # Повторная индексация текста не возвращает значения: карта пуста.
    restored, unresolved = restore_text(masked, store, prepared.mask_map_ref)
    assert unresolved, "метка должна остаться неразрешённой"
    assert CONTROL["phone"] not in restored


def test_purged_data_not_in_backup_dump(tmp_path, policy, analyst, rv):
    path = tmp_path / "mask_maps.sqlite"
    store = MaskMapStore(path)
    gateway = PrivacyGateway(policy=policy, store=store, config=synthetic_config(ttl_seconds=60))
    prepared = gateway.prepare_payload(
        analyst, "local_generation", "local-main",
        Inputs(question=f"Ответственный {CONTROL['fio_full']}, тел. {CONTROL['phone']}."), rv,
    )
    # Файл хранилища — резервная копия карты: значения только в шифротексте.
    blob = path.read_bytes()
    assert CONTROL["phone"].encode() not in blob
    assert CONTROL["fio_full"].encode() not in blob

    # После отзыва сессии карта удаляется; запись перезаписана.
    assert store.revoke_scope(prepared.mask_map_ref) >= 1
    assert store.counts(prepared.mask_map_ref) == 0
