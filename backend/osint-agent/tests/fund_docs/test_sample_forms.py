"""Private D2 workflow. Only synthetic office packages and a temporary repository."""

from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment

from osint_agent.api import pitchdeck
from osint_agent.fund_docs import form_layout as layout
from osint_agent.main import create_app
from osint_agent.pitchdeck.repository import PitchDeckRepository

from .test_quarter import URL, content, upload


@pytest.fixture
async def web(tmp_path, monkeypatch):
    folder = tmp_path / "documents-d1"
    monkeypatch.setattr(pitchdeck, "_repository", PitchDeckRepository(folder))
    monkeypatch.setenv("MMA_DOCUMENTS_D1_ROOT", str(folder))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        yield client


def sample(ext, filled=True):
    old = "ПрошлаяКомпания" if filled else ""
    if ext == "docx":
        o = Document()
        o.core_properties.author = "УдалитьАвтора"
        table = o.add_table(rows=2, cols=2)
        table.style = "Table Grid"
        table.cell(0, 0).text = "Название проекта"
        table.cell(0, 1).text = old
        table.cell(1, 0).text = "Продукт"
        table.cell(1, 1).text = old
    else:
        o = Workbook()
        o.properties.creator = "УдалитьАвтора"
        s = o.active
        s.title = "Итоги"
        s.append(["Название проекта", old])
        s.append(["Продукт", old])
        s.append(["Факт выручки", 987654 if filled else None])
        s["B3"].number_format = "#,##0.00"
        s["B4"] = "=B3*2"
        s.column_dimensions["A"].width = 32
    return content(o)


def material(name, product):
    d = Document()
    d.add_paragraph("Проект: " + name)
    d.add_paragraph("Продукт: " + product)
    d.add_paragraph("Выручка: 7 млн руб.")
    return content(d)


def path(d):
    return URL + "/" + d["id"] + "/forms"


async def project(web, name="Альфа"):
    deal = (await web.post(URL, json={"name": name})).json()
    return await upload(web, deal, [("Ввод.docx", material(name, "Стенд"))])


async def inspect(web, d, ext, mode="filled", previous=None):
    files = {"file": ("form." + ext, sample(ext, mode == "filled"))}
    if mode == "pair":
        files["example"] = ("example." + ext, sample(ext))
    data = {"name": "Учебная форма", "mode": mode}
    if previous:
        data["previous"] = previous
    r = await web.post(path(d) + "/inspect", data=data, files=files)
    assert r.status_code == 200, r.text[:300]
    return r.json()


async def approve(web, d, meta):
    rules = [
        dict(
            id=f["id"],
            label=f["label"],
            action="fill",
            kind=f["kind"],
            required=f["required"],
            source="any",
        )
        for f in meta["fields"]
    ]
    r = await web.post(
        path(d) + "/library/" + meta["id"] + "/publish", json={"reviewed": True, "fields": rules}
    )
    assert r.status_code == 200, r.text[:300]
    return r.json()


def start(d, meta, **opts):
    return (
        dict(
            token=str(uuid4()),
            revision=d["revision"],
            form=meta["id"],
            name="Отчёт",
            files=[d["files"][0]["id"]] if d["files"] else [],
        )
        | opts
    )


@pytest.mark.parametrize("ext", ["docx", "xlsx"])
@pytest.mark.parametrize("mode", ["blank", "filled", "pair"])
async def test_two_projects(web, mode, ext):
    a = await project(web)
    b = await project(web, "Бета")
    meta = await inspect(web, a, ext, mode)
    assert "ПрошлаяКомпания" not in str(meta)
    assert (await web.get(path(b) + "/library/" + meta["id"])).status_code == 404
    await approve(web, a, meta)
    for d in [a, b]:
        first = await web.post(path(d) + "/runs", json=start(d, meta))
        assert first.status_code == 200, first.text[:150]
        state = first.json()
        assert not state["issues"] and state["fields"][1]["value"] == "Стенд"
        uri = path(d) + "/runs/" + state["id"]
        assert (await web.get(uri + "/draft?version=1")).content[:2] == b"PK"
        res = await web.post(uri + "/release", json={"version": 1})
        assert res.status_code == 200, res.text[:150]
        uid = res.json()["output"]
        assert (await web.post(uri + "/release", json={"version": 1})).json()["output"] == uid
        result = (await web.get(URL + "/" + d["id"] + "/files/" + uid)).content
        with ZipFile(BytesIO(result)) as z:
            xml = b"".join(z.read(k) for k in z.namelist())
            for val in (
                "ПрошлаяКомпания",
                "УдалитьАвтора",
                "987654",
                "Бета" if d == a else "Альфа",
                "__MMA_FIELD_",
            ):
                assert val.encode() not in xml
            assert d["name"].encode() in xml
        if ext == "xlsx":
            sheet = load_workbook(BytesIO(result)).active
            assert sheet["B3"].value == 7000000 and sheet["B4"].value == "=B3*2"
            assert sheet["B3"].number_format == "#,##0.00"
        else:
            assert Document(BytesIO(result)).tables[0].style.name == "Table Grid"
    next_version = await inspect(web, a, ext, "blank", meta["id"])
    assert (await approve(web, a, next_version))["edition"] == 2
    assert (await web.get(path(b) + "/library/" + meta["id"])).json()["status"] == "archived"
    assert (await web.get(uri)).json()["output"] == uid


