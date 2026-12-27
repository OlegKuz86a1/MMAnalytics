import asyncio
import hmac
import json
import sqlite3
from contextlib import asynccontextmanager, closing
from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from docx import Document

from osint_agent import event_log, processing
from osint_agent.api import documents, pitchdeck
from osint_agent.market.providers.factory import get_llm_client
from osint_agent.pitchdeck import project, slide_vision
from osint_agent.pitchdeck.llm import LocalLLMError, LocalTextClient
from osint_agent.pitchdeck.models import DeckAnalysis, Slide
from osint_agent.research.review import profile

BASE = "/api/v1/pitchdeck"
URL = "http://inference:8100"
KEY = uuid4().hex
ACTOR = "test-actor"
AUTH = {"X-MMA-Workspace-Key": KEY, "X-MMA-Actor": ACTOR}


@pytest.fixture
def environment(monkeypatch, tmp_path):
    events = []
    sent = []
    signer = uuid4().hex
    monkeypatch.setenv("PITCHDECK_DATA_DIR", str(tmp_path / "decks"))
    monkeypatch.setenv("MMA_WORKSPACE_ENABLED", "true")
    monkeypatch.setenv("MMA_INFERENCE_URL", URL)
    monkeypatch.setenv("MMA_DECK_AUTO", "0")
    monkeypatch.setenv("MMA_SLIDE_VISION", "1")
    monkeypatch.setenv("PITCHDECK_LOCAL_API", "https://external.invalid")
    for env, secret in (
        ("MMA_WORKSPACE_KEY", KEY),
        ("MMA_AUDIT_HMAC_KEY", signer),
        ("MMA_AUDIT_DATABASE_URL", "postgresql://test.invalid"),
    ):
        path = tmp_path / env
        path.write_text(secret)
        monkeypatch.setenv(f"{env}_FILE", str(path))

    def infer(request):
        sent.append(request)
        assert str(request.url).startswith(URL + "/v1/")
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen4"}]})
        assert request.url.path == "/v1/chat/completions"
        assert json.loads(request.content)["model"] == "qwen4"
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    original = LocalTextClient.__init__

    def connect(self, base_url, model):
        original(self, base_url, model, transport=httpx.MockTransport(infer))

    monkeypatch.setattr(LocalTextClient, "__init__", connect)
    monkeypatch.setattr(event_log.EventWriter, "start", lambda self: None)
    monkeypatch.setattr(event_log.EventWriter, "write", lambda self, row: events.append(row))
    return events, sent, signer


@asynccontextmanager
async def opened():
    app = processing.create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://processing"
        ) as client:
            yield client, app.state.processing


def test_private_profile_rejects_bad_credentials_and_cloud(environment, monkeypatch):
    monkeypatch.setenv("MMA_INFERENCE_URL", "http://inference:8100@external.invalid")
    with pytest.raises(ValueError):
        processing.create_app()
    monkeypatch.setenv("MMA_INFERENCE_URL", URL)
    monkeypatch.delenv("MMA_WORKSPACE_KEY_FILE")
    monkeypatch.setenv("MMA_WORKSPACE_KEY", KEY)
    with pytest.raises(ValueError):
        processing.create_app()
    with pytest.raises(LocalLLMError):
        LocalTextClient("http://127.0.0.1:8090/v1", "qwen4")
    assert profile().base_url == get_llm_client().settings.base_url == URL + "/v1"
    assert not slide_vision.enabled()


