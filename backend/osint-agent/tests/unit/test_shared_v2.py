"""Private scheduling tests. Only synthetic evidence and mocked providers."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from osint_agent.pitchdeck import chapter_research as chapters
from osint_agent.pitchdeck import depth_chapters as depth
from osint_agent.pitchdeck import (
    identity_roles,
    proof_tools,
)
from osint_agent.pitchdeck import report_schedule as schedule


@pytest.fixture(autouse=True)
def unified(monkeypatch):
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v2")
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)
    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)


def test_one_evidence_set_per_version(monkeypatch):
    read = Mock(return_value=[{"text": "quote"}])
    monkeypatch.setattr(proof_tools, "_collect", read)
    data = {"intelligence": {"metrics": []}}
    with proof_tools.evidence_session():
        proof_tools.collect([], {}, data)[0].clear()
        data["agent_review"] = {"generated": "ignored"}
        assert proof_tools.collect([], {}, data) == [{"text": "quote"}]
        assert read.call_count == 1
        data["intelligence"]["metrics"].append({"value": 2})
        proof_tools.collect([], {}, data)
        proof_tools.collect([], {"ogrn": "other"}, data)
        assert read.call_count == 3
    with proof_tools.evidence_session():
        proof_tools.collect([], {"ogrn": "other"}, data)
        assert read.call_count == 4


async def test_names_separate_slides_and_projects(monkeypatch):
    read = Mock(return_value=[])
    monkeypatch.setattr(identity_roles, "tag", read)
    pages = [SimpleNamespace(number=1, text="Заявитель")]
    token = identity_roles.start_names(pages)
    try:
        await identity_roles.names_for(pages)
        await identity_roles.names_for(pages)
        assert read.call_count == 1
        pages[0].text = "Иная компания"
        await identity_roles.names_for(pages)
        assert read.call_count == 2
    finally:
        await identity_roles.finish_names(token)
    await identity_roles.names_for(pages)
    assert read.call_count == 3


async def test_prepared_sources_bound_to_profile(monkeypatch):
    fetch = AsyncMock(return_value={"product": {"refs": [{}]}})
    monkeypatch.setattr(chapters, "public_sources", fetch)
    async with schedule.search_window():
        schedule.prefetch({"ru": "насосы"})
        schedule.prefetch({"ru": "насосы"})
        await schedule.chapter_sources({"ru": "насосы"})
        assert fetch.await_count == 1
        await schedule.chapter_sources({"ru": "датчики"})
        assert fetch.await_count == 2


async def test_review_only_open_questions(monkeypatch):
    row = dict(text="Показатель", sources=[dict(quote="Измерение")], status="Заявление команды")
    ch = dict(
        id="market", checks=[dict(row, label="Размер", missing=False)], lines=[], title="Рынок"
    )
    data = dict(
        chapter_research=dict(
            approved={"market.c0": row},
            seal="ok",
            verification=dict(decisions={"market.c0": "yes"}),
            cross={"conflicts": [], "duplicates": []},
        )
    )
    assert depth.resolved(ch, data) == {1}
    ask = AsyncMock(return_value={})
    monkeypatch.setattr(depth.dp, "ask", ask)
    monkeypatch.setattr(depth, "context", lambda *args: [dict(text="Пример", kind="deck")])
    part = await depth.study(None, ch, [], data, {}, {})
    await depth.reconcile(
        None,
        [],
        data,
        {"chapters": [ch]},
        {},
        lambda _: None,
        {"computed": {}, "chapters": {"market": part}},
    )
    ask.assert_not_awaited()
    data["chapter_research"]["cross"]["conflicts"].append("market.c0")
    assert not depth.resolved(ch, data)
    data["chapter_research"]["cross"]["conflicts"].clear()
    ch["checks"][0]["sources"] = [dict(quote="Новая версия")]
    assert not depth.resolved(ch, data)
    ch["checks"][0]["sources"] = row["sources"]
    data["chapter_research"]["verification"]["decisions"]["market.c0"] = "partial"
    assert not depth.resolved(ch, data)


@pytest.mark.parametrize(
    "word,route",
    [
        ("датчики давления", "industrial"),
        ("программное обеспечение", "digital"),
        ("платформа для испытаний приборов", "general"),
        ("прочее", "general"),
    ],
)
def test_focus(word, route):
    assert chapters.focus_area({"ru": word}) == route


async def test_joint_science_and_web(monkeypatch):
    from osint_agent.market.providers.base import SearchPage
    from osint_agent.market.providers.openalex import OpenAlexProvider

    monkeypatch.setenv("MMA_DECK_AUTO", "1")
    monkeypatch.setenv("MMA_PUBLIC_OPENALEX_API_KEY", "test")
    started, science = asyncio.Event(), asyncio.Event()

    async def web(*args):
        started.set()
        await asyncio.wait_for(science.wait(), 1)
        return dict(status="empty", items=[], provider="web")

    async def papers(self, query, **kwargs):
        await asyncio.wait_for(started.wait(), 1)
        assert query == "pressure sensors"
        science.set()
        return SearchPage(items=[dict(id="https://openalex.org/W123", abstract="Test")])

    monkeypatch.setattr(chapters.disc.deep, "fetch", web)
    monkeypatch.setattr(OpenAlexProvider, "search", papers)
    monkeypatch.setattr(chapters, "passage", lambda *a: dict(url=a[-1]["url"], place="Study"))
    result = await chapters.public_sources(
        dict(ru="датчики давления", en="pressure sensors", brand="example"), {"EXA_API_KEY": "test"}
    )
    assert result["product"]["refs"][0]["place"] == "OpenAlex. Study"
    assert not result["traction"]["refs"]
    assert not result["business"]["refs"]


async def test_science_no_search_proxy_or_brand_leak(monkeypatch):
    from osint_agent.market.providers.base import SearchPage
    from osint_agent.market.providers.openalex import OpenAlexProvider

    proxy = Mock(side_effect=AssertionError("Proxy reserved for web searches"))
    lookup = AsyncMock(return_value=SearchPage(items=[]))
    monkeypatch.setattr(chapters.disc.v, "search_proxy", proxy)
    monkeypatch.setattr(OpenAlexProvider, "search", lookup)
    topic = SimpleNamespace(en="pressure sensors")
    assert await chapters.science(topic, {"brand": "Pressure"}, "test") == {}
    assert await chapters.science(topic, {}, "test")
    lookup.assert_awaited_once()
    proxy.assert_not_called()


def test_private_only(monkeypatch):
    assert schedule.unified()
    monkeypatch.setenv("MMA_DEMO_SPACE", "1")
    assert not schedule.enabled()
