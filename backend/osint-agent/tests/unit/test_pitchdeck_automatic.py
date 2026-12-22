from unittest.mock import AsyncMock

import httpx
import pytest

from osint_agent.api import pitchdeck as api
from osint_agent.pitchdeck import automatic as a
from osint_agent.pitchdeck import verification as v
from osint_agent.pitchdeck.models import DeckAnalysis, Slide
from osint_agent.pitchdeck.repository import PitchDeckRepository

P = v.PublicProfile(inn="7707083893", domain="example.org", ru="датчики", en="sensors")
ID = dict(
    inn=P.inn,
    company="ООО Спектр",
    legal_name="ООО Спектр",
    domain=P.domain,
    registry="https://checko.ru/",
)
PAIR = (ID, "1027700132195")
KEYS = dict(CHECKO_API_KEY="fake", EXA_API_KEY="fake", TAVILY_API_KEY="fake")


def report(text):
    return dict(slides=[dict(number=1, text=text)])


@pytest.mark.asyncio
async def test_resolve_site_rejects_mismatched_numbers(monkeypatch):
    site = AsyncMock(return_value=({P.inn}, {"1195958036482"}, {P.inn: "pdf"}, {}))
    monkeypatch.setattr(a, "site_identity", site)
    monkeypatch.setattr(a, "lookup", AsyncMock(return_value=PAIR))
    with pytest.raises(a.UnresolvedError):
        await a.resolve(report("Контакты https://example.org/"), "fake")
    site.return_value = ({P.inn}, {PAIR[1]}, {P.inn: "pdf#page=2"}, {})
    found = await a.resolve(report("Контакты https://example.org/"), "fake")
    assert found.identity["inn"] == P.inn and found.source == "pdf#page=2"


@pytest.mark.asyncio
async def test_reject_ambiguous(monkeypatch):
    async def lookup(client, key, kind, value):
        if value == P.inn:
            return PAIR
        return dict(ID, inn=value, company="ООО Радуга"), "1195958036482"

    monkeypatch.setattr(a, "lookup", lookup)
    with pytest.raises(a.UnresolvedError):
        await a.resolve(report("Спектр и Радуга ИНН 7707083893 ИНН 5905062274"), "fake")


def test_only_public_contacts():
    assert not a.domains(report("Контакты abc@gmail.com, pitch.pdf, t.me"))
    assert not any(a.identifiers("Объём 7707083893 ОГРН 1195958036483"))
    assert a.identifiers("ИНН 7707083893")[0] == {P.inn}


@pytest.mark.asyncio
async def test_registry_only_without_product(monkeypatch):
    monkeypatch.setattr(a, "lookup", AsyncMock(return_value=PAIR))
    monkeypatch.setattr(a, "products", AsyncMock(return_value=[]))
    monkeypatch.setattr(v, "finances", AsyncMock(return_value={"years": []}))
    monkeypatch.setattr(v, "cross_ids", AsyncMock(return_value=[]))
    search = AsyncMock()
    monkeypatch.setattr(v, "collect_public", search)
    result = await a.automatic(report("Спектр ИНН 7707083893"), KEYS, None)
    assert result["profile"]["inn"] == P.inn and result["alerts"]
    search.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("both", [False, True])
