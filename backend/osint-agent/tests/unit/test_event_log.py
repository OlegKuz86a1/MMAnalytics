import asyncio
import hashlib
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from docx import Document

from osint_agent import event_log
from osint_agent.api import pitchdeck
from osint_agent.main import create_app
from osint_agent.pitchdeck.llm import LocalLLMError, OllamaClient
from osint_agent.pitchdeck.repository import PitchDeckRepository

DEALS = "/api/v1/pitchdeck/projects/deals"


def _client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.0.2.77", 123)),
        base_url="https://test",
        headers={"X-Forwarded-For": "203.0.113.29", "X-User": "privateuser"},
    )


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(pitchdeck, "_repository", PitchDeckRepository(tmp_path))
    monkeypatch.setenv("MMA_AUDIT_DATABASE_URL", os.getenv("MMA_TEST_AUDIT_DATABASE_URL", "unused"))
    monkeypatch.setenv("MMA_AUDIT_HMAC_KEY", uuid4().hex)
    monkeypatch.setenv("KNOWLEDGE_USER_ACCESS", "privateuser:privatekey:ws")
    return create_app()


@pytest.fixture
def entries(app, monkeypatch):
    collected = []
    monkeypatch.setattr(app.state.audit_writer, "write", collected.append)
    return collected


async def _room(client):
    data = BytesIO()
    doc = Document()
    doc.add_paragraph("confidential text")
    doc.save(data)
    payload = data.getvalue()
    deal = (await client.post(DEALS, json={"name": "privatecompany"})).json()["id"]
    path = f"{DEALS}/{deal}/files/"
    fields = {"file": ("confidential-name.docx", payload)}
    upload = await client.post(path + "ic1?revision=1&token=privatetoken", files=fields)
    assert upload.is_success
    key = upload.json()["files"][0]["id"]
    failed = await client.post(path + "ic1?revision=2", files=fields)
    assert failed.status_code == 409
    assert (await client.get(path + key)).content == payload
    return deal, key, payload


async def test_audit_room_session_separation_privacy_and_failures(app, entries):
    async with _client(app) as client:
        deal, key, payload = await _room(client)
        assert len({e["session_id"] for e in entries}) == 1
        assert all(e["source_ip"] == "192.0.2.0/24" and not e["authenticated"] for e in entries)
        assert all(e.get("actor_id") is None for e in entries)
        requests = [e for e in entries if e["event_type"] == "http.request"]
        assert len({e["request_id"] for e in requests}) == 4
        assert all(deal not in e["operation"] and "?" not in e["operation"] for e in requests)
        assert any("{deal_id}" in e["operation"] for e in requests)
        success, failed = [e for e in entries if e["event_type"] == "document.upload"]
        read = next(e for e in entries if e["event_type"] == "document.read")
        for entry in (success, read):
            assert entry["document_id"] == key and entry["project_id"] == deal
            assert entry["document_size"] == len(payload)
            assert entry["document_sha256"] == hashlib.sha256(payload).hexdigest()
            assert entry["document_type"] == "docx" and entry["status"] == "success"
        assert failed["status"] == "failure" and failed["error_code"] == "http_409"
        assert failed["request_id"] == requests[2]["request_id"]
        cookie = client.cookies.get(event_log.COOKIE)
        client.cookies.clear()
        client.cookies.set(event_log.COOKIE, cookie[:-1] + ("a" if cookie[-1] != "a" else "0"))
        await client.get("/api/v1/privateurl?key=privatekey")
        assert entries[-1]["session_id"] != success["session_id"]
        assert entries[-1]["operation"] == "GET unmatched"
        assert sum(e["event_type"] == "session.open" for e in entries) == 2
        for secret in ("private", "confidential", "192.0.2.77", "203.0.113.29", cookie):
            assert secret not in repr(entries)


async def test_principal_is_trusted_only_after_authentication(app, entries):
    async with _client(app) as client:
        for key in ["wrongkey", "privatekey"]:
            await client.post("/api/v1/knowledge/search", headers={"X-Api-Key": key}, json={})
        await client.get(DEALS)
    denied, verified, anonymous = [e for e in entries if e["event_type"] == "http.request"]
    assert denied["status"] == "denied" and denied["authenticated"] is False
    assert verified["authenticated"] is True and len(verified["actor_id"]) == 64
    assert not anonymous["authenticated"] and anonymous["actor_id"] is None
    assert all(secret not in repr(entries) for secret in ["wrongkey", "privateuser", "privatekey"])


