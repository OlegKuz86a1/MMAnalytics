"""Astra review. Only run with checks/test_pg.sh on a temporary database."""
import sys
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/osint-agent/tests/knowledge"))
from test_b7_deep_research import (  # noqa: E402
    FUND_A, SENSOR, SAME_PERIOD, HistoryChatService, Principal, _accept, _ask, _member,
    _report, _sources, deep_corpus,  # noqa: F401
)


def _selected(corpus, other):
    member = _member(FUND_A)
    chat = HistoryChatService(corpus["repo"])
    ids = [corpus["v1"]["document_id"], other["document_id"]]
    result = chat.select_documents(
        "conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True
    )
    assert len(result["selected"]) == 2
    return chat, member


@pytest.mark.parametrize("question", [
    "Кого сравнивали?", "Как изменились оценки рынка?", "Чего не хватает для вывода?"
])
def test_shared_domain_different_companies(deep_corpus, question):
    repo = deep_corpus["repo"]
    other = _accept(repo, _report(
        uuid4().hex, company="Другая учебная компания", cutoff="2026-07-31",
        created="2026-08-01T10:00:00+03:00", sources=_sources(SAME_PERIOD),
    ), FUND_A, Principal(name="import-service", is_service=True))
    try:
        chat, member = _selected(deep_corpus, other)
        answer = _ask(chat, question, FUND_A, member, **SENSOR)
        assert not answer.sources and (
            "company_domain_mismatch" in answer.limitations or answer.clarification
        ), (answer.text[:180], answer.limitations)
    finally:
        repo.withdraw_document(other["document_id"], workspace_id=FUND_A)


def test_same_day_is_not_a_time_series(deep_corpus):
    repo = deep_corpus["repo"]
    other = _accept(repo, _report(
        uuid4().hex, created="2026-04-02T10:00:00+03:00", sources=_sources(SAME_PERIOD),
    ), FUND_A, Principal(name="import-service", is_service=True))
    try:
        chat, member = _selected(deep_corpus, other)
        answer = _ask(chat, "Как изменились оценки рынка?", FUND_A, member, **SENSOR)
        assert answer.support == "insufficient_confirmations" and not answer.sources, (
            answer.text[:200], answer.limitations
        )
    finally:
        repo.withdraw_document(other["document_id"], workspace_id=FUND_A)


def test_invalid_year_month(deep_corpus):
    chat, member = _selected(deep_corpus, deep_corpus["v2"])
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member, as_of="0000-02", **SENSOR)
    assert "invalid_date" in ans.limitations and not ans.sources


def test_month_boundary_gaps_english_product(deep_corpus):
    chat, member = _selected(deep_corpus, deep_corpus["v2"])
    ans = _ask(chat, "Чего не хватает для вывода?", FUND_A, member,
               as_of="2026-03", product="TRAINING SENSORS")
    assert "research_versions:1" in ans.limitations and "2026-09-30" not in ans.text
    assert all(x.document_id == deep_corpus["v1"]["document_id"] for x in ans.sources)
