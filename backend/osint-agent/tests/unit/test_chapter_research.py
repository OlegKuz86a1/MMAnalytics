"""Synthetic fixtures only. No documents, provider keys or model server required."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

from osint_agent.api.documents import analyst_report
from osint_agent.pitchdeck import chapter_research as ch
from osint_agent.pitchdeck import company_memo, investment_case


def example():
    s = dict(
        file="test.pdf", part=1, place="стр. 1", quote="Прототип измеряет расход. Погрешность 3 %."
    )
    section = dict(
        sources=[s],
        fact="Команда показывает датчик.",
        effect="Проверить поставку.",
        gap="Серия.",
        ask="Кто принял датчик?",
        signal="basic",
    )
    data = dict(
        version=1,
        files=[],
        company_check={},
        revision="test",
        sections=[],
        underwriting=dict(
            model="qwen4",
            method=ch.u.VERSION,
            sections={k: section for k in ch.TOPICS},
            cards={},
            metrics=[],
        ),
    )
    data["underwriting"]["input_hash"] = ch.u.binding(data)
    rows = [
        dict(id=1, kind="deck", text=s["quote"], sources=[s], status="declared"),
        dict(
            id=2,
            kind="accounts",
            text="Выручка за 2025 год 450 руб.",
            status="record",
            sources=[dict(url="https://example.org/year")],
        ),
    ]
    return data, rows


def task(pool):
    out = dict(
        p0=dict(refs=[1], text="Прототип измеряет расход."),
        p1=dict(refs=[1], text="Погрешность составляет 99 %."),
        p2=dict(refs=[1], text="Кто провёл испытания?"),
        c0=dict(refs=[1], text="Прототип измеряет расход."),
        c2=dict(refs=[1], text="Указана погрешность 3 %."),
    )
    return dict(ids=list(pool), draft=out, accepted={c: c != "p2" for c in out})


def fixture():
    data, rows = example()
    pool = ch.sources("product", data, rows, {})
    a = data["chapter_research"] = dict(
        binding=ch.binding(data),
        policy=ch.POLICY,
        search={},
        digest=ch.fingerprint(rows),
        chapters={"product": task(pool)},
    )
    return data, rows, a


def test_each_question_has_its_own_method_and_scope():
    data, rows = example()
    assert set(ch.TOPICS) == set(company_memo.CHAPTERS)
    assert len({r["method"] for r in ch.TOPICS.values()}) == 9
    for key in ch.TOPICS:
        assert len(ch.questions(key)) >= 9
        pool = ch.sources(key, data, rows, {})
        assert 1 in pool
        assert (2 in pool) == ("accounts" in ch.TOPICS[key]["kinds"])


@pytest.mark.parametrize("ref", [True, -1, 0, "1", None, 2])
def test_reference_must_belong_to_local_search(ref):
    data, rows = example()
    pool = ch.sources("product", data, rows, {})
    assert not ch.validate(dict(text="Прототип измеряет расход.", refs=[ref]), pool)


@pytest.mark.parametrize(
    "text",
    [
        "Погрешность 3 млн руб.",
        "Расход 8 %.",
        "Деньги поступают за услугу.",
        "Плательщики — клиенты.",
        "Роман Петров проверил расход.",
        "См. https://example.org/test",
    ],
)
def test_claims_require_their_own_numbers_roles_and_urls(text):
    data, rows = example()
    assert not ch.validate(dict(text=text, refs=[1]), ch.sources("product", data, rows, {}))


def test_review_graph_version_conflict_and_export():
    data, rows, a = fixture()
    a["cross"] = dict(conflicts=["product.p0"], duplicates=[])
    ch.seal(data, a, rows)
    assert set(a["approved"]) == {"product.c0", "product.c2"}
    assert "chapter_research" not in analyst_report(data)
    assert ch.current(json.loads(json.dumps(data)))
    assert not ch.current(dict(data, version=2))
    assert not ch.current(dict(data, sections=[dict(fields=[dict(note="Изменено")])]))
    with pytest.raises(ValueError):
        ch.seal(data, a, rows[:1])
    a["approved"]["product.c0"]["text"] = "Новый текст."
    assert not ch.current(data)


def test_seal_handles_integer_lens_keys_and_grade_carries_to_total():
    data, rows, a = fixture()
    data["market_lens"] = {"evidence": {i: str(i) for i in range(12)}}
    a["binding"] = ch.binding(data)
    ch.seal(data, a, rows)
    saved = json.loads(json.dumps(data))
    assert ch.current(saved)
    memo = investment_case.shape(
        saved, dict(chapters=[dict(id=k, title=t[0]) for k, t in company_memo.CHAPTERS.items()])
    )
    new = ch.attach(saved, memo)
    c = next(x for x in new["chapters"] if x["id"] == "product")
    assert c["score"] == 6 and new["business"] == 5.13 and new["total"] is None
    assert c["checks"][2]["sources"][0]["part"] == 1
    assert c["checks"][3]["status"] == "Недостаточно данных"
    assert not any("99" in x["text"] for x in c["lines"])
    assert next(f for f in new["factors"] if f["id"] == "product")["score"] == 6


def test_external_paper_is_not_product_test_or_score():
    data, rows = example()
    pool = {1: dict(rows[0], kind="web")}
    assert not ch.approved("product", pool, task(pool))
    for score in [2, 5, None]:
        c = {"score": score}
        assert not ch.grade("product", {}, c)
        assert c["score"] == score


def test_accounts_only_comparable_periods():
    y = dict(year=2024, revenue=200, net_profit=40, url="https://example.org/a")
    prev = dict(year=2023, revenue=100, url="https://example.org/b")
    check = dict(company="Компания", years=[prev, y])
    row = ch.accounts_line(dict(company_check=check))
    assert "100,0 %" in row["text"] and "20,0 %" in row["text"] and len(row["sources"]) == 2
    for changes in (dict(year=2022), dict(revenue=0), dict(url="file:///zzz")):
        row = ch.accounts_line(dict(company_check=dict(check, years=[dict(prev, **changes), y])))
        assert "За год" not in row["text"] and len(row["sources"]) == 1


@pytest.mark.asyncio
async def test_search_does_not_send_documents_and_never_uses_a_snippet(monkeypatch):
    monkeypatch.setenv("MMA_DECK_AUTO", "1")
    fetch = AsyncMock(
        return_value=dict(
            status="ok",
            provider="test",
            items=[
                dict(
                    title="Датчики",
                    url="https://example.org/page",
                    passage="Датчики измеряют расход." * 50,
                )
            ],
        )
    )
    monkeypatch.setattr(ch.disc.deep, "fetch", fetch)
    assert not await ch.public_sources(None, {"EXA_API_KEY": "test"})
    assert not await ch.public_sources(dict(ru="расходомеры", en="flow meters"), {})
    profile = dict(ru="датчики расхода", en="flow meters", brand="private", quote="секретный файл")
    results = await ch.public_sources(profile, {"EXA_API_KEY": "test"})
    assert set(results) == set(ch.EN)
    for call in fetch.call_args_list:
        assert "private" not in call.args[-1] and "секрет" not in call.args[-1]
    assert not ch.extra_rows(results, [])


@pytest.mark.asyncio
async def test_unavailable_model_keeps_the_existing_record(monkeypatch):
    data, rows, a = fixture()
    client = Mock(spec=ch.u.LocalTextClient, model="qwen4")
    client.chat_json = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(ch.proof_tools, "collect", lambda *args: rows)
    await ch.run(client, [], {}, data, lambda msg: None)
    assert ch.current(data)["approved"] == {}
    assert data["underwriting"]["sections"]["product"]["signal"] == "basic"
    assert not ch.attach(data, {"chapters": []}).get("review")


@pytest.mark.asyncio
async def test_new_study_validates_before_adding_comparison(monkeypatch):
    data, rows, a = fixture()
    client = Mock(spec=ch.u.LocalTextClient, model="qwen4")

    async def model(prompt, *, schema, max_tokens):
        if "conflicts" in schema["properties"]:
            return dict(conflicts=[], duplicates=[])
        if "items" in schema["properties"]:
            return dict(items=[])
        if all(v.get("enum")==["yes","partial","reject"] for v in schema["properties"].values()):
            return dict.fromkeys(schema["properties"],"reject")
        return {
            k: True if v["type"] == "boolean" else dict(text="Прототип измеряет расход.", refs=[1])
            for k, v in schema["properties"].items()
        }

    client.chat_json = AsyncMock(side_effect=model)
    monkeypatch.setattr(ch.proof_tools, "collect", lambda *args: rows)
    await ch.run(client, [], {}, data, lambda msg: None)
    saved = ch.current(data)
    assert set(saved["chapters"]) == set(ch.TOPICS)
    assert all(not k.endswith("comparison") for k in saved["approved"])
    assert saved["approved"]["solution.p0"]["refs"] == [1]
    assert saved["cross"] == dict(conflicts=[], duplicates=[])


@pytest.mark.parametrize(
    "text",
    [
        "Внедрение дешевле при том же результате.",
        "Партнёрство с промышленной группой.",
        "Инвестиции в проект невозможны.",
        "Продукт генерирует выручку.",
        "Компания признана банкротом.",
    ],
)
def test_comparison_does_not_invent_proof(text):
    data, rows = example()
    assert not ch.validate(dict(text=text, refs=[1]), ch.sources("product", data, rows, {}))


def test_comparison_requires_two_different_origins():
    data, rows = example()
    pool = ch.sources("finance", data, rows, {})
    row = task(pool)
    row["contrast"] = dict(
        ids=list(pool),
        draft={"comparison": dict(text="Прототип измеряет расход.", refs=[1])},
        accepted={"comparison": True},
    )
    assert "comparison" not in ch.approved("finance", pool, row)
    row["contrast"]["draft"]["comparison"]["refs"] = [1, 2]
    assert len(ch.approved("finance", pool, row)["comparison"]["sources"]) == 2


def test_new_public_sources_index_has_no_collision_or_duplicates():
    _, rows = example()
    ref = dict(url="https://example.org/study", place="Исследование", quote="Данные об отрасли.")
    search = {k: dict(refs=[ref]) for k in ("problem", "solution")}
    added = ch.extra_rows(search, rows)
    assert len(added) == 1 and added[0]["id"] == 3
    assert added[0]["sources"] == [ref] and rows[-1]["id"] == 2
    assert all(len(s["evidence_needed"]) == len(s["criteria"]) for s in ch.TOPICS.values())


def test_critic_cannot_drop_an_entirely_different_conclusion_as_duplicate():
    data, rows, a = fixture()
    a["cross"] = dict(conflicts=[], duplicates=["product.p0", "product.c2"])
    ch.seal(data, a, rows)
    assert "product.p0" not in a["approved"]  # redundant with c0
    assert "product.c2" in a["approved"]


@pytest.mark.asyncio
async def test_context_uses_only_chapter_publication_and_keeps_both_links():
    from osint_agent.pitchdeck import research_context

    data, rows, a = fixture()
    ref = dict(
        url="https://example.org/study",
        place="Исследование",
        quote="Погрешность расходомеров измеряют на испытательном стенде.",
    )
    a["search"] = {"product": {"refs": [ref]}}
    extra = ch.extra_rows(a["search"], rows)
    client = Mock(spec=ch.u.LocalTextClient, model="qwen4")

    async def model(prompt, *, schema, max_tokens):
        if schema["properties"]["product"]["type"] == "boolean":
            return {"product": True}
        return {
            "product": {
                "source": 3,
                "text": "В публикации расходомеры проверяли на стенде. Как испытывали прототип?",
            }
        }

    client.chat_json = AsyncMock(side_effect=model)
    await research_context.context(client, a, data, rows + extra)
    ch.seal(data, a, rows)
    assert a["approved"]["product.comparison"]["refs"] == [1, 3]
    assert a["approved"]["product.comparison"]["sources"][1]["url"] == ref["url"]
