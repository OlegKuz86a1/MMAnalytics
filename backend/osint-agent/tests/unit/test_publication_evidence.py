from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import chart_evidence as charts
from osint_agent.pitchdeck import (
    claim_check,
    claim_sources,
    dated_findings,
    field_review,
    maker,
    named_peers,
    publication,
    registry_match,
)
from osint_agent.pitchdeck.project_form import fingerprint

REF = dict(file="demo.pdf", part=1, place="Слайд 1")
INN = "7707083893"


def example():
    return dict(
        slides=[
            dict(number=1, text="Создаём будущее\nSfera"),
            dict(number=2, text="Команда ГК Sfera"),
            dict(number=3, text="Системы Sfera для промышленности"),
        ],
        _images={"3": dict(domains=["sfera.ru", "partner.ru"])},
    )


def test_image_domain_tied_to_repeated_cover_brand():
    doc = example()
    assert maker.leads(doc) == {"sfera.ru": {3}}
    doc["slides"][0]["text"] = "Создаём будущее"
    assert maker.leads(doc) == {}


async def test_maker_site_and_complete_registry_match(monkeypatch):
    from osint_agent.pitchdeck import automatic as a

    home = dict(url="https://sfera.ru/", pages=["АО «Сфера Рус» — производитель датчиков Sfera"])
    monkeypatch.setattr(registry_match, "search", AsyncMock(return_value={INN: 'АО "Сфера Рус"'}))
    info = dict(domain="sfera.ru", legal_name="АО «Сфера Рус»")
    monkeypatch.setattr(a, "lookup", AsyncMock(return_value=(info, "1027700132195")))
    binding = await maker.resolve(None, "", example(), "sfera.ru", [3], home)
    assert binding.identity["maker"]["source"] == home["url"]
    info["domain"] = "others.ru"
    with pytest.raises(a.UnresolvedError):
        await maker.resolve(None, "", example(), "sfera.ru", [3], home)
    assert not list(maker.mentions(dict(pages=["АО «Сфера Рус» — дилер Sfera"]), "sfera"))


async def test_incomplete_registry_results_retry_by_distinctive_term(monkeypatch):
    raw = dict(total_pages=45, total_records=1118, results=[dict(name="Другой Рус", inn=INN)])
    precise = dict(total_pages=1, total_records=1, results=[dict(name="Лаборатория Рус", inn=INN)])
    fetch = AsyncMock(side_effect=[SimpleNamespace(success=True, data=x) for x in (raw, precise)])
    monkeypatch.setattr(registry_match.CheckoConnector, "_search", fetch)
    assert await registry_match.search(None, "", "name", "Лаборатория Рус") == {
        INN: "Лаборатория Рус"
    }
    assert fetch.call_args.args[1]["query"] == "Лаборатория"


def test_repeated_footer_not_axis_years():
    assert charts.document_year([dict(text="2020 2021 2023")] * 4) is None
    assert charts.document_year([dict(text="07.05.2022 стр. 1")] * 3) == 2022
    assert not charts.document_year([dict(text="07.05.2022"), dict(text="07.05.2023")] * 2)


def test_only_read_geometry_consistent_numeric_labels(tmp_path):
    import pdfplumber
    from reportlab.pdfgen.canvas import Canvas

    dest = tmp_path / "figure.pdf"
    fig = Canvas(str(dest), pagesize=(400, 320))
    fig.setFont("Helvetica", 9)
    fig.setFillColorRGB(1, 0, 0)
    fig.rect(50, 45, 7, 6, stroke=0, fill=1)
    fig.drawString(61, 46, "Forecast")
    for x, value, year in ((80, 40, 2021), (145, 60, 2022), (210, 50, 2023)):
        fig.rect(x - 8, 90, 16, value * 2, stroke=0, fill=1)
        fig.drawCentredString(x, 95 + value * 2, str(value))
        fig.drawCentredString(x, 76, str(year))
    fig.save()
    with pdfplumber.open(dest) as book:
        page = book.pages[0]
        assert charts.series(page) == [
            dict(label="Forecast", values={"2021": "40", "2022": "60", "2023": "50"})
        ]
        words = page.extract_words()
        next(w for w in words if w["text"] == "40")["text"] = "42"
        assert not charts.series(SimpleNamespace(extract_words=lambda: words, rects=page.rects))


def test_protocol_conditions_not_validation():
    fragment = "Протокол испытаний № 11-07/23 от 23 августа 2023, 10 часов при 30 °C"
    assert charts.scan_table(fragment, REF)["settings"] == ["10", "30"]
    assert charts.scan_table(fragment + " и 15 часов при 30 °C", REF)["settings"] == []
    assert not charts.scan_table("Испытания прошли 10 часов при 30 °C", REF)


