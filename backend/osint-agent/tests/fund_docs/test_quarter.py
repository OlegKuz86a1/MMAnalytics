"""Synthetic D1 workflow. No external model or customer material."""

from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from osint_agent.api import pitchdeck
from osint_agent.fund_docs import office_templates as office
from osint_agent.main import create_app
from osint_agent.pitchdeck.repository import PitchDeckRepository

URL = "/api/v1/pitchdeck/projects/deals"
PERIOD = "2026-Q4"


def content(book):
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def sources(name, plan=10000, actual=12400, other="12", period=PERIOD):
    book = Workbook()
    ws = book.active
    ws.title = "Итоги"
    ws.append(["Проект", name])
    ws.append(["Период", period])
    ws["A10"] = "Выручка за квартал"
    ws.append(["Показатель", "Единица", "План", "Факт"])
    ws.append(["Выручка", "тыс. руб.", plan, actual])
    for c in "ABCD":
        ws.column_dimensions[c].width = 30
    doc = Document()
    doc.add_paragraph("Проект: " + name)
    doc.add_paragraph("Период: " + period)
    doc.add_paragraph(f"Выручка за квартал составила {other} млн руб.")
    return [("Бюджет.xlsx", content(book)), ("Пояснение.docx", content(doc))]


@pytest.fixture
async def web(tmp_path, monkeypatch):
    folder = tmp_path / "documents-d1"
    monkeypatch.setattr(pitchdeck, "_repository", PitchDeckRepository(folder))
    monkeypatch.setenv("MMA_DOCUMENTS_D1_ROOT", str(folder))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        yield client


async def upload(web, deal, files):
    for filename, data in files:
        r = await web.post(
            f"{URL}/{deal['id']}/files/monitoring?revision={deal['revision']}",
            files={"file": (filename, data)},
        )
        assert r.status_code == 201, r.text[:200]
        deal = r.json()
    return deal


async def project(web, name="Север", **kw):
    deal = (await web.post(URL, json={"name": name, "stage": "monitoring"})).json()
    assert deal["document_preparation"] and not deal["project_id"]
    return await upload(web, deal, sources(name, **kw))


def form(deal, **extra):
    return dict(
        revision=str(deal["revision"]),
        title="Квартальный отчёт",
        period=PERIOD,
        formats="both",
        token=str(uuid4()),
        files=[f["id"] for f in deal["files"]],
        **extra,
    )


def reports(deal):
    return f"{URL}/{deal['id']}/reports"


async def start(web, deal, **opts):
    data = form(deal)
    data.update(opts)
    res = await web.post(reports(deal), data=data)
    assert res.status_code == 200, res.text[:250]
    state = res.json()
    return reports(deal) + "/" + state["id"], state


async def resolve(web, path, state):
    choice = next(e["id"] for e in state["entries"] if e["place"] == "Итоги · D12")
    patch = dict(
        version=state["version"],
        selection=dict(state["selection"], actual=choice),
        manual={},
        reason="Использован закрытый квартал.",
        note="Расчёт по закрытому кварталу.",
    )
    saved = await web.put(path, json=patch)
    assert saved.status_code == 200, saved.text[:200]
    assert (await web.put(path, json=patch)).status_code == 409
    return saved.json()


