"""Independent corroboration must survive an end-to-end pass with no external network."""

from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import diligence as d
from osint_agent.pitchdeck import independent as m
from osint_agent.pitchdeck import independent_review as review
from osint_agent.pitchdeck import independent_sources as src

ARTICLE = "https://expo.test/partners"
VENDOR = "https://sensor.test/"
REC = {"verification": {"profile": {"domain": "subject.test"}}, "result": {"slides": []}}
INTEL = {"topic": "датчики давления", "rivals": []}
QUOTE = "Производитель Sensor выпускает промышленные датчики давления."
PAGES = [dict(queries=1, ok=1, docs=[dict(url=ARTICLE, rows=[dict(url=ARTICLE, quote=QUOTE)])])]


def supplier():
    facts = dict(
        product="Промышленные датчики давления для котельных",
        buyers="Заказчики — предприятия теплоснабжения",
        region="Поставляем датчики по России",
        business="Производитель датчиков давления",
        deployment="Завод в Перми внедрил 25 датчиков давления",
    )
    return dict(
        name="Sensor",
        label="Sensor промышленные датчики",
        domain="sensor.test",
        external=[dict(quote=QUOTE, url=ARTICLE, kind="association", name="Sensor")],
        findings={k: dict(url=VENDOR, quote=q) for k, q in facts.items()},
        read=[VENDOR],
        rows=[dict(url=VENDOR, quote=q, keys=[k]) for k, q in facts.items()],
        verdict=dict.fromkeys(facts, True),
        assessment=dict.fromkeys(facts, 2),
    )


def compare(x):
    return m.combine(REC, INTEL, PAGES, [], [x])["rivals"]


def test_repeated_pass_is_not_independent_evidence():
    x = supplier()
    first = m.combine(REC, INTEL, PAGES, [], [x])
    assert first["rivals"][0]["probable"]
    assert {r["url"] for r in first["rivals"][0]["sources"]} == {ARTICLE, VENDOR}
    assert m.combine(REC, first, PAGES, [], [x]) == first
    assert first["outside"]["added"] == 1 and not INTEL["rivals"]
    duplicate = m.combine(REC, INTEL, PAGES, [], [x, x])
    assert duplicate["rivals"] == first["rivals"]
    assert duplicate["outside"]["examined"] == 2 and duplicate["outside"]["added"] == 1


@pytest.mark.parametrize("key", list(d.LABELS))
def test_no_promotion_with_missing_fact(key):
    x = supplier()
    del x["assessment"][key]
    assert not any(r["probable"] for r in compare(x))


def test_same_publisher_and_rewritten_quotes_rejected():
    x = supplier()
    x["external"][0]["url"] = "https://press.sensor.test/"
    assert not review.external_proof(x, REC)
    x = supplier()
    x["external"][0]["quote"] += " Изменение"
    assert not compare(x)
    x = supplier()
    x["findings"]["product"]["quote"] += " Изменение"
    assert not compare(x)


def test_tender_cannot_be_a_sale_or_reveal_a_private_query():
    pool = {
        1: dict(url=ARTICLE, quote="Компания Sensor опубликовала тендер. Победитель не определён.")
    }
    choice = {"items": [{"id": 1, "name": "Sensor", "kind": "purchase"}]}
    assert not src.names(choice, pool, set())
    assert not src.queries({"topic": "звоните +79995554433"})
    assert not src.followup({"topic": "public@subject.test"})
    assert set(src.KINDS) == {x[0] for x in src.queries(INTEL)}


async def test_live_orchestration_without_initial_seeds(monkeypatch):
    async def fetch(client, keys, lang, text):
        url = VENDOR if "Sensor" in text else ARTICLE
        return dict(status="ok", items=[dict(url=url, title="Sensor датчики давления")])

    async def read(url, host):
        return dict(url=url, title="Sensor датчики давления", pages=[QUOTE], links=[])

    monkeypatch.setattr(src.deep, "fetch", fetch)
    monkeypatch.setattr(src.industry_reader, "read", read)
    monkeypatch.setattr(src.verification, "search_proxy", lambda: None)
    model = AsyncMock()

    async def answer(prompt, **kw):
        if prompt.startswith(src.FIND):
            row = dict(id=1, name="Sensor", kind="association")
        elif prompt.startswith(review.CHECK):
            row = dict(id=1, external=1, product=1)
        elif prompt.startswith(d.AUDIT):
            row = dict(id=1, product=2)
        else:
            row = dict(id=1, article=1, product=1)
        return dict(items=[row])

    model.chat_json.side_effect = answer
    out = await m.run(REC, INTEL, model, lambda msg: None, {"TAVILY_API_KEY": "test"})
    assert out["outside"]["added"] == 1
    assert not out["rivals"][0]["probable"]
    assert out["rivals"][0]["external"][0]["url"] == ARTICLE


async def test_error_keeps_primary_comparison(monkeypatch):
    monkeypatch.setattr(m.verification, "credentials", lambda: {"EXA_API_KEY": "test"})
    monkeypatch.setattr(m, "run", AsyncMock(side_effect=TimeoutError()))
    result = await m.enrich(REC, INTEL, None, lambda msg: None)
    assert result["outside_error"] and result["rivals"] == INTEL["rivals"]
