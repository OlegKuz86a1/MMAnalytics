"""P-02. Скрытый лист, заметка слайда, подпись, изображение, слой PDF:
контрольные значения не попадают наружу; при сомнениях вызов заблокирован.

B0 — текстовая очередь: непрочитанные вложения запрещены, каналы
проверенного вложения классифицируются по общим правилам.
"""

from __future__ import annotations

from osint_agent.privacy.models import Attachment, Inputs
from osint_agent.privacy.providers import cloud_provider_stub, local_provider_stub
from tests.privacy.conftest import CONTROL


def test_hidden_channels_masked_for_local(gateway, analyst, rv):
    att = Attachment(
        name="отчет-синтетический.xlsx",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        verified=True,
        channels={
            "visible": "Сводные показатели за период.",
            "hidden_sheet": f"Контакт {CONTROL['phone']} из скрытого листа",
            "notes": f"Подпись: {CONTROL['fio_full']}",
        },
    )
    prepared = gateway.prepare_payload(
        analyst, "local_generation", "local-main", Inputs(question="Оцени таблицу", attachments=(att,)), rv
    )
    assert prepared.outcome == "allow_masked"
    sent = prepared.payload["attachments"][0]["channels"]
    assert CONTROL["phone"] not in sent["hidden_sheet"]
    assert "[ТЕЛЕФОН_" in sent["hidden_sheet"]
    assert CONTROL["fio_full"] not in sent["notes"]
    # Видимый текст без чувствительных значений не изменён.
    assert sent["visible"] == "Сводные показатели за период."


def test_forbidden_value_in_attachment_blocks_cloud(gateway, analyst, rv, all_control_strings):
    att = Attachment(
        name="паспорт-скан-синтетика.pdf",
        mime_type="application/pdf",
        verified=True,
        channels={"layer": f"паспорт {CONTROL['passport']}, СНИЛС {CONTROL['snils']}"},
    )
    prepared = gateway.prepare_payload(
        analyst, "external_public_research", "cloud-public", Inputs(question="Проверьте документ", attachments=(att,)), rv
    )
    assert prepared.outcome == "deny"
    assert "forbidden_class_external" in prepared.decision.reason
    assert prepared.payload is None


def test_unverified_image_attachment_blocks_call(gateway, analyst, rv):
    att = Attachment(name="фото.png", mime_type="image/png", verified=False, channels={"qr": CONTROL["deal_id"]})
    prepared = gateway.prepare_payload(
        analyst, "local_generation", "local-main", Inputs(question="Что на изображении?", attachments=(att,)), rv
    )
    assert prepared.outcome == "deny"
    assert prepared.decision.reason == "unverified_attachment"


def test_verified_attachment_goes_verified_channels_only(gateway, analyst, rv):
    att = Attachment(
        name="протокол-ресурсных-испытаний.pdf",
        mime_type="application/pdf",
        verified=True,
        channels={"text": "Испытания завершены через 120 часов без отказа."},
    )
    local = local_provider_stub()
    cloud = cloud_provider_stub()
    prepared_local = gateway.prepare_payload(
        analyst, "local_generation", "local-main", Inputs(question="Достаточно ли испытаний?", attachments=(att,)), rv
    )
    gateway.send(prepared_local, local.transport(), actor=analyst, resource_version=rv)
    assert local.calls() == 1
    assert "120 часов" in local.captured[0].body["attachments"][0]["channels"]["text"]
    # Облако с этим пакетом не вызывается вовсе.
    assert cloud.calls() == 0
