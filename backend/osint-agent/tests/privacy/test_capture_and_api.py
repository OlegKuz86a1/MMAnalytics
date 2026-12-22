"""Фиксация фактического исходящего запроса (P6) + FastAPI mount/unmount.

Тестовый получатель перехватывает запрос после сериализации: тело,
адрес, заголовки. Свидетельство — обезличенный файл в tests/privacy/evidence.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from osint_agent.privacy.api import MountContext, mount, unmount
from osint_agent.privacy.models import Actor, Inputs, ResourceVersion
from osint_agent.privacy.providers import cloud_provider_stub, local_provider_stub
from tests.privacy.conftest import CONTROL, DEAL_A, FUND


# --- тестовое приложение ---------------------------------------------------------

def _make_app(gateway, actor_holder):
    app = FastAPI()
    container = {"app": app}

    def resolve_actor(request: Request) -> Actor:
        # Актёр из контекста сервера, не из тела запроса.
        return actor_holder["actor"]

    def resolve_resource(version_id: str):
        # Книга ресурсов сервера: классификация не берётся из запроса.
        if version_id == "version-01":
            return ResourceVersion(workspace_id=FUND, version_id=version_id, classification="confidential", deal_id=DEAL_A)
        return None

    ctx = MountContext(gateway=gateway, resolve_actor=resolve_actor, resolve_resource=resolve_resource)
    mount(container, ctx)
    return app, container


def test_api_mount_authorize_prepare_restore(gateway, analyst, rv):
    holder = {"actor": analyst}
    app, container = _make_app(gateway, holder)
    client = TestClient(app)

    body = {
        "action": "chat",
        "resource_version": {
            "workspace_id": FUND, "version_id": "version-01",
            "classification": "restricted", "deal_id": DEAL_A,  # попытка самоназначить доступ
        },
    }
    # Сервер берёт ресурс из своей книги (классификация не повышается клиентом).
    r = client.post("/api/v2/privacy/authorize", json=body)
    assert r.status_code in (200, 403)

    prepared_body = {
        "purpose": "local_generation",
        "provider_id": "local-main",
        "resource_version": {"workspace_id": FUND, "version_id": "version-01", "deal_id": DEAL_A},
        "question": f"Сводка по {CONTROL['company']}, контакт {CONTROL['phone']}.",
    }
    r2 = client.post("/api/v2/privacy/prepare", json=prepared_body)
    assert r2.status_code == 200
    data = r2.json()
    assert data["outcome"] == "allow_masked"
    assert CONTROL["phone"] not in (data["payload_preview"] or "")

    masked_preview = data["payload_preview"]
    ref = data["mask_map_ref"]
    r3 = client.post("/api/v2/privacy/restore", json={
        "masked_text": masked_preview,
        "mask_map_ref": ref,
        "resource_version": {"workspace_id": FUND, "version_id": "version-01", "deal_id": DEAL_A},
    })
    assert r3.status_code == 200
    assert CONTROL["phone"] in r3.json()["text"]

    # Чужой пользователь не восстанавливает.
    holder["actor"] = Actor(name="intruder", fund="fund-other", clearance=3, purposes=frozenset({"local_generation"}))
    r4 = client.post("/api/v2/privacy/restore", json={
        "masked_text": masked_preview,
        "mask_map_ref": ref,
        "resource_version": {"workspace_id": FUND, "version_id": "version-01", "deal_id": DEAL_A},
    })
    assert r4.status_code == 403

    # Очистка маршрутов.
    unmount(container)
    r5 = client.post("/api/v2/privacy/prepare", json=prepared_body)
    assert r5.status_code == 404


# --- перехват фактического запроса и свидетельство --------------------------------

def test_outbound_capture_evidence(gateway, analyst, rv, tmp_path):
    text = (
        f"{CONTROL['fio_full']} (тел. {CONTROL['phone']}, {CONTROL['title']} в {CONTROL['city']}):"
        f" {CONTROL['company']} заявляет ресурс 1 000 часов, протокол {CONTROL['doc']} фиксирует"
        f" 120 часов, транш 25 млн, сделка {CONTROL['deal_id']}."
    )
    local = local_provider_stub()
    cloud = cloud_provider_stub()

    prepared_local = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    assert prepared_local.outcome == "allow_masked"
    gateway.send(prepared_local, local.transport(), actor=analyst, resource_version=rv)

    prepared_cloud = gateway.prepare_payload(analyst, "external_public_research", "cloud-public", Inputs(question=text), rv)
    cloud_sent = prepared_cloud.decision.allowed
    if cloud_sent:
        gateway.send(prepared_cloud, cloud.transport(), actor=analyst, resource_version=rv)

    all_secrets = [
        CONTROL["fio_full"], CONTROL["fio_other"], CONTROL["phone"], CONTROL["email"],
        CONTROL["passport"], CONTROL["snils"], CONTROL["card"], CONTROL["account"],
        CONTROL["person_inn"], CONTROL["closed_term"],
    ]
    local_leaks = [s for s in all_secrets if local.find_leak([s])]
    cloud_leaks = [s for s in all_secrets if cloud.find_leak([s])] if cloud_sent else []

    evidence = {
        "synthetic": True,
        "local_recipient": {
            "endpoint": local.captured[0].endpoint if local.calls() else None,
            "body_question": local.captured[0].body["question"] if local.calls() else None,
            "leaked_control_strings": local_leaks,
        },
        "cloud_recipient": {
            "endpoint": cloud.captured[0].endpoint if cloud.calls() else None,
            "calls": cloud.calls(),
            "denied_reason": None if cloud_sent else prepared_cloud.decision.reason,
            "leaked_control_strings": cloud_leaks,
        },
        "journal_events": len(gateway.journal().all()),
    }
    out_dir = Path(__file__).parent / "evidence"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "b0_outbound.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

    # Утечка контрольной строки блокирует сдачу.
    assert not local_leaks, f"утечка к локальному получателю: {local_leaks}"
    assert not cloud_leaks, f"утечка к облачному получателю: {cloud_leaks}"
    assert local.calls() == 1