async def test_release(web):
    for name, value, other in [("Север", 12400, "12"), ("Юг", 8600, "8")]:
        d = await project(web, name, actual=value, other=other)
        token = str(uuid4())
        path, state = await start(web, d, token=token)
        assert (await start(web, d, token=token))[0] == path
        assert state["issues"] and state["values"]["actual"] is None
        assert {e["place"] for e in state["entries"]} == {"Итоги · C12", "Итоги · D12", "Абзац 3"}
        assert (await web.post(path + "/release", json={"version": 1})).status_code == 409
        saved = await resolve(web, path, state)
        assert saved["changes"][0]["after"]["reason"] == saved["reason"]
        if value == 12400:
            assert saved["values"]["delta"] == "2400000.00" and saved["values"]["percent"] == "0.24"
        release = await web.post(path + "/release", json={"version": 2})
        assert release.status_code == 200, release.text[:200]
        out = release.json()["outputs"]
        assert (await web.post(path + "/release", json={"version": 2})).json()["outputs"] == out
        assert (await web.get(path)).json()["outputs"] == out
        for fmt, uid in out.items():
            body = (await web.get(f"{URL}/{d['id']}/files/{uid}")).content
            with ZipFile(BytesIO(body)) as z:
                xml = b"".join(z.read(k) for k in z.namelist())
                assert (
                    name.encode() in xml and ("Север" if name == "Юг" else "Юг").encode() not in xml
                )
            if fmt == "xlsx":
                wb = load_workbook(BytesIO(body))
                assert wb["Данные"]["B6"].value == value * 1000
                assert wb["Отчёт"]["B7"].data_type == "f"
            else:
                assert Document(BytesIO(body)).tables[0].cell(2, 1).text == office.display(
                    "actual", value * 1000
                )


@pytest.mark.parametrize("plan,delta", [(0, "12400000.00"), (None, None)])
async def test_plan(web, plan, delta):
    d = await project(web, plan=plan)
    path, state = await start(web, d, formats="xlsx")
    result = (await resolve(web, path, state))["values"]
    assert result["delta"] == delta and result["percent"] is None


async def test_scope_and_refresh(web, monkeypatch):
    d = await project(web)
    foreign = await project(web, "Другая")
    path, state = await start(web, d)
    assert (await web.get(reports(foreign) + "/" + state["id"])).status_code == 404
    assert (await web.post(reports(foreign), data=form(d))).status_code == 404
    saved = await resolve(web, path, state)
    out = (await web.post(path + "/release", json={"version": saved["version"]})).json()["outputs"]
    item = f"{URL}/{d['id']}"
    data = (await web.get(item)).json()
    data = await upload(web, data, sources(d["name"], actual=13000)[:1])
    path2, new = await start(
        web,
        data,
        parent=state["id"],
        parent_version="3",
        files=[data["files"][0]["id"], d["files"][0]["id"]],
    )
    assert new["note"] == saved["note"] and new["previous"]["actual"] == "12400000.00"
    assert (await resolve(web, path2, new))["values"]["actual"] == "13000000.00"
    assert (await web.get(path)).json()["values"]["actual"] == "12400000.00"
    monkeypatch.delenv("MMA_DOCUMENTS_D1_ROOT")
    assert (await web.get(path)).status_code == 404
    monkeypatch.setenv("MMA_DOCUMENTS_D1_ROOT", str(pitchdeck.get_repository().root))
    assert (
        await web.delete(item + "/files/" + d["files"][0]["id"] + f"?revision={data['revision']}")
    ).status_code == 200
    assert (await web.get(path)).status_code == 404
    assert (await web.get(item + "/files/" + out["xlsx"])).status_code == 404
    assert (await web.post(path2 + "/release", json={"version": 2})).status_code == 404


async def test_input_guards(web):
    d = await project(web, actual="=10000+2400")
    path, state = await start(web, d)
    assert "D12" in str(state["warnings"])
    data = form(d)
    data["files"] = [str(uuid4()) for _ in range(7)]
    assert (await web.post(reports(d), data=data)).status_code == 422
    assert (
        await web.post(reports(d), data=form(d), files={"docx": ("broken.docx", b"bad")})
    ).status_code == 422
    data = form(d)
    data["period"] = "2025-Q1"
    assert (await web.post(reports(d), data=data)).status_code == 422
    wb = load_workbook(BytesIO(office.blank("xlsx")))
    wb["Данные"].sheet_state = "hidden"
    res = await web.post(reports(d), data=form(d), files={"xlsx": ("blank.xlsx", content(wb))})
    assert res.status_code == 422 and "скрыт" in res.text


