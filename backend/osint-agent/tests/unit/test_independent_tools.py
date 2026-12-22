"""The five search tools operate without reading project documents."""

import asyncio
import json
import uuid

import httpx
import pytest
from fastapi import FastAPI

from osint_agent.api import research
from osint_agent.research import independent, service

SAMPLE = dict(ru="мембранные насосы", en="diaphragm pumps")
KEYS = dict(EXA_API_KEY="fake-a", TAVILY_API_KEY="fake-b")
BASE = "/api/v2/research"


@pytest.mark.parametrize("tool", independent.SECTIONS)
@pytest.mark.asyncio
async def test_only_confirmed_queries_leave(tool):
    key, topic, approved, preview = independent.prepare(
        independent.PublicTopic(tool=tool, **SAMPLE), KEYS
    )
    assert key.startswith("tool-" + tool + "-")
    assert set(r.section for r in approved) == set(independent.SECTIONS[tool])
    sent = []

    def external(req):
        sent.append((req.url.host, json.loads(req.content)["query"]))
        return httpx.Response(200, json={"results": []})

    report = await service.run(
        topic,
        lambda stage: None,
        keys=KEYS,
        transport=httpx.MockTransport(external),
        approved_requests=approved,
    )
    expected = [
        ("api.tavily.com" if q["provider"] == "Tavily" else "api.exa.ai", q["text"])
        for q in preview["queries"]
    ]
    assert sorted(sent) == sorted(expected)
    assert len(report["attempts"]) == len(sent)
    assert preview["publications"] == (8 if tool in {"patents", "radar"} else 0)


@pytest.mark.parametrize(
    "ru",
    [
        "ООО 1234567890",
        "файл.doc",
        "телефон 8 999 123 45 67",
        "Иванов Пётр Иванович",
        "email test@invalid.org",
        "токен доступа",
        "платеж по сделке",
        "инн компании",
    ],
)
def test_private_terms_rejected(ru):
    with pytest.raises(ValueError):
        independent.prepare(independent.PublicTopic(tool="market", ru=ru, en="pump"), KEYS)


@pytest.mark.asyncio
async def test_approval_scope_archive_and_replay(monkeypatch, tmp_path):
    app = FastAPI()
    app.include_router(research.router)
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.delenv("MMA_PUBLIC_FUND", raising=False)
    monkeypatch.setenv("MMA_PUBLIC_LIVE", "0")
    monkeypatch.setenv("MMA_TOOLS_LIVE", "0")
    monkeypatch.setenv("MMA_DECK_EXA_API_KEY", "never_expose_this_key")
    monkeypatch.setattr(research, "jobs", {})
    calls = []

    async def runner(t, stage, *, keys, proxy, approved_requests):
        calls.append(t.ru)
        assert not keys.get("CHECKO_API_KEY")
        row = dict(
            url="https://motors.example/series",
            excerpt="Diaphragm pumps are available in two sizes.",
            title="Diaphragm pumps",
            label="Возможный аналог",
            level="Текст из поиска",
        )
        return {
            "ru": t.ru,
            "en": t.en,
            "cutoff": "2026-05-01",
            "attempts": [{"id": 0, "status": "ok", "received": 2}],
            "sections": {
                "competitors": [
                    row,
                    dict(row, date="2030-01-01"),
                    dict(row, url="javascript:evil()"),
                ]
            },
        }

    monkeypatch.setattr(research, "run", runner)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        endpoint = BASE + "/independent/"
        body = {"tool": "competitors", **SAMPLE}
        headers = {"Idempotency-Key": str(uuid.uuid4())}
        assert (await client.post(endpoint + "preview", json=body)).status_code == 503
        monkeypatch.setenv("MMA_TOOLS_LIVE", "1")
        assert (await client.get(endpoint + "options")).json()["enabled"]
        assert (
            await client.post(BASE, json={"topic": "inn-12345"}, headers=headers)
        ).status_code == 503
        assert (
            await client.post(endpoint + "preview", json=dict(body, project="x"))
        ).status_code == 422
        preview = await client.post(endpoint + "preview", json=body)
        assert "never_expose_this_key" not in preview.text
        approved = dict(body, preview=preview.json()["preview"], consent=True)
        for changes, expected in [
            ({"consent": False}, 422),
            ({"tool": "patents"}, 409),
            ({"en": "pumps"}, 409),
        ]:
            reply = await client.post(endpoint + "start", json=approved | changes, headers=headers)
            assert reply.status_code == expected
        assert not calls and not list(tmp_path.iterdir())
        reply = await client.post(endpoint + "start", json=approved, headers=headers)
        assert reply.status_code == 202
        rid = reply.json()["run_id"]
        await asyncio.gather(*research.tasks)
        again = await client.post(endpoint + "start", json=approved, headers=headers)
        assert again.json() == reply.json() and calls == [body["ru"]]
        assert (await client.get(BASE + "/" + rid)).json()["stage"] == "done"
        history = (await client.get(BASE + "/archive/competitors?version=" + rid)).json()
        assert len(history["rows"]) == 1
        assert history["journal"][0]["received"] == 2
        assert history["journal"][0]["text"] == preview.json()["queries"][0]["text"]
        assert history["rows"][0]["title"] == "Diaphragm pumps"
        assert not (await client.get(BASE + "/archive/technology")).json()["rows"]
        assert (await client.get(BASE)).json()[0]["versions"] == [rid]
