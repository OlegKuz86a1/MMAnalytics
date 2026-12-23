"""Small synthetic fixtures. No documents, provider credentials or running LLM required."""

import asyncio
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from osint_agent.pitchdeck import checkpoints as cp
from osint_agent.pitchdeck import (
    criterion_review,
    orchestrator,
    review_flow,
    review_parallel,
    slide_vision,
)
from osint_agent.pitchdeck import review_contracts as rules
from osint_agent.research import deep, search_session


@pytest.mark.parametrize("engine", ["classic", "langgraph"])
@pytest.mark.parametrize("ready,retry", [(False, False), (True, False), (True, True)])
async def test_same_roles_and_at_most_one_retry(engine, ready, retry, monkeypatch):
    if engine == "langgraph":
        pytest.importorskip("langgraph.graph")
    monkeypatch.setenv("MMA_REVIEW_ENGINE", engine)
    log = []

    class Steps:
        def __getattr__(self, name):
            async def visit(state=None):
                if state:
                    assert set(state) <= {"ready", "retry"}
                log.append(name)
                return {"ready": ready, "retry": retry}

            return visit

    await review_flow.run(Steps())
    expected = ["researcher", "analyst"]
    if ready:
        expected += ["critic", "writer", "verifier"]
        if retry:
            expected += ["revision", "recheck"]
        expected += ["compare"]
    assert log == expected


async def test_fail_closed_engine(monkeypatch):
    monkeypatch.setenv("MMA_REVIEW_ENGINE", "wrong")
    with pytest.raises(ValueError):
        await review_flow.run(None)


@pytest.mark.parametrize("ids", [[True], [0], [1, 1], ["1"], [], [2]])
def test_never_coerce_or_invent_refs(ids):
    assert rules.references(dict(text="Текст", refs=ids), {1}) is None


def test_veto_and_writer_are_distinct():
    assert not rules.references(dict(text="Текст", refs=[1], status="supported"), {1})
    assert rules.verdict(dict(result="supported", reason="  "), reason=True) == "unavailable"
    assert rules.verdict(dict(result="supported", extra=0)) == "unavailable"
    assert not rules.criteria({"a": "yes"}, {"a": {}, "b": {}})
    assert not rules.criteria({"a": True}, {"a": {}})
    for ids in ([0], [True], ["1"], [2], [1, 1]):
        assert rules.positions(rules.FinalCheck, dict(conflicts=ids, overclaims=[]), 1) is None
    with pytest.raises(ValidationError):
        rules.Claim(team_claim="Тест", source_ids=[1], status="supported")
    with pytest.raises(ValidationError):
        rules.Claim(team_claim="Тест", verified_fact="Тест", source_ids=[1], status="needs_check")


def test_a_declaration_is_not_a_verified_fact():
    slide = dict(file="a", part=1, quote="Оборот")
    record = dict(url="https://bo.nalog.gov.ru/id/1", quote="В отчётности")
    imitation = dict(record, url=record["url"].replace(".ru/", ".ru.invalid/"))
    rows = [
        dict(kind="claim", id=i + 1, text="Заявление", status=s, sources=refs)
        for i, (s, refs) in enumerate(
            [
                ("confirmed", [slide, record]),
                ("confirmed", [slide]),
                ("confirmed", [slide, imitation]),
                ("partial", [slide, record]),
                ("insufficient", [slide]),
                ("conflict", [slide, record]),
                ("confirmed", [record]),
            ]
        )
    ]
    values = rules.claim_records(rows)
    assert [r["status"] for r in values] == [
        "supported",
        "needs_check",
        "needs_check",
        "needs_check",
        "insufficient_data",
        "refuted",
    ]
    assert values[0]["verified_fact"] == record["quote"]
    assert all(r["verified_fact"] is None for r in values[1:])


async def test_fallback_once_and_reuse_only_identical_success(monkeypatch):
    calls = []

    async def page(provider, q):
        await asyncio.sleep(0)
        calls.append((provider.name, q))
        if provider.name.startswith("tavily"):
            return dict(
                provider=provider.name, status="error", error_code="credits_exhausted", items=[]
            )
        return dict(provider=provider.name, status="ok", items=[{"title": q}])

    monkeypatch.setattr(deep, "_page", page)
    keys = dict(EXA_API_KEY="one", TAVILY_API_KEY="two")
    with search_session.session() as state:
        a, b, c = await asyncio.gather(*(deep.fetch(None, keys, "ru", q) for q in ["x", "y", "x"]))
        assert a["fallback_reason"] == b["fallback_reason"] == "credits_exhausted"
        assert a == c and a["provider"] == "exa_search"
        a["items"].clear()
        assert c["items"]
        assert state.counts["reused"] == 1
        assert len(calls) == 3
        await deep.fetch(None, dict(EXA_API_KEY="three"), "ru", "x")
        assert len(calls) == 4
    assert search_session.current() is None
    with search_session.session():
        await deep.fetch(None, keys, "ru", "x")
        assert len(calls) == 6


async def test_successful_empty_page_never_spends_backup_budget(monkeypatch):
    query = AsyncMock(return_value=dict(provider="tavily", status="empty", items=[]))
    monkeypatch.setattr(deep, "_page", query)
    with search_session.session():
        page = await deep.fetch(None, dict(TAVILY_API_KEY="one", EXA_API_KEY="two"), "ru", "x")
    assert page["status"] == "empty" and query.await_count == 1