def test_legend_own_model_and_public_only_peer_queries():
    doc = dict(
        name="demo.pdf",
        pages=[
            dict(
                number=1,
                text=("Сравнение с конкурентами\nSfera Alpha Другие\nSfera XR300 — устройство"),
            )
        ],
    )
    peers = field_review.peers([doc], [dict(REF, name="XR300")], "sfera")
    assert [r["name"] for r in peers] == ["Alpha"]
    assert not named_peers.anchors(peers, [], dict(brand="Sfera"))
    site = dict(url="https://alpha.ru/catalog", title="Альтернативы")
    assert "Alpha" in named_peers.anchors(peers, [site], dict(brand="Sfera"))
    assert not named_peers.anchors(peers, [site], dict(brand="Alpha"))


def test_sector_only_if_grounded_never_send_brand():
    raw = dict(
        ru="датчики давления",
        en="pressure sensors",
        brand="Sfera",
        slide=1,
        quote="Sfera выпускает датчики давления",
    )
    rec = dict(_sector=dict(profile=raw), result=dict(slides=[dict(number=1, text=raw["quote"])]))
    queries = claim_sources.sector_queries(rec)
    assert len(queries) == 3 and "Sfera" not in repr(queries)
    raw["ru"] = "датчики Sfera"
    assert not claim_sources.sector_queries(rec)


def test_sector_context_cannot_confirm_deployment(monkeypatch):
    monkeypatch.setattr(claim_check, "deployment", lambda *_: ("XL300", [REF]))
    item = list(
        claim_check.review(
            [("use", dict(REF, quote="Внедрили XL300"))], {}, {}, dict(scope="sector"), {}
        )
    )[0]
    assert item["status"] == "insufficient" and len(item["refs"]) == 1


def test_compare_same_entity_only_and_reject_unit_confusion():
    report = dict(
        profile=dict(inn=INN),
        years=[dict(year=2025, revenue=150000000, url="https://bo.nalog.gov.ru/2025")],
    )
    curve = dict(
        label="Прогноз выручки, млн руб.",
        values={"2022": "57", "2025": "200"},
        year=2023,
        source=REF,
        scope_ids=[INN],
    )
    ref = dated_findings.actual(curve, report, "2025")
    assert "-25,0 %" in ref[0] and ref[1]["url"].endswith("2025")
    for change in (dict(collective=True), dict(scope_ids=[]), dict(label="Объём, тыс. тн")):
        assert not dated_findings.actual(dict(curve, **change), report, "2025")
    row = list(
        dated_findings.bars(
            dict(charts=[dict(curve, label="Прогноз продаж", unit="тыс.тн")]), report
        )
    )[0]
    assert "200 тыс. т" in row["value"] and row["sources"] == [REF]


def test_margin_requires_two_adjacent_years():
    a = dict(year=2023, revenue=3000, net_profit=90, url="https://bo.nalog.gov.ru/2023")
    b = dict(a, year=2025, net_profit=60, url="https://bo.nalog.gov.ru/2025")
    assert dated_findings.margin(dict(years=[a, b])) is None
    item = dated_findings.margin(dict(years=[dict(a, year=2024), b]))
    assert "2,0 %" in item["value"] and len(item["sources"]) == 2


def test_name_order_and_patronymic_do_not_mean_different_people():
    field = dict(directors=[dict(name="Иван Петров", year=2022, source=REF)])
    check = dict(
        company="Компания", profile=dict(inn=INN), registry="https://checko.ru/company/1234"
    )
    leader = dict(name="Петров Иван Петрович", role="Генеральный директор")
    data = dict(officers={INN: [leader]})
    assert dated_findings.director(data, field, check) is None
    leader["name"] = "Сидоров Сергей Иванович"
    note = dated_findings.director(data, field, check)
    assert "2022" in note["text"] and "Сидоров" in note["text"] and len(note["sources"]) == 2


def case():
    data = dict(field_review=dict(charts=[], directors=[]), recipient=dict(state="unknown"))
    lines = [
        dict(text=v, sources=[REF])
        for v in (
            "Получатель инвестиций — ГК Проект",
            "Факт: отгрузки за 2022 год [refs: 1]",
            "Пилот по плану",
        )
    ]
    memo = dict(
        automatic=True,
        metrics=[],
        accounts=[],
        decision="Уточнить",
        chapters=[
            dict(
                id="deal",
                lines=lines,
                checks=[dict(label="Доля и размывание", text="Доля рынка 5 %", sources=[REF])],
            )
        ],
    )
    return data, memo