async def test_no_repeated_403_and_fallback(monkeypatch, both):
    calls = []

    def mock(request):
        calls.append(request.url.host)
        if both or request.url.host == "api.tavily.com":
            return httpx.Response(403, text="html")
        return httpx.Response(200, json={"results": []})

    factory = httpx.AsyncClient

    def client(**kw):
        assert kw.pop("proxy") == "http://127.0.0.1:8888"
        assert not kw["trust_env"]
        return factory(transport=httpx.MockTransport(mock), **kw)

    async def deep(topic, stage, *, keys, query):
        for lang in ["ru", "en", "ru"]:
            await query(lang, "test")
        return {}

    monkeypatch.setenv("MMA_DECK_SEARCH_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setattr(httpx, "AsyncClient", client)
    monkeypatch.setattr(v.deep, "run_deep", deep)
    out = await v.collect_public(P, ID, KEYS)
    assert calls.count("api.tavily.com") == 1 and calls.count("api.exa.ai") == (1 if both else 3)
    assert out["failures"] == ({"Exa": 403, "Tavily": 403} if both else {"Tavily": 403})


def test_proxy_off_and_no_insecure_remote(monkeypatch):
    monkeypatch.delenv("MMA_DECK_SEARCH_PROXY", raising=False)
    assert v.search_proxy() is None
    monkeypatch.setenv("MMA_DECK_SEARCH_PROXY", "http://proxy.example.org")
    with pytest.raises(ValueError):
        v.search_proxy()


@pytest.mark.asyncio
async def test_upload_schedules_check_and_resumes(tmp_path, monkeypatch):
    repo = PitchDeckRepository(tmp_path)
    aid = repo.create("sample.pdf", ".pdf", b"fixture")
    result = DeckAnalysis(slides=[Slide(number=1, text="Спектр")], report_version=2)
    monkeypatch.setattr(api, "auto_enabled", lambda: True)
    monkeypatch.setattr(api, "read_deck", lambda p: [])
    monkeypatch.setattr(api, "analyze_deck", AsyncMock(return_value=result))
    calls = []
    monkeypatch.setattr(api, "schedule_check", lambda repo, aid: calls.append(aid))
    await api.run_analysis(aid, repo, AsyncMock())
    assert calls == [aid] and repo.pending() == [aid]
    repo.job(aid, "checking")
    reopened = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(api, "get_repository", lambda: reopened)
    api.resume_checks()
    assert calls == [aid, aid]
    reopened.delete(aid)
    assert reopened.pending() == []


@pytest.mark.asyncio
async def test_too_specific_service_requires_independent_evidence_for_broadening():
    item = dict(ru="Доставка цветов", en="Flower delivery", quote="Круглосуточная доставка цветов")
    deck = dict(insights=[dict(section="product", text="Доставка заказов по городу")])
    model = AsyncMock()
    model.chat_json.return_value = {"ru": "Доставка", "en": "Delivery", "kind": "service"}
    updated = await a.common_service(item, deck, model)
    assert updated["ru"] == "доставка" and updated["quote"] == item["quote"]
    assert "по городу" not in model.chat_json.await_args.args[0]
    assert await a.common_service(dict(item, quote="Живые цветы"), deck, model) == dict(
        item, quote="Живые цветы"
    )
    model.reset_mock()
    deck["insights"][0]["text"] = "Доставка цветов на дом"
    assert await a.common_service(item, deck, model) == item
    model.chat_json.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("cue", ["Свяжитесь с нами", "Регистрация", "Юридический адрес"])
async def test_last_page_verified_details_when_ocr_joins_logo(monkeypatch, cue):
    lookup = AsyncMock(return_value=(dict(ID, domain=""), PAIR[1]))
    monkeypatch.setattr(a, "lookup", lookup)
    doc = report("@ИСПЕКТР")
    doc["slides"].append(dict(number=23, text=f'ООО «Спектр» {cue}\nИНН: {P.inn}'))
    found = await a.resolve(doc, "fake")
    assert found.slides == [23] and found.identity["inn"] == P.inn
    assert "Название и ИНН" in found.basis
    lookup.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("line", [
    "ООО «Другая» ИНН 7707083893",
    "Клиент ООО «Спектр» ИНН 7707083893",
    "ООО «Спектр» ИНН 7707083893 ОГРН 1195958036482",
    "ООО «Спектр» и ООО «Покупатель» ИНН 7707083893",
    "ООО «Спектр» ИНН 7707083893 ИНН 5905062274",
])
async def test_closing_contact_requires_exact_applicant(monkeypatch, line):
    monkeypatch.setattr(a, "lookup", AsyncMock(return_value=PAIR))
    doc = report("Новый прибор")
    doc["slides"].append(dict(number=8, text=line+" Свяжитесь с нами"))
    with pytest.raises(a.UnresolvedError):
        await a.resolve(doc, "fake")
