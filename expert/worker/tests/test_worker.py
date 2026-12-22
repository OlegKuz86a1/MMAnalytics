import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from expert.worker.analysis import InvalidEvidence, apply_cascade, load_documents, version_result
from expert.worker.app import Settings, create_app
from expert.worker.research import Candidate, check_model, decision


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
        assert request.url.host == "model"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4"}]})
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

    app = create_app(Settings(), httpx.MockTransport(respond))
    with TestClient(app) as c:
        assert c.get("/live").json()["ok"]
        assert c.get("/health").json() == {"ready": True, "model": "qwen4"}
        assert c.get("/docs").status_code == 404
        response = c.post("/analyze", json={"model": "other", "documents": ["test-marker"]})
        assert response.status_code == 200
        assert seen == [3, 4]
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
        Settings(llm_url=url)


def test_missing_model_never_generates():
    def unavailable(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": [{"id": "other"}]})

    with TestClient(create_app(Settings(), httpx.MockTransport(unavailable))) as client:
        assert not client.get("/health").json()["ready"]
        assert client.post("/analyze").status_code == 503


@pytest.mark.parametrize("response", ["incomplete", "unsupported", "not-json", "timeout", "error"])
def test_refuse_without_fallback(response):
    def invalid(req):
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "qwen4"}]})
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

    with TestClient(create_app(Settings(), httpx.MockTransport(invalid))) as client:
        r = client.post("/analyze")
        assert r.status_code == (504 if response == "timeout" else 502)
        assert "details-must-not-leak" not in r.text and "versions" not in r.text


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
    app = create_app(Settings(), httpx.MockTransport(lambda req: httpx.Response(500)))
    with TestClient(app) as client:
        asyncio.run(app.state.engine.slots.acquire())
        assert client.post("/analyze").status_code == 429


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


def test_reject_unexpected_weights(tmp_path):
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors"):
        (tmp_path / name).write_bytes(b"test")
    with pytest.raises(ValueError, match="весов"):
        check_model(tmp_path, "0" * 64)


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


def test_unset_optional_revision(monkeypatch):
    monkeypatch.setenv("DEMO_MODEL_REVISION", "")
    assert Settings.from_env().revision == "unverified"


@pytest.mark.parametrize(
    "endpoint, engine",
    [("http://127.0.0.1:11434/v1", "auto"), ("http://model:8090/v1", "ollama")],
)
def test_native_ollama(endpoint, engine):
    settings = Settings(
        engine=engine, llm_url=endpoint, model="qwen3.5:27b-q4_K_M", revision="a" * 64
    )

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": settings.model, "digest": settings.revision}]}
            )
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert not body["think"] and not body["stream"]
        assert body["model"] == settings.model
        assert body["options"] == {
            "temperature": 0,
            "seed": 42,
            "num_ctx": 8192,
            "num_predict": 1200,
        }
        assert body["format"]["type"] == "object"
        docs = json.loads(body["messages"][1]["content"])["documents"]
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"content": json.dumps(sample("4" in docs))},
            },
        )

    with TestClient(create_app(settings, httpx.MockTransport(respond))) as client:
        assert client.get("/health").json()["ready"]
        assert client.post("/analyze").status_code == 200


def test_native_ollama_wrong_version():
    def respond(request):
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": "qwen4", "digest": "b" * 64}]})

    settings = Settings(engine="ollama", revision="a" * 64)
    with TestClient(create_app(settings, httpx.MockTransport(respond))) as client:
        assert not client.get("/health").json()["ready"]
        assert client.post("/analyze").status_code == 503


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