def test_assembled_report_review_preserves_drafts_and_correct_ids():
    data, memo = case()
    first = publication.project(data, memo)
    ch = first["chapters"][0]
    assert len(ch["lines"]) == 2 and ch["checks"][0]["missing"]
    assert ch["lines"][0]["text"] == "По данным проекта, отгрузки за 2022 год"
    data["final_audit"] = dict(
        digest=fingerprint(publication.indexed(first)), rejected={"deal.lines.0": "conflicts"}
    )
    assert [x["text"] for x in publication.project(data, memo)["chapters"][0]["lines"]] == [
        "Пилот по плану"
    ]
    assert len(memo["chapters"][0]["lines"]) == 3
    data["recipient"]["state"] = "named"
    assert len(publication.project(data, memo)["chapters"][0]["lines"]) == 3


def test_broken_page_or_private_link_blocked():
    data, memo = case()
    memo["chapters"][0]["lines"][1]["sources"] = [dict(url="http://127.0.0.1/x")]
    _, _, _, issues = publication.packet(data, memo, [])
    assert set(issues.values()) == {"invalid_url", "invalid_page"}


def test_amounts_must_agree_with_printed_total_and_each_bar():
    from osint_agent.pitchdeck.chart_totals import parts

    bars = []
    texts = []
    for i, qty in enumerate([20, 70, 30]):
        x = i * 70
        bars.append(
            dict(fill=True, bottom=210, top=210 - qty, width=20, height=qty, x0=x, x1=x + 20)
        )
        texts.append(dict(x0=x, x1=x + 20, top=195 - qty, bottom=207 - qty, text=str(qty)))
        texts.append(dict(x0=x, x1=x + 20, top=216, bottom=223, text="Завод" + str(i)))
    page = SimpleNamespace(chars=[], rects=bars, width=300, extract_words=lambda: texts)
    assert parts(page, 120) == {"Завод0": 20, "Завод1": 70, "Завод2": 30}
    assert parts(page, 110) is None
    texts[0]["text"] = "30"
    texts[4]["text"] = "20"
    assert parts(page, 120) is None


async def test_bad_publication_response_cannot_invent_removals(monkeypatch, tmp_path):
    data, memo = case()
    monkeypatch.setattr(publication.investment, "compose", lambda *_: dict(memo=memo))
    monkeypatch.setattr(
        publication.u, "query", AsyncMock(return_value=dict(overclaims=[199], conflicts=[]))
    )
    result = await publication.run(None, dict(result={}), data, [], tmp_path, lambda *_: None)
    assert result is None


async def test_sector_search_results_never_upgrade_the_startup(monkeypatch):
    docs = [dict(name="example.pdf", pages=[dict(number=1, text="Обзор")])]
    web = dict(
        scope="sector",
        pages=[dict(url="https://test.example/company", pages=["Описание"])],
        requests=2,
    )
    monkeypatch.setattr(claim_check, "extract", AsyncMock(return_value=[]))
    monkeypatch.setattr(claim_check, "judge", AsyncMock(return_value={}))
    monkeypatch.setattr(
        claim_check, "candidates", lambda *_: [("sales", dict(REF, quote="Продажи в регионе"))]
    )
    monkeypatch.setattr(claim_check, "repeated_claim", lambda *_: ("Ошибка", []))
    result = await claim_check.analyze({}, docs, {}, None, lambda *_: None, web)
    assert result["items"][0]["status"] == "insufficient"
    assert result["scope"] == "sector" and result["pages"] == 1


def test_null_search_text_does_not_cancel_next_competitor():
    hits = [
        dict(title="Каталог", url="https://catalog.ru", document_text=None),
        dict(title="Каталог", url="https://catalog.ru/items", document_text="Alpha products"),
    ]
    assert "Alpha" in named_peers.anchors([dict(name="Alpha")], hits, dict(brand="Sfera"))


def test_gallery_names_bind_by_position_and_not_pdf_order():
    from osint_agent.pitchdeck.team_cards import cards, misattributed

    def word(t, x, y):
        return dict(text=t, x0=x, x1=x + 85, top=y, bottom=y + 10)

    words = [
        word("Андрей Петров", 200, 110),
        word("Иван Иванов", 20, 110),
        word("Генеральный директор", 22, 121),
        word("Мажоритарный акционер", 201, 121),
    ]
    people = [dict(name=n, role=r) for n, r in cards(words, 400)]
    assert len(people) == 2
    assert misattributed("Мажоритарный акционер — Иван Иванов.", people)
    assert not misattributed("Генеральный директор — Иван Иванов.", people)
    assert not misattributed("Мажоритарный акционер — Андрей Петров.", people)
    words[2]["x0"] += 50
    assert not list(cards(words, 400))


def test_market_share_with_brand_is_not_equity():
    from osint_agent.pitchdeck.criterion_review import answers_question

    assert not answers_question(
        "deal.c3", "Доля Тест на рынке — 30 %. Размывание акций неизвестно."
    )
    assert answers_question("deal.c3", "Доля инвестора после раунда — 25 % капитала.")


