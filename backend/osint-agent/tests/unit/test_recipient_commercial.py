from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import commercial as c, recipient as r

INN = "7707083893"
NAME = 'ООО "Тестовый пример"'
OGRN = "1027700132195"


def docs(*texts):
    return [dict(name=f"doc-{n}", pages=[dict(number=1, text=t)]) for n, t in enumerate(texts)]


def registry(monkeypatch, active=True):
    data = {
        "ИНН": INN,
        "ОГРН": OGRN,
        "НаимСокр": NAME,
        "Статус": {"Код": "001" if active else "002"},
        "Руковод": [{"ФИО": "Иванов Иван Петрович"}],
    }
    reg = AsyncMock(return_value={"data": data})
    monkeypatch.setattr(r.russian, "registry", reg)
    return reg


@pytest.mark.asyncio
async def test_explicit_recipient_in_attachment(monkeypatch):
    registry(monkeypatch)
    files = docs("Производитель ООО «Пример один»", f"Получатель инвестиций — {NAME}, ИНН {INN}")
    z = await r.assess(files, {"profile": {"inn": INN}}, "test")
    assert z["state"] == "named" and z["inn"] == INN
    assert z["sources"][0]["file"] == "doc-1"
    assert z["sources"][1]["url"].endswith(OGRN)
    mismatch = await r.assess(files, {"profile": {"inn": "123"}}, "test")
    assert mismatch["state"] == "review" and "другое юрлицо" in mismatch["text"]


@pytest.mark.asyncio
async def test_no_assumption_from_partnership_or_negative(monkeypatch):
    reg = registry(monkeypatch)
    z = await r.assess(
        docs(f"Ожидания от партнерства. {NAME} не привлекает инвестиции."), {}, "test"
    )
    assert z["state"] == "unknown"
    reg.assert_not_called()


@pytest.mark.asyncio
async def test_director_is_a_lead_not_a_deal(monkeypatch):
    registry(monkeypatch)
    check = dict(company=NAME, profile=dict(inn=INN))
    files = docs("Команда. Иванов Иван Петрович, директор")
    result = await r.assess(files, check, "test")
    assert result["candidate"]["inn"] == INN and result["state"] == "unknown"
    registry(monkeypatch, False)
    assert not (await r.assess(files, check, "test"))["candidate"]


@pytest.mark.asyncio
async def test_recipient_name_and_id_conflict(monkeypatch):
    registry(monkeypatch)
    for files in [
        docs("Получатель инвестиций ООО «Другой проект», ИНН " + INN),
        docs("Получатель инвестиций ИНН " + INN, "Получатель инвестиций ИНН 1234567890"),
    ]:
        result = await r.assess(files, None, "test")
        assert result["state"] == "review" and "inn" not in result


@pytest.mark.asyncio
async def test_name_only_search_requires_unique_current_match(monkeypatch):
    registry(monkeypatch)
    hits, _ = r.signals(docs(f"{NAME} привлекает инвестиции"))
    monkeypatch.setattr(r.registry_match, "search", AsyncMock(return_value={INN: NAME}))
    assert (await r.match(None, "test", hits))[0]["inn"] == INN
    monkeypatch.setattr(
        r.registry_match, "search", AsyncMock(return_value={INN: NAME, "123": NAME})
    )
    assert not await r.match(None, "test", hits)


def test_comparison_needs_all_evidence():
    facts = {k: dict(state="same") for k in c.AXES}
    assert c.classify(facts) == "direct"
    assert c.classify(facts, True) == "review"
    for k in c.AXES:
        assert c.classify({key: v for key, v in facts.items() if key != k}) != "direct"
    facts["business"]["state"] = "different"
    assert c.classify(facts) == "review"


def test_region_and_delivery_guards():
    assert not c.admissible("region", "рынок России", "Офис компании в России")
    assert not c.admissible("region", "рынок России", "Клиенты компании в Казахстане")
    assert c.admissible("region", "рынок РФ", "Поставка клиентам в России")
    assert not c.admissible("business", "Аренда", "Продажа приборов")
    assert c.admissible("business", "Лицензия", "Покупка лицензии")
    assert not c.extract(
        {"product": {"s": True, "p": 1, "state": "same"}}, [{"quote": "A"}], [{"quote": "B"}]
    )


@pytest.mark.asyncio
async def test_no_mixing_two_products_or_unsupported_vote():
    class Model:
        n = 0

        async def chat_json(self, *a, **kw):
            self.n += 1
            if self.n == 1:
                return dict(
                    product=dict(p=1, s=1, state="same"),
                    buyers=dict(p=1, s=2, state="same"),
                    business=dict(p=1, s=1, state="same"),
                )
            return dict(product="same", business="unknown", buyers="same")

    refs = [
        dict(quote="Продажа систем", url="https://test.com/a"),
        dict(quote="Клиент завода", url="https://test.com/b"),
    ]
    result = await c.compare(Model(), "test.com", {}, refs, [dict(quote="Продажа систем")])
    assert list(result) == ["product"]
