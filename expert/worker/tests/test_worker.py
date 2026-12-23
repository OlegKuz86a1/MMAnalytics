import asyncio
import base64
import gzip
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from expert.worker.analysis import (
    InvalidEvidence,
    apply_cascade,
    load_documents,
    version_result,
)
from expert.worker.app import Engine, Settings, create_app
from expert.worker.research import Candidate, decision


def transport(handler):
    instance = str(uuid4())

    def reply(request):
        assert request.url.host == "inference"
        if request.url.path == "/health":
            return httpx.Response(200, json={
                "model": "qwen4", "ready": True, "instance": instance, "nli": False, "events": []
            })
        if request.url.path == "/v1/prepare":
            assert len(json.loads(request.content)["documents"]) == 4
            return httpx.Response(200, json={
                "entities": {}, "scores": {}, "instance": instance, "events": []
            })
        assert request.headers["X-MMA-Instance"] == instance
        return handler(request)

    return httpx.MockTransport(reply)


def sample(with_receipt):
    items = {
        "delivery": {
            "source": 2,
            "quote": "Учебная лаборатория Л-17 приняла 10 приборов ММ-10 по договору Д-17.",
            "status": "confirmed",
            "text": "По акту приняты 10 приборов.",
        },
        "payment": {
            "source": 3,
            "quote": "покупатель должен перечислить 1 200 000 рублей до 25 декабря 2026 года.",
            "status": "unconfirmed",
            "text": "Счёт на 1 200 000 рублей не подтверждает зачисление.",
        },
        "plan": {
            "source": 1,
            "quote": "В следующем году планируем поставить ещё 30 приборов.",
            "status": "planned",
            "text": "Команда планирует поставить ещё 30 приборов.",
        },
    }
    if with_receipt:
        items["payment"] = {
            "source": 4,
            "quote": "зачислено 1 200 000 рублей от Учебной лаборатории Л-17.",
            "status": "confirmed",
            "text": "Зачислено 1 200 000 рублей.",
        }
    return items


def completion(data):
    return httpx.Response(
        200, json={"choices": [{"message": {"content": json.dumps(data)}, "finish_reason": "stop"}]}
    )


def test_real_pdf_pipeline_with_isolated_mock():
    seen = []

    def respond(request):
        assert request.url.host == "inference"
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert not body["stream"] and body["model"] == "qwen4"
        assert body["response_format"]["type"] == "json_schema"
        docs = json.loads(body["messages"][1]["content"])["documents"]
        assert "test-marker" not in request.content.decode()
        assert "Д-17" in docs["1"]
        if "4" not in docs:
            assert "Учебная выписка операций" not in request.content.decode()
        seen.append(len(docs))
        return completion(sample("4" in docs))

    app = create_app(Settings(), transport(respond))
    with TestClient(app) as c:
        assert c.get("/live").json()["ok"]
        first_health = c.get("/health")
        assert first_health.json() == {"ready": True, "model": "qwen4"}
        second_health = c.get("/health")
        instance = first_health.headers["X-MMA-Instance"]
        assert str(UUID(instance)) == second_health.headers["X-MMA-Instance"]
        prep = timings(first_health, "X-MMA-Preparation")
        assert prep == timings(second_health, "X-MMA-Preparation")
        assert [x["document_id"] for x in prep if x["event_type"] == "document.check"] == [
            "D17-1", "D17-2", "D17-3", "D17-4"
        ]
        assert all(x["model"] is None for x in prep)
        assert c.get("/docs").status_code == 404
        response = c.post("/analyze", json={"model": "other", "documents": ["test-marker"]})
        assert response.status_code == 200
        assert seen == [3, 4]
        log = timings(response)
        assert [x["operation"] for x in log if x["event_type"] == "model.call"] == [
            "v1.dossier", "v2.dossier"
        ]
        assert {x["model"] for x in log if x["event_type"] == "model.call"} == {"qwen4"}
        assert all(x["status"] == "success" and x["error_code"] is None for x in log)
        assert [x["document_id"] for x in log if x["operation"].endswith(".payment")] == [
            "D17-3", "D17-4"
        ]
        assert all(x["operation"] != "prepare" for x in log)
        report = response.json()
        first, second = report["versions"]
        assert report["model"] == "qwen4"
        assert [x["status"] for x in first["items"]] == ["confirmed", "unconfirmed", "planned"]
        assert first["items"][1]["sources"] == [1, 3] and first["request"]
        assert second["items"][1]["sources"] == [3, 4] and not second["request"]
        assert second["items"][1]["status"] == "confirmed"


