import asyncio
import json
import uuid
from datetime import date

import httpx
import pytest
from fastapi import FastAPI

from osint_agent.api import research
from osint_agent.market.research_budget import ResearchBudget
from osint_agent.research.evidence import analyze, public_url, tables
from osint_agent.research.patents import parse, read_publications
from osint_agent.research.service import Topic, run
from osint_agent.research.signals import compare_demand, market_signals


def html(n, year=2020):
    return f"""<dd itemprop="publicationNumber">{n}</dd><time itemprop="publicationDate">{year}-02-01</time>
    <span itemprop="title">Reverse osmosis membrane</span><section itemprop="family"><h2>ID=55</h2></section>
    <section itemprop="claims"><div class="claim" num="1">A reverse osmosis membrane</div>
    <div class="claim" num="2">According to <claim-ref>claim 1</claim-ref></div>
    <div class="claim" num="3">A reverse osmosis apparatus</div></section>""".encode()


def test_claims():
    a = parse(html("US12345B2"), "US12345B2", date(2024, 1, 1))
    assert [c["number"] for c in a["claims"]] == [1, 3]
    assert a["family"] == "google:55"
    assert parse(html("US12345B2"), "US12345B2", date(2019, 1, 1))["status"] == "after_cutoff"
    with pytest.raises(ValueError):
        parse(html("US12345B2"), "US99999B2", date(2024, 1, 1))


def dataset():
    return dict(
        ru="мембраны обратного осмоса",
        en="reverse osmosis membranes",
        cutoff="2026-01-01",
        budget={},
        attempts=[dict(id=1, section="competitors", provider="exa", lang="en")],
        leads=[
            dict(
                url="https://patents.google.com/patent/" + n + "/en",
                matches=[dict(record={"title": t, "rank": i})],
            )
            for i, (n, t) in enumerate(
                [
                    ("RU12345A1", "Floor mat"),
                    ("US12345B2", "Reverse osmosis membranes"),
                    ("GB12345A1", "Reverse osmosis membrane"),
                    ("EP12345A1", "Reverse osmosis membranes"),
                ]
            )
        ],
    )


@pytest.mark.asyncio
async def test_rank_before_read_and_group():
    def handle(req):
        assert req.url.host == "patents.google.com"
        return httpx.Response(200, content=html(req.url.path.split("/")[2]))

    d = dataset()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as c:
        docs = await read_publications(d, c, ResearchBudget(max_document_reads=3), limit=3)
    assert "RU12345A1" not in docs
    result = analyze(d, docs)
    families = result["sections"]["patents"]
    assert len(families) == 1 and len(families[0]["publications"]) == 3 and families[0]["relevant"]


def test_own_domains_and_secret_urls():
    d = dataset()
    d["leads"] = [
        dict(
            id="x",
            url="https://shop.vendor.ru/m",
            matches=[
                dict(
                    request_id=1,
                    date_status="recent",
                    record=dict(
                        title="Reverse osmosis membranes",
                        document_text="Our product range includes reverse osmosis membranes.",
                    ),
                )
            ],
        )
    ]
    assert analyze(d, {}, exclude=["vendor.ru"])["excluded"]["self"] == 1
    assert analyze(d, {})["sections"]["competitors"][0]["label"] == "Возможный аналог"
    assert not public_url("https://shop.example/x?token=private")
    assert not public_url("javascript:alert(1)")


def test_comparison():
    table = "Аналоги\n|Brand A|Brand B|\n|---|---|\n|A123|B456|"
    assert tables(table)[0][1]["model"] == "B456"
    assert not tables(table.replace("Аналоги", "Параметры"))
    assert not tables(table.replace("Brand A", "1200 mm"))


def test_sizing():
    scope = dict(
        product="X",
        period="2024",
        territory="RF",
        currency="RUB",
        channel="contract",
        price_basis="current",
        tax_basis="net",
        kind="demand",
        sources=["a"],
    )
    args = (
        500000000,
        [0.2],
        [
            dict(
                name="buyers", n_eligible=200, p_buy=0.25, acv_buyers=1800000, acv_potential=1800000
            )
        ],
    )
    result = compare_demand(*args, baseline=scope, alternative={**scope, "sources": ["b"]})
    assert (
        float(result["top"]) == 1e8
        and float(result["bottom"]) == 9e7
        and result["divergence_pct"] == "10.53"
    )
    with pytest.raises(ValueError):
        compare_demand(*args, baseline=scope, alternative={**scope, "period": "2023"})
    assert compare_demand(*args, baseline=scope, alternative=scope)["status"] == "shared_evidence"


def test_market():
    row = dict(
        level="Текст из поиска",
        label="Показатель для сверки",
        excerpt="Global X market reached $2.2 billion in 2024",
        title="Sample",
        url="https://example.com",
        host="example.com",
    )
    assert not market_signals([row, {**row, "host": "b", "label": "Прогноз"}], 2025)
    assert (
        market_signals([row, {**row, "host": "b"}], 2025)[0]["observations"][0]["million_usd"]
        == "2200.0"
    )


@pytest.mark.asyncio
async def test_channels():
    def handler(req):
        if req.url.host == "api.exa.ai":
            assert json.loads(req.content)["contents"]["text"]["maxCharacters"] == 14000
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": "https://factory.example/m",
                            "title": "Reverse osmosis membranes",
                            "text": "Our product range includes reverse osmosis membranes.",
                        }
                    ]
                },
            )
        return httpx.Response(429)

    d = await run(
        Topic(ru="Мембраны", en="reverse osmosis membranes", web="split"),
        lambda s: None,
        keys={"EXA_API_KEY": "fake", "TAVILY_API_KEY": "fake"},
        transport=httpx.MockTransport(handler),
    )
    assert d["sections"]["competitors"] and any(
        e["status"] == "rate_limited" for e in d["attempts"]
    )


@pytest.mark.asyncio
async def test_local_api(monkeypatch, tmp_path):
    app = FastAPI()
    app.include_router(research.router)
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.setenv("MMA_PUBLIC_LIVE", "0")
    (tmp_path / "topics.json").write_text(json.dumps({"test": {"ru": "вода", "en": "water"}}))
    called = []

    async def runner(t, stage):
        called.append(t)
        return {"ru": t.ru}

    monkeypatch.setattr(research, "run", runner)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as c:
        assert (
            await c.get("/api/v2/research", headers={"Origin": "https://example.org"})
        ).status_code == 403
        assert (await c.get("/api/v2/research")).status_code == 200
        args = dict(json={"topic": "test"}, headers={"Idempotency-Key": str(uuid.uuid4())})
        assert (await c.post("/api/v2/research", **args)).status_code == 503
        monkeypatch.setenv("MMA_PUBLIC_LIVE", "1")
        monkeypatch.setenv("EXA_API_KEY", "fake")
        assert (
            await c.post(
                "/api/v2/research", headers=args["headers"], json={"topic": "test", "inn": "123"}
            )
        ).status_code == 422
        a = await c.post("/api/v2/research", **args)
        assert a.status_code == 202
        assert a.json() == (await c.post("/api/v2/research", **args)).json()
        await asyncio.sleep(0.01)
        assert len(called) == 1
        assert (await c.get("/api/v2/research/" + a.json()["run_id"])).json()["report"][
            "ru"
        ] == "вода"
        research.jobs.pop(a.json()["run_id"])