async def test_gateway_only_and_no_spoofing(environment, monkeypatch):
    events, _, signer = environment
    async with opened() as (client, jobs):
        assert (await client.get("/health")).json() == {
            "active": 0,
            "model": "qwen4",
            "ready": True,
            "service": "processing",
            "status": "ok",
        }
        for path in ("/", "/docs", "/openapi.json", BASE + "/status", "/api/v2/research"):
            assert (await client.get(path)).status_code == 403
        assert (await client.post("/health")).status_code == 403
        for headers in (
            {"X-MMA-Workspace-Key": KEY},
            {**AUTH, "X-MMA-Workspace-Key": "wrong"},
            {**AUTH, "X-MMA-Actor": "invalid actor"},
            [*AUTH.items(), ("X-MMA-Actor", "other")],
            [*AUTH.items(), ("X-MMA-Workspace-Key", "other")],
            {"X-User": ACTOR, "Authorization": "Bearer " + KEY},
        ):
            assert (await client.get(BASE + "/status", headers=headers)).status_code == 403
        request = uuid4()
        headers = {
            **AUTH,
            "X-Request-ID": str(request),
            "X-MMA-Network": "192.0.2.0/24",
            "X-User": "other",
            "X-Forwarded-For": "203.0.113.1",
        }
        result = await client.get(BASE + "/status", headers=headers)
        assert result.json()["model_installed"] is True
        assert (
            events[-1]["actor_id"] == hmac.digest(signer.encode(), ACTOR.encode(), "sha256").hex()
        )
        assert events[-1]["authenticated"] is True
        assert events[-1]["request_id"] == request
        assert events[-1]["source_ip"] == "192.0.2.0/24"
        assert ACTOR not in repr(events) and KEY not in repr(events)
        assert (await client.get(BASE + "/projects/deals", headers=AUTH)).is_success
        assert (await client.get("/api/v2/research", headers=AUTH)).is_success
        with pytest.raises(BlockingIOError):
            async with opened():
                pass
        assert jobs.running

        async def offline():
            return {"available": False}

        monkeypatch.setattr(pitchdeck, "model_status", offline)
        response = await client.get("/health")
        assert response.status_code == 503 and not response.json()["ready"]


async def test_deck_file_secrets_are_private(environment, monkeypatch, tmp_path, caplog):
    keys = {name: uuid4().hex for name in ("CHECKO_API_KEY", "EXA_API_KEY", "TAVILY_API_KEY")}
    for name, value in keys.items():
        path = tmp_path / name
        path.write_text(value + "\n")
        monkeypatch.setenv("MMA_DECK_" + name, "legacy")
        monkeypatch.setenv("MMA_DECK_" + name + "_FILE", str(path))
    assert pitchdeck.v.credentials() == keys
    async with opened() as (client, jobs):
        response = await client.get(BASE + "/projects/settings", headers=AUTH)
        assert response.json()["providers"] == {
            "CHECKO": True, "EXA": True, "TAVILY": True, "YANDEX": False,
        }
        yandex = {k: uuid4().hex for k in ("YANDEX_API_KEY", "YANDEX_FOLDER_ID")}
        for key_name, secret in yandex.items():
            secret_path = tmp_path / key_name
            secret_path.write_text(secret)
            monkeypatch.setenv("MMA_DECK_" + key_name + "_FILE", str(secret_path))
        response = await client.get(BASE + "/projects/settings", headers=AUTH)
        assert all(response.json()["providers"].values())
        assert not any(key in response.text + caplog.text for key in (keys | yandex).values())
    path.write_text(keys[name] + "\nextra")
    with pytest.raises(ValueError) as err:
        processing.create_app()
    assert keys[name] not in str(err.value)
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED")
    assert set(pitchdeck.v.credentials().values()) == {"legacy"}


def word():
    data = BytesIO()
    doc = Document()
    doc.add_paragraph("Синтетические данные")
    doc.save(data)
    return data.getvalue()


async def _upload(client):
    result = await client.post(
        BASE + "/projects", headers=AUTH, files={"files": ("test.docx", word())}
    )
    assert result.status_code == 202
    return result.json()["id"]


async def idle(jobs):
    async def wait():
        while jobs.active():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), timeout=20)


