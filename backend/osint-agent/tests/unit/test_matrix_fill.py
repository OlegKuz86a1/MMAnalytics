from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import matrix_fill as fill
from osint_agent.pitchdeck import matrix_search as search


def cell(quote="Описание", url="https://vendor.ru/"):
    return dict(value=quote, source=dict(url=url, quote=quote))


def matrix():
    panel = dict(
        kind="offers",
        columns=[
            dict(title="Проект"),
            dict(title="V", domain="vendor.ru"),
            dict(title="R", domain="example.ru"),
        ],
        rows=[dict(title="География", cells=[cell(), None, cell()])],
    )
    return dict(
        tables=[panel], gaps=[], project_gaps=[], left_out=[], count=1, comparable=1, complete=True
    )


def page(url="https://vendor.ru/regions"):
    return dict(
        url=url,
        title="Города России",
        pages=["Компания обслуживает 32 города на территории России с 2025 года."],
        sha="abc",
        format="html",
    )


def web(*data):
    return dict(date="2026-12-18", requests=1, responses=1, pages={"vendor.ru": data})


def test_limit_and_no_private_data_in_search():
    m = matrix()
    m["gaps"] = [dict(title="Секретное соглашение проект Топаз", cell=cell("Топаз 123"))]
    sites, jobs = search.plan({}, {"topic": "промышленные роботы"}, m)
    assert len(jobs) <= 14 and "vendor.ru" in sites and "Топаз" not in str(jobs)
    assert not search.allowed("https://vendor.ru.foreign.org/x", "vendor.ru")
    assert not search.allowed("https://vendor.ru/x?key=private", "vendor.ru")


@pytest.mark.asyncio
async def test_real_pipeline_checks_source_and_two_model_votes(monkeypatch):
    m = matrix()
    model = AsyncMock()
    model.chat_json.side_effect = [
        dict(items=[dict(id=1, ref=1)]),
        dict(items=[dict(id=1, reason="Указана география", verdict="full")]),
    ]
    monkeypatch.setattr(search, "collect", AsyncMock(return_value=web(page())))
    info = dict(topic="перевозки", competitor_matrix=m)
    out = await fill.fill({}, info, [], model, lambda _: None)
    assert out["search"]["added"] == 1 and out["search"]["promoted"] == 0
    assert out["tables"][0]["rows"][0]["cells"][1]["value"] == page()["pages"][0]
    assert m["tables"][0]["rows"][0]["cells"][1] is None
    assert out["tables"][0]["rows"][0]["cells"][0] == cell()
    assert model.chat_json.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        dict(items=[dict(id=1, reason="Планы", verdict="partial")]),
        dict(items=[dict(id=1, reason="a", verdict="full")] * 2),
        dict(items=[]),
    ],
)
async def test_reject_weak_or_duplicate_vote(response):
    m = matrix()
    model = AsyncMock()
    model.chat_json.side_effect = [dict(items=[dict(id=1, ref=1)]), response]
    out = await fill.fill(
        {}, dict(topic="тест", competitor_matrix=m), [], model, lambda _: None, web(page())
    )
    assert not out["search"]["added"] and out["tables"] == m["tables"]


@pytest.mark.asyncio
async def test_local_project_document_does_not_flow_into_rival():
    m = matrix()
    m["tables"][0]["rows"][0]["cells"] = [None, cell(), cell()]
    model = AsyncMock()
    model.chat_json.side_effect = [
        dict(items=[dict(id=1, ref=1)]),
        dict(items=[dict(id=1, reason="Есть города", verdict="full")]),
    ]
    docs = [dict(name="A.pdf", pages=[dict(number=3, ocr=False, text=page()["pages"][0])])]
    out = await fill.fill(
        {}, dict(topic="перевозки", competitor_matrix=m), docs, model, lambda _: None, web()
    )
    c = out["tables"][0]["rows"][0]["cells"][0]
    assert c["source"]["part"] == 3 and c["source"]["file"] == "A.pdf"
    assert out["comparable"] == 1 and out["project_gaps"] == []
    assert not list(
        fill.excerpts(dict(col=1, host="vendor.ru"), docs, web(page("https://other.ru/")))
    )


def test_gap_becomes_one_row_not_extra_find():
    m = matrix()
    m["gaps"] = [dict(title="Модули", cell=cell())]
    decisions = [
        (dict(ti=0, col=j), -1, cell()["source"], [0, 0, 0, 0, "Страница"]) for j in [1, 2]
    ]
    result = fill.apply(m, decisions, {})
    assert (
        result["count"] == 2
        and result["search"]["added"] == 2
        and result["search"]["promoted"] == 1
    )
    assert not result["gaps"] and result["search"]["after"]["filled"] == 5


def test_separate_contracts_and_variants():
    t = dict(
        kind="measures",
        columns=[dict(title="A"), dict(title="МК-420")],
        rows=[dict(title="Степень защиты", cells=[cell("Корпус IP54"), None])],
    )
    ref = dict(
        kind="product",
        reg="2",
        place="лист",
        url="https://zakupki.gov.ru/card",
        quote="МК-420 IP40",
    )
    data = dict(eis_makers=dict(items=[dict(code="МК-420", refs=[ref])]))
    notes = fill.other_specs(data, t, web())
    assert notes[0]["value"] == "IP40" and t["rows"][0]["cells"][1] is None
    for quote in ["МК-4200 IP40", "МК-420 IP40 и выше", "МК-420 и МК-660 IP40"]:
        ref["quote"] = quote
        assert not fill.other_specs(data, t, web())


def test_calculated_time_vs_average_and_price_timing():
    assert not fill.specific("Расчёт времени", "Среднее время 20 минут")
    assert fill.specific("Расчёт времени", "Приложение считает по пробкам")
    assert not fill.specific("Цена до заказа", "Стоимость зависит от тарифа")
