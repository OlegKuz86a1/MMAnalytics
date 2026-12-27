"""One real request shape per provider. The transport is synthetic."""

import base64
import json

import httpx
import pytest

from osint_agent.pitchdeck import automatic, checkpoints, discovery, verification
from osint_agent.research import deep, search_routes, search_session


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)
    for name in ("CHECKO", "EXA", "TAVILY", "YANDEX"):
        monkeypatch.setenv(f"MMA_DECK_{name}_API_KEY", f"test-{name}")
    monkeypatch.setenv("MMA_DECK_YANDEX_FOLDER_ID", "test-folder")
    monkeypatch.setenv("MMA_DECK_SEARCH_PROVIDER", "yandex")
    monkeypatch.setenv("MMA_DECK_SEARCH_PROXY", "http://127.0.0.1:8888")
    calls = []

    original = httpx.AsyncClient.post

    async def post(client, url, **kwargs):
        if client.base_url.host == "test":
            return await original(client, url, **kwargs)
        calls.append((url, kwargs))
        if "yandex.net/" in url:
            xml = """<yandexsearch><doc><url>https://example.ru/product</url>
                     <title>Каталог</title><passages><passage>Приборы <hlword>давления</hlword>
                     для производства</passage></passages></doc></yandexsearch>"""
            return httpx.Response(200, json={"rawData": base64.b64encode(xml.encode()).decode()})
        return httpx.Response(200, json={"results": []})

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return calls


async def test_yandex_keys_and_xml_per_region(configured):
    keys = verification.credentials()
    assert keys["CHECKO_API_KEY"] == "test-CHECKO"
    assert not keys["EXA_API_KEY"] and not keys["TAVILY_API_KEY"]
    assert verification.search_proxy() is None
    with search_session.session():
        for lang in ("ru", "ru_exa", "en"):
            page = await deep.fetch(None, keys, lang, "приборы давления")
            assert page["provider"] == "yandex_search"
            assert "Приборы давления" in page["items"][0]["passage"]
            assert "test-" not in json.dumps(page)
    assert [kw["json"]["query"]["searchType"] for _, kw in configured] == [
        "SEARCH_TYPE_RU",
        "SEARCH_TYPE_COM",
    ]
    for url, kw in configured:
        assert url == "https://searchapi.api.cloud.yandex.net/v2/web/search"
        assert kw["headers"]["Authorization"] == "Api-Key test-YANDEX"
        assert kw["json"]["folderId"] == "test-folder"
        assert kw["follow_redirects"] is False


async def test_yandex_fails_closed(configured, monkeypatch):
    for query in ("Тестов Иван Петрович", "контакт test@example.com"):
        assert not (await deep.fetch(None, verification.credentials(), "ru", query))["items"]
    monkeypatch.delenv("MMA_DECK_YANDEX_FOLDER_ID")
    assert not search_routes.web(verification.credentials())
    assert not search_routes.corporate(verification.credentials())
    assert not configured
    monkeypatch.setenv("MMA_DECK_SEARCH_PROVIDER", "unknown")
    with pytest.raises(ValueError):
        verification.credentials()


async def test_yandex_no_fallback_or_repeated_billing_failure(configured, monkeypatch):
    async def denied(client, url, **kwargs):
        configured.append(url)
        return httpx.Response(402)

    monkeypatch.setattr(httpx.AsyncClient, "post", denied)
    with search_session.session():
        for query in ("рынок приборов", "заказчики приборов"):
            page = await deep.fetch(None, verification.credentials(), "ru", query)
            assert page["error_code"] == "payment_required"
    assert len(configured) == 1 and "yandex.net/" in configured[0]


@pytest.mark.parametrize("provider", ["exa", "tavily", "yandex"])
async def test_only_selected_provider_for_registry_and_market(configured, monkeypatch, provider):
    monkeypatch.setenv("MMA_DECK_SEARCH_PROVIDER", provider)
    keys = verification.credentials()
    assert search_routes.web(keys)
    assert search_routes.corporate(keys).get(provider.upper() + "_API_KEY")
    await automatic.indexed_pages("example.ru", keys)
    pages = await discovery.lookup(discovery.Topic(ru="приборы", en="instruments"), keys)
    assert all(r["provider"] == provider + "_search" for _, r in pages)
    assert len(configured) == 7
    assert all(provider in url for url, _ in configured)


def test_separate_checkpoints(configured, tmp_path, monkeypatch):
    keys = set()
    for name in ("auto", "yandex", "exa", "tavily"):
        monkeypatch.setenv("MMA_DECK_SEARCH_PROVIDER", name)
        keys.add(checkpoints.Journal(tmp_path, 1, "doc", "qwen4").scope)
    assert len(keys) == 4


