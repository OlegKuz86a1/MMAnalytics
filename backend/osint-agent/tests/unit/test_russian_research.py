import asyncio
import uuid
from datetime import date

import pytest

from osint_agent.api import research
from osint_agent.research import russian as ru
from osint_agent.research import service

INN = "9715426731"
BUYER = "7740000076"


def identity():
    return ru.identify(
        INN,
        {
            "data": {
                "ИНН": INN,
                "ОГРН": "1234567890123",
                "НаимСокр": 'ООО "Пример"',
                "Статус": {"Код": "001"},
                "Контакты": {"ВебСайт": "https://sample.example"},
            }
        },
    )


@pytest.mark.parametrize(
    "inn", ["0000000000", "9715426730", "123456789012", "../../../x", "", None]
)
def test_reject_invalid_legal_inn(inn):
    assert not ru.legal(inn)


def test_identity():
    assert identity()["domain"] == "sample.example"
    for inn, status in [(BUYER, "001"), (INN, "000")]:
        with pytest.raises(ru.IdentityError):
            ru.identify(
                INN, {"data": {"ИНН": inn, "ОГРН": "1234567890123", "Статус": {"Код": status}}}
            )


def test_product_must_exist_in_domain_source():
    i = identity()
    pages = [
        dict(
            url="https://sample.example/catalog",
            text="Завод производит силовые кабели для линий передачи.",
        )
    ]
    good = dict(ru="силовые кабели", en="power cables", quote="производит силовые кабели")
    assert len(ru.supported(i, pages, [good, good])) == 1
    assert not ru.supported(
        i, pages, [dict(good, quote="производит оптику"), dict(good, ru="телефоны")]
    )
    assert not ru.supported(i, [dict(pages[0], url="https://sample.example.evil.ru")], [good])


def test_supplier_customer_period_and_subject():
    row = dict(
        РегНомер="1",
        Дата="2026-03-03",
        Постав=[{"ИНН": INN}],
        Заказ={"ИНН": BUYER},
        Объекты=[{"Наим": "Кабели силовые"}],
        СтрЕИС="https://zakupki.gov.ru/card/1",
    )
    rows = [
        row,
        row,
        dict(row, РегНомер="2"),
        dict(row, РегНомер="3", Дата="2019-03-01"),
        dict(row, РегНомер="4", Объекты=[{"Наим": "Отопление здания"}]),
        dict(row, РегНомер="5", Постав=[{"ИНН": BUYER}]),
        dict(row, РегНомер="6", Дата="2030-01-01"),
        dict(row, РегНомер="7", Заказ={"ИНН": INN}),
        dict(row, РегНомер="8", СтрЕИС="https://zakupki.gov.ru.example/1"),
    ]
    result = ru.purchases(
        INN,
        "силовые кабели",
        {"44": {"company": {"ИНН": INN}, "data": {"Записи": rows}}, "223": None},
        date(2026, 12, 16),
    )
    assert (result["buyers"], result["repeat"], result["recent"], len(result["items"])) == (
        1,
        1,
        2,
        3,
    )
    assert result["checked"]["223"] is None


def test_filter_adjacent_products():
    assert not ru.overlap("гидрораспределители", "гидроприводы и гидравлика")
    assert not ru.overlap(
        "услуги мобильной связи", "мобильные устройства и услуги фиксированной связи"
    )
    assert ru.overlap("услуги мобильной связи", "Услуги сотовой связи")
    t = ru.make_topic(identity(), dict(ru="услуги мобильной связи", en="mobile communication"))
    assert not ru.supplier(
        t,
        dict(
            url="https://other.ru/",
            host="other.ru",
            title="Производитель",
            quote="Оборудование для усиления мобильной связи",
        ),
    )