async def test_background_timing_retries_errors_and_context(app, entries):
    tasks = []
    projects = [uuid4(), uuid4()]

    @event_log.tracked("report.generate", "demo")
    async def work(key):
        invalid = key == projects[1]
        await asyncio.to_thread(event_log.emit, "stage.check", "stage.thread", "success")

        def model(_request):
            return httpx.Response(
                200, json={"message": {"content": "private" if invalid else "{}"}}
            )

        llm = OllamaClient(
            "http://127.0.0.1:11434", "qwen:27b", transport=httpx.MockTransport(model)
        )
        try:
            await llm.chat_json("privateprompt", schema={})
        except LocalLLMError as exc:
            event_log.failed(exc)
        finally:
            await llm.aclose()

    @app.post("/api/test/{index}")
    async def start(index: int):
        event_log.bind_project(projects[index])
        tasks.append(asyncio.create_task(work(projects[index])))

    async with _client(app) as client:
        await asyncio.gather(*(client.post(f"/api/test/{i}") for i in range(2)))
        await asyncio.gather(*tasks)
    assert len({e["run_id"] for e in entries}) == 2
    for i, project in enumerate(projects):
        group = [e for e in entries if e["project_id"] == str(project)]
        assert len({e["request_id"] for e in group}) == 1
        assert len({e["run_id"] for e in group}) == 1
        assert any(e["operation"] == "stage.thread" for e in group)
        call = next(e for e in group if e["event_type"] == "model.call")
        assert call["model"] == "qwen:27b" and call["duration_ms"] >= 0
        assert call["error_code"] == ("llm_bad_json" if i else None)
        begin, end = [e for e in group if e["event_type"] == "report.generate"]
        assert begin["status"] == "started" and end["status"] == ("failure" if i else "success")
        assert end["duration_ms"] >= call["duration_ms"]
    assert "private" not in repr(entries)


def test_failed_transport_never_reveals_url(monkeypatch, caplog):
    import psycopg

    def fail(*args, **kwargs):
        raise RuntimeError("private-error")

    monkeypatch.setattr(psycopg, "connect", fail)
    writer = event_log.EventWriter("private-url")
    writer.start()
    with event_log.recovery(writer):
        event_log.emit("stage.check", "stage", "success")
    writer.close()
    assert writer.dropped == 1 and "workspace_audit_lost" in caplog.text
    assert "private" not in caplog.text