def test_format():
    doc = Document()
    p = doc.add_paragraph()
    p.add_run("{{pro").bold = True
    p.add_run("ject}} {{period}} {{actual}}")
    vals = dict.fromkeys(office.SLOTS, None)
    vals.update(project="Пример", actual="1200", period=PERIOD, note="=1+1")
    out = Document(BytesIO(office.fill(content(doc), "docx", vals)))
    assert out.paragraphs[0].runs[0].bold and out.paragraphs[0].text.startswith("Пример 2026-Q4")
    wb = load_workbook(BytesIO(office.blank("xlsx")))
    prepared = load_workbook(BytesIO(office.fill(office.blank("xlsx"), "xlsx", vals)))
    assert prepared.sheetnames == wb.sheetnames
    for sheet in prepared:
        old = wb[sheet.title]
        assert sheet.freeze_panes == old.freeze_panes and sheet.merged_cells == old.merged_cells
        assert sheet.column_dimensions["B"].width == old.column_dimensions["B"].width
        assert sheet.row_dimensions[5].height == old.row_dimensions[5].height
        assert sheet.print_area == old.print_area
        for row in old:
            for c in row:
                if c.data_type == "f":
                    assert sheet[c.coordinate].value == c.value
                assert sheet[c.coordinate].style_id == c.style_id
    assert prepared["Отчёт"]["A10"].data_type == "s"
    wb["Данные"]["C5"] = '=WEBSERVICE("https://example.org")'
    with pytest.raises(ValueError):
        office.fill(content(wb), "xlsx", vals)


@pytest.mark.parametrize("fmt", ["docx", "xlsx"])
async def test_custom_blank_and_manual(web, fmt):
    d = await project(web)
    data = form(d)
    data["formats"] = fmt
    blank = await web.get(reports(d) + "/blank/" + fmt)
    res = await web.post(reports(d), data=data, files={fmt: ("custom." + fmt, blank.content)})
    assert res.status_code == 200, res.text[:300]
    path = reports(d) + "/" + res.json()["id"]
    preview = path + "/draft/" + fmt
    assert (await web.get(preview + "?version=1")).content[:2] == b"PK"
    patch = dict(
        version=1,
        selection=dict(res.json()["selection"], actual="manual"),
        manual={"actual": "12 345 678,9"},
        reason="",
        note="Текст",
    )
    saved = await web.put(path, json=patch)
    assert saved.json()["issues"]
    assert (await web.get(preview + "?version=1")).status_code == 409
    patch.update(version=2, reason="Сверено с актом")
    r = await web.put(path, json=patch)
    assert r.json()["values"]["actual"] == "12345678.90"
    result = await web.post(path + "/release", json={"version": 3})
    assert list(result.json()["outputs"]) == [fmt]
    assert (await web.get(preview + "?version=4")).status_code == 409


async def test_atomic(web, monkeypatch):
    from fastapi import HTTPException

    from osint_agent.api import deals

    d = await project(web)
    path, state = await start(web, d)
    await resolve(web, path, state)
    original = deals.store_file

    def fail(*args):
        if args[3].endswith(".xlsx"):
            raise HTTPException(413, "Ошибка записи")
        return original(*args)

    monkeypatch.setattr(deals, "store_file", fail)
    assert (await web.post(path + "/release", json={"version": 2})).status_code == 413
    assert len((await web.get(URL + "/" + d["id"])).json()["files"]) == 2
    assert not (await web.get(path)).json()["outputs"]


async def test_unreadable_sources(web):
    import pypdfium2 as pdf

    d = await project(web)
    doc = pdf.PdfDocument.new()
    doc.new_page(200, 200).close()
    stream = BytesIO()
    doc.save(stream)
    doc.close()
    d = await upload(web, d, [("Скан.pdf", stream.getvalue())])
    res = await web.post(reports(d), data=form(d))
    assert res.status_code == 422 and "текст" in res.text.lower()
    wb = Workbook()
    wb.create_sheet("закрытый").sheet_state = "hidden"
    d = await upload(web, d, [("Книга.xlsx", content(wb))])
    data = form(d)
    data["files"] = data["files"][:1]
    result = await web.post(reports(d), data=data)
    assert result.status_code == 422 and "скрыт" in result.text
    path = f"{URL}/{d['id']}/files/monitoring?revision={d['revision']}"
    assert (await web.post(path, files={"file": ("inv.docx", b"oops")})).status_code == 422
    assert (
        await web.post(path, files={"file": ("big.docx", b"x" * (25 * 1024**2 + 1))})
    ).status_code == 413


