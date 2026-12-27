"""Private focused review. All sources are synthetic."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import (
    commercial,
    depth_chapters,
    report_schedule,
    sector_focus,
    supply,
)


@pytest.fixture(autouse=True)
def experiment(monkeypatch):
    for flag in ("MMA_REPORT_STABLE", "MMA_REPORT_CONTINUITY", "MMA_REPORT_FOCUSED"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v3")
    for flag in ("MMA_DEMO_SPACE", "MMA_WORKSPACE_ENABLED"):
        monkeypatch.delenv(flag, raising=False)


def test_no_cloud(monkeypatch):
    assert report_schedule.focused()
    monkeypatch.setattr(report_schedule.analysis_profile, "cloud", lambda: True)
    assert not report_schedule.focused()


def test_literal_category_requires_an_independent_product_page():
    pages = {"1": "Конкуренты. Промышленные датчики давления."}
    p = {"ru": "датчики давления"}
    assert sector_focus.support(p, pages) == 0
    pages.update({"2": "Датчики давления серии А.", "3": "Датчики давления серии А."})
    assert sector_focus.support(p, pages) == 1


async def test_no_extra_call_when_grounded():
    sector = dict(profile=dict(ru="датчики давления", brand="Марка"))
    rec = {"result": {"slides": [{"number": 1, "text": "Датчики давления серии А."}]}}
    model = SimpleNamespace(model="qwen4", chat_json=AsyncMock())
    assert await sector_focus.choose_category(rec, model, sector) == sector
    model.chat_json.assert_not_awaited()


def test_ballot_never_invents_acceptance_or_line():
    options = supply.ballot([({"принято": ""}, [("one", "q")]), ({"принято": "Акт"}, [])])
    assert supply.decode_ballot({"1": "accepted:1", "2": "near:1"}, options) == {}
    votes = supply.decode_ballot({"1": "exact:1", "2": "accepted:0"}, options)
    assert votes[1] == dict(match="exact", line=1, delivery=False)
    assert votes[2] == dict(match="exact", line=0, delivery=True)


def test_second_pass_keeps_disputes_and_legacy_checks():
    criteria = {1: "a", 2: "b", 3: "c"}
    assert depth_chapters.disputed_numbers(criteria, {}, {}) == criteria
    assert depth_chapters.disputed_numbers(
        criteria, {1: True}, dict(scanned=True, disputed=[2, 7])
    ) == {1: "a", 2: "b"}
    schema = depth_chapters.targeted_schema({2: "b"}, 4)["properties"]["answers"]
    assert schema["items"]["properties"]["number"]["enum"] == [2]
    assert schema["items"]["properties"]["refs"]["items"]["enum"] == [1, 2, 3, 4]


async def test_archive_cannot_confirm_current_supplier(monkeypatch):
    url = "https://equipment.ru/prices"
    quote = "Предприятия приобретают датчики давления для оборудования в России."
    ref = dict(url=url, quote=quote, place="equipment.ru")
    evidence = {k: dict(state="same", supplier=ref, project=ref) for k in commercial.AXES}
    monkeypatch.setattr(commercial, "project_refs", lambda *a: [ref])
    monkeypatch.setattr(commercial, "compare", AsyncMock(return_value=evidence))
    intel = dict(
        topic="датчики давления",
        topic_en="pressure sensors",
        review_sources=[dict(kind="offer", mode="index", url=url, quotes=[quote])],
    )
    items = {"equipment.ru": dict(url=url, quote=quote, name="Test")}
    result = await commercial.evaluate({}, [{}], intel, items, {}, None, lambda x: None)
    assert result["items"][0]["status"] == "review"
    pages = {"equipment.ru": [dict(url=url, pages=[quote])]}
    result = await commercial.evaluate({}, [{}], intel, items, pages, None, lambda x: None)
    assert result["items"][0]["status"] == "direct"
    own = dict(verification=dict(profile=dict(domain="equipment.ru")))
    assert not (await commercial.evaluate(own, [{}], intel, items, pages, None, lambda x: None))[
        "items"
    ]


async def test_batch_retry_is_local_and_single_use(caplog, monkeypatch):
    from osint_agent.pitchdeck import reader

    error = reader.LocalLLMError("llm_bad_json", "secret text")
    attempt = AsyncMock(side_effect=[error, [1], [3]])
    assert await reader.read_checked("audit", [1, 2, 3], attempt) == [1, 3]
    assert [a.args[0] for a in attempt.await_args_list] == [[1, 2, 3], [1, 2], [3]]
    assert "secret text" not in caplog.text
    for code, count in (("remote_llm_refused", 1), ("llm_unavailable", 2)):
        attempt = AsyncMock(side_effect=reader.LocalLLMError(code, "secret text"))
        with pytest.raises(reader.LocalLLMError):
            await reader.read_checked("audit", [1, 2], attempt)
        assert attempt.await_count == count
    monkeypatch.delenv("MMA_REPORT_FOCUSED")
    attempt = AsyncMock(side_effect=error)
    with pytest.raises(reader.LocalLLMError):
        await reader.read_checked("audit", [1, 2], attempt)
    assert attempt.await_count == 1


def test_direct_needs_all_five_and_real_deployment():
    left = [dict(quote="Поставки приборов для заводов в России.")]
    right = [dict(quote="Поставили приборы для завода в России.")]
    pairs = dict.fromkeys(commercial.AXES, dict(state="same", p=1, s=1))
    facts = commercial.extract(pairs, left, right)
    assert commercial.classify(facts) == "direct"
    for axis in commercial.AXES:
        assert commercial.classify({k: v for k, v in facts.items() if k != axis}) != "direct"
    right[0]["quote"] = "Пилотные испытания приборов для завода, офис в России."
    assert commercial.extract(pairs, left, right).keys() == {"product", "buyers"}


def test_index_223_maintains_counts(tmp_path):
    from contextlib import closing

    from osint_agent.pitchdeck import eis_index

    with closing(eis_index.connect(tmp_path / "test.db")) as db:
        db.executemany(
            "insert into contracts(signed,data,excluded) values (?,?,?)",
            [('2025-01-01', '{"law":"223"}', 0), ('2025-01-02', '{"law":"44"}', 0),
             ('2024-12-01', '{"law":"223"}', 1), ('2026-03-03', '{"law":"223"}', 0)]
        )
        query = """select substr(signed,1,4),count(*) from contracts
            where excluded=0 and signed between '2024-01-01' and '2026-01-01'
            and json_extract(data,'$.law')='223' group by 1"""
        db.execute("drop index coverage_223")
        before = list(db.execute(query))
        eis_index.index_223(db)
        eis_index.index_223(db)
        assert list(db.execute(query)) == before == [("2025", 1)]
        assert "coverage_223" in str(list(db.execute("explain query plan " + query)))
        db.execute("update contracts set excluded=1 where signed='2025-01-01'")
        assert not list(db.execute(query))


def test_product_anchor_requires_same_primary_and_page():
    quote = "Компания выпускает приборы для измерения давления."
    doc = dict(name="test", pages=[dict(number=3, text=quote)])
    profile = dict(file="test", quote=quote, part=3)
    assert commercial.anchor_refs(doc, dict(anchor=profile), [])[0]["part"] == 3
    for changes in (dict(file="copy"), dict(part=4), dict(quote="Чужой бренд")):
        assert not commercial.anchor_refs(doc, dict(anchor=profile | changes), [])


async def test_multiple_products_bind_both_votes_to_the_target():
    model = SimpleNamespace(chat_json=AsyncMock(side_effect=[
        dict(product=dict(p=1, s=1, state="same")), dict(product="unknown")
    ]))
    seed = dict(target_category=["датчики давления", "pressure sensors"])
    refs = [dict(quote="датчики", url="https://example.org/product")]
    assert await commercial.compare(model, "example.org", seed, refs, refs) == {}
    assert model.chat_json.await_count == 2
    for call in model.chat_json.await_args_list:
        assert "pressure sensors" in call.args[0]
        assert "category" not in call.kwargs["schema"]["properties"]


async def test_supplier_pairs_reuse_only_identical_sources(tmp_path, monkeypatch):
    from osint_agent.pitchdeck import checkpoints

    ref = dict(url="https://test.ru", quote="поставка", place="test.ru")
    product = dict(quote="материал", part=1)
    valid = dict(product=dict(state="same", supplier=ref, project=product))
    compare = AsyncMock(side_effect=[valid, {}, {}, valid])
    monkeypatch.setattr(commercial, "compare", compare)

    async def evaluate(version, title, offer):
        with checkpoints.Journal(tmp_path, version, "doc", "qwen4").activate():
            return await commercial.check_pairs(
                None, "test.ru", {}, [offer], [product], SimpleNamespace(ru=title, en="test"), 5
            )

    assert await evaluate(1, "товар", ref) == valid
    assert await evaluate(2, "товар", ref) == valid
    assert compare.await_count == 1
    assert not await evaluate(3, "товар", dict(ref, quote="другой текст"))
    assert not await evaluate(4, "товар", dict(ref, quote="другой текст"))
    assert await evaluate(5, "другая категория", ref) == valid
    assert compare.await_count == 4


def test_only_same_project_and_exact_visible_verified_evidence_survive(monkeypatch, tmp_path):
    from osint_agent.pitchdeck import criterion_review, fact_ledger

    monkeypatch.setenv("MMA_REPORT_LEDGER", "1")
    assert report_schedule.ledger()
    code = "product.c0"
    quote = "Датчик давления передаёт показания на пульт оператора."
    source = dict(file="Документ.pdf", part=1, quote=quote)
    row = dict(id=1, kind="deck", status="declared", text=quote, sources=[source])
    item = dict(text=quote, refs=[1], status="По данным проекта", sources=[source])
    check = dict(item)
    chapter = dict(id="product", checks=[check])
    visible = dict(chapters=[chapter])
    study = dict(approved={code: item}, verification=dict(decisions={code: "yes"}),
                 cross=dict(conflicts=[]))
    data = dict(chapter_research=study, revision="docs1", underwriting={})
    with fact_ledger.history(tmp_path, {}):
        assert fact_ledger.pinned(chapter, data) == {1}
        ledger = fact_ledger.publish(data, visible, [row], "seal")
        assert list(ledger["facts"]) == [code]
        for decision, conflicts, missing in [
            ("partial", [], False), ("yes", [code], False), ("yes", [], True)
        ]:
            study["verification"]["decisions"][code] = decision
            study["cross"]["conflicts"] = conflicts
            check["missing"] = missing
            assert not fact_ledger.pinned(chapter, data)
            assert not fact_ledger.publish(data, visible, [row], "seal")["facts"]
        check["missing"] = False
        check["text"] = quote + " Заказчик оплатил поставку."
        assert not fact_ledger.publish(data, visible, [row], "seal")["facts"]
    previous = {"final_audit": dict(published="seal", ledger=ledger)}
    with fact_ledger.history(tmp_path, previous):
        updated = dict(row, id=7)
        carried = fact_ledger.recover(data, [updated], {})
        assert carried == {code: dict(item, refs=[7])}
        items = {}
        criterion_review.apply(items, [updated], dict(
            carried=carried, decisions={code: "yes"}, candidates={}, accepted={}
        ))
        assert items == carried
        assert not fact_ledger.recover(data, [row], {code: {}})
        assert not fact_ledger.recover(dict(data, revision="docs2"), [row], {})
        assert not fact_ledger.recover(data, [dict(row, text=quote + " Изменение.")], {})
        assert not fact_ledger.recover(data, [dict(row, sources=[dict(source, part=2)])], {})
    with fact_ledger.history(tmp_path / "other", previous):
        assert not fact_ledger.recover(data, [row], {})
    ledger["facts"][code]["item"] = dict(item, text="Подмена факта")
    with fact_ledger.history(tmp_path, previous):
        assert not fact_ledger.recover(data, [row], {})


async def test_grouped_notes_reject_sibling_references(monkeypatch):
    from osint_agent.pitchdeck import depth_peers as peers

    monkeypatch.setenv("MMA_REPORT_LEDGER", "1")
    inputs = {k: {"evidence": {37: k}} for k in ("product", "team", "market")}
    query = AsyncMock(return_value=dict(product={"refs": [1]}, team={"refs": [1]},
                                       market={"refs": [3]}))
    single = AsyncMock(return_value=dict(refs=[], text="Повтор"))
    monkeypatch.setattr(peers.u, "query", query)
    monkeypatch.setattr(peers, "ask", single)
    result = await peers.grouped(None, "notes", "note", inputs,
                                 {"properties": {"refs": {"items": {}}}}, 300)
    assert result["product"]["refs"] == result["market"]["refs"] == [37]
    assert result["team"]["refs"] == []
    assert query.await_count == single.await_count == 1
    assert single.await_args.args[1] == "notes.team"


async def test_contract_type_dedup_never_merges_buyers(monkeypatch):
    from osint_agent.pitchdeck import eis_market

    monkeypatch.setenv("MMA_REPORT_LEDGER", "1")
    ask = AsyncMock(return_value={"1": 2, "2": 42, "3": 0, "4": True})
    monkeypatch.setattr(eis_market, "ask", ask)
    rows = [dict(kind="product", buyer=n, quote=q) for n, q in enumerate([
        "Поставка; датчики давления", "Поставка; датчики давления", "Кабели",
        "Крепёж", "Проектирование"
    ])]
    await eis_market.validate_kind({}, None, "", rows)
    assert ask.await_count == 1
    assert [r["buyer"] for r in rows] == list(range(5))
    assert [r["kind"] for r in rows] == ["product"] * 2 + ["related"] * 3
    assert [r.get("kind_unverified", False) for r in rows] == [False] * 2 + [True, False, True]


def test_only_deduplicated_traceable_competitor_leads():
    from osint_agent.pitchdeck.depth_peers import unconfirmed_offers

    url = "https://instrument.ru/product"
    quote = "Датчики давления применяются для мониторинга расхода воды."
    offer = dict(domain="instrument.ru", status="review", source=dict(url=url, quote=quote))
    source = dict(kind="offer", url=url, quotes=[quote])
    data = dict(intelligence=dict(commercial=dict(items=[offer, offer]), review_sources=[source]))
    leads = list(unconfirmed_offers(data, []))
    assert len(leads) == 1 and leads[0]["lead_only"]
    assert not list(unconfirmed_offers(data, ["instrument.ru"]))
    offer["evidence"] = [dict(state="different")]
    assert not list(unconfirmed_offers(data, []))
    offer.pop("evidence")
    source["quotes"] = []
    assert not list(unconfirmed_offers(data, []))


def test_recovery_uses_original_slide_and_quote_validation(monkeypatch, tmp_path):
    from osint_agent.pitchdeck import fact_ledger

    monkeypatch.setenv("MMA_REPORT_LEDGER", "1")
    quote = "Датчик давления передаёт показания на пульт оператора."
    source = dict(file="Документ.pdf", part=3, quote=quote)
    row = dict(id=1, kind="deck", status="declared", text=quote.replace(" ", "\n"),
               sources=[dict(source, quote=quote.replace(" ", "\n"))])
    item = dict(text="«" + quote[:-1] + "».", refs=[1],
                status="Заявление команды", sources=[source])
    code = "product.c0"
    study = dict(approved={code: item}, verification=dict(accepted={code: "yes"}),
                 cross=dict(conflicts=[]))
    data = dict(chapter_research=study, revision="docs1", underwriting={})
    visible = dict(chapters=[dict(id="product", checks=[item])])
    with fact_ledger.history(tmp_path, {}):
        saved = fact_ledger.publish(data, visible, [row], "x")
    with fact_ledger.history(tmp_path, dict(final_audit=dict(published="x", ledger=saved))):
        assert fact_ledger.recover(data, [row], {}) == {code: item}
        assert not fact_ledger.recover(data, [dict(row, text=quote)], {})


async def test_multiple_products_require_an_explicit_supported_cover(monkeypatch):
    from osint_agent.pitchdeck import discovery

    monkeypatch.setenv("MMA_REPORT_LEDGER", "1")
    monkeypatch.delenv("MMA_REPORT_PORTFOLIO_CATEGORY", raising=False)
    assert not report_schedule.portfolio_category()
    monkeypatch.setenv("MMA_REPORT_PORTFOLIO_CATEGORY", "1")
    assert report_schedule.portfolio_category()
    title = "Техприбор. Промышленные датчики давления для гидравлики"
    rec = dict(result=dict(slides=[dict(number=1, text=title),
                                   dict(number=2, text="Линейка продуктов для гидравлики")]))
    raw = dict(brand="Техприбор", ru="датчики давления", en="pressure sensors",
               quote=title, slide=1)
    model = SimpleNamespace(model="qwen4", chat_json=AsyncMock(return_value=raw))
    result = await discovery.prepare_sector(rec, model)
    assert result["profile"]["slide"] == 1
    assert model.chat_json.await_count == 1
    assert "Линейка" not in model.chat_json.await_args.args[0]
    assert not sector_focus.portfolio_cover({"1": title, "2": "Линейка продуктов конкурента"})
    model.chat_json = AsyncMock(side_effect=[dict(raw, ru="платформа автоматизации"), raw])
    assert (await discovery.prepare_sector(rec, model))["profile"]["ru"] == raw["ru"]
    assert model.chat_json.await_count == 2
    assert "Линейка" in model.chat_json.await_args.args[0]


def test_every_fragment_is_required_even_on_the_same_slide():
    from osint_agent.pitchdeck.fact_ledger import cited

    ref = dict(file="Предложение.pdf", part=1)
    first, second = dict(ref, quote="Датчики температуры"), dict(ref, quote="Срок 6 недель")
    rows = [dict(text="Датчики температуры", sources=[ref]),
            dict(text="Срок 6 недель", sources=[ref])]
    assert cited([first, second], rows)
    assert not cited([first, dict(second, quote="Срок 6 дней")], rows)