@pytest.mark.parametrize("model", ["", "other", "qwen2.5vl:7b"])
def test_profile_allowlist(model):
    with pytest.raises(ValueError):
        Settings(model=model)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.test/v1",
        "http://model:8090/v2",
        "http://model:8090/v1?redirect=1",
        "http://user@model:8090/v1",
    ],
)
def test_local_only(url):
    with pytest.raises(ValueError):
        Settings(inference_url=url)


def test_missing_model_never_generates():
    def unavailable(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"ready": True, "model": "other"})

    with TestClient(create_app(Settings(), httpx.MockTransport(unavailable))) as client:
        assert not client.get("/health").json()["ready"]
        assert client.post("/analyze").status_code == 503


@pytest.mark.parametrize("response", ["incomplete", "unsupported", "not-json", "timeout", "error"])
def test_refuse_without_fallback(response):
    def invalid(req):
        if response == "timeout":
            raise httpx.ReadTimeout("details-must-not-leak")
        if response == "error":
            return httpx.Response(500, text="details-must-not-leak")
        if response == "not-json":
            return httpx.Response(200, text="details-must-not-leak")
        if response == "incomplete":
            return httpx.Response(200, json={"choices": [{"finish_reason": "length"}]})
        result = sample(False)
        result["payment"]["status"] = "confirmed"
        return completion(result)

    with TestClient(create_app(Settings(), transport(invalid))) as client:
        r = client.post("/analyze")
        assert r.status_code == (504 if response == "timeout" else 502)
        assert "details-must-not-leak" not in r.text and "versions" not in r.text
        log = timings(r)
        assert log[0]["status"] == "failure"
        code = {
            "incomplete": "INVALID_VALUE",
            "unsupported": "INVALID_EVIDENCE",
            "not-json": "INVALID_JSON",
            "timeout": "TIMEOUT",
            "error": "MODEL_HTTP_500"
        }[response]
        assert any(row["error_code"] == code for row in log)
        calls = [row for row in log if row["event_type"] == "model.call"]
        assert len(calls) == (1 if response in ("error", "timeout") else 2)


@pytest.mark.parametrize(
    "field,change",
    [
        ("delivery", {"text": "Приняты 888 приборов."}),
        ("delivery", {"quote": "ООО «Другая компания» получила 10 приборов."}),
        ("delivery", {"source": 1}),
        ("payment", {"status": "confirmed"}),
        ("payment", {"text": "Счёт просрочен."}),
        ("payment", {"text": "Счёт на 1 200 000 долларов."}),
        ("plan", {"quote": "Стоимость партии 1 200 000 рублей"}),
    ],
)
def test_reject_ungrounded_claims(field, change):
    result = sample(False)
    result[field].update(change)
    with pytest.raises(InvalidEvidence):
        version_result(1, load_documents(), result)


def test_receipt_must_be_present():
    docs = load_documents()
    del docs[4]
    with pytest.raises(InvalidEvidence):
        version_result(1, docs, sample(True))


def test_locked_worker():
    app = create_app(Settings(), transport(lambda req: httpx.Response(500)))
    with TestClient(app) as client:
        asyncio.run(app.state.engine.slots.acquire())
        busy = client.post("/analyze")
        assert busy.status_code == 429
        events = timings(busy)
        assert len(events) == 1 and events[0]["error_code"] == "BUSY"


