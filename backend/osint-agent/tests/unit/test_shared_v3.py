"""Private, local schedule. No customer data or real model access."""

from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import (
    depth_chapters,
    depth_search,
    investment_sections,
    project,
    report_schedule,
)


@pytest.fixture(autouse=True)
def compact(monkeypatch):
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v3")
    monkeypatch.setenv("MMA_REPORT_PARALLELISM", "3")
    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)


def test_scoped(monkeypatch):
    assert report_schedule.compact() and report_schedule.slots() == 3
    monkeypatch.setenv("MMA_DEMO_SPACE", "1")
    assert not report_schedule.compact() and report_schedule.slots() == 1


def test_project_sources():
    src = dict(file="a.pdf", part=1, place="Стр. 1", quote="Продали\n 12 приборов")
    cleaned = dict(src, quote="Продали 12 приборов")
    assert investment_sections.align_passages([cleaned], [src]) == [src]
    for change in (dict(file="b.pdf"), dict(part=2), dict(quote="Продали 21 прибор")):
        assert not investment_sections.align_passages([dict(cleaned, **change)], [src])


def example():
    return dict(name="test.pdf", sha="sha", pages=[
        dict(number=1, text="Покупатели — сети магазинов.", ocr=False)
    ])


def test_only_genuine_excerpts_routed():
    doc = example()
    src = next(project.passages(doc))
    ans = dict(src, text="Заменить оригинал домыслом")
    data = {"sections": [{"fields": [{"id": "buyers", "answers": [ans]}]}]}
    assert depth_chapters.form_passages("problem", data, [doc]) == [src]
    assert not depth_chapters.form_passages("finance", data, [doc])
    ans["part"] = 2
    assert not depth_chapters.form_passages("problem", data, [doc])


async def test_unique_extraction_channels(monkeypatch, tmp_path):
    found = []

    async def accept(client, task, batch, fields, **kwargs):
        found.extend(fields)
        return []

    monkeypatch.setattr(project, "accepted", accept)
    for name in ("literal", "audit", "read_title", "gap_ids"):
        monkeypatch.setattr(project, name, AsyncMock(return_value=[]))
    await project.read_document(
        tmp_path, example(), object(), project.methodology(), "", lambda _: None
    )
    assert not set(found) & {"name", *project.FORM_CONFIG["literal"]}
    assert "product" in found
    project.literal.assert_awaited_once()
    project.read_title.assert_awaited_once()


async def test_freshness_and_scope(monkeypatch):
    get = AsyncMock(return_value={"pages": [{"title": "Сайт производителя"}]})
    monkeypatch.setattr(report_schedule, "depth_pages", get)
    monkeypatch.setattr(depth_search, "plan", lambda rec, report: ([], report.get("sector")))
    rec, study = {"test": 1}, {"peers": {"named": []}}
    data = {"sector": "приборы", "deck_rivals": [], "chapter_research": study}
    async with report_schedule.search_window():
        report_schedule.prepare_depth(rec, data, study, None)
        await report_schedule.consume_depth(rec, data, None)
        assert get.await_count == 1
        study["peers"]["named"].append("Дополнительная заявка")
        await report_schedule.consume_depth(rec, data, None)
        assert get.await_count == 2
    await report_schedule.consume_depth(rec, data, None)
    assert get.await_count == 3


def test_publication_wording_keeps_verified_fact():
    row = dict(text="Срок службы пять лет", status="По материалам проекта",
               sources=[dict(file="sample.pdf", part=3, quote="Срок службы пять лет")])
    data = dict(chapter_research=dict(
        approved={"product.c0": row}, seal="ok",
        verification=dict(decisions={"product.c0": "yes"}),
        cross={"conflicts": [], "duplicates": []},
    ))
    displayed = dict(row, status="По данным проекта")
    chapter = dict(id="product", checks=[displayed])
    assert depth_chapters.resolved(chapter, data) == {1}
    assert row["status"] == "По материалам проекта"
    for change in (
        dict(status="Подтверждено"), dict(text="Срок службы шесть лет"),
        dict(sources=[dict(row["sources"][0], part=4)]),
    ):
        assert not depth_chapters.resolved(dict(chapter, checks=[dict(displayed, **change)]), data)
    data["chapter_research"]["cross"]["conflicts"].append("product.c0")
    assert not depth_chapters.resolved(chapter, data)