async def test_openalex_without_web_search(monkeypatch):
    from osint_agent.pitchdeck import chapter_research as chapters

    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v2")
    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)
    monkeypatch.setenv("MMA_DECK_AUTO", "1")
    monkeypatch.setenv("MMA_PUBLIC_OPENALEX_API_KEY", "test")

    async def article(topic, profile, key):
        return dict(provider="OpenAlex", ref={"url": "https://openalex.org/W123"})

    async def unexpected(*args):
        pytest.fail("No web search with missing credentials")

    monkeypatch.setattr(chapters, "science", article)
    monkeypatch.setattr(deep, "fetch", unexpected)
    rows = await chapters.public_sources({"ru": "насосы", "en": "pumps"}, {})
    assert rows["product"]["refs"] == [{"url": "https://openalex.org/W123"}]


async def test_search_snippet_never_substitutes_for_original(monkeypatch):
    import asyncio

    from osint_agent.pitchdeck import chapter_research as chapters

    calls = []

    async def read(url, domain):
        calls.append(domain)
        if domain == "empty.ru":
            return {"status": "unavailable"}
        return dict(status="read", pages=["Только текст публикации"], url=url)

    monkeypatch.setattr(chapters.disc.industry_reader, "read", read)
    items = [
        dict(url="https://" + host + "/a", passage="Описание поисковика")
        for host in ("localhost", "startup.ru", "empty.ru", "empty.ru", "buyer.ru", "late.ru")
    ]
    docs = await chapters.read_hits(items, {"domain": "startup.ru"}, asyncio.Semaphore(2))
    assert set(calls) == {"empty.ru", "buyer.ru"}
    assert [doc["document_text"] for doc in docs] == ["Только текст публикации"]


@pytest.mark.parametrize("provider", ["exa", "tavily", "yandex"])
async def test_fixed_comparison_batch(configured, monkeypatch, provider):
    from scripts import compare_deck_search as compare

    monkeypatch.setenv("MMA_DECK_SEARCH_PROVIDER", provider)
    assert compare.plan("exa", 12)["batch"] == compare.plan(provider, 12)["batch"]
    assert configured == []
    result = await compare.run(compare.plan(provider, 2))
    assert len(configured) == len(result["rows"]) == 2
    assert "test-" not in json.dumps(result)
    if provider == "yandex":
        assert result["rows"][0]["urls"] == ["https://example.ru/product"]


async def test_ui_choice_persists_without_secrets_or_leakage(configured, monkeypatch, tmp_path):
    import asyncio
    from io import BytesIO

    from docx import Document

    from osint_agent import analysis_profile
    from osint_agent.api import pitchdeck
    from osint_agent.main import create_app
    from osint_agent.pitchdeck.llm import LocalTextClient
    from osint_agent.pitchdeck.repository import PitchDeckRepository

    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)
    monkeypatch.setenv("MMA_DECK_SEARCH_PROVIDER", "auto")
    repo = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(pitchdeck, "_repository", repo)
    monkeypatch.setattr(
        pitchdeck,
        "build_client",
        lambda: LocalTextClient(
            "http://127.0.0.1:8090/v1",
            "qwen4",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"data": [{"id": "qwen4"}]})
            ),
        ),
    )
    seen = []

    async def read(aid, repository, client, raws):
        seen.append(search_routes.mode())
        await client.aclose()

    monkeypatch.setattr(pitchdeck, "_extract", read)
    doc = Document()
    doc.add_paragraph("Проверка настройки")
    out = BytesIO()
    doc.save(out)
    files = {"files": ("test.docx", out.getvalue())}
    folders = []

    async def check(folder):
        with analysis_profile.scope(folder):
            await asyncio.sleep(0)
            return search_routes.mode()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/v1/pitchdeck/"
    ) as c:
        settings = (await c.get("projects/settings")).json()
        assert settings["providers"]["YANDEX"] and "test-" not in json.dumps(settings)
        for name in search_routes.PROVIDERS:
            res = await c.post("projects", files=files, data={"search_provider": name})
            assert res.status_code == 202
            aid = res.json()["id"]
            await asyncio.sleep(0)
            folder = repo.folder(aid)
            folders.append(folder)
            assert (folder / search_routes.FILE).read_text() == json.dumps(name)
            assert (await c.get(f"analyses/{aid}")).json()["search_provider"] == name
        assert seen == list(search_routes.PROVIDERS)
        assert await asyncio.gather(*(check(f) for f in folders)) == seen
        assert search_routes.mode() == "auto"
        monkeypatch.delenv("MMA_DECK_YANDEX_FOLDER_ID")
        assert not (await c.get("projects/settings")).json()["providers"]["YANDEX"]
        for name, status in (("bad", 422), ("yandex", 503)):
            res = await c.post("projects", files=files, data={"search_provider": name})
            assert res.status_code == status
    with analysis_profile.scope(folders[-1]):
        assert not search_routes.web(verification.credentials())
