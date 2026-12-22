"""Contract tests for the document-only branch, including partial model responses."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import investment
from osint_agent.pitchdeck import investment_sections as s


def project():
    doc = dict(
        name="Пример.pdf",
        sha="doc-sha",
        pages=[
            dict(number=1, ocr=False, text="В 2023 году выручка сервиса составила 10 млн ₽."),
            dict(number=2, ocr=False, text="В 2023 году выручка сервиса составила 20 млн ₽."),
        ],
    )
    report = dict(
        name=doc["name"],
        revision="form",
        sections=[
            dict(
                fields=[
                    dict(
                        id="description",
                        answers=[dict(s.evidence([doc])[0], text="Выручка сервиса в 2023 году.")],
                    )
                ]
            )
        ],
    )
    return [doc], report


def draft(n=1):
    return dict(
        refs=[n],
        status="ready",
        evidence=f"В 2023 году выручка сервиса составила {10 * n} млн ₽.",
        conclusion="Нужно проверить отчёт о продажах.",
        question="Можно получить отчёт о продажах?",
    )


def row(i=1):
    return s.parse(s.TOPICS[i - 1], draft(i), s.evidence(project()[0]))


def alert(**kw):
    return {
        **dict(
            pair="1-2",
            status="conflict",
            text="За 2023 год указаны и 10 млн ₽, и 20 млн ₽.",
            action="Сверить суммы по отчётности.",
        ),
        **kw,
    }


def test_amounts_bound_to_a_single_source_and_identity():
    docs, report = project()
    sources = s.evidence(docs)
    for patch in [
        dict(refs=[]),
        dict(refs=[-1]),
        dict(refs=[3]),
        dict(refs=[True]),
        dict(refs=[2]),
        dict(evidence="Выручка 10 млрд ₽."),
        dict(conclusion="В 2024 году выручка выросла."),
        dict(question="Почему доля выросла на 29%?"),
        dict(status="missing"),
        dict(evidence="н/д"),
    ]:
        assert s.parse(s.TOPICS[0], draft() | patch, sources) is None
    assert row()["sources"] == [sources[0]]
    assert row(2)["sources"] == [sources[1]]
    refs = [
        dict(quote="Рынок 30 млрд рублей и 20 млн долларов."),
        dict(quote="План на 2021 год 50,1 млн ₽. Объём дополнительных работ 15–20%."),
    ]
    assert s.grounded(["План на 2021 год 50,1 млн рублей.", "Объём работ 15–20 процентов."], refs)
    assert not s.grounded(["План на 2021 год 50,1 млрд рублей."], refs)
    assert not s.grounded(["План на 2021 год 50,1 млн долларов."], refs)
    assert not s.grounded(["План на 2021 год −50,1 млн ₽."], refs)
    assert not s.grounded(["Объём работ 15–20 млн рублей."], refs)


def test_no_speculative_escalation_or_foreign_number():
    first, second = row(), row(2)
    assert s.pair_item(alert(), first, second, "boundary") is None
    assert s.pair_item(alert(text="Выручка 33 млн ₽."), first, second, "conflict") is None
    assert s.pair_item(alert(status="ok"), first, second, "gap") == {}
    assert s.pair_item(alert(status="boundary"), first, second, "conflict")["status"] == "boundary"


@pytest.mark.asyncio
async def test_real_pair_status_requires_two_reports_with_sources():
    client = AsyncMock()
    client.chat_json.side_effect = [{"1-2": "conflict"}, {"1-2": alert()}]
    checked = await s.cross_check(client, [row(), row(2)])
    assert checked["checked"] == 1 and checked["status"] == "complete"
    both = checked["items"][0]
    assert [r["part"] for r in both["sources"]] == [1, 2]
    assert both["status"] == "conflict" and both["left"] != both["right"]
    for call in client.chat_json.await_args_list:
        assert '"sources"' in call.args[0]
    client.chat_json.side_effect = [{"1-2": "conflict"}, {"items": [alert(), alert()]}]
    assert (await s.cross_check(client, [row(), row(2)]))["status"] == "unavailable"
    client.chat_json.side_effect = [{"1-2": "ok"}, {"1-2": alert(status="ok")}]
    part = await s.cross_check(client, [row(), row(2), s.base(s.TOPICS[2], "missing")])
    assert part == dict(status="partial", checked=1, eligible=1, items=[])


@pytest.mark.asyncio
async def test_documents_only_independent_prompts_cache_and_export_binding(tmp_path):
    docs, report = project()
    prompts = []
    client = AsyncMock(spec=s.LocalTextClient)
    client.model = "qwen4"

    async def response(prompt, *, schema, max_tokens):
        if prompt.startswith(s.RULES["edit"]):
            assert schema == s.SECTION
            return draft()
        if schema == s.SECTION:
            prompts.append(prompt)
            return draft()
        if schema == s.ACCEPT:
            return dict(accepted=list(range(1, 10)))
        if prompt.startswith(s.RULES["select"]):
            return {str(i): [1, 2] for i in range(1, 10)}
        if prompt.startswith(s.RULES["explain"]):
            return {k: alert(status="ok") for k in schema["properties"]}
        assert len(schema["properties"]) == 36
        return dict.fromkeys(schema["properties"], "ok")

    client.chat_json.side_effect = response
    report["brief"] = "THIS_IS_NOT_EVIDENCE"
    await s.prepare(tmp_path, report, docs, client, lambda msg: None)
    assert len(set(prompts)) == 9
    for topic, prompt in zip(s.TOPICS, prompts, strict=True):
        assert topic["prompt"] in prompt and "THIS_IS_NOT_EVIDENCE" not in prompt
        assert draft()["question"] not in prompt
    result = s.read(tmp_path, docs)
    assert len(result["sections"]) == 9
    assert result["cross"] == dict(status="complete", checked=36, eligible=36, items=[])
    n = client.chat_json.await_count
    await s.prepare(tmp_path, report, docs, client, lambda msg: None)
    assert client.chat_json.await_count == n
    s.d.store(
        s.benchmark_path(tmp_path, docs, result), dict(title="Сверка", items=[{"label": "A"}])
    )
    view = investment.compose(report, {}, docs, tmp_path)
    assert view["analysis"]["benchmark"]["title"] == "Сверка"
    altered = deepcopy(docs)
    altered[0]["pages"][0]["text"] = "Другие данные"
    assert s.read(tmp_path, altered) is None
    report["sections"][0]["fields"][0]["note"] = "Исправлено по оригиналу"
    assert investment.compose(report, {}, docs, tmp_path)["analysis"] is None
    result["sections"][0]["status"] = "limited"
    s.d.store(s.cache_file(tmp_path, docs), result)
    assert "benchmark" not in s.read(tmp_path, docs)


@pytest.mark.asyncio
async def test_no_cloud_or_experiments_and_outage_does_not_replace_data(tmp_path):
    docs, report = project()
    client = AsyncMock()
    await s.prepare(tmp_path, report, docs, client, lambda msg: None)
    client.chat_json.assert_not_called()
    local = AsyncMock(spec=s.LocalTextClient)
    local.model = "qwen4"
    await s.prepare(tmp_path, report | dict(comparison=True), docs, local, lambda msg: None)
    local.chat_json.assert_not_called()
    local.chat_json.side_effect = TimeoutError()
    await s.prepare(tmp_path, report, docs, local, lambda msg: None)
    result = s.read(tmp_path, docs)
    assert len(result["sections"]) == 9 and result["cross"]["status"] == "unavailable"
    assert local.chat_json.await_count == 3
    assert all(r["status"] == "unavailable" for r in result["sections"])


@pytest.mark.asyncio
async def test_rejected_editor_does_not_replace_valid_input_and_no_guessing():
    client = AsyncMock()
    client.chat_json.return_value = draft(2) | {"refs": [1]}
    candidate = row()
    assert await s.revise(client, s.TOPICS[0], candidate) == candidate
    assert (
        s.parse(
            s.TOPICS[7],
            draft() | dict(evidence="Размер продаж нужно уточнить."),
            candidate["sources"],
        )["status"]
        == "limited"
    )
    assert (
        s.parse(
            s.TOPICS[7], draft() | dict(status="missing", refs=[], evidence="", conclusion=""), []
        )["status"]
        == "missing"
    )


@pytest.mark.asyncio
async def test_no_inflation_when_pair_explanation_fails():
    client = AsyncMock()
    third = row() | dict(id="ab", title="Третья тема")
    client.chat_json.side_effect = [{"1-2": "conflict", "1-3": "ok", "2-3": "ok"}, TimeoutError()]
    cross = await s.cross_check(client, [row(), row(2), third])
    assert cross == dict(status="partial", checked=2, eligible=3, items=[])
    client.chat_json.side_effect = [{"1-2": "ok"}, {"1-2": alert(status="gap")}]
    cross = await s.cross_check(client, [row(), row(2)])
    assert cross["items"][0]["status"] == "gap"