async def test_prefetch_independent_sources_after_market(monkeypatch):
    from osint_agent.pitchdeck import claim_sources, supply, technical_sources

    monkeypatch.setenv("MMA_REPORT_OVERLAP_SOURCES", "1")
    catalog, claims, orders = (AsyncMock(return_value=[i]) for i in range(3))
    monkeypatch.setattr(technical_sources, "collect", catalog)
    monkeypatch.setattr(claim_sources, "collect", claims)
    monkeypatch.setattr(supply, "prepare_sources", orders)
    docs = [example()]
    rec = dict(verification={"profile": {"domain": "example.test"}}, result={}, _sector={})
    topic = "оборудование"
    async with report_schedule.search_window():
        for _ in range(2):
            report_schedule.prepare_sources(rec, topic, docs, None)
        get = report_schedule.source_task
        assert await get("catalog", topic, {}) is None
        assert await get("catalog", topic, rec["verification"]) == [0]
        assert await get("claims", topic, dict(rec, _sector={"a": 1})) is None
        assert await get("claims", topic, rec) == [1]
        assert await get("orders", "новая тема", docs) is None
        assert await get("orders", topic, [dict(example(), sha="updated")]) is None
        assert await get("orders", topic, docs) == [2]
        assert await get("orders", topic, docs) is None
    for request in (catalog, claims, orders):
        request.assert_awaited_once()


async def test_reuse_purchase_sources_preserves_new_registry_matches(monkeypatch):
    from osint_agent.pitchdeck import supply

    monkeypatch.setattr(supply, "source_material", AsyncMock(side_effect=AssertionError))
    last = {"market_contracts": {"entries": [{"reg": "new"}]}}
    monkeypatch.setattr(supply.supply_search, "pointers",
                        lambda intel, local, numbers: [intel["market_contracts"]["entries"][0]])
    fetch = AsyncMock(return_value=[])
    monkeypatch.setattr(supply.supply_eis, "fetch", fetch)
    monkeypatch.setattr(supply, "evidence", lambda *args: [])
    await supply.discover(last, ["тема"], {}, ([], [], [], [], []))
    assert fetch.await_args.args[0] == [{"reg": "new"}]


async def test_cancel_unconsumed_sources(monkeypatch):
    import asyncio

    from osint_agent.pitchdeck import claim_sources, supply, technical_sources

    monkeypatch.setenv("MMA_REPORT_OVERLAP_SOURCES", "1")
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def hold(*args):
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(technical_sources, "collect", hold)
    monkeypatch.setattr(claim_sources, "collect", AsyncMock(return_value={}))
    monkeypatch.setattr(supply, "prepare_sources", AsyncMock(return_value=None))
    async with report_schedule.search_window():
        report_schedule.prepare_sources({}, "оборудование", [example()], None)
        await asyncio.wait_for(started.wait(), 2)
    assert cancelled.is_set()


async def test_long_list_leaves_room_for_other_literal_fields(monkeypatch):
    from osint_agent.pitchdeck import reader

    monkeypatch.setenv("MMA_REPORT_OVERLAP_SOURCES", "1")
    rows = [dict(quote=f"Патент номер {i} на измеритель") for i in range(1, 16)]
    rows.append(dict(quote="Клиент подписал договор на поставку двух приборов"))
    first = [dict(field="patents", source=i, text=r["quote"])
             for i, r in enumerate(rows[:15], 1)]
    second = [
        dict(field="demand", source=16, text=rows[-1]["quote"]),
        dict(field="patents", source=16, text=rows[-1]["quote"]),
        dict(field="actual", source=16, text="Поступила оплата в размере 10 млн рублей"),
    ]
    client = AsyncMock()
    client.chat_json.side_effect = [{"items": first}, {"items": second}]
    checked = []

    async def verify(client, entries, *args):
        checked.extend(entries)
        return entries

    monkeypatch.setattr(reader, "audit", verify)
    result = await reader.literal(client, rows, project.methodology(), "")
    assert client.chat_json.await_count == 2
    properties = client.chat_json.await_args.kwargs["schema"]["properties"]
    assert "patents" not in properties["items"]["items"]["properties"]["field"]["enum"]
    assert checked == result
    assert [k for k, _ in result] == ["patents"] * 15 + ["demand"]