def test_cascade_routes_only_uncertain_candidates():
    assigned = Candidate(1, "Продано 10 приборов", "10 приборов")
    uncertain = Candidate(2, "Ожидается ещё 5 приборов", "5 приборов")

    async def classify(instruction, inputs, schema):
        assert list(inputs) == ["f1"]
        assert inputs["f1"]["source"] == 2
        return {"f1": "not_confirmed"}

    labels = {assigned: decision(0.94), uncertain: decision(0.41)}
    assert asyncio.run(apply_cascade(classify, labels)) == {
        assigned: "achieved",
        uncertain: "not_confirmed",
    }
    assert decision(0.1) == "not_confirmed"
    assert decision(0.3) is None
    assert decision(0.9) == "achieved"


def test_stated_and_accepted_quantity_conflict():
    docs = load_documents()
    docs[2] = docs[2].replace("10 приборов", "8 приборов")
    report = sample(False)
    row = report["delivery"]
    row.update(status="conflict", quote="приняла 8 приборов", text="По акту приняты 8 приборов.")
    result = version_result(1, docs, report)
    assert result["items"][0]["sources"] == [1, 2]
    row["status"] = "confirmed"
    with pytest.raises(InvalidEvidence):
        version_result(1, docs, report)


def test_wrong_contract_does_not_confirm_payment():
    docs = load_documents()
    docs[4] = docs[4].replace("Д-17", "Д-99")
    with pytest.raises(InvalidEvidence):
        version_result(2, docs, sample(True))


@pytest.mark.parametrize(
    "original, changed",
    [
        ("Л-17", "Л-99"),
        ("С-17", "С-99"),
        ("Статус операции Исполнена", "Статус операции Отклонена"),
    ],
)
def test_payment_requires_matching_executed_operation(original, changed):
    docs = load_documents()
    docs[4] = docs[4].replace(original, changed)
    result = sample(True)
    row = result["payment"]
    row["quote"] = row["quote"].replace(original, changed)
    with pytest.raises(InvalidEvidence):
        version_result(2, docs, result)


def test_unit_price_cannot_confirm_payment():
    docs = load_documents()
    docs[4] = docs[4].replace("1 200 000", "120 000")
    result = sample(True)
    row = result["payment"]
    for field in ("quote", "text"):
        row[field] = row[field].replace("1 200 000", "120 000")
    with pytest.raises(InvalidEvidence):
        version_result(2, docs, result)


def test_plan_quantity_cannot_confirm_delivery():
    docs = load_documents()
    docs[2] = docs[2].replace("10 приборов", "30 приборов")
    result = sample(False)
    row = result["delivery"]
    for field in ("quote", "text"):
        row[field] = row[field].replace("10 приборов", "30 приборов")
    with pytest.raises(InvalidEvidence):
        version_result(1, docs, result)


def test_plan_year_is_bound_to_adjacent_heading():
    docs = load_documents()
    report = sample(False)
    report["plan"]["text"] = "План поставки 30 приборов в 2027 году"
    assert version_result(1, docs, report)["items"][2]["status"] == "planned"
    report["plan"]["text"] = "План поставки 30 приборов в 2026 году"
    with pytest.raises(InvalidEvidence):
        version_result(1, docs, report)


