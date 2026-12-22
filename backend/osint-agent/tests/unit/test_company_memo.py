from io import BytesIO
from zipfile import ZipFile

from osint_agent.pitchdeck import company_memo as cm
from osint_agent.pitchdeck import eis_summary, project_export, supply


def test_weights_and_unknown_are_not_zero():
    factors = [
        dict(title="factor", weight=w, score=n)
        for w, n in zip((30, 25, 10, 10, 15, 10), (7, 5, 6, 3, 2, 2), strict=True)
    ]
    assert cm.grading(factors)[1] == 4.75
    factors[1]["score"] = None
    assert cm.grading(factors)[1] is None


def test_periods_and_company_revenue_are_separate():
    check = dict(
        years=[
            dict(year=2021, revenue=200),
            dict(year=2023, revenue=100),
            dict(year=2024, revenue=75, net_profit=0),
        ]
    )
    rows = cm.accounts(check)
    assert rows[-1]["profit"].startswith("0") and rows[-1]["change"] == "-25,0 %"
    assert rows[1]["change"] == "Нет базы"


def test_revised_source_discards_review():
    source = dict(file="deck.pdf", part=1, quote="отчёт", text="отчёт")
    report = dict(
        name="deck.pdf",
        date="2026-03-01",
        version=2,
        recipient=dict(state="unknown", text="Нет данных"),
        editorial=dict(
            decision="Черновик",
            chapters=dict(
                team=dict(basis={"0": dict(text="Уточнение", sources=[source], partial=True)})
            ),
        ),
        investment=dict(analysis=dict(sections=[dict(id="team")])),
    )
    memo = cm.assemble(report, lambda keys: None)
    assert memo["chapters"][0]["score"] == 1 and memo["total"] is None
    report["sections"] = [dict(fields=[dict(note="Изменение")])]
    memo = cm.assemble(report, lambda keys: None)
    assert memo["decision"] != "Черновик" and memo["chapters"][0]["score"] is None
    assert [s["id"] for s in memo["chapters"] if s["id"] != "finance"] == [
        "team",
        "market",
        "product",
        "problem",
        "solution",
        "business",
        "traction",
        "deal",
    ]
    report["investment"]["memo"] = memo
    doc = ZipFile(BytesIO(project_export.export(report))).read("word/document.xml").decode()
    assert (
        doc.index("Сведения о компании")
        < doc.index("Ключевые показатели")
        < doc.index("Сводная оценка")
    )
    assert "ФРИИ" not in doc and "Черновик" not in doc


def test_contract_and_short_snippet_are_not_two_orders():
    title = "Испытания системы распределённого измерения температуры по всей длине ствола скважины"
    row = dict(
        stage="contract",
        subject=title,
        url="https://zakupki.gov.ru/223/purchase/public/purchase/info/common-info.html?regNumber=32000000001",
        number="32000000001",
        law="223",
        match="near",
        award="32000000001-01",
        date="2020-04-04",
    )
    news = dict(subject=title[4:], url="https://example.org", match="exact", stage="tender")
    assert supply.shortlist([news, row]) == [row]
    intel = {"supply": {"items": [row, dict(row), news, dict(row, stage="prices")]}}
    assert not eis_summary.summarize(intel, "2020-04-01")
    g = eis_summary.summarize(intel, "2022-01-01")
    assert len(g) == 1 and g[0]["count"] == 1 and g[0]["kind"] == "related"
    assert "Приёмку" in cm.demand(dict(intelligence=intel))["text"]