def test_presentation_is_not_a_payment_receipt():
    row = dict(text="Прямые продажи заводу подтверждены", sources=[REF])
    assert publication.reason("traction.lines.0", row, {}) == "payment"
    row["text"] = "Прямые продажи заводу не подтверждены"
    assert not publication.reason("traction.lines.0", row, {})


@pytest.mark.asyncio
async def test_chart_reference_cannot_become_a_verbatim_quote(monkeypatch):
    from osint_agent.pitchdeck import chapter_research as chapters
    from osint_agent.pitchdeck import criterion_review as review

    chart = dict(id=1, kind="deck", text="График. План выпуска на год", sources=[REF])
    excerpt = "Объём выпуска зависит от даты ввода второй линии."
    prose = dict(id=2, kind="deck", text=excerpt, sources=[dict(REF, part=2, quote=excerpt)])
    answers = {
        "product.c1": dict(refs=[1], sources=chart["sources"]),
        "product.c2": dict(refs=[2], sources=prose["sources"]),
    }
    monkeypatch.setattr(chapters, "extract", lambda *_: answers)
    mock = AsyncMock(return_value={"product": dict(text=excerpt, refs=[2])})
    monkeypatch.setattr(review, "checkpoint", mock)
    audit = AsyncMock(return_value={"product": "yes"})
    monkeypatch.setattr(review, "audit", audit)
    studies = {"verification": {"candidates": {}}}
    await review.insights(None, studies, [chart, prose], {})
    assert mock.await_args.args[1][0]["product"]["sources"] == {2: excerpt}
    assert audit.await_args.args[1]["product"]["sources"] == [excerpt]
    assert studies["verification"]["insights"]["product"]["refs"] == [2]


def test_chart_breakdown_is_cited_once_with_verified_arithmetic():
    from osint_agent.pitchdeck.chart_totals import describe, restates_breakdown

    chart = dict(
        label="Поставки",
        period="2024",
        total=3500,
        parts={"Север": 1000, "Юг": 2500},
        source=REF,
        unit="тн",
    )
    row = dict(text="Поставки 3 500 тонн с разбивкой по трём заказчикам.", sources=[REF])
    assert restates_breakdown(row, [chart])
    assert not restates_breakdown(dict(row, sources=[dict(REF, part=2)]), [chart])
    assert not restates_breakdown(
        dict(row, text="Поставки 3 500 т. Оплата требует сверки."), [chart]
    )
    actual = describe(chart)
    assert "Север — 1 000 т" in actual["text"] and "Юг — 2 500 т" in actual["text"]
    assert not restates_breakdown(actual, [chart])


@pytest.mark.asyncio
async def test_named_vendor_in_body_survives_cutoff(monkeypatch):
    from osint_agent.pitchdeck import peer_review as peers

    def entry(i):
        text = f"Company number {i} supplies production equipment for industrial plants."
        return dict(
            url=f"https://example{i}.com/product", title="Equipment", document_text=text * 10
        )

    pages = [entry(i) for i in range(13)]
    pages[-1]["document_text"] += "\nSpecificBrand produces industrial equipment for oil producers."
    profile = dict(ru="Промышленное оборудование", en="Industrial equipment")
    info = dict(
        tag=profile, marks={"SpecificBrand": dict(mark="SpecificBrand")}, pages=[dict(items=pages)]
    )
    monkeypatch.setattr(peers, "valid_link", lambda item, _: item["url"])
    monkeypatch.setattr(peers, "rank", lambda *_: 0.62)
    sites = await peers.pages_for(info, profile, {})
    assert len(sites) == 12
    assert "SpecificBrand" in sites["example12.com"][0]["quote"]


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [True, False])
async def test_brand_description_requires_own_source_and_separate_review(monkeypatch, final):
    from osint_agent.pitchdeck import peer_review as peers

    ref = dict(
        url="https://vendor.example/products", quote="Vendor makes machines for glass cutting."
    )
    entry = dict(candidate=dict(name="Vendor"), matched=[dict(domain="vendor.example", source=ref)])
    text = "Компания выпускает станки для резки стекла."
    monkeypatch.setattr(peers, "supplier_url", lambda *_: True)
    api = AsyncMock(side_effect=[{"0": {"text": text, "source": 1}}, {"0": final}])
    monkeypatch.setattr(peers, "ask", api)
    await named_peers.describe(None, [entry], {"vendor.example": [ref]}, {})
    assert ("offering" in entry) == final
    assert "category" not in entry
    if final:
        assert entry["offering"] == dict(source=ref, text=text)
    assert api.await_args.args[3]["0"]["quote"] == ref["quote"]