@pytest.mark.skipif(
    not os.getenv("MMA_TEST_AUDIT_DATABASE_URL"), reason="dedicated Postgres required"
)
async def test_postgres_insert_only_writer(app):
    import psycopg

    writer = app.state.audit_writer
    writer.start()
    try:
        async with _client(app) as client:
            deal, key, payload = await _room(client)
    finally:
        await asyncio.to_thread(writer.close)
    assert writer.dropped == 0
    with psycopg.connect("") as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT event_type,status,document_id,document_size,host(source_ip),session_id
                FROM public.audit_events WHERE service='workspace' AND project_id=%s
                ORDER BY occurred_at""",
                (deal,),
            )
            rows = cur.fetchall()
            cur.execute(
                """SELECT count(*) FROM public.audit_events AS http
                JOIN public.audit_events AS doc USING (service, request_id)
                WHERE http.service = 'workspace' AND doc.project_id = %s
                  AND http.event_type = 'http.request'
                  AND doc.event_type IN ('document.upload', 'document.read')
                  AND doc.occurred_at BETWEEN http.occurred_at
                      AND http.occurred_at + (http.duration_ms + 1) * interval '1 millisecond'
                  AND (doc.status = 'success' OR
                      (doc.occurred_at = http.occurred_at
                       AND doc.duration_ms = http.duration_ms))""",
                (deal,),
            )
            assert cur.fetchone()[0] == 3
    assert {row[4] for row in rows} == {"192.0.2.0"}
    assert len({row[5] for row in rows}) == 1
    assert ("document.upload", "success", key, len(payload)) in [r[:4] for r in rows]
    assert ("document.upload", "failure") in [r[:2] for r in rows]
    assert ("document.read", "success", key) in [r[:3] for r in rows]


async def test_real_project_upload_automatic_report_failure_and_hidden_queries(
    app, entries, monkeypatch
):
    from osint_agent.api import documents
    from osint_agent.pitchdeck import checkpoints
    from osint_agent.pitchdeck.models import DeckAnalysis, Slide

    class Model:
        async def health(self):
            return {"model_installed": True}

        async def aclose(self):
            pass

    async def extraction(path, client, **kwargs):
        return DeckAnalysis(
            filename=kwargs["filename"],
            slide_count=1,
            slides=[Slide(number=1, text=kwargs["raw_slides"][0].text)],
            model="test",
        )

    async def core(*args):
        async def stage():
            raise ValueError("private-data")

        await checkpoints.checkpoint("peers.follow.privatehost", ["privateinput"], stage)

    monkeypatch.setattr(pitchdeck, "auto_enabled", lambda: False)
    monkeypatch.setattr(pitchdeck.v, "credentials", lambda: {"CHECKO_API_KEY": ""})
    monkeypatch.setattr(pitchdeck, "analyze_deck", extraction)
    monkeypatch.setattr(documents, "local", Model)
    monkeypatch.setattr(documents.orchestrator, "core", core)

    doc = Document()
    doc.add_paragraph("private content")
    data = BytesIO()
    doc.save(data)
    async with _client(app) as client:
        response = await client.post(
            "/api/v1/pitchdeck/projects", files={"files": ("private-name.docx", data.getvalue())}
        )
        assert response.status_code == 202
        for _ in range(10):
            if not pitchdeck._tasks:
                break
            await asyncio.wait_for(asyncio.gather(*pitchdeck._tasks), timeout=2)

    assert len({e["session_id"] for e in entries}) == 1
    assert len({e["run_id"] for e in entries}) == 1
    assert {e["project_id"] for e in entries} == {response.json()["id"]}
    report = [e for e in entries if e["event_type"] == "report.generate"]
    assert [e["status"] for e in report] == ["queued", "started", "failure"]
    assert report[-1]["error_code"] == "ValueError"
    assert any(e["operation"] == "deck.extract" and e["status"] == "success" for e in entries)
    assert any(e["operation"] == "report.peers" and e["status"] == "failure" for e in entries)
    assert any(e["event_type"] == "http.request" and e["status"] == "success" for e in entries)
    assert {e["document_id"] for e in entries if e["event_type"].startswith("document.")} == {
        hashlib.sha256(data.getvalue()).hexdigest()
    }
    assert "private" not in repr(entries)


async def test_interval_start_and_end_for_nested_audit_events(app, entries, monkeypatch):
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    elapsed = 0

    def now(zone):
        return origin + timedelta(milliseconds=elapsed)

    clock = SimpleNamespace(monotonic=lambda: elapsed / 1000, time=lambda: origin.timestamp())
    monkeypatch.setattr(event_log, "time", clock)
    monkeypatch.setattr(event_log, "datetime", SimpleNamespace(now=now))

    @app.get("/api/timing")
    async def timing():
        nonlocal elapsed
        elapsed = 100
        with event_log.observe("report.generate", "report"):
            elapsed = 300
            with event_log.observe("stage.check", "check"):
                elapsed = 500
                with event_log.observe("model.call", "test", model="model") as span:
                    elapsed = 1250
                    span.fail("bad_response")
                elapsed = 1500
            elapsed = 2000
        elapsed = 2500

    async with _client(app) as client:
        await client.get("/api/timing")

    begin = next(e for e in entries if e["status"] == "started")
    assert begin["occurred_at"] == origin + timedelta(milliseconds=100)
    assert begin["duration_ms"] is None
    expected = {
        "http.request": (0, 2500),
        "report.generate": (100, 2000),
        "stage.check": (300, 1500),
        "model.call": (500, 1250),
    }
    for entry in entries:
        if entry["duration_ms"] is None:
            continue
        start, end = expected.pop(entry["event_type"])
        assert entry["occurred_at"] == origin + timedelta(milliseconds=start)
        completed = entry["occurred_at"] + timedelta(milliseconds=entry["duration_ms"])
        assert completed == origin + timedelta(milliseconds=end)
    assert not expected
