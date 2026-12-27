"""Private, synthetic regression cases for the evidence continuity trial."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import criterion_review as cr
from osint_agent.pitchdeck import depth_chapters as depth
from osint_agent.pitchdeck import (
    publication,
    report_schedule,
    review_parallel,
)


@pytest.fixture(autouse=True)
def experiment(monkeypatch):
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v3")
    monkeypatch.setenv("MMA_REPORT_CONTINUITY", "1")
    monkeypatch.setenv("MMA_REPORT_PARALLELISM", "3")
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)
    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)


def test_separate_profiles(monkeypatch):
    assert report_schedule.continuity()
    for flag in ("MMA_WORKSPACE_ENABLED", "MMA_DEMO_SPACE"):
        monkeypatch.setenv(flag, "1")
        assert not report_schedule.continuity()
        monkeypatch.delenv(flag)
    monkeypatch.setattr(report_schedule.analysis_profile, "cloud", lambda: True)
    assert not report_schedule.continuity()


def sample():
    text = "Выручка за 2023 год составила 20 млн рублей."
    row = dict(
        text=text,
        label="Выручка",
        status="Частично · по материалам проекта",
        sources=[dict(file="sample", part=2, quote=text)],
        missing=False,
    )
    other = dict(row, status="По данным проекта")
    chapter = dict(id="finance", title="Финансы", checks=[row, other], lines=[])
    study = dict(
        approved={"finance.c0": deepcopy(row), "finance.c1": deepcopy(other)},
        seal="example",
        verification=dict(decisions={"finance.c0": "partial", "finance.c1": "yes"}),
        cross={"conflicts": [], "duplicates": ["finance.c1"]},
    )
    return chapter, dict(chapter_research=study, field_review={})


def test_exact_protection_and_conflict(monkeypatch):
    chapter, report = sample()
    assert depth.resolved(chapter, report) == {2}
    assert depth.resolved(chapter, report, include_partial=True) == {1, 2}
    monkeypatch.delenv("MMA_REPORT_CONTINUITY")
    assert not depth.resolved(chapter, report, include_partial=True)
    monkeypatch.setenv("MMA_REPORT_CONTINUITY", "1")
    report["chapter_research"]["cross"]["conflicts"].append("finance.c1")
    chapter["checks"][0]["sources"][0]["part"] = 3
    assert not depth.resolved(chapter, report, include_partial=True)


async def test_partial_remains_open_for_improvement(monkeypatch):
    chapter, report = sample()
    ask = AsyncMock(side_effect=[{}, {"accept": [], "discard": []}])
    monkeypatch.setattr(depth.dp, "ask", ask)
    monkeypatch.setattr(depth, "context", lambda *a: [dict(text="Отчётность", kind="deck")])
    part = await depth.study(None, chapter, [], report, {}, {})
    assert ask.await_args_list[0].args[3]["criteria"] == {1: "Выручка"}
    assert not ask.await_args_list[1].args[3]["old"]
    assert part["remove"] == []


@pytest.mark.parametrize("reply", [{"q": True}, {"q": -1}, {"q": 2}, {"q": 1, "x": 1}, {}])
async def test_selector_rejects_bad_indices(monkeypatch, reply):
    monkeypatch.setattr(cr.u, "query", AsyncMock(return_value=reply))
    deck = {3: "Документ приводит объём заказов за декабрь."}
    assert await cr.select_passages(None, {"q": "Объём?"}, cr.passages(deck), [3], "a") == {}


async def test_only_literal_passages_with_additional_review(monkeypatch):
    chapter, _ = sample()
    text = chapter["checks"][0]["text"]
    deck = {3: text}
    code = "finance.c0"
    monkeypatch.setattr(cr.u, "query", AsyncMock(return_value={code: 1}))
    proposed, batch, trace = {}, {}, {}
    await cr.fill_gaps(None, [(("finance",), {code: "Выручка"})], deck, {}, proposed, batch, trace)
    assert batch[code]["sources"] == [text] and proposed[code] == dict(source=3, quote=text)
    rows = [dict(id=3, text=text, kind="deck", sources=[dict(file="sample", part=2)])]
    review = dict(candidates=proposed, decisions={}, accepted={code: "reject"})
    items = {}
    cr.apply(items, rows, review)
    assert not items
    review["accepted"][code] = "partial"
    cr.apply(items, rows, review)
    assert items[code]["status"].startswith("Частично")
    assert items[code]["sources"][0]["quote"] == text
    rows[0]["text"] = text.replace("20 млн", "10 млн")
    items.clear()
    cr.apply(items, rows, review)
    assert not items


async def test_final_veto_and_no_source(monkeypatch):
    chapter, report = sample()
    chapter["lines"] = [dict(text="Покупатель подтверждает поставку.", sources=[])]
    report["chapter_research"]["verification"]["lookup"] = {"finance.c0": "passage"}
    memo = dict(chapters=[chapter], accounts=[], decision="")
    docs = [dict(name="sample", pages=[dict(number=2, text=chapter["checks"][0]["text"])])]
    monkeypatch.setattr(cr.u, "query", AsyncMock(return_value=dict(conflicts=[], overclaims=[2])))
    audit = await publication.audit_memo(None, report, memo, docs, lambda _: None)
    assert audit["rejected"]["finance.lines.0"] == "missing_source"
    assert audit["criterion_path"]["finance.c0"] == "final_overclaims"
    assert audit["criterion_path"]["finance.c1"] == "final_repeat"


async def test_parallel_preserves_order_and_bound():
    active = high = 0

    async def work(n):
        nonlocal active, high
        active += 1
        high = max(active, high)
        await asyncio.sleep(0.001 * (6 - n))
        active -= 1
        return n

    assert await review_parallel.independent(range(6), work) == list(range(6))
    assert high == 3 and active == 0
