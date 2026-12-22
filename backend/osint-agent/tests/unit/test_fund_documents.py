from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from docx import Document
from fastapi import FastAPI
from pptx import Presentation

from osint_agent.api import materials

ROOT = "/api/v1/pitchdeck/projects/fund/"


@pytest.fixture
async def api():
    app = FastAPI()
    app.include_router(materials.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        yield client


def doc_text(res):
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    doc = Document(BytesIO(res.content))
    return "\n".join(p.text for p in doc.paragraphs)


async def test_all_drafts_standalone(api, monkeypatch):
    async def no_session(*args):
        raise AssertionError("manual drafts cannot read project records")

    monkeypatch.setattr(materials.documents, "session", no_session)
    forms = (await api.get(ROOT + "forms")).json()
    assert len(forms) == 8
    for kind, info in forms.items():
        fields = {k: "Запись секретаря" for k in info["fields"]}
        data = dict(
            kind=kind,
            subject="Учебный проект",
            period="2026-02-01",
            fields=fields,
            extra=[dict(title="Согласование", value="Передать юристу")],
        )
        if kind == "lp":
            data.update(
                period="2026-Q3",
                metrics=[
                    dict(name="Орбита", indicator="Штат", unit="чел.", actual=5, source="Записка")
                ],
            )
        if kind == "ballot":
            fields["agenda"] = "Первый вопрос\nВторой вопрос"
        res = await api.post(ROOT + "export", json=data)
        assert res.status_code == 200
        if kind == "presentation":
            deck = Presentation(BytesIO(res.content))
            assert "Передать юристу" in " ".join(
                shape.text for slide in deck.slides for shape in slide.shapes
            )
            continue
        text = doc_text(res)
        assert info["title"] in text and "Передать юристу" in text
        assert "Инвестиционное заключение" not in text
        if kind == "ballot":
            assert text.count("☐ За") == 2 and "Принятые решения" not in text


async def test_lp_plan_actual_source_and_gaps(api):
    metric = dict(name="Учебная", indicator="Выручка", unit="тыс. руб.", source="Книга, А5")
    data = dict(
        kind="lp",
        period="2026-Q4",
        subject="Фонд",
        metrics=[
            metric | dict(plan="10", actual="12"),
            metric | dict(name="Нулевой план", plan="0", actual="12"),
            metric | dict(name="Нет отчёта"),
            metric | dict(name="Нет плана", actual="0"),
        ],
    )
    res = await api.post(ROOT + "export", json=data)
    text = doc_text(res)
    assert "3 из 4" in text and "Книга, А5" in text and "Нет плана" in text
    tables = Document(BytesIO(res.content)).tables
    assert [t.cell(1, 3).text for t in tables] == [
        "20,00 %",
        "Нет расчёта",
        "Нет расчёта",
        "Нет расчёта",
    ]
    assert tables[0].cell(1, 2).text == "2,00"
    assert tables[2].cell(1, 1).text == "Нет данных"
    assert tables[3].cell(1, 1).text == "0"
    for rows in ([metric, metric], [metric | dict(actual="123", source="")], []):
        assert (await api.post(ROOT + "export", json=data | dict(metrics=rows))).status_code == 422


async def test_fund_attachment_rejects_wrong_snapshot_and_reuses_sources(api, monkeypatch):
    ref = dict(id=str(uuid4()), version=3, sections=[0])
    body = dict(subject="Образец", kind="ic2", reference=ref)
    fields = [dict(question="Срок", answers=[dict(file="Итог.xlsx", place="C4", text="Май")])]
    report = dict(
        name="Образец",
        version=3,
        date="2026-01-02",
        investment={"title": "Секрет"},
        sections=[dict(title="План", fields=fields), dict(title="Лишнее", fields=[])],
    )

    async def session(key):
        assert key == ref["id"]
        return dict(report=report, stale=False, error="", state="")

    monkeypatch.setattr(materials.documents, "session", session)
    text = doc_text(await api.post(ROOT + "export", json=body))
    assert all(x in text for x in ("План", "Итог.xlsx", "C4", "Май", "Версия 3"))
    assert "Секрет" not in text and "Лишнее" not in text
    for change in (dict(sections=[1, 1]), dict(sections=[2]), dict(sections=[])):
        res = await api.post(ROOT + "export", json=body | dict(reference=ref | change))
        assert res.status_code == 422
    body["kind"] = "minutes"
    assert (await api.post(ROOT + "export", json=body)).status_code == 422
    body["kind"] = "summary"
    report["version"] = 4
    assert (await api.post(ROOT + "export", json=body)).status_code == 409


async def test_manual_document_saved_to_selected_deal_without_an_analysis(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from osint_agent.api import deals

    monkeypatch.setattr(deals.pitchdeck, "get_repository", lambda: SimpleNamespace(root=tmp_path))
    app = FastAPI()
    app.include_router(deals.router)
    app.include_router(materials.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        doc = await client.post(
            ROOT + "export",
            json={
                "kind": "minutes",
                "subject": "Учебный проект",
                "period": "2026-03-16",
                "fields": {"agenda": "Рассмотрение вопроса"},
            },
        )
        assert doc.status_code == 200
        deal_url = "/api/v1/pitchdeck/projects/deals"
        deal = (await client.post(deal_url, json={"name": "Учебная сделка"})).json()
        files_url = f"{deal_url}/{deal['id']}/files"
        res = await client.post(
            files_url + "/ic2",
            params={"revision": deal["revision"]},
            files={"file": ("Протокол.docx", doc.content)},
        )
        assert res.status_code == 201
        (entry,) = res.json()["files"]
        assert entry["stage"] == "ic2"
        assert (await client.get(files_url + "/" + entry["id"])).content == doc.content
