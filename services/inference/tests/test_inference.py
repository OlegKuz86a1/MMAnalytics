import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from services.inference.app import Settings, create_app
from services.inference.research import LocalResearch, check_model


def payload(model="qwen4"):
    return {
        "model": model,
        "messages": [{"role": "system", "content": "instructions"}, {"role": "user", "content": "data"}],
        "temperature": 0,
        "max_tokens": 1500,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "dossier_evidence", "schema": {"type": "object"}, "strict": True},
        },
    }


def test_reject_unexpected_weights(tmp_path):
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "model.safetensors"):
        (tmp_path / name).write_bytes(b"test")
    with pytest.raises(ValueError, match="весов"):
        check_model(tmp_path, "0" * 64)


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
        assert body["messages"] == payload(settings.model)["messages"]
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"content": json.dumps({"result": 42})},
            },
        )

    with TestClient(create_app(settings, httpx.MockTransport(respond))) as client:
        assert client.get("/health").json()["ready"]
        result = client.post("/v1/chat/completions", json=payload(settings.model))
        assert result.status_code == 200
        assert json.loads(result.json()["choices"][0]["message"]["content"]) == {"result": 42}
        assert client.get("/api/tags").json()["models"][0]["digest"] == settings.revision
        original = payload(settings.model)
        response = client.post("/api/chat", json={
            "model": settings.model,
            "messages": original["messages"],
            "format": original["response_format"]["json_schema"]["schema"],
        })
        assert response.json()["done"] is True


def test_native_ollama_wrong_version():
    def respond(request):
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": "qwen4", "digest": "b" * 64}]})

    settings = Settings(engine="ollama", revision="a" * 64)
    with TestClient(create_app(settings, httpx.MockTransport(respond))) as client:
        assert not client.get("/health").json()["ready"]
        assert client.post("/v1/chat/completions", json=payload()).status_code == 503


