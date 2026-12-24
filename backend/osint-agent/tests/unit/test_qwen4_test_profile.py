import json

import httpx
import pytest

from osint_agent.market.providers.local_llm import LocalLLM, LocalLLMSettings
from osint_agent.research.interpretation import SECTIONS, interpret_once


def sample():
    return dict(
        id="b" * 32,
        ru="Мембраны",
        cutoff="2026-12-15",
        review="PRIVATE",
        comparisons=[
            dict(
                rows=[[{"brand": "Alpha", "model": "X2"}, {"brand": "Beta", "model": "Y3"}]],
                url="https://b.test",
            )
        ],
        sections=dict(
            market=[
                dict(
                    title="Рынок",
                    url="https://a.test",
                    excerpt="Global RO market reached $2 billion in 2024",
                    level="Текст из поиска",
                    label="Показатель для сверки",
                )
            ],
            technology=[
                dict(title="Тестирование мембран", level="Аннотация", url="https://c.test")
            ],
            patents=[
                dict(
                    publications=[
                        dict(
                            number="US12345B2",
                            published="2025-01-01",
                            title="Патент",
                            claims=[dict(number=1, excerpt="Материал")],
                            relevant=True,
                            url="https://patents.google.com/patent/US12345B2/en",
                        )
                    ]
                )
            ],
        ),
    )


def answer():
    return {
        s: {"ref": s[0].upper() + "1", "check": code}
        for s, code in zip(SECTIONS, ["scope", "buyers", "scale", "territory"])
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ok", "context", "schema"])
async def test_single_request(case):
    seen = []

    def handler(req):
        seen.append(req)
        assert req.url.path == "/v1/chat/completions"
        payload = json.loads(req.content)
        assert (
            payload["model"] == "qwen4"
            and b"PRIVATE" not in req.content
            and b"https://" not in req.content
        )
        if case == "context":
            return httpx.Response(
                400,
                json={
                    "error": {
                        "type": "exceed_context_size_error",
                        "n_prompt_tokens": 10,
                        "n_ctx": 2048,
                    }
                },
            )
        body = answer() if case == "ok" else {}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = LocalLLM(
            LocalLLMSettings(base_url="http://127.0.0.1:18095/v1", model="qwen4"), client=client
        )
        result = await interpret_once(model, sample())
    assert result["ok"] == (case == "ok") and len(seen) == 1
    if case == "ok":
        assert result["sections"]["market"]["evidence"]["sources"][0]["url"] == "https://a.test"


def test_reject_legacy_invented_and_cross_section():
    from osint_agent.research.grounding import catalog, validate

    cards = catalog(sample())
    assert all(v["state"] == "linked" for v in validate(cards, answer()).values())
    old = {s: "Это доказано" for s in SECTIONS}
    assert all(v["state"] == "rejected" for v in validate(cards, old).values())
    for bad in [
        {"ref": "M1", "check": "scope", "text": "точный размер — 20 млрд"},
        {"ref": "P1", "check": "scope"},
        {"ref": "M1", "check": "territory"},
        {"ref": "M1", "check": "scope", "url": "https://other.invalid"},
        {"ref": "M55", "check": "basis"},
    ]:
        selected = answer()
        selected["market"] = bad
        out = validate(cards, selected)
        assert out["market"]["state"] == "rejected" and "evidence" not in out["market"]
        assert out["patents"]["state"] == "linked"


def test_rebuild_from_source_and_cutoff():
    from osint_agent.research.grounding import catalog, validate

    data = sample()
    data["market_signals"] = [{"period": "2024", "observations": [{"million_usd": "9999999"}]}]
    data["sections"]["technology"][0]["date"] = "2026-12-16"
    data["sections"]["patents"][0]["publications"][0]["url"] = (
        "https://patents.google.com/patent/US99999B2/en"
    )
    data["comparisons"][0]["url"] = "javascript:alert()"
    data["sections"]["market"].append(
        {
            **data["sections"]["market"][0],
            "url": "https://other.test",
            "excerpt": "Global RO market reached $3 billion in 2024",
        }
    )
    rows = validate(catalog(data), answer())
    assert "9999999" not in str(rows) and "3 000" in str(rows) and "2 000" in str(rows)
    assert all(rows[s]["state"] == "insufficient" for s in SECTIONS[1:])


@pytest.mark.asyncio
@pytest.mark.usefixtures("local_review_profile")
async def test_one_slot_api_and_reload(tmp_path, monkeypatch):
    import asyncio

    from fastapi import FastAPI

    from osint_agent.api.research import router
    from osint_agent.research import review

    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path / "collection"))
    folder = review.root()
    (folder / "test").mkdir(parents=True)
    (folder / "topics.json").write_text(json.dumps({"test": {"ru": "Мембраны", "en": "membranes"}}))
    data = sample()
    path = folder / "test" / (data["id"] + ".json")
    path.write_text(json.dumps(data))
    app = FastAPI()
    app.include_router(router)
    calls = []

    def handler(req):
        calls.append(req.method)
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "qwen4"}]})
        assert req.url.host == "127.0.0.1" and req.url.path == "/v1/chat/completions"
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(answer())}}]}
        )

    cls = httpx.AsyncClient

    def stub(**kwargs):
        return cls(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(review.httpx, "AsyncClient", stub)
    base = "/api/v2/research/" + data["id"] + "/review"
    confirm = {"X-MMA-Review": "confirm"}
    async with cls(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
        assert (await api.post(base, headers=confirm)).status_code == 409
        assert not calls
        review.approve(data)
        assert (await api.get(base)).json()["enabled"]
        assert (
            await api.post(base, json={"question": "not allowed"}, headers=confirm)
        ).status_code == 422
        assert (await api.post(base)).status_code == 422
        assert not calls
        first, second = await asyncio.gather(
            api.post(base, headers=confirm), api.post(base, headers=confirm)
        )
        assert 200 in {first.status_code, second.status_code}
        assert (await api.get(base)).json()["linked"] == 4
        assert (await api.post(base, headers=confirm)).json()["generated"]
        assert calls.count("POST") == 1
        data["sections"]["technology"][0]["title"] = "Другое исследование"
        path.write_text(json.dumps(data))
        assert not (await api.get(base)).json()["generated"]
        assert (await api.post(base, headers=confirm)).status_code == 409
        assert calls.count("POST") == 1


@pytest.mark.usefixtures("local_review_profile")
def test_reject_expired_and_different_report(tmp_path, monkeypatch):
    from osint_agent.research import review

    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path / "collection"))
    d = sample()
    review.approve(d)
    assert review.view(d)["enabled"]
    assert not review.view({**d, "id": "c" * 32})["enabled"]
    future = review.time.time() + 310
    monkeypatch.setattr(review.time, "time", lambda: future)
    assert not review.view(d)["enabled"]