def timings(response, header="X-MMA-Timings"):
    value = response.headers[header]
    assert len(value) < 3500 and "=" not in value
    payload = gzip.decompress(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    assert len(payload) < 32768
    events = json.loads(payload)
    assert "details-must-not-leak" not in str(events) and "test-marker" not in str(events)
    assert 0 < len(events) <= 64
    for row in events:
        assert set(row) == {
            "event_type", "operation", "model", "document_id", "duration_ms",
            "occurred_at", "status", "error_code"
        }
        assert datetime.fromisoformat(row["occurred_at"]).tzinfo == UTC
        assert type(row["duration_ms"]) is int and row["duration_ms"] >= 0
    return events


def test_preparation_failure_never_attempts_generation(monkeypatch):
    def broken(_):
        raise ValueError("details-must-not-leak")

    monkeypatch.setattr(Engine, "prepare", broken)
    with TestClient(create_app(Settings(), httpx.MockTransport(lambda req: pytest.fail()))) as c:
        health = c.get("/health")
        assert not health.json()["ready"]
        assert timings(health, "X-MMA-Preparation")[0]["error_code"] == "INVALID_VALUE"
        failure = c.post("/analyze")
        assert failure.status_code == 503
        log = timings(failure)
        assert log[0]["error_code"] == "UNAVAILABLE"
        assert not [row for row in log if row["event_type"] == "model.call"]


def test_recovered_retry_and_cascade_have_independent_events():
    calls = []

    async def respond(req):
        fields = json.loads(json.loads(req.content)["messages"][1]["content"])
        calls.append(len(calls))
        if "documents" not in fields:
            return completion({"f0": "not_confirmed"})
        result = sample("4" in fields["documents"])
        if len(calls) == 2:
            result["delivery"]["text"] = "Приняты 888 приборов."
        return completion(result)

    app = create_app(Settings(), transport(respond))
    with TestClient(app) as c:
        app.state.engine.labels = {Candidate(2, "Ожидается ещё 5 приборов", "5 приборов"): None}
        first = c.post("/analyze")
        second = c.post("/analyze")
        assert first.status_code == second.status_code == 200
        events = timings(first)
        assert events[0]["status"] == "success"
        assert any(event["error_code"] == "INVALID_EVIDENCE" for event in events)
        actual = [event for event in events if event["event_type"] == "model.call"]
        assert [e["operation"] for e in actual] == ["v1.cascade", "v1.dossier", "v1.retry", "v2.dossier"]
        assert actual[0]["document_id"] == "D17-2"
        assert not any(e["operation"] == "v1.retry" for e in timings(second))


def test_concurrent_requests_do_not_mix_timings():
    first = asyncio.Event()
    release = asyncio.Event()

    async def reply(req):
        if not first.is_set():
            first.set()
            await release.wait()
            raise httpx.ReadTimeout("details-must-not-leak")
        fields = json.loads(json.loads(req.content)["messages"][1]["content"])
        return completion(sample("4" in fields["documents"]))

    async def run():
        app = create_app(Settings(concurrency=2), transport(reply))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://worker") as c,
        ):
            slow = asyncio.create_task(c.post("/analyze"))
            await asyncio.wait_for(first.wait(), 2)
            fast = await c.post("/analyze")
            release.set()
            failed = await slow
            assert fast.status_code == 200 and failed.status_code == 504
            assert all(event["status"] == "success" for event in timings(fast))
            bad = timings(failed)
            assert [e["operation"] for e in bad if e["model"]] == ["v1.dossier"]
            assert not any(e["operation"].startswith("v2.") for e in bad)

    asyncio.run(run())


def test_deadline_is_logged_even_when_cancelling_inflight_inference():
    async def stalled(req):
        await asyncio.sleep(10)

    app = create_app(Settings(timeout=1), transport(stalled))
    with TestClient(app) as c:
        result = c.post("/analyze")
        assert result.status_code == 504
        events = timings(result)
        assert events[0]["error_code"] == "TIMEOUT"
        calls = [x for x in events if x["event_type"] == "model.call"]
        assert len(calls) == 1 and calls[0]["error_code"] == "CANCELLED"
        assert calls[0]["duration_ms"] >= 900


