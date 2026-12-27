"""Private visual reading, matching and evidence access. Only synthetic fixtures."""

from io import BytesIO

import pytest
from docx import Document
from openpyxl import load_workbook
from PIL import Image

from osint_agent.fund_docs import form_vision as v

from .test_quarter import URL, content, upload
from .test_sample_forms import approve, inspect, path, start
from .test_sample_forms import web as _web

web = _web
LABEL = "Испытания образца на площадке покупателя"
CELL = {"kind": "table", "label": LABEL, "value": "да, см. п. 9", "aligned": True}


def test_dates_and_sensitive_pages():
    assert not v.private_page("2023 2024 2025 2026")
    assert v.private_page("Контакты\ncontact@example.com")
    assert not v.year_axis("2023 2024 2026 2025")
    assert not v.year_axis("1234 5678 1234 5678")


def test_no_guesses_or_mixed_periods():
    text = "Прогноз выручки в млн руб. 2023 2024 2025 15 28 39"
    row = dict(kind="chart", topic="finance", label="Выручка, млн руб. 2024", value="28")
    assert v.checked([row], text)[0]["label"].startswith("Прогноз")
    for item in [
        dict(row, value="89"),
        dict(row, label="Выручка"),
        dict(row, label="Факт за 2024"),
        dict(row, kind="image"),
    ]:
        assert not v.checked([item], text)
    assert not v.checked([dict(row, value="28 млрд руб.")], text)


async def test_reject_other_model(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"model": "external"}

    class Client:
        async def post(self, url, **kw):
            assert url.startswith("http://127.0.0.1:")
            assert kw["json"]["model"] == v.vl.MODEL
            return Response()

    with pytest.raises(ValueError):
        await v.vl.request(Client(), "x", "question", {}, 60)

    async def reject(*args):
        return {"a": False, "b": "true"}

    monkeypatch.setattr(v.vl, "request", reject)
    assert not await v.confirmed_cells(Client(), "x", {"a": CELL, "b": CELL})


def test_conflicts_and_decisions():
    def field(**kw):
        return (
            dict(
                action="fill",
                kind="text",
                choice="",
                reason="",
                source="any",
                options=[],
                label=LABEL,
            )
            | kw
        )

    rows = [
        dict(CELL, id=str(i), value=value, file_id="a") for i, value in enumerate(["да", "нет"])
    ]
    fields = [
        field(),
        field(choice="manual"),
        field(source="xlsx"),
        field(kind="number"),
        field(label=LABEL + " и на стенде"),
    ]
    v.match(dict(fields=fields, vision=dict(rows=rows), files=[dict(id="a", name="data.pdf")]))
    assert len(fields[0]["options"]) == 2 and not fields[0]["choice"]
    assert not any(f["options"] for f in fields[1:])


@pytest.mark.parametrize("ext", ["docx", "xlsx"])
async def test_office_flow(web, monkeypatch, ext):
    photo = BytesIO()
    Image.new("RGB", (450, 290), "white").save(photo, format="PNG")
    d = Document()
    d.add_picture(photo)
    raw = content(d)
    assert v.targets(raw, "a.docx") == [1]
    calls = []

    async def read(client, data, name, n):
        calls.append(n)
        assert data == raw
        return dict(route="table", rows=[CELL])

    monkeypatch.setattr(v, "read", read)

    async def create(name):
        deal = (await web.post(URL, json={"name": name})).json()
        return await upload(web, deal, [("Материал.docx", raw)])

    deal = await create("Север")
    meta = await inspect(web, deal, ext)
    meta["fields"][1]["label"] = LABEL
    await approve(web, deal, meta)
    uri = path(deal) + "/runs"

    async def run():
        resp = await web.post(uri, json=start(deal, meta, vision=True))
        u = uri + "/" + resp.json()["id"]
        return u, (await web.get(u)).json()

    u, s = await run()
    assert s["ai"]["status"] == "done"
    assert s["vision"]["done"] == 1 and not s["vision"]["failed"]
    f = s["fields"][1]
    assert f["value"] == CELL["value"] and f["id"] in s["issues"]
    assert not s.get("cache")
    proof = "/evidence/" + f["choice"]
    image = await web.get(u + proof)
    assert image.content.startswith(b"\x89PNG") and "no-store" in image.headers["cache-control"]
    assert (await web.get(u + "/evidence/wrong")).status_code == 404
    other = await create("Юг")
    assert (await web.get(path(other) + "/runs/" + s["id"] + proof)).status_code == 404
    draft = await web.get(u + "/draft", params={"version": s["version"]})
    assert draft.status_code == 200
    if ext == "xlsx":
        ws = load_workbook(BytesIO(draft.content)).active
        assert ws["B4"].value == "=B3*2"
        result = ws["B2"].value
    else:
        result = Document(BytesIO(draft.content)).tables[0].cell(1, 1).text
    assert CELL["value"] in result and "Материал.docx" in result
    assert (await run())[1]["vision"]["cached"] == 1 and calls == [1]


def test_numeric_units():
    field = dict(
        action="fill", kind="rub", choice="", reason="", source="pdf", options=[], label=LABEL
    )
    rows = [
        dict(CELL, id=str(i), value=value, file_id="a")
        for i, value in enumerate(["да", "7 млн руб."])
    ]
    v.match(dict(fields=[field], vision=dict(rows=rows), files=[dict(id="a", name="data.pdf")]))
    assert field["choice"] == "1"
    assert field["options"][0]["value"] == "7000000.00"


async def test_unavailable_still_offers_text(web, monkeypatch):
    from .test_sample_forms import project

    deal = await project(web)
    meta = await inspect(web, deal, "docx")
    await approve(web, deal, meta)

    async def down(*args):
        raise ConnectionError("Do not disclose details")

    monkeypatch.setattr(v, "read", down)
    monkeypatch.setattr(v, "targets", lambda *a: [1])
    uri = path(deal) + "/runs"
    rid = (await web.post(uri, json=start(deal, meta, vision=True))).json()["id"]
    result = await web.get(uri + "/" + rid)
    s = result.json()
    assert s["vision"]["failed"] == 1 and s["fields"][1]["value"] == "Стенд"
    assert "Do not disclose" not in result.text