async def test_previous_edition_requires_exact_policy_and_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("MMA_REPORT_CACHE", "1")
    fn = AsyncMock(return_value={"decision": "yes"})

    async def check(edition, inputs, *, revision="a", accept=True):
        job = cp.Journal(tmp_path, edition, revision, "qwen4")
        await job.step(
            "review", inputs, fn, usable=lambda v: accept and v == fn.return_value, reusable=True
        )
        job.publish(lambda: None)
        return job.reused

    original = {"a": 0, "b": 1}
    assert not await check(1, original)
    assert await check(2, original)
    assert not await check(3, dict(reversed(original.items())))
    assert not await check(4, original, revision="x")
    assert not await check(5, original)
    monkeypatch.setenv("MMA_QWEN_REVISION", "new")
    assert not await check(6, original)
    assert not await check(7, original, accept=False)
    assert not await check(8, original)
    with closing(sqlite3.connect(tmp_path / cp.DB)) as db, db:
        db.execute("UPDATE steps SET payload='{}' WHERE payload IS NOT NULL")
    assert not await check(9, original)
    monkeypatch.setenv("MMA_REPORT_CACHE", "0")
    assert not await check(10, original)
    assert fn.await_count == 9


async def test_reuse_never_extends_expiration(tmp_path, monkeypatch):
    monkeypatch.setenv("MMA_REPORT_CACHE", "1")
    fn = AsyncMock(return_value={"a": 1})
    for i, now in enumerate((1000, 1009, 1011)):
        monkeypatch.setattr(cp, "time", SimpleNamespace(time=lambda: now))
        job = cp.Journal(tmp_path, i, "r", "qwen4")
        await job.step("a", [1], fn, usable=bool, reusable=True, ttl=10)
        job.publish(lambda: None)
    assert fn.await_count == 2


async def test_bounded_parallelism_and_cancellation(monkeypatch):
    monkeypatch.setenv("MMA_REPORT_PARALLELISM", "2")
    active = set()
    maximum = 0

    async def worker(i):
        nonlocal maximum
        active.add(i)
        maximum = max(maximum, len(active))
        try:
            await asyncio.sleep(0)
            if i < 0:
                raise ValueError()
            return i
        finally:
            active.remove(i)

    assert await review_parallel.ordered(range(6), worker) == list(range(6))
    assert maximum == 2 and not active
    with pytest.raises(ValueError):
        await review_parallel.ordered([-1, 1, 2], worker)
    assert not active


async def test_visual_prefetch_only_same_primary_source(tmp_path, monkeypatch):
    monkeypatch.setenv("MMA_PARALLEL_VISION", "1")
    monkeypatch.setenv("MMA_SLIDE_VISION", "1")
    seen = asyncio.Event()
    calls = []

    async def read(folder, doc, progress):
        calls.append(doc["sha"])
        seen.set()
        return [doc["sha"]]

    monkeypatch.setattr(slide_vision, "scan", read)
    doc = dict(name="a.pdf", pages=[1], sha="a")
    async with orchestrator.early_slides(tmp_path, [doc], SimpleNamespace(model="qwen4")):
        await asyncio.wait_for(seen.wait(), 1)
        assert await orchestrator.read_slides(tmp_path, doc, print) == ["a"]
        assert await orchestrator.read_slides(tmp_path, dict(doc, sha="b"), print) == ["b"]
    assert calls == ["a", "b"]
    assert orchestrator._slides.get() is None


async def test_partial_votes_never_count_as_accepted(monkeypatch):
    monkeypatch.setenv("MMA_REVIEW_BATCH", "10")
    attempts = []

    async def query(client, prompt, schema, limit):
        ids = list(schema["properties"])
        attempts.append(len(ids))
        if len(ids) > 6:
            return {ids[0]: "yes"}
        return dict.fromkeys(ids, "reject")

    monkeypatch.setattr(criterion_review.u, "query", query)
    batch = {str(i): {} for i in range(10)}
    votes = await criterion_review.audit(None, batch, "audit")
    assert votes == dict.fromkeys(batch, "reject")
    assert attempts == [10, 5, 5]
    attempts.clear()
    monkeypatch.delenv("MMA_REVIEW_BATCH")
    assert await criterion_review.audit(None, batch, "audit") == votes
    assert attempts == [6, 4]


def test_editor_may_only_reference_proposed_and_original_rows():
    proposed, original = {0, 1, 3}, {1, 2}
    assert rules.editorial(dict(accept=[0, 3], discard=[1]), proposed, original)
    for indices in ([True], [False], [2], [3, 3], ["0"]):
        assert not rules.editorial(dict(accept=indices, discard=[]), proposed, original)
    assert not rules.editorial(dict(accept=[0], discard=[3]), proposed, original)


def test_revalidate_verified_implications_without_trusting_extra_model_fields():
    text = "Испытания прошли на одной площадке. Для оценки спроса нужны данные о повторных заказах."
    src = dict(file="a", part=2, quote=text)
    rows = [dict(kind="deck", id=1, sources=[src], text=text)]
    entry = dict(text=text, refs=[1], sources=[src], status="supported")
    audit = dict(insights=dict(traction=entry))
    items = {}
    criterion_review.expose(items, rows, audit)
    assert items["traction.insight"]["status"] == "Вывод по материалам проекта"
    entry["sources"] = [dict(src, part=3)]
    invalid = {}
    criterion_review.expose(invalid, rows, audit)
    assert not invalid