def runtime(request):
    assert request.url.host == "model" and request.url.port == 8090
    assert "authorization" not in request.headers
    if request.url.path == "/v1/models":
        return httpx.Response(200, json={"data": [{"id": "qwen4"}, {"id": "other"}]})
    assert request.url.path == "/v1/chat/completions"
    body = json.loads(request.content)
    assert body["stream"] is False
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["model"] == "qwen4" and body["temperature"] == 0
    return httpx.Response(200, json={
        "choices": [{"message": {"content": "{}", "reasoning_content": "private"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2, "extra": "private"},
    })


def test_workspace_and_demo_contract():
    app = create_app(Settings(), httpx.MockTransport(runtime))
    with TestClient(app) as c:
        assert c.get("/live").json()["ok"]
        health = c.get("/health").json()
        assert health["status"] == "ok" and health["ready"]
        assert health["events"][0]["operation"] == "models.load"
        assert c.get("/v1/models").json()["data"] == [{"id": "qwen4", "object": "model"}]
        for name in ("deck", "dossier_evidence", "market_response", None):
            data = payload()
            if name:
                data["response_format"]["json_schema"]["name"] = name
            else:
                data.pop("response_format")
                data.pop("stream")
            response = c.post(
                "/v1/chat/completions",
                json=data,
                headers={"Authorization": "Bearer fake", "X-MMA-Instance": health["instance"]},
            )
            assert response.status_code == 200 and "private" not in response.text
            assert response.json()["choices"][0]["message"]["content"] == "{}"
            assert response.json()["usage"] == {"prompt_tokens": 10, "completion_tokens": 2}
        stale = c.post("/v1/chat/completions", json=payload(), headers={"X-MMA-Instance": "stale"})
        assert stale.status_code == 503
        assert c.get("/api/tags").status_code == c.get("/docs").status_code == 404
        assert c.post("/api/chat", json=payload()).status_code == 404
        assert c.post("/v1/other", json=payload()).status_code == 404


@pytest.mark.parametrize("change", [
    {"model": "other"}, {"stream": True}, {"messages": []}, {"max_tokens": 4097},
    {"messages": [{"role": "system", "content": "private", "images": ["data"]}]},
    {"chat_template_kwargs": {"enable_thinking": True}},
    {"temperature": 2}, {"tools": []}, {"url": "https://example.test/"},
])
def test_bad_options_never_forwarded(change):
    with TestClient(create_app(Settings(), httpx.MockTransport(lambda req: pytest.fail()))) as c:
        result = c.post("/v1/chat/completions", json=payload() | change)
        assert result.status_code in {400, 422} and "private" not in result.text


def test_body_limit_and_no_invalid_documents():
    with TestClient(create_app(Settings(), httpx.MockTransport(lambda req: pytest.fail()))) as c:
        assert c.post("/v1/prepare", json={"data": "a" * 1048576}).status_code == 413
        assert c.post("/v1/prepare", content="{}").status_code == 415
        invalid = {"text": "test", "candidates": [{"context": "test", "value": "invented"}]}
        assert c.post("/v1/prepare", json={"documents": [invalid]}).status_code == 422
        assert c.post("/v1/prepare", json={"documents": []}).status_code == 422


def test_preparation_diagnostics(monkeypatch):
    from expert.worker.telemetry import measure

    def fake(self, docs):
        assert docs[0].candidates[0].value == "10"
        with measure("extract.entities", event_type="model.call", model="gliner2.5-multi-v1", source=1):
            entities = {1: {"company": ["Test"]}}
        with measure("classify.status", event_type="model.call", model="mdeberta-v3-base-finetuned", source=1):
            scores = {1: [0.98]}
        return entities, scores

    monkeypatch.setattr(LocalResearch, "prepare", fake)
    with TestClient(create_app(Settings(), httpx.MockTransport(runtime))) as c:
        doc = {"text": "Test 10", "candidates": [{"context": "Test 10", "value": "10"}]}
        prepared = c.post("/v1/prepare", json={"documents": [doc]}).json()
        assert prepared["instance"] == c.get("/health").json()["instance"]
        assert prepared["entities"]["1"]["company"] == ["Test"]
        assert prepared["scores"] == {"1": [0.98]}
        assert [x["operation"] for x in prepared["events"]] == ["extract.entities", "classify.status"]
        assert all(x["duration_ms"] >= 0 and x["document_id"] == "D17-1" for x in prepared["events"])


def test_broken_weights_prevent_preparation(monkeypatch):
    def broken(*args):
        raise ValueError("private")

    monkeypatch.setattr(LocalResearch, "__init__", broken)
    with TestClient(create_app(Settings(gliner=True), httpx.MockTransport(runtime))) as c:
        health = c.get("/health")
        assert "private" not in health.text and health.json()["ready"] is False
        assert health.json()["events"][0]["error_code"] == "INVALID_VALUE"
        assert c.post("/v1/prepare", json={}).status_code == 503


@pytest.mark.parametrize("code", [302, 429, 500, 503, 504])
def test_failed_generation_never_leaks_or_redirects(code):
    def respond(request):
        if request.method == "GET":
            return runtime(request)
        return httpx.Response(code, text="private", headers={"location": "https://example.test/"})

    with TestClient(create_app(Settings(), httpx.MockTransport(respond))) as c:
        result = c.post("/v1/chat/completions", json=payload())
        assert result.status_code == (code if code in {429, 503, 504} else 502)
        assert "private" not in result.text and "location" not in result.headers


def test_bounded_generation_and_deadline():
    async def run():
        busy = asyncio.Event()

        async def stalled(request):
            if request.method == "GET":
                return runtime(request)
            busy.set()
            await asyncio.sleep(10)

        app = create_app(Settings(timeout=1), httpx.MockTransport(stalled))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://inference") as client,
        ):
            first = asyncio.create_task(client.post("/v1/chat/completions", json=payload()))
            await asyncio.wait_for(busy.wait(), 2)
            assert (await client.post("/v1/chat/completions", json=payload())).status_code == 429
            assert (await first).status_code == 504
            assert not app.state.engine.slots.locked()

    asyncio.run(run())
