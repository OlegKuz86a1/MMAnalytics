"""Independent, synthetic regression cases. Use only a disposable PostgreSQL instance."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from osint_agent.api.history_chat import mount
from osint_agent.fund_docs.mfti_report import (
    CompanyRecord, MonthlyValue, build_company_report, revise_company_record,
)
from osint_agent.knowledge.access import Principal
from test_b3_chat import corpus  # noqa: F401


@pytest.mark.parametrize("case", ["missing", "null", "empty_stages", "other_document"])
def test_claim_boundary(corpus, case):
    ws, deal = corpus["ws"], corpus["deal"]
    rights = dict(name="synthetic", allowed_workspaces=frozenset({ws}))
    actor = Principal(**rights, allowed_deals=frozenset({deal}), allowed_stages=frozenset({"review"}))
    app = FastAPI()
    mount({"app": app}, SimpleNamespace(resolve_actor=lambda request: actor),
          repo=lambda: corpus["repo"])
    client = TestClient(app)
    turn = dict(conversation_id="test-" + case, question="Почему отказали по датчику?", workspace_id=ws)
    path = "/api/v2/chat/turns"
    assert client.post(path, json=turn).json()["support"] == "decision_based"
    if case == "missing":
        actor = SimpleNamespace(**rights)
    elif case == "null":
        actor = Principal(**rights, allowed_deals=None)
    elif case == "empty_stages":
        actor = Principal(**rights, allowed_deals=frozenset({deal}), allowed_stages=frozenset())
    else:
        selected = client.post("/api/v2/chat/selection", json=dict(
            workspace_id=ws, conversation_id=turn["conversation_id"], document_ids=["synthetic-unavailable"]
        ))
        if selected.status_code in (403, 404, 422):
            return
        assert selected.status_code == 200 and not selected.json()["selected"]
        return
    reply = client.post(path, json=turn)
    assert reply.status_code in (200, 403)
    if reply.status_code == 200:
        assert not reply.json()["sources"] and reply.json()["support"] != "decision_based"


def sample():
    return CompanyRecord("Учебная", "TEST", "review", date(2025, 1, 1), metrics={
        "revenue": [MonthlyValue(month, Decimal(n)) for month, n in
                    [("2025-12", 100), ("2026-01", 10), ("2026-04", 200)]],
        "funds_received": [MonthlyValue("2026-01", Decimal(5), cur) for cur in ("USD", "RUB")],
    })


def test_cutoff():
    result = build_company_report(sample(), year="2026", as_of="2026-03")
    assert result["revenue"]["ytd"] == Decimal(10)


def test_identifiers():
    result = build_company_report(sample(), year="2026", as_of="2026-03")
    assert (result["project_inn"], result["stage"]) == ("TEST", "review")


def test_revision_keeps_other_currency():
    corrected, _ = revise_company_record(sample(), metric="funds_received", month="2026-01",
                                         new_value=Decimal(6), currency="RUB")
    assert {v.currency for v in corrected.metrics["funds_received"]} == {"USD", "RUB"}
