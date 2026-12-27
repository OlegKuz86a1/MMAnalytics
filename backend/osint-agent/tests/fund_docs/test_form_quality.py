"""Only generated, isolated test cases. Never use an existing deal directory."""

from io import BytesIO
from uuid import uuid4

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from osint_agent.fund_docs import form_answers, form_fields, form_review

from . import test_organization, test_sample_forms
from .test_organization import ORG, seed
from .test_quarter import URL, content, upload
from .test_sample_forms import approve, inspect, path, start

web = test_sample_forms.web
client = test_organization.client


def tables():
    book = Workbook()
    sheet = book.active
    sheet.append(["Показатель", "Ед. изм.", "2025 факт", "2026 план", "2027п", "Сумма"])
    sheet.append(["Выручка", "тыс. руб.", None, None, None, "=SUM(C2:E2)"])
    sheet.append(["Чистая прибыль", "млн руб.", None, None, None, "=SUM(C3:E3)"])
    sheet["C2"].number_format = "#,##0.00"
    doc = Document()
    doc.add_paragraph("Проект: Озеро")
    doc.add_paragraph("Отчёт о прибылях, млн руб.")
    t = doc.add_table(rows=3, cols=4)
    for row, values in zip(
        t.rows,
        [
            ["Показатель", "2025ф", "2026п", "2027ф"],
            ["Выручка", "3 123", "4 005", "100"],
            ["Чистая прибыль", "(20)", "0", "12"],
        ],
        strict=True,
    ):
        for cell, s in zip(row.cells, values, strict=True):
            cell.text = s
    return content(book), content(doc)


async def test_excel_from_word_annual_table(web):
    form, doc = tables()
    deal = (await web.post(URL, json={"name": "Озеро"})).json()
    deal = await upload(web, deal, [("Ввод.docx", doc)])
    result = await web.post(
        path(deal) + "/inspect",
        data={"mode": "blank", "name": "План"},
        files={"file": ("test.xlsx", form)},
    )
    meta = result.raise_for_status().json()
    assert len(meta["fields"]) == 6
    await approve(web, deal, meta)
    runs = path(deal) + "/runs"
    rec = (await web.post(runs, json=start(deal, meta))).raise_for_status().json()
    assert not rec["issues"]
    assert rec["fields"][0]["options"][0]["place"].startswith("Таблица 1, строка 2, столбец 2")
    out = (
        (await web.post(runs + "/" + rec["id"] + "/release", json={"version": rec["version"]}))
        .raise_for_status()
        .json()
    )
    res = await web.get(URL + "/" + deal["id"] + "/files/" + out["output"])
    sheet = load_workbook(BytesIO(res.content)).active
    assert sheet["C2"].number_format == "#,##0.00"
    assert [sheet[k].value for k in ("C2", "D2", "E2", "F2")] == [
        3123000,
        4005000,
        None,
        "=SUM(C2:E2)",
    ]
    assert [sheet[k].value for k in ("C3", "D3", "E3")] == [-20, 0, None]


@pytest.mark.parametrize("sheets", [1, 12])
def test_excel_rates(sheets):
    book = Workbook()
    for _ in range(sheets - 1):
        book.create_sheet()
    sheet = book.active
    sheet.append(["Ед. изм.", "I кв 2026", "2025", "2026"])
    sheet.append(["Ставка налога на прибыль", 0.10, 0, 0.2])
    for c in sheet[2][1:]:
        c.number_format = "0%"
    ref = dict(name="a.xlsx", id="a", data=content(book))
    cache = {"a": form_fields.collect(ref, "Озеро")}
    field = dict(key="tax", kind="percent", source="any")

    def options(year):
        return form_fields.candidates(field, [ref], cache, "Озеро", year=year)

    assert len(options(None)) == 3
    assert float(options(2025)[0]["value"]) == 0
    assert len(options(2026)) == 1 and float(options(2026)[0]["value"]) == 20
    assert "D2" in options(2026)[0]["place"] and not options(2024)


async def test_template_library_owner_only(client):
    w, _ = client()
    async with w:
        a, b, _ = await seed(w)
        d = (await w.post(URL, json={"name": "Озеро"})).json()
        meta = await inspect(w, d, "docx")
        link = ORG + "/funds/" + a + "/templates"
        assert not (await w.get(link)).json()["available"]
        await approve(w, d, meta)
        req = dict(ids=[meta["id"]], reviewed=True, version=1)
        assert (
            await w.post(link, json=dict(req, ids=req["ids"] + [str(uuid4())]))
        ).status_code == 409
        assert not (await w.get(link)).json()["forms"]
        assert len((await w.post(link, json=req)).raise_for_status().json()["forms"]) == 1
        assert (await w.post(link, json=req)).status_code == 409
        assert not (await w.get(ORG + "/funds/" + b + "/templates")).json()["forms"]
        assert not (await w.get("/funds/" + a + URL)).json()
        staff, _ = client("staff1")
        async with staff as other:
            assert (await other.get(link)).status_code == 403
            assert (await other.post(link, json=req)).status_code == 403


