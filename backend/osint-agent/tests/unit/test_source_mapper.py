"""Public-source routing on synthetic input. No network or original presentation."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import (
    commercial,
    discovery,
    eis_market,
    market_lens,
    report_schedule,
    rival_categories,
    source_mapper,
    supply,
)

CATEGORY = {"ru": "датчики давления", "en": "pressure sensors"}
CHOICE = {"market": "association", "offer": "trials"}


def model(result):
    return SimpleNamespace(model="qwen4", chat_json=AsyncMock(return_value=result))


@pytest.fixture(autouse=True)
def scope(monkeypatch):
    async def inline(fn, *args):
        return fn(*args)

    monkeypatch.setattr(asyncio, "to_thread", inline)
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v3")
    monkeypatch.setenv("MMA_SOURCE_MAPPER", "1")
    monkeypatch.setenv("MMA_REPORT_OVERLAP_SOURCES", "1")
    monkeypatch.setenv("MMA_REPORT_PARALLELISM", "3")
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)
    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)


def test_closed_scope(monkeypatch):
    assert report_schedule.mapped()
    for setting in ("MMA_WORKSPACE_ENABLED", "MMA_DEMO_SPACE"):
        monkeypatch.setenv(setting, "1")
        assert not report_schedule.mapped()
        monkeypatch.delenv(setting)
    monkeypatch.delenv("MMA_SOURCE_MAPPER")
    assert not report_schedule.mapped()


@pytest.mark.asyncio
async def test_exact_category_only():
    chosen = model(CHOICE)
    plan = await source_mapper.prepare(
        dict(CATEGORY, quote="not_public", brand="private_brand"), chosen
    )
    assert plan["mode"] == "qwen4"
    assert "private_brand" not in str(chosen.chat_json.call_args)
    assert "not_public" not in str(chosen.chat_json.call_args)
    topic = discovery.Topic(**CATEGORY)
    initial = discovery.plan(topic)
    plan["targets"][0]["query"] = "https://invented.invalid/"
    queries = source_mapper.plan(topic, plan)
    assert (
        len(queries) == 8
        and queries[:6] == initial
        and all("invented" not in q for _, _, q in queries)
    )
    assert [q for q in queries if q[1] != "ru_exa"] == [q for q in initial if q[1] != "ru_exa"]
    assert sum(q not in initial for q in queries) == 2
    other = discovery.Topic(ru="мониторинг зданий", en="building monitoring")
    assert source_mapper.plan(other, plan) == discovery.plan(other)


@pytest.mark.asyncio
async def test_invalid_key_timeout_and_private_category():
    assert not source_mapper.routes(dict(CATEGORY, ru="почта test@example.org"), CHOICE)
    for result in ([], {}, dict(CHOICE, offer="visit https://invented.invalid")):
        plan = await source_mapper.prepare(CATEGORY, model(result))
        assert plan["mode"] == "standard" and not plan["targets"]
    failing = model(None)
    failing.chat_json.side_effect = TimeoutError
    assert (await source_mapper.prepare(CATEGORY, failing))["mode"] == "standard"
    assert await source_mapper.prepare({}, model(CHOICE)) is None


@pytest.mark.asyncio
async def test_search_keeps_core_and_only_adds_uncovered_routes(monkeypatch):
    topic = discovery.Topic(**CATEGORY)
    plan = await source_mapper.prepare(CATEGORY, model(CHOICE))
    sent = []

    async def lookup(c, keys, provider, q):
        sent.append(q)
        if "испытаний" in q:
            return dict(items=[], status="ok", provider="test")
        return dict(items=[{"url": "https://example.org/public"}], status="ok", provider="test")

    monkeypatch.setattr(discovery.deep, "fetch", lookup)
    monkeypatch.setattr(discovery, "industry_data", lambda *args: [])
    monkeypatch.setattr(discovery, "read_public", AsyncMock(return_value=[]))
    _, pages, _ = await discovery.public_material(CATEGORY, {}, plan)
    assert len(sent) == 8
    assert all(query in sent for _, _, query in discovery.plan(topic))
    assert len(pages) == 8
    stats = source_mapper.account(
        plan, pages, [{"kind": "offer", "url": "https://example.org/public"}]
    )
    assert stats[0]["hits"] == 1 and not stats[0]["retained"]
    assert stats[1]["hits"] == 0 and not stats[1]["retained"]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_offers_do_not_replace_procurement(monkeypatch, changed):
    started = asyncio.Event()
    calls = []

    async def offers(rec, docs, result, model, progress):
        calls.append(result["rivals"][0]["name"])
        started.set()
        return dict(result, commercial={"approved": calls[-1]})

    async def contracts(rec, result, model, progress, **kwargs):
        await asyncio.wait_for(started.wait(), 1)
        if changed:
            result["rivals"][0]["name"] = "updated"
        return dict(result, market_contracts={"entries": [123]}, buyer_review={"total": 3})

    monkeypatch.setattr(commercial, "enrich", offers)
    monkeypatch.setattr(eis_market, "enrich", contracts)
    monkeypatch.setattr(supply, "investigate_orders", AsyncMock(return_value=None))
    info = {"topic": "topic", "rivals": [{"name": "initial"}]}
    updated = await rival_categories.parallel_offers({}, info, None, lambda _: None, [{}], None)
    assert updated["buyer_review"]["total"] == 3 and updated["market_contracts"]["entries"] == [123]
    assert calls == (["initial", "updated"] if changed else ["initial"])
    assert updated["commercial"]["approved"] == updated["rivals"][0]["name"]


@pytest.mark.asyncio
async def test_lens_order_independent_of_completion(monkeypatch):
    done = asyncio.Event()

    async def evaluate(client, choices, group):
        if group[0] == "timing":
            done.set()
        await asyncio.wait_for(done.wait(), 1)
        return {group[0]: True}, list(group)

    monkeypatch.setattr(market_lens, "review_topics", evaluate)
    output = {}
    await market_lens.review(None, {}, output)
    assert list(output["items"]) == output["history"] == ["ai", "exit", "timing"]


def test_trace_counts_exact_cited_pages_once():
    urls = ["https://example.org/a", "https://example.org/b"]
    src = [{"url": url} for url in urls]
    plan = {"targets": [{"kind": "offer", "route": "pricing"}]}
    results = [("offer", {"mapper_route": "pricing", "items": src, "status": "ok"})]
    routes = source_mapper.account(plan, results, [dict(item, kind="offer") for item in src])
    cited = {"sources": src[:1]}
    missing = {"missing": True, "sources": src[1:]}
    other = {"sources": [{"url": "https://example.org/c"}]}
    memo = {
        "chapters": [
            {"id": "market", "lines": [cited, cited], "checks": [missing]},
            {"id": "team", "lines": [other]},
        ]
    }
    assert source_mapper.citations(routes, memo) == [
        dict(route="pricing", cited=1, chapters=["market"])
    ]


@pytest.mark.asyncio
async def test_two_publishers_suppress_covered_search_without_approving_claims():
    topic = discovery.Topic(**CATEGORY)
    mapping = await source_mapper.prepare(CATEGORY, model(CHOICE))
    docs = [
        dict(
            kind="offer",
            url=f"https://{host}/offer",
            quotes=[
                "Датчики давления для заказчиков. Протокол испытаний поставленного оборудования."
            ],
        )
        for host in ("a.example.org", "b.example.org", "other.net")
    ]
    assert len(source_mapper.plan(topic, mapping, docs[:2])) == 8
    assert len(source_mapper.plan(topic, mapping, docs)) == 7
    assert all("испытаний" not in q for _, _, q in source_mapper.plan(topic, mapping, docs))
    assert "confirmed" not in mapping


@pytest.mark.asyncio
async def test_supplement_cannot_evict_existing_page(monkeypatch):
    known = dict(kind="offer", url="https://one.org/first", quotes=[])
    newcomer = dict(kind="offer", url="https://two.org/new", quotes=[])
    base = [known]
    mapping = await source_mapper.prepare(CATEGORY, model(CHOICE))
    monkeypatch.setattr(discovery, "industry_data", lambda *args: [])
    monkeypatch.setattr(discovery, "read_public", AsyncMock(side_effect=[base, [newcomer, known]]))

    async def lookup(topic, keys, extra=None):
        return [("offer", {"items": [newcomer, known], "status": "ok"})] if extra else []

    monkeypatch.setattr(discovery, "lookup", lookup)
    _, pages, docs = await discovery.public_material(CATEGORY, {}, mapping)
    assert docs == [known, newcomer] and base == [known]
    route = source_mapper.account(mapping, pages, docs)[1]
    assert (route["retained"], route["additional"]) == (2, 1)


@pytest.mark.asyncio
async def test_contract_verification_matches_sequential_batches(monkeypatch):
    docs = [
        dict(
            subject=f"предмет {i}",
            lines=[f"позиция {i}"],
            explicit=True,
            date="2026-01-01",
            reg=str(i),
        )
        for i in range(24)
    ]
    done = asyncio.Event()
    calls = []

    async def ask(client, prompt, schema):
        if "confirmed" not in schema["properties"]["items"]["items"]["properties"]:
            return dict(items=[dict(id=i, kind="product", evidence=1) for i in range(1, 9)])
        calls.append(prompt)
        if len(calls) == 3:
            done.set()
        if report_schedule.overlap_sources():
            await asyncio.wait_for(done.wait(), 1)
        return dict(items=[dict(id=i, confirmed=i != 2) for i in range(1, 8)])

    monkeypatch.setattr(eis_market, "ask", ask)
    parallel = await eis_market.review(None, "example", docs)
    assert len(calls) == 3 and parallel[0] == 21 and len(parallel[1]) == 18
    monkeypatch.delenv("MMA_REPORT_OVERLAP_SOURCES")
    sequential = await eis_market.review(None, "example", docs)
    assert sequential == parallel and calls[3:] == calls[:3]
