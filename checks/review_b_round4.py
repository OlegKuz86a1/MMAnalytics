"""Synthetic checks of document selection and coverage. Disposable PG only."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_b3_chat import corpus  # noqa: F401

from osint_agent.api.history_chat import mount
from osint_agent.fund_docs.mfti_report import (
    CompanyRecord, MonthlyValue, build_portfolio_report, quarterly_and_ytd,
)
from osint_agent.knowledge.access import Principal


def test_new_selection_survives_first_question_in_deal(corpus):
    ws, deal = corpus["ws"], corpus["deal"]
    actor = Principal(name="analyst", allowed_workspaces=frozenset({ws}),
                      allowed_deals=frozenset({deal}), allowed_stages=frozenset({"review"}))
    app = FastAPI()
    mount({"app": app}, SimpleNamespace(resolve_actor=lambda request: actor),
          repo=lambda: corpus["repo"])
    client = TestClient(app)
    context = dict(conversation_id="switch", workspace_id=ws)
    path = "/api/v2/chat/"
    question = "Почему отказали по датчику?"
    first = client.post(path+"turns", json={**context, "question":question})
    assert first.json()["support"] == "decision_based"
    context["deal_id"] = deal
    selected = client.post(path+"selection", json={**context, "document_ids":[corpus["doc_plain"]]})
    assert selected.json()["selected"] == [corpus["doc_plain"]]
    reply = client.post(path+"turns", json={**context, "question":question})
    assert reply.status_code == 200
    assert not reply.json()["sources"] and reply.json()["support"] != "decision_based"


def test_workspace_selector_matches_effective_rights():
    # Component contract, not an assertion about actual token issuance.
    user = Principal(name="no-funds", allowed_workspaces=None, is_service=False)
    assert not user.can_use("private-example")
    with pytest.raises(HTTPException):
        user.workspace_filter("private-example")


def sample(included, metrics=True):
    return CompanyRecord("Учебная", "TEST", "review", included, metrics={
        "funds_received": [MonthlyValue("2026-03", Decimal(5))],
    } if metrics else {})


def report(records):
    return build_portfolio_report(records, year="2026", as_of="2026-03-15",
                                  expected_companies=["Учебная"])


def test_duplicate_report_does_not_double_count():
    company = sample(date(2026,1,1))
    try:
        result = report([company,company])
    except ValueError:
        return
    assert result["coverage"]["companies_counted"] <= 1
    assert result["portfolio_funds_received"].get("RUB", 0) <= 5


def test_no_coverage_before_join_date():
    result = report([sample(date(2026,3,20))])
    assert not result["portfolio_funds_received"]
    assert result["coverage"]["companies_counted"] == 0


def test_empty_card_is_not_received_data():
    assert report([sample(date(2026,1,1),False)])["coverage"]["companies_counted"] == 0


def test_no_untyped_mixed_total():
    try:
        totals = quarterly_and_ytd([MonthlyValue("2026-01",Decimal(100),"RUB"),
                                    MonthlyValue("2026-02",Decimal(50),"USD")])
    except ValueError:
        return
    assert totals.get("ytd") is None
