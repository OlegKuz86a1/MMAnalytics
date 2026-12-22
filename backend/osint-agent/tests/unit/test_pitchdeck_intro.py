from unittest.mock import AsyncMock

import httpx
import pytest

from osint_agent.pitchdeck import automatic as a
from osint_agent.pitchdeck.brief import read_brief
from osint_agent.pitchdeck.entities import _organization
from osint_agent.pitchdeck.intro import introductions
from osint_agent.pitchdeck.models import DeckAnalysis, Slide
from osint_agent.pitchdeck.report import refresh_brief

TEXT = (
    "www.spectra.example\nО предприятии\nАкционерное общество «Научно-производственное "
    "предприятие «Спектр» — компания, специализирующаяся на\nпроизводстве "
    "оптических датчиков для измерения толщины стекла. "
    "В линейке продукции компании представлены: датчики толщины, сканеры и другие устройства."
)
NAME = 'АО "НПП "СПЕКТР"'
INN = "7707083893"
OGRN = "1027700132195"


def deck():
    return DeckAnalysis(slides=[Slide(number=1, text="| | %%"), Slide(number=2, text=TEXT)])


async def test_separate_description_and_product_from_source():
    d = deck()
    c = AsyncMock()
    c.chat_json.side_effect = [
        dict(
            items=[
                dict(
                    field="description",
                    source=2,
                    text="Команда выпускает оптические датчики для стекла.",
                ),
                dict(field="product", source=2, text="Датчики толщины, сканеры."),
            ]
        ),
        dict(accepted=[1, 2]),
        {"1": "supported", "2": "supported"},
    ]
    d.insights, issues = await read_brief(c, d.slides)
    assert not issues
    refresh_brief(d)
    desc, products = d.insights
    assert (desc.section, products.section) == ("description", "product")
    assert desc.slide == products.slide == 2
    assert products.text == "Датчики толщины, сканеры."
    assert all(x.evidence in " ".join(TEXT.split()) for x in d.insights)
    assert d.summary.text.startswith(desc.text)
    assert all(not _organization(x) for x in ["ВЫВОД", "Деньги", "Манометр"])


def test_no_language_fallback_after_abstention():
    d = deck()
    assert not refresh_brief(d).insights
    d.slides[1].text = "Клиент АО «Спектр» производит медицинское оборудование."
    assert not introductions(d.model_dump())
    d.slides[1].text = "АО «Спектр» не производит датчики, но планирует начать."
    assert not refresh_brief(d).insights


def checko(monkeypatch, second=False):
    factory = httpx.AsyncClient
    calls = []

    def handler(req):
        import json

        body = json.loads(req.content)
        assert "стекла" not in str(body)
        calls.append(req.url.path)
        hit = dict(ИНН=INN, ОГРН=OGRN, НаимСокр=NAME)
        if req.url.path.endswith("/search"):
            assert body["by"] == "name" and body["query"] == "Спектр"
            hits = [hit, dict(hit, ИНН="5905062274")] if second else [hit]
            data = dict(Записи=hits, ЗапВсего=len(hits))
        else:
            assert body["inn"] == INN
            data = dict(hit, Статус=dict(Код="001"))
        return httpx.Response(200, json=dict(meta=dict(status="ok"), data=data))

    monkeypatch.setattr(
        a.httpx, "AsyncClient", lambda **kw: factory(transport=httpx.MockTransport(handler), **kw)
    )
    return calls


@pytest.mark.asyncio
async def test_named_deck_with_unreachable_domain(monkeypatch):
    calls = checko(monkeypatch)
    monkeypatch.setattr(
        a, "site_identity", AsyncMock(return_value=(set(), set(), {}, dict(pages=[], links=[])))
    )
    result = await a.resolve(deck().model_dump(), "key")
    assert result.identity["inn"] == INN and result.identity["domain"] == "spectra.example"
    assert result.deck_domain and result.slides == [2]
    assert len(calls) == 2
    pages = [
        dict(
            text="АО НПП Спектр. Оптические датчики для лабораторий.",
            provider="tavily_search",
            url="https://spectra.example/",
        )
    ]
    monkeypatch.setattr(a, "indexed_pages", AsyncMock(return_value=pages))
    model = AsyncMock()
    model.chat_json.return_value = dict(
        products=[dict(ru="Оптические датчики", en="optical sensors", quote="Оптические датчики")]
    )
    products = await a.products(result, model, {"TAVILY_API_KEY": "hidden"})
    assert products[0]["status"] == "snippet"
    assert a.choose(products, refresh_brief(deck()).model_dump()) == products[0]
    pages[0]["text"] = "АО Другая компания. Оптические датчики для лабораторий."
    assert not await a.products(result, model, {"TAVILY_API_KEY": "hidden"})


@pytest.mark.asyncio
async def test_duplicate_legal_name(monkeypatch):
    calls = checko(monkeypatch, True)
    with pytest.raises(a.UnresolvedError, match="несколько"):
        await a.resolve(deck().model_dump(), "key")
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_same_name_conflicting_site(monkeypatch):
    checko(monkeypatch)
    monkeypatch.setattr(a, "site_identity", AsyncMock(return_value=({"5905062274"}, set(), {}, {})))
    with pytest.raises(a.UnresolvedError, match="расходятся"):
        await a.resolve(deck().model_dump(), "key")


@pytest.mark.asyncio
async def test_no_site_still_checks_registry(monkeypatch):
    checko(monkeypatch)
    d = deck()
    d.slides[1].text = TEXT.replace("www.spectra.example", "")
    found = await a.resolve(d.model_dump(), "key")
    assert found.identity["inn"] == INN and not found.identity["domain"]
