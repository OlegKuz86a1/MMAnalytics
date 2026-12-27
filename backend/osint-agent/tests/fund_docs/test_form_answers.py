"""Private answers. No model server, files or access tokens required."""

from io import BytesIO

import pytest
from docx import Document

from osint_agent.fund_docs import form_answers as ai
from osint_agent.privacy.classification import Classifier

from .test_quarter import URL, content, upload
from .test_sample_forms import approve, inspect, path, start
from .test_sample_forms import web as _web_fixture

web = _web_fixture
LINE = "Установка измеряет давление в трубах и передаёт показания оператору."


class Model:
    def __init__(self):
        self.calls = []
        self.failure = False

    async def health(self):
        return {"model_installed": not self.failure}

    async def aclose(self):
        pass

    async def chat_json(self, prompt, **kwargs):
        self.calls.append(prompt)
        assert "test@site.ru" not in prompt and "Петров Иван" not in prompt
        if "accepted" in kwargs["schema"]["properties"]:
            return {"accepted": [1]}
        return {
            "items": [
                {"field": "1", "source": 1, "text": LINE},
                {"field": "1", "source": 1, "text": "Установка измеряет давление в 450 трубах."},
                {"field": "1", "source": 999, "text": LINE},
                {"field": "0", "source": 1, "text": "Чужой проект"},
                {"field": "1", "source": 1, "text": "Установка передаёт показания оператору."},
            ]
        }


@pytest.mark.parametrize("ext", ["docx", "xlsx"])
async def test_checked_answers(web, monkeypatch, ext):
    local = Model()
    monkeypatch.setattr(ai, "client", lambda: local)
    d = (await web.post(URL, json={"name": "Полюс"})).json()
    doc = Document()
    doc.add_paragraph(LINE + " Петров Иван Иванович test@site.ru")
    d = await upload(web, d, [("Тест.docx", content(doc))])
    meta = await inspect(web, d, ext)
    await approve(web, d, meta)
    uri = path(d) + "/runs"
    data = start(d, meta, qwen=True)
    created = (await web.post(uri, json=data)).json()
    assert created["ai"]["status"] == "reading"
    result = uri + "/" + created["id"]
    state = (await web.get(result)).json()
    assert state["ai"]["status"] == "done"
    assert len(local.calls) == 2
    assert (await web.post(uri, json=data)).json()["id"] == created["id"]
    assert len(local.calls) == 2
    answer = state["fields"][1]
    assert answer["value"] == LINE and len(answer["options"]) == 1
    assert state["issues"] == ["1"]
    assert (
        await web.post(result + "/release", json={"version": state["version"]})
    ).status_code == 409
    patch = {
        "version": state["version"],
        "changes": {"1": {"choice": answer["choice"], "reason": "Сверено"}},
    }
    reviewed = (await web.put(result, json=patch)).json()
    assert not reviewed["issues"]
    assert (
        await web.post(result + "/read", json={"version": reviewed["version"]})
    ).status_code == 409
    final = (await web.post(result + "/release", json={"version": reviewed["version"]})).json()
    file = (await web.get(URL + "/" + d["id"] + "/files/" + final["output"])).content
    if ext == "docx":
        text = Document(BytesIO(file)).tables[0].cell(1, 1).text
    else:
        from openpyxl import load_workbook

        text = load_workbook(BytesIO(file)).active["B2"].value
    assert LINE in text and "Тест.docx" in text and "Абзац 1" in text


