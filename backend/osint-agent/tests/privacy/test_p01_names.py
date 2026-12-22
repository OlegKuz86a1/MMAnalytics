"""P-01. Инициалы, падежи, два однофамильца: разные лица не склеены,
имена отсутствуют в фактическом запросе получателя."""

from __future__ import annotations

import re

from osint_agent.privacy.models import Inputs
from osint_agent.privacy.providers import cloud_provider_stub, local_provider_stub
from tests.privacy.conftest import CONTROL


def test_declensions_merge_to_one_person(gateway, analyst, rv):
    text = f"{CONTROL['fio_full']} подписал протокол. Ранее {CONTROL['fio_declined']} сообщал о планах."
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    assert prepared.outcome == "allow_masked"
    q = prepared.payload["question"]
    assert "Иванов" not in q and "Аркадий" not in q
    # Оба склонения заменены одной меткой одной личности.
    tokens = re.findall(r"\[ФИО_\d+\]", q)
    assert len(tokens) == 2
    assert tokens[0] == tokens[1]


def test_two_same_surname_people_not_merged(gateway, analyst, rv):
    text = (
        f"Встречу провёл {CONTROL['fio_full']}, замечания передал {CONTROL['fio_other']}."
        f" Контакты: {CONTROL['phone']}."
    )
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    assert prepared.outcome == "allow_masked"
    q = prepared.payload["question"]
    assert "Иванов" not in q
    tokens = [t for t in ("[ФИО_1]", "[ФИО_2]") if t in q]
    assert len(tokens) == 2, "однофамильцы должны получить разные метки"

    # Восстановление возвращает каждого своего человека.
    restored = gateway.restore_for_viewer(analyst, q, prepared.mask_map_ref, rv)
    assert CONTROL["fio_full"] in restored and CONTROL["fio_other"] in restored


def test_ambiguous_surname_not_merged(gateway, analyst, rv):
    # Голая фамилия без имени/инициала: двух однофамельцев в словаре — не объединять.
    text = "Замечания передал Иванов. Подпись ставил Иванов."
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    q = prepared.payload["question"]
    assert "Иванов" not in q
    assert prepared.decision.field_counts.get("person_name") == 2
    # Каждое неоднозначное упоминание получило отдельную метку.
    tokens = re.findall(r"\[ФИО_\d+\]", q)
    assert len(tokens) == 2
    assert tokens[0] != tokens[1]


def test_names_absent_from_actual_recipient(gateway, analyst, rv, all_control_strings):
    text = (
        f"{CONTROL['fio_full']} ({CONTROL['title']}, {CONTROL['city']}) сообщил:"
        f" {CONTROL['company']} заявляет ресурс 1 000 часов."
    )
    local = local_provider_stub()
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    gateway.send(prepared, local.transport(), actor=analyst, resource_version=rv)
    assert local.calls() == 1
    leaked = [c for c in all_control_strings if local.find_leak([c])]
    # Персональные имена не уходят и локальному получателю (замена ролями).
    assert not local.find_leak([CONTROL["fio_full"], CONTROL["fio_other"], CONTROL["title"]])


def test_initials_match_person(gateway, analyst, rv):
    text = "Отчёт подготовил Иванов А. П. Дубль: Иванов А.П. в копии письма."
    prepared = gateway.prepare_payload(analyst, "local_generation", "local-main", Inputs(question=text), rv)
    q = prepared.payload["question"]
    assert "Иванов" not in q
    # Инициалы и фамилия одного человека — одна метка.
    assert q.count("[ФИО_1]") == 2