@pytest.mark.asyncio
async def test_empty_no_generation():
    class Never:
        async def complete(self, *args, **kwargs):
            raise AssertionError

    assert (await interpret_once(Never(), {"ru": "Test", "cutoff": "2026-12-15"}))[
        "error"
    ] == "empty"


def test_grounding_matches_measure_and_distinguishes_abstention():
    from osint_agent.research.grounding import catalog, validate

    report = sample()
    report["sections"]["market"][0]["excerpt"] = "Shipments reached 603,307 units/year"
    report["sections"]["patents"] = []
    choices = answer()
    choices["market"]["check"] = "basis"
    choices["competitors"] = {"ref": "none", "check": "none"}
    result = validate(catalog(report), choices)
    assert "отгрузки" in result["market"]["question"]
    assert "налоги" not in result["market"]["question"]
    assert result["patents"]["reason"] == "missing_evidence"
    assert result["competitors"]["reason"] == "abstained"
    report["sections"]["market"][0]["excerpt"] = "In 2024 sales reached $2 billion."
    assert "налоги" in validate(catalog(report), choices)["market"]["question"]


def test_candidate_title_does_not_establish_a_comparison():
    from osint_agent.research.grounding import catalog, validate

    d = sample()
    d["comparisons"] = []
    d["sections"]["competitors"] = [dict(title="Каталог изделий", url="https://d.test")]
    result = validate(catalog(d), answer())
    assert "Кто покупает" in result["competitors"]["question"]