@pytest.mark.asyncio
async def test_job_uses_public_inn_only(tmp_path, monkeypatch):
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.setenv("MMA_PUBLIC_LIVE", "1")
    monkeypatch.setattr(
        research, "credentials", lambda: {"CHECKO_API_KEY": "test", "TAVILY_API_KEY": "test"}
    )
    monkeypatch.setattr(research, "jobs", {})
    t = ru.make_topic(identity(), dict(ru="силовые кабели", en="power cables"))

    async def run(inn, stage, *, keys, requested):
        assert inn == INN and requested is None
        stage("registry")
        return t, dict(ru=t.ru)

    monkeypatch.setattr(ru, "run_inn", run)
    rid = uuid.uuid4()
    await research.create(research.Start(topic="inn-" + INN), rid, legacy=True)
    await asyncio.gather(*research.tasks)
    assert (await research.status(rid))["report"]["ru"] == t.ru
    assert service.topics()[ru.key_for(t)].inn == INN
    assert (await research.catalog())[0]["versions"] == [rid.hex]


def test_product_keys_separate():
    t = ru.make_topic(identity(), dict(ru="кабели", en="cables"))
    assert (
        len(
            {
                ru.key_for(t),
                ru.key_for(t.model_copy(update={"ru": "фильтры"})),
                ru.key_for(t.model_copy(update={"inn": BUYER})),
            }
        )
        == 3
    )


def test_subproduct_uses_server_version_and_scope(monkeypatch, tmp_path):
    from fastapi import HTTPException

    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    items = [dict(ru="матрасы", en="mattresses"), dict(ru="кровати", en="beds")]
    topic = ru.make_topic(identity(), items[0])
    ru.remember(topic)
    rid = uuid.uuid4().hex
    service.save(ru.key_for(topic), rid, dict(deep=dict(identity=identity(), products=items)))
    other, choices = research.resolve_product("product-" + rid + "-1")
    assert other.ru == "кровати" and choices == items
    with pytest.raises(HTTPException):
        research.resolve_product("product-" + rid + "-3")
    monkeypatch.setenv("MMA_PUBLIC_FUND", "fund-2")
    with pytest.raises(HTTPException):
        research.resolve_product("product-" + rid + "-1")


def test_named_candidate_not_from_unchecked_or_target():
    t = ru.make_topic(identity(), dict(ru="матрасы", en="mattresses"))
    source = dict(
        ref="S1",
        kind="competitor",
        status="matched",
        url="https://another.example/",
        quote="Компания Альфа производит матрасы. Компания Пример — покупатель.",
    )
    names = [dict(name=x, ref="S1") for x in ("Пример", "Альфа", "Бета")]
    assert [r["name"] for r in ru.leads(t, {"sources": [source]}, names)] == ["Альфа"]
    assert not ru.leads(t, {"sources": [dict(source, status="lead")]}, names)


@pytest.mark.asyncio
async def test_workspace_uses_registry_only_with_documents(tmp_path, monkeypatch):
    import httpx

    from osint_agent.main import create_app

    app = create_app()
    paths = app.openapi()["paths"]
    assert "/api/v1/pitchdeck/analyses/{analysis_id}/auto" in paths
    assert "/api/v1/pitchdeck/projects/{key}/report" in paths
    for name in ("companies", "counterparties", "persons", "graph"):
        assert not any(path.startswith("/api/v1/" + name) for path in paths)
    monkeypatch.setenv("MMA_PUBLIC_LIVE", "1")
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    saved = ru.make_topic(identity(), dict(ru="силовые кабели", en="power cables"))
    monkeypatch.setattr(
        research,
        "topics",
        lambda: {"saved": saved, "open": service.Topic(ru="кабели", en="cables")},
    )

    def unexpected():
        raise AssertionError("Standalone verification must stop before getting credentials")

    monkeypatch.setattr(research, "credentials", unexpected)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        url = "/api/v2/research"
        catalog = (await client.get(url)).json()
        assert not catalog[0]["enabled"] and catalog[1]["enabled"]
        assert not any(t["allow_inn"] for t in catalog)
        for key in ("inn-" + INN, "saved", "product-" + "0" * 32 + "-0"):
            response = await client.post(
                url + "?legacy=true",
                json={"topic": key},
                headers={"Idempotency-Key": str(uuid.uuid4())},
            )
            assert response.status_code == 403