async def test_restart_once_per_stage_and_recover_after_publish(environment, monkeypatch):
    events, sent, _ = environment
    extraction = asyncio.Event()
    generating = asyncio.Event()

    async def blocked(*args, **kwargs):
        extraction.set()
        await asyncio.Event().wait()

    async def extract(path, client, **kwargs):
        text = kwargs["raw_slides"][0].text
        assert "Синтетические данные" in text
        await client.chat_json(text, schema={"type": "object"})
        return DeckAnalysis(
            filename=kwargs["filename"],
            model=client.model,
            report_version=2,
            slide_count=1,
            slides=[Slide(number=1, text=text)],
        )

    async def pause(*args, **kwargs):
        generating.set()
        await asyncio.Event().wait()

    async def core(rec, folder, docs, client, progress):
        return dict(
            version=1, sections=[], finance_only=True, revision=project.revision(docs, None)
        )

    async def noop(*args):
        return None

    monkeypatch.setattr(pitchdeck, "analyze_deck", blocked)
    monkeypatch.setattr(documents.orchestrator, "core", pause)
    async with opened() as (client, jobs):
        aid = await _upload(client)
        await asyncio.wait_for(extraction.wait(), timeout=3)
        assert (await client.get("/health")).json()["active"] == 1
        analysis = jobs.history(aid)[0]
        assert analysis["state"] == "running"
    monkeypatch.setattr(pitchdeck, "analyze_deck", extract)
    async with opened() as (client, jobs):
        await asyncio.wait_for(generating.wait(), timeout=3)
        report, recovered = jobs.history(aid)
        assert recovered["state"] == "done" and recovered["attempts"] == 2
        assert recovered["job_id"] == analysis["job_id"]
        assert report["state"] == "running" and report["run_id"] == analysis["run_id"]
        duplicate = await client.post(BASE + f"/projects/{aid}/report", headers=AUTH)
        assert duplicate.status_code == 409
    monkeypatch.setattr(documents.orchestrator, "core", core)
    monkeypatch.setattr(documents.orchestrator, "visual_stage", noop)
    monkeypatch.setattr(documents.investment, "prepare", noop)
    monkeypatch.setattr(documents.investment_sections, "prepare", noop)
    monkeypatch.setattr(documents, "_add_finance", noop)
    async with opened() as (client, jobs):
        await idle(jobs)
        response = await client.get(BASE + f"/analyses/{aid}", headers=AUTH)
        done = response.json()["jobs"][0]
        assert done["job_id"] == report["job_id"]
        assert done["state"] == "done" and done["attempts"] == 2
        project_dir = jobs.repo.folder(aid)
        assert (project_dir / "summary-v1.json").exists()
        with closing(sqlite3.connect(jobs.repo.db_path)) as db, db:
            db.execute("UPDATE processing_jobs SET state='running' WHERE kind='report'")
        (project_dir / "report-pending.json").write_text('{"version":1}')
    async with opened() as (client, jobs):
        assert jobs.active() == 0
        assert jobs.history(aid)[0]["state"] == "done"
        assert jobs.history(aid)[0]["attempts"] == 2
        assert not (project_dir / "summary-v2.json").exists()
        assert not (project_dir / "report-pending.json").exists()
    assert len([r for r in sent if r.method == "POST"]) == 1
    audited = [e for e in events if str(e["run_id"]) == analysis["run_id"]]
    recovered = [e["operation"] for e in audited
                 if e["event_type"] == "processing.job" and e.get("error_code") == "worker_interrupted"]
    assert recovered == ["analysis", "report"]
    assert len({e["session_id"] for e in audited}) == 1
    assert len({e["actor_id"] for e in audited}) == 1
    assert any(e["model"] == "qwen4" for e in audited if e["event_type"] == "model.call")
    assert any(e["status"] == "success" for e in audited if e["event_type"] == "report.generate")
    assert "test.docx" not in repr(events) and "Синтетические данные" not in repr(events)


