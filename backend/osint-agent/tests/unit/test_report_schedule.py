"""Small synthetic examples for the opt-in report scheduler."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from osint_agent import analysis_profile
from osint_agent.pitchdeck import (
    extract,
    investment_sections,
    review_parallel,
    underwriting,
)
from osint_agent.pitchdeck import report_schedule as schedule
from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.pitchdeck.models import Verdict
from osint_agent.research import search_session


@pytest.fixture
def shared(monkeypatch):
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v1")
    monkeypatch.setenv("MMA_REPORT_PARALLELISM", "3")


async def test_two_paths_one_source_review(shared, monkeypatch):
    docs = [dict(name="file.pdf", pages=[dict(number=1, ocr=False, text="Проверка прототипа")])]
    contents = dict(team=dict(fact="Совместная разработка"))
    write = AsyncMock(return_value=contents)
    monkeypatch.setattr(underwriting, "write", write)
    client = LocalTextClient("http://127.0.0.1:8090/v1", "qwen4")
    try:
        async with schedule.shared_documents(client, docs, {"result": True}):
            views = await schedule.joined(
                schedule.document_findings(client, docs, None),
                schedule.document_findings(client, docs, None),
            )
            assert views[0] == views[1] == contents
            views[0]["team"].clear()
            assert views[1]["team"]["fact"] == "Совместная разработка"
            assert not schedule.sharing(client, list(docs))
            assert not schedule.sharing(object(), docs)
        assert not schedule.sharing(client, docs)
        write.assert_awaited_once()
    finally:
        await client.aclose()


async def test_cloud_does_not_opt_in(shared, tmp_path):
    analysis_profile.approve(tmp_path)
    with analysis_profile.scope(tmp_path):
        assert not schedule.enabled()
        assert schedule.slots() == 1


async def test_resume_and_overlap(shared):
    event = asyncio.Event()

    async def core():
        schedule.materials_ready()
        await asyncio.wait_for(event.wait(), 1)
        return "ok"

    async def background():
        event.set()
        return "done"

    assert await schedule.collect(core, background) == ("ok", "done")
    assert await schedule.collect(AsyncMock(return_value="cached"), background) == (
        "cached",
        "done",
    )


async def test_sibling_shutdown_on_error(shared):
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def slow():
        try:
            started.set()
            await asyncio.sleep(10)
        finally:
            stopped.set()

    async def fail():
        await started.wait()
        raise ValueError("stop")

    with pytest.raises(ValueError):
        await schedule.joined(fail(), slow())
    assert stopped.is_set()


async def test_output_order_and_bound(shared):
    high = running = 0

    async def item(i):
        nonlocal high, running
        running += 1
        high = max(high, running)
        await asyncio.sleep((7 - i) / 1000)
        running -= 1
        return i

    assert await review_parallel.ordered(range(7), item) == list(range(7))
    assert high == 3


async def test_grouped_verdict_preserves_ids_and_recovers_missing(shared, monkeypatch):
    monkeypatch.setattr(extract, "describe_fact", str)
    fallback = AsyncMock(return_value=Verdict.unsure)
    monkeypatch.setattr(extract, "verify_fact", fallback)
    client = AsyncMock()
    client.chat_json.return_value = {"2": {"verdict": "неверно"}, "1": {"verdict": "верно"}}
    votes = await extract.verify_group(client, ["a", "b", "c"], "Проверка")
    assert votes == [Verdict.correct, Verdict.wrong, Verdict.unsure]
    fallback.assert_awaited_once_with(client, "c", "Проверка", None, "text")


async def test_pages_bound_to_domain_and_run():
    page = {"status": "read", "pages": ["article"]}
    fetch = AsyncMock(side_effect=[{"status": "unavailable"}, page, page, page])
    url = "https://example.org/article"
    with search_session.session() as a:
        assert (await a.read_page(url, None, fetch))["status"] == "unavailable"
        results = await asyncio.gather(*(a.read_page(url, None, fetch) for _ in range(3)))
        results[1]["pages"].clear()
        assert results[2] == page
        assert fetch.await_count == 2
        await a.read_page(url, "example.org", fetch)
    with search_session.session() as b:
        await b.read_page(url, None, fetch)
    assert fetch.await_count == 4


async def test_verified_entries_still_need_independent_review(shared, monkeypatch):
    monkeypatch.setattr(schedule, "sharing", lambda *args: True)
    source = {"quote": "Продукт решает задачу логистики", "file": "file.pdf", "part": 1}
    draft = dict(
        fact="Продукт решает задачу логистики",
        effect="Важна оценка пользы",
        ask="Как проверяется результат?",
        signal="basic",
        sources=[source],
    )
    monkeypatch.setattr(schedule, "document_findings", AsyncMock(return_value={"product": draft}))
    judge = AsyncMock(return_value=set())
    monkeypatch.setattr(investment_sections, "audit", judge)
    assert not await investment_sections.shared_entries(None, [], [dict(source, part=2)])
    judge.assert_not_awaited()
    assert not await investment_sections.shared_entries(None, [], [source])
    judge.assert_awaited_once()
    idx = next(i for i, t in enumerate(investment_sections.TOPICS, 1) if t["id"] == "product")
    judge.return_value = {idx}
    approved = await investment_sections.shared_entries(None, [], [source])
    assert approved[idx]["sources"] == [source]
    assert approved[idx]["status"] == "limited"


async def test_generation_timeout_excludes_the_local_queue(shared):
    import httpx

    async def backend(request):
        if request.headers.get("x-test") == "slow":
            await asyncio.sleep(10)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    client = LocalTextClient(
        "http://127.0.0.1:8090/v1", "qwen4", transport=httpx.MockTransport(backend)
    )
    try:
        async with client._slots, client._slots, client._slots:
            task = asyncio.create_task(client.chat_json("test", schema={}, execution_timeout=0.03))
            await asyncio.sleep(0.06)
            assert not task.done()
        assert await asyncio.wait_for(task, 1) == {}
        client._client.headers["x-test"] = "slow"
        with pytest.raises(asyncio.TimeoutError):
            await client.chat_json("test", schema={}, execution_timeout=0.03)
        assert not client._slots.locked()
    finally:
        await client.aclose()