async def test_manual_survives_failure_and_restart(web, monkeypatch):
    local = Model()
    local.failure = True
    monkeypatch.setattr(ai, "client", lambda: local)
    d = (await web.post(URL, json={"name": "Полюс"})).json()
    doc = Document()
    doc.add_paragraph(LINE)
    d = await upload(web, d, [("Ввод.docx", content(doc))])
    meta = await inspect(web, d, "docx")
    await approve(web, d, meta)
    uri = path(d) + "/runs"
    created = (await web.post(uri, json=start(d, meta, qwen=True))).json()
    run = uri + "/" + created["id"]
    state = (await web.get(run)).json()
    assert state["ai"]["status"] == "failed" and state["can_read"]
    assert (await web.post(run + "/read", json={"version": 1})).status_code == 409
    local.failure = False
    await web.post(run + "/read", json={"version": state["version"]})
    state = (await web.get(run)).json()
    assert state["fields"][1]["value"] == LINE
    patch = {
        "version": state["version"],
        "changes": {"1": {"choice": "manual", "value": "Вручную", "reason": "Проверка"}},
    }
    reviewed = (await web.put(run, json=patch)).json()
    assert not reviewed["can_read"]
    assert reviewed["fields"][1]["value"] == "Вручную"


def test_guards():
    assert not ai.supported(
        "Объём поставки 20 млн руб.", "Объём поставки 20 тыс. руб. и 15 млн руб."
    )
    assert not ai.supported("Продукт компании Atlas измеряет давление.", LINE)
    assert not ai.supported("Установка измеряет давление [1].", LINE)
    assert not ai.supported("Установка измеряет давление https://test.ru", LINE)
    redacted = ai.redact("Иванов Пётр Сергеевич test@site.ru +7 (999) 555-55-55", Classifier())
    assert "Иванов" not in redacted and "555" not in redacted and "@" not in redacted


def test_do_not_invent_acronym_expansion():
    q = "Компания сравнивает два метода сборки с технологией АБВ."
    bad = (
        "Компания сравнивает два метода сборки с технологией АБВ (абсолютная бортовая верификация)."
    )
    assert ai.grounded_text(bad, q) == q
    assert not ai.supported(bad, q)
    assert ai.grounded_text(bad, bad) == bad


def test_scan_layout_and_warning(monkeypatch):
    from types import SimpleNamespace

    from osint_agent.fund_docs import form_fields as ff

    docs = [
        dict(name="Скан.pdf", size=5, pages=[dict(number=3, ocr=True, text="Недостаточно текста")])
    ]
    monkeypatch.setattr(
        ff.documents, "prepare", lambda *a, **kwargs: (docs, [SimpleNamespace(image_png=b"fake")])
    )
    monkeypatch.setattr(ff.ocr, "recognize", lambda data, layout: LINE if layout == 3 else "")
    result = ff.collect(dict(name="Скан.pdf", data=b"test", id="id"), "Полюс")
    assert result["fragments"][0]["quote"] == LINE
    assert "стр. 3" in result["fragments"][0]["place"]
    assert any("скана" in w for w in result["warnings"])


def test_no_wrong_source_or_overwrite():
    fields = [dict(kind="text", action="fill", key="science", source="pdf", options=[], choice="")]
    state = dict(
        project="Полюс",
        fields=fields,
        files=[dict(id="a", name="A.xlsx"), dict(id="b", name="B.pdf")],
        cache={k: dict(fragments=[dict(quote=LINE, page=1, place="стр. 1")]) for k in ("a", "b")},
    )
    batch, total = ai.batch_for(state, ai.pending(state))
    assert total == 1 and batch[0]["file_id"] == "b"
    for choice in ["manual", "missing", "any"]:
        fields[0]["choice"] = choice
        assert not ai.pending(state)


def test_citation_stays_with_answer():
    from osint_agent.fund_docs import form_layout as layout

    d = Document()
    d.add_paragraph("ПРОДУКТ")
    d.add_table(rows=1, cols=1)
    blank, meta = layout.compile_form(content(d), "docx")
    f = meta["fields"][0]
    f.update(action="fill", choice="a", options=[dict(id="a", model="qwen4")])
    data = layout.render(blank, "docx", [f], {"0": LINE + " [Файл, стр. 2]"})
    table = Document(BytesIO(data)).tables[0]
    assert "cantSplit" in table.rows[0]._tr.xml
    assert table.cell(0, 0).text.endswith("стр. 2]")