def test_recovery_and_preparation_per_inference_instance():
    configured = None
    prepared = []
    calls = []

    def respond(request):
        if request.url.path == "/health":
            if configured is None:
                raise httpx.ConnectError("Service is not running")
            return httpx.Response(200, json={
                "model": "qwen4", "ready": True, "instance": configured, "nli": True, "events": []
            })
        if request.url.path == "/v1/prepare":
            prepared.append(configured)
            docs = json.loads(request.content)["documents"]
            scores = {str(i): [0.98] * len(doc["candidates"]) for i, doc in enumerate(docs, 1)}
            events = [{
                "event_type": "model.call", "operation": op, "model": model, "document_id": "D17-1",
                "occurred_at": "2026-01-01T10:00:00Z", "status": "success", "error_code": None,
                "duration_ms": 184,
            } for op, model in (
                ("extract.entities", "gliner2.5-multi-v1"),
                ("classify.status", "mdeberta-v3-base-finetuned"),
            )]
            return httpx.Response(200, json={
                "entities": {"1": {"contract": ["Д-17"]}}, "scores": scores,
                "instance": configured, "events": events,
            })
        assert request.url.path == "/v1/chat/completions"
        calls.append(request.headers["X-MMA-Instance"])
        inputs = json.loads(json.loads(request.content)["messages"][1]["content"])
        assert inputs["entities"] == {"1": {"contract": ["Д-17"]}}
        assert {item["label"] for item in inputs["document_status"]} == {"achieved"}
        return completion(sample("4" in inputs["documents"]))

    app = create_app(Settings(), httpx.MockTransport(respond))
    with TestClient(app) as c:
        assert not c.get("/health").json()["ready"]
        assert c.post("/analyze").status_code == 503
        previous = None
        for i in range(2):
            configured = str(uuid4())
            health = c.get("/health")
            assert health.json()["ready"]
            latest = health.headers["X-MMA-Instance"]
            assert latest != previous and latest == c.get("/health").headers["X-MMA-Instance"]
            previous = latest
            assert [x["model"] for x in timings(health, "X-MMA-Preparation") if x["model"]] == [
                "gliner2.5-multi-v1", "mdeberta-v3-base-finetuned"
            ]
            assert c.post("/analyze").status_code == 200
            assert len(prepared) == i + 1 and prepared[-1] == configured
            assert calls[-2:] == [configured, configured]


@pytest.mark.parametrize("bad", [
    {"entities": {"1": {"company": ["not in document"]}}},
    {"scores": {"1": [0.9]}},
    {"events": [{"operation": "private-data"}]},
])
def test_bad_preparation_stops_generation(bad):
    instance = str(uuid4())

    def respond(request):
        if request.url.path == "/health":
            return httpx.Response(200, json={
                "ready": True, "model": "qwen4", "nli": False, "instance": instance, "events": []
            })
        assert request.url.path == "/v1/prepare"
        return httpx.Response(200, json={
            "instance": instance, "entities": {}, "scores": {}, "events": []
        } | bad)

    with TestClient(create_app(Settings(), httpx.MockTransport(respond))) as c:
        health = c.get("/health")
        assert not health.json()["ready"] and c.post("/analyze").status_code == 503
        events = timings(health, "X-MMA-Preparation")
        assert "private-data" not in str(events) and events[-1]["status"] == "failure"


@pytest.mark.parametrize("change", [{"revision": "old"}, {"gliner": False}, {"nli": True}])
def test_requested_profile_checked_before_preparation_and_on_each_report(change, monkeypatch):
    monkeypatch.setenv("DEMO_MODEL", "qwen4")
    monkeypatch.setenv("DEMO_MODEL_REVISION", "current")
    monkeypatch.setenv("DEMO_GLINER", "true")
    monkeypatch.setenv("DEMO_NLI", "false")
    monkeypatch.setenv("MMA_INFERENCE_URL", "http://inference:8100")
    instance = str(uuid4())
    profile = {
        "ready": True, "model": "qwen4", "instance": instance, "events": [],
        "revision": "current", "gliner": True, "nli": False,
    }
    active = profile | change

    def respond(request):
        if request.url.path == "/health":
            return httpx.Response(200, json=active)
        assert active == profile and request.url.path == "/v1/prepare"
        return httpx.Response(200, json={"instance": instance, "entities": {}, "scores": {}, "events": []})

    with TestClient(create_app(Settings.from_env(), httpx.MockTransport(respond))) as c:
        assert c.post("/analyze").status_code == 503
        active = profile
        assert c.get("/health").json()["ready"]
        active = profile | change
        assert not c.get("/health").json()["ready"] and c.post("/analyze").status_code == 503