def test_source_group_only_for_unambiguous_answers():
    sentence = "Завод разрабатывает датчики давления."
    assert not form_answers.supported("Завод разрабатывает датчики вместо приборов.", sentence)
    fields = []
    for i in range(7):
        o = dict(
            id="a",
            value=sentence,
            quote=sentence,
            place="Абзац 1",
            file_id="s",
            check=True,
            model="qwen4",
            policy=form_answers.VERSION,
        )
        fields.append(
            dict(
                id=str(i),
                key="product",
                kind="text",
                action="fill",
                value=sentence,
                choice="a",
                reason="",
                options=[o],
            )
        )
    fields[2]["required"] = True
    fields[3]["options"].append(dict(o, id="b"))
    fields[4]["options"][0]["visual"] = True
    fields[5]["value"] = fields[5]["options"][0]["value"] = "Выпуск 40 датчиков"
    fields[5]["options"][0]["quote"] = fields[5]["value"]
    fields[6]["previous"] = "old"
    r = dict(fields=fields, issues=[f["id"] for f in fields], files=[dict(id="s")], output=None)
    assert form_review.groups(r) == [dict(file_id="s", fields=["0", "1"])]
    fields[0]["options"][0]["quote"] += " Подробности в отдельном приложении."
    assert not form_review.groups(r)
    fields[0]["options"][0]["quote"] = sentence
    r["ai"] = {"status": "reading"}
    assert not form_review.groups(r)


async def test_batch_review_annual_requires_explicit_source_and_year(web):
    form, doc = tables()
    raw = Document(BytesIO(doc))
    raw.paragraphs[0].clear()
    deal = (await web.post(URL, json={"name": "Озеро"})).json()
    deal = await upload(web, deal, [("Данные.docx", content(raw))])
    meta = (
        (
            await web.post(
                path(deal) + "/inspect",
                data={"mode": "blank", "name": "План"},
                files={"file": ("test.xlsx", form)},
            )
        )
        .raise_for_status()
        .json()
    )
    await approve(web, deal, meta)
    runs = path(deal) + "/runs"
    rec = (await web.post(runs, json=start(deal, meta))).raise_for_status().json()
    link = runs + "/" + rec["id"]
    (g,) = rec["review_groups"]
    assert g["annual"] and g["fields"] == rec["issues"] and len(g["fields"]) == 4
    choices = {f["id"]: {"choice": f["choice"]} for f in rec["fields"] if f["value"]}
    last = g["fields"][-1]
    choices.pop(last)
    body = dict(version=rec["version"], reviewed_source=g["file_id"], changes=choices)
    assert (await web.put(link, json=body)).status_code == 409
    body["reviewed_table"] = True
    assert (await web.put(link, json=dict(body, reviewed_source="other"))).status_code == 409
    assert (
        await web.put(link, json=dict(body, changes={**choices, last: {"choice": "missing"}}))
    ).status_code == 409
    new = (await web.put(link, json=body)).raise_for_status().json()
    assert new["issues"] == [last] and not new["review_groups"]
    assert (await web.put(link, json=body)).status_code == 409
    assert (await web.post(link + "/release", json=dict(version=new["version"]))).status_code == 409


def test_revenue_requires_period_and_status():
    _, data = tables()
    source = dict(name="Обзор.docx", id="a", data=data)
    raw = form_fields.collect(source, "Озеро")
    field = dict(key="revenue", kind="text", source="any")

    def options(year=None):
        return form_fields.candidates(field, [source], {"a": raw}, "Озеро", year=year)

    (item,) = options()
    assert item["check"] and item["series"] and "столбцы 2, 3, 4" in item["place"]
    assert (
        item["value"]
        == "2025 (факт) — 3 123 млн руб. 2026 (план) — 4 005 млн руб. 2027 (факт) — 100 млн руб."
    )
    assert options(2026)[0]["value"] == "2026 (план) — 4 005 млн руб."
    assert not options(2028)
    raw["items"] = [dict(key="revenue", raw="За пять лет с 2020 компания выросла до 2 млрд руб.")]
    assert not options()
    assert "revenue" not in form_answers.QUESTIONS