def test_custom_formula_and_date():
    from datetime import datetime

    book = load_workbook(BytesIO(office.blank("xlsx")))
    sheet = book.active
    sheet["B11"] = datetime(2026, 12, 31)
    sheet["B11"].number_format = "dd.mm.yyyy"
    sheet["B12"] = "=SUM(B5:B6)"
    sheet["B13"] = "{{percent}}"
    sheet["B13"].number_format = "0.0%"
    values = dict.fromkeys(office.SLOTS, None)
    values.update(title="Контроль", project="Берег", actual="810", period=PERIOD, percent="0.15")
    target = load_workbook(BytesIO(office.fill(content(book), "xlsx", values))).active
    for cell in ("B11", "B12"):
        assert target[cell].value == sheet[cell].value
        assert target[cell].number_format == sheet[cell].number_format
    assert target["B13"].value == 0.15 and target["B13"].number_format == "0.0%"
    sheet["B13"] = "Итого {{percent}}"
    with pytest.raises(ValueError):
        office.fill(content(book), "xlsx", values)


async def test_mismatch_and_changed_version(web):
    from osint_agent.api import deals

    d = await project(web)
    path, state = await start(web, d)
    await resolve(web, path, state)
    with deals.connection(write=True) as db:
        db.execute("UPDATE filings SET version=3 WHERE id=?", (d["files"][0]["id"],))
    assert (await web.get(path)).status_code == 409
    assert (await web.post(path + "/release", json={"version": 2})).status_code == 409
    d = await upload(web, d, [("Чужая.docx", sources("Восток")[1][1])])
    data = form(d)
    data["files"] = data["files"][:1]
    result = await web.post(reports(d), data=data)
    assert result.status_code == 422 and "Восток" not in result.text


def test_word_graphics_sections_and_headers():
    import base64

    word = Document()
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    word.add_picture(BytesIO(image))
    word.sections[0].header.paragraphs[0].text = "{{project}}"
    word.sections[0].footer.paragraphs[0].text = "{{period}}"
    word.add_section()
    table = word.add_table(rows=1, cols=1)
    table.style = "Table Grid"
    table.cell(0, 0).text = "{{actual}}"
    data = content(word)
    result = office.fill(data, "docx", dict(project="Север", period=PERIOD, actual="123"))
    target = Document(BytesIO(result))
    assert len(target.sections) == 2 and len(target.inline_shapes) == 1
    assert target.sections[0].header.paragraphs[0].text == "Север"
    assert target.sections[0].footer.paragraphs[0].text == PERIOD
    assert target.tables[0].style.name == "Table Grid"
    with ZipFile(BytesIO(result)) as z:
        assert z.read("word/media/image1.png") == image


def test_stale_cache():
    out = BytesIO()
    with ZipFile(BytesIO(office.blank("xlsx"))) as book, ZipFile(out, "w") as new:
        for path in book.namelist():
            raw = book.read(path)
            if path == "xl/worksheets/sheet1.xml":
                raw = raw.replace(b"</f><v></v>", b"</f><v>999999</v>")
            new.writestr(path, raw)
    assert load_workbook(BytesIO(out.getvalue()), data_only=True).active["B7"].value == 999999
    values = dict.fromkeys(office.SLOTS, None)
    values.update(project="Север", period=PERIOD, actual="111")
    data = office.fill(out.getvalue(), "xlsx", values)
    assert load_workbook(BytesIO(data), data_only=True).active["B7"].value is None
    target = load_workbook(BytesIO(data))
    assert target.active["B7"].data_type == "f" and target.calculation.fullCalcOnLoad
