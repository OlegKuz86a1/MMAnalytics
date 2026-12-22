"""Finance table tests use synthetic documents and do not require a model or network."""

from decimal import Decimal

import pytest
from reportlab.pdfgen.canvas import Canvas

from osint_agent.pitchdeck.finance_math import derive
from osint_agent.pitchdeck.finance_tables import _chart, _grid, extract_tables


def _facts(rows, title="Базовый сценарий"):
    return list(_grid(rows, title, " · тест.pdf, стр. 2", "тест.pdf", 2))


def test_grid_separates_forecast_actual_and_partial_first_year():
    facts = _facts(
        [
            ["Показатели", "2024 (с11.10)", "2025", "2026"],
            ["Выручка,\nмлн. руб.", "0,4", "8\nфакт –1,25", "12"],
            ["Кол-во\nоборудования, шт.", "2", "15\nфакт –5", "51"],
        ]
    )
    values = {(x["period"], x["metric"], x["status"]): x for x in facts}
    assert len(facts) == len(values) == 8
    partial = values["2024", "revenue", "forecast"]
    plan = values["2025", "revenue", "forecast"]
    actual = values["2025", "revenue", "reported"]
    assert partial["amount"] == Decimal("400000")
    assert partial["scope"] != actual["scope"]
    assert plan["scope"] == actual["scope"]
    assert plan["amount"] == Decimal("8000000")
    assert actual["amount"] == Decimal("1250000")
    assert actual["currency"] == "RUB"
    assert actual["value"] == "1,25 млн ₽"
    (ref,) = actual["sources"]
    assert (ref["file"], ref["part"], ref["place"]) == ("тест.pdf", 2, "Стр. 2")
    assert all(t in ref["quote"] for t in ("млн. руб.", "2025", "8 факт –1,25"))
    units = values["2025", "units", "reported"]
    assert units["currency"] == "count"
    assert "оборудования" in units["scope"]
    assert units["amount"] == 5
    (growth,) = derive(facts)
    assert growth["value"] == "50%"  # 12/8. No growth against a partial year or a fact.


def test_header_overrides_title_and_untagged_values_are_not_actuals():
    facts = _facts(
        [
            ["Показатели", "2021 Ф", "2022П", "2023", "2024 (прогноз)"],
            ["Чистая прибыль, тыс.руб.", "−3,5", "0", "1 210", "-1"],
        ],
        "План и факт",
    )
    assert [f["status"] for f in facts] == ["reported", "forecast", "assumption", "forecast"]
    assert [f["amount"] for f in facts] == [-3500, 0, 1210000, -1000]


def test_total_requires_same_metric_scale_and_sum_in_every_column():
    rows = [
        ["Выручка", None, "", "2025", "2026"],
        ["", "Продажи", "тыс.руб.", "6 240", "35 000"],
        ["", "Поддержка", "тыс.руб.", "-", "150 000"],
        ["Выручка итого", None, "", "6 240", "185 000"],
    ]
    facts = _facts(rows, "Прогнозная выручка")
    assert [f["amount"] for f in facts] == [6240000, 185000000]
    assert all(f["status"] == "forecast" and "тыс.руб." in f["sources"][0]["quote"] for f in facts)
    for row, col, value in [(0, 0, "Расходы"), (1, 2, "руб."), (2, 4, "149 999")]:
        changed = [r[:] for r in rows]
        changed[row][col] = value
        assert _facts(changed) == []


@pytest.mark.parametrize(
    "rows",
    [
        [["", "2025", "2025"], ["Выручка, руб.", "1", "2"]],
        [["", "2026", "2025"], ["Выручка, руб.", "1", "2"]],
        [["", "2025", "2026"], ["Выручка", "1", "2"]],
        [["", "2025", "2026"], ["Выручка, USD", "1", "2"]],
        [["", "2025", "2026"], ["Количество, шт.", "-1", "2,5"]],
        [["", "2025", "2026"], ["Выручка, руб.", "1\n2", "1%"]],
        [["", "2025", "2026"], ["Выручка, руб.", "1", "2"], ["Клиент", "", ""]],
        [["", "2025", "2026"], ["Выручка, руб.", "1", "2"], ["", "2027", "2028"]],
    ],
)
def test_ambiguous_grid_is_skipped(rows):
    assert not _facts(rows)


def test_pdf_coordinates_isolate_adjacent_tables_and_skip_ocr(tmp_path):
    path = tmp_path / "synthetic.pdf"
    pdf = Canvas(str(path), pagesize=(600, 300))
    for x, name, amounts in [(20, "Client A", ["12", "24"]), (320, "Client B", ["2", "2"])]:
        pdf.drawString(x, 250, name)
        pdf.grid([x, x + 120, x + 195, x + 270], [230, 200, 170])
        for offset, date, val in zip([125, 200], ["2023", "2024"], amounts):
            pdf.drawString(x + offset, 210, date)
            pdf.drawString(x + offset, 180, val)
        pdf.drawString(x + 5, 180, "EBITDA, RUB")
    pdf.save()
    page = dict(text="EBITDA, RUB 2023 2024", ocr=False, number=1)
    doc = dict(name="document.pdf", pages=[page])
    rows = extract_tables(path, doc)
    assert [r["amount"] for r in rows] == [12, 24, 2, 2]
    assert len({r["scope"] for r in rows}) == 2
    assert "Client A" in rows[0]["scope"] and "Client B" in rows[-1]["scope"]
    assert all(r["status"] == "assumption" for r in rows)
    assert all(r["sources"][0]["file"] == doc["name"] for r in rows)
    assert not derive(rows)
    page["ocr"] = True
    assert extract_tables(path, doc) == []


def test_chart_requires_every_printed_label_and_clear_alignment():
    def word(x, y, text):
        return dict(x0=x - 20, x1=x + 20, top=y, bottom=y + 10, text=text)

    words = [word(30, 50, "Выручка")]
    for x, year, value in [(150, 2019, "45"), (250, 2020, "80"), (350, 2021, "1 050")]:
        words += [word(x, 250, str(year)), word(x, 160 - x / 5, value + " млн руб.")]
    rows = _chart(words, "graph.pdf", 1)
    assert [r["amount"] for r in rows] == [45000000, 80000000, 1050000000]
    assert all(r["status"] == "assumption" for r in rows)
    assert not _chart(words[:-1], "graph.pdf", 1)
    assert not _chart(words + [word(250, 200, "10%")], "graph.pdf", 1)
    assert not _chart(words[:-1] + [word(330, 90, "1 050 млн руб.")], "graph.pdf", 1)
