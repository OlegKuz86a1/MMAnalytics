from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import automatic as match
from osint_agent.pitchdeck import deck_rivals, team_search
from osint_agent.pitchdeck import registry_match as registry

INN = "7707083893"
ALT = "5905062274"
PERSON = "Петров Сергей Александрович"


def fake_registry(monkeypatch, twins=False):
    async def lookup(client, key, inn):
        return {
            "data": {
                "ИНН": inn,
                "ОГРН": "1027700132195" if inn == INN else "1195958036482",
                "НаимСокр": 'ООО "СЕВЕР ЛАБ"' if inn == INN or twins else 'ООО "СЕВЕР БИЗНЕС"',
                "Руковод": [{"ФИО": PERSON}],
                "Статус": {"Код": "117" if inn == INN else "001", "Наим": "Статус из реестра"},
            }
        }

    monkeypatch.setattr(registry.russian, "registry", lookup)
    monkeypatch.setattr(
        registry,
        "search",
        AsyncMock(
            return_value={
                INN: 'ООО "СЕВЕР ЛАБ"',
                ALT: 'ООО "СЕВЕР ЛАБ"' if twins else 'ООО "СЕВЕР БИЗНЕС"',
            }
        ),
    )


async def test_logo_and_chief_are_both_required(monkeypatch):
    fake_registry(monkeypatch)
    doc = {"slides": [dict(number=1, text="Датчики и измерители параметров · прототип")]}
    assert await registry.corroborate(None, "", doc) is None
    doc["_cover_ocr"] = PERSON + ", директор"
    assert await registry.corroborate(None, "", doc) is None
    doc["_cover_ocr"] += "\nСЕВЕР\n. XY ЛАБ"
    linked = await registry.corroborate(None, "", doc)
    assert linked.identity["inn"] == INN and not linked.identity["registry_record"]["active"]


async def test_team_and_maker_on_different_slides(monkeypatch):
    fake_registry(monkeypatch)
    doc = {
        "slides": [
            dict(number=1, text="Сергей Петров Генеральный директор\n«SENSORS»"),
            dict(number=4, text="Команда SENSORS\n" + PERSON),
            dict(number=18, text='Производитель Компания, страна ООО "Север Лаб", РФ'),
        ]
    }
    assert team_search.signals(doc)[0] == "SENSORS"
    linked = await registry.corroborate(None, "", doc)
    assert linked.slides == [4, 18] and linked.identity["inn"] == INN
    fake_registry(monkeypatch, True)
    with pytest.raises(match.UnresolvedError):
        await registry.corroborate(None, "", doc)
    doc["slides"][-1]["text"] = 'Конкуренты. Производитель ООО "Север Лаб"'
    assert not registry.company_hints(doc)


async def test_rival_names_require_verbatim_slide_and_exclude_self():
    model = AsyncMock()
    model.chat_json.return_value = {
        "items": [{"id": 1, "name": word} for word in ("Пример", "Второй", "Второй", "Придуманный")]
    }
    result = await deck_rivals.extract(
        [
            {
                "name": "test.pdf",
                "pages": [
                    {"number": 1, "text": "Пример"},
                    {"number": 8, "text": "Конкуренты · Пример и Второй"},
                ],
            }
        ],
        model,
    )
    assert [(r["name"], r["part"]) for r in result] == [("Второй", 8)]