async def test_conflict_and_replacement(web):
    d = await project(web)
    d = await upload(web, d, [("Второй.docx", material(d["name"], "Датчик"))])
    meta = await inspect(web, d, "docx")
    await approve(web, d, meta)
    create = path(d) + "/runs"
    state = (
        await web.post(create, json=start(d, meta, files=[f["id"] for f in d["files"]]))
    ).json()
    uri = create + "/" + state["id"]
    assert state["issues"] == ["1"]
    assert (await web.post(uri + "/release", json={"version": 1})).status_code == 409
    patch = {
        "version": 1,
        "changes": {"1": {"choice": "manual", "value": "Датчик давления", "reason": "Проверено"}},
    }
    assert not (await web.put(uri, json=patch)).json()["issues"]
    assert (await web.put(uri, json=patch)).status_code == 409
    next_run = (await web.post(create, json=start(d, meta, parent=state["id"], version=2))).json()
    assert next_run["fields"][1]["value"] == "Датчик давления"
    assert next_run["issues"] == ["1"]
    assert (await web.get(uri)).json()["version"] == 2


async def test_forbidden_reference_and_missing_deal(web):
    a = await project(web)
    b = await project(web, "Бета")
    raw = sample("docx")
    a = await upload(web, a, [("Пример.docx", raw)])
    res = await web.post(
        path(a) + "/inspect",
        files={"file": ("form.docx", raw)},
        data={"name": "Форма", "mode": "filled"},
    )
    meta = res.json()
    await approve(web, a, meta)
    assert (await web.post(path(a) + "/runs", json=start(a, meta))).status_code == 422
    assert (
        await web.post(path(a) + "/runs", json=start(a, meta, files=[b["files"][0]["id"]]))
    ).status_code == 404


def test_block_unclassified_content_and_external_formula():
    d = Document()
    d.add_paragraph("Проект: Прежний")
    d.add_paragraph("Сведения о предыдущем проекте")
    with pytest.raises(ValueError):
        layout.compile_form(content(d), "docx", "filled")
    book = load_workbook(BytesIO(sample("xlsx")))
    book.active["B4"] = "='[1]old'!B5"
    with pytest.raises(ValueError):
        layout.compile_form(content(book), "xlsx", "blank")
    book.active["B4"] = None
    book.active["B3"].comment = Comment("Старое значение", "Автор")
    with pytest.raises(ValueError):
        layout.compile_form(content(book), "xlsx", "filled")


def test_multiline_and_repeating_rows():
    word = Document()
    word.add_paragraph("БИЗНЕС-МОДЕЛЬ")
    word.add_paragraph("[Описание модели")
    word.add_paragraph("продаж]")
    table = word.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Продукт"
    data, meta = layout.compile_form(content(word), "docx", "blank")
    assert meta["fields"][0]["key"] == "business"
    meta["fields"][1]["action"] = "repeat"
    doc = Document(
        BytesIO(layout.render(data, "docx", meta["fields"], {"0": "Подписка", "1": "А\nБ"}))
    )
    assert [a.text for a in doc.paragraphs] == ["БИЗНЕС-МОДЕЛЬ", "Подписка"]
    assert [r.cells[1].text for r in doc.tables[0].rows] == ["А", "Б"]


async def test_original_and_revocation(web, monkeypatch):
    repo = pitchdeck.get_repository()
    project_id = repo.create("Документ.pdf", ".pdf", b"dummy")
    monkeypatch.setattr(
        repo,
        "get",
        lambda uid: dict(
            id=uid,
            status="done",
            filename="Документ.pdf",
            result={"slides": [dict(number=1, text="Проект: Тест\nПродукт: Сканер")]},
        ),
    )
    d = (await web.post(URL, json={"name": "Тест", "project_id": project_id})).json()
    meta = await inspect(web, d, "docx")
    await approve(web, d, meta)
    ref = (await web.get(path(d))).json()["originals"][0]
    state = (await web.post(path(d) + "/runs", json=start(d, meta, files=[ref["id"]]))).json()
    assert state["fields"][1]["value"] == "Сканер"
    uri = path(d) + "/runs/" + state["id"]
    uid = (await web.post(uri + "/release", json={"version": 1})).json()["output"]
    monkeypatch.setattr(repo, "get", lambda uid: None)
    assert (await web.get(uri)).status_code == 404
    assert (await web.get(URL + "/" + d["id"] + "/files/" + uid)).status_code == 404
    reused = await web.post(
        path(d) + "/runs",
        json=start(
            d, meta, files=[uid], revision=(await web.get(URL + "/" + d["id"])).json()["revision"]
        ),
    )
    assert reused.status_code == 404


def test_same_sheet_and_formulas_but_different_labels():
    clean, meta = layout.compile_form(sample("xlsx", False), "xlsx", "blank")
    filled = load_workbook(BytesIO(sample("xlsx")))
    filled.active["A2"] = "Заключение о рисках"
    with pytest.raises(ValueError, match="подписи"):
        layout.compare_example(clean, content(filled), "xlsx", meta)