async def test_snapshot_changed_on_disk_rejects_stale_retry(environment, monkeypatch):
    extraction = asyncio.Event()

    async def blocked(*args, **kwargs):
        extraction.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(pitchdeck, "analyze_deck", blocked)
    async with opened() as (client, jobs):
        aid = await _upload(client)
        await asyncio.wait_for(extraction.wait(), timeout=3)
        path = jobs.repo.deck_path(aid)
    path.write_bytes(b"changed")
    async with opened() as (client, jobs):
        await idle(jobs)
        assert jobs.history(aid)[0]["error_code"] == "inputs_changed"
        assert jobs.repo.get(aid)["status"] == "failed"
        assert not (jobs.repo.folder(aid) / "summary.json").exists()


async def test_transient_model_failure_retries_same_extraction(environment, monkeypatch):
    attempts = []

    async def intermittent(*args, **kwargs):
        attempts.append(event_log.job_identity()["run_id"])
        if len(attempts) == 1:
            raise LocalLLMError("llm_unavailable", "Недоступно")
        raise LocalLLMError("llm_bad_json", "Некорректный ответ")

    monkeypatch.setattr(pitchdeck, "analyze_deck", intermittent)
    async with opened() as (client, jobs):
        aid = await _upload(client)
        await idle(jobs)
        (job,) = jobs.history(aid)
        assert job["attempts"] == 2 and attempts == [job["run_id"], job["run_id"]]
        assert job["state"] == "failed" and job["error_code"] == "llm_bad_json"


async def test_uploaded_document_does_not_publish_an_empty_model_answer(environment):
    events, sent, _ = environment
    async with opened() as (client, jobs):
        aid = await _upload(client)
        await idle(jobs)
        response = await client.get(BASE + f"/analyses/{aid}", headers=AUTH)
        assert response.status_code == 200
        record = response.json()
        assert record["status"] == "done"
        assert record["result"]["model"] == "qwen4"
        assert record["result"]["input_mode"] == "text"
        assert record["result"]["slides"][0]["text"].endswith("Синтетические данные\n")
        assert any(request.method == "POST" for request in sent)
        assert [(job["kind"], job["state"]) for job in record["jobs"]] == [
            ("report", "failed"),
            ("analysis", "done"),
        ]
        project_url = BASE + f"/projects/{aid}"
        result = await client.get(project_url, headers=AUTH)
        assert result.status_code == 200
        assert result.json()["report"] is None
        assert result.json()["error"]
        assert any(e["operation"] == "project.summary" and e["status"] == "failure" for e in events)


async def test_restart_during_company_check_resumes_before_report(environment, monkeypatch):
    entered = asyncio.Event()

    async def hold(*args):
        entered.set()
        await asyncio.Event().wait()

    async def resolved(folder, report, *args):
        return {"digest": pitchdeck.v.digest(report), "alerts": []}

    async def incomplete(*args):
        raise documents.orchestrator.IncompleteResearch()

    monkeypatch.setattr(pitchdeck, "auto_enabled", lambda: True)
    monkeypatch.setattr(documents.orchestrator, "identify", hold)
    async with opened() as (client, jobs):
        aid = await _upload(client)
        await asyncio.wait_for(entered.wait(), timeout=10)
        first, analysis = jobs.history(aid)
        assert first["kind"] == "check" and first["state"] == "running"
    monkeypatch.setattr(documents.orchestrator, "identify", resolved)
    monkeypatch.setattr(documents.orchestrator, "core", incomplete)
    async with opened() as (client, jobs):
        await idle(jobs)
        report, resumed, original = jobs.history(aid)
        assert resumed["job_id"] == first["job_id"] and resumed["attempts"] == 2
        assert resumed["state"] == "done" and report["state"] == "failed"
        assert original["job_id"] == analysis["job_id"]
        assert resumed["run_id"] == original["run_id"] == report["run_id"]
        assert jobs.repo.get(aid)["verification_state"] == "complete"
