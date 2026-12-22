from datetime import date
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from docx import Document
from fastapi import FastAPI
from pptx import Presentation

from osint_agent.api import materials
from osint_agent.pitchdeck.materials import export


@pytest.fixture
def report():
    return dict(
        name="Проект.pdf",
        date="2026-12-17T00:00:00+00:00",
        version=3,
        sections=[
            dict(
                title="Рынок",
                fields=[
                    dict(
                        question="Объём рынка",
                        answers=[
                            dict(text="Оценка в проекте", file="План.xlsx", place="B35"),
                            dict(
                                text="Оценка по открытым данным",
                                url="https://example.org/study",
                                place="Отчёт",
                                public=True,
                            ),
                        ],
                        note="Только прогноз",
                        review=[dict(file="Отчёт.pdf", place="стр. 5")],
                    ),
                    dict(question="Спрос", answers=[]),
                ],
            ),
            dict(title="Не выбрано", fields=[]),
        ],
    )


@pytest.mark.parametrize("kind", ["presentation", "bulletin"])
def test_exports_preserve_citations_and_limits(report, kind):
    data = export(report, kind, {0})
    with ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        rels = b"".join(archive.read(path) for path in archive.namelist() if path.endswith(".rels"))
        assert b"https://example.org/study" in rels
    if kind == "presentation":
        slides = Presentation(BytesIO(data)).slides
        text = " ".join(shape.text for slide in slides for shape in slide.shapes)
    else:
        text = " ".join(p.text for p in Document(BytesIO(data)).paragraphs)
    for value in (
        "Оценка в проекте",
        "Только прогноз",
        "Нужно проверить",
        "План.xlsx · B35",
        "Недостаточно информации",
        "Отчёт.pdf · стр. 5",
    ):
        assert value in text
    assert "Не выбрано" not in text


def test_long_evidence_repeats_its_source_on_every_slide(report):
    field = report["sections"][0]["fields"][0]
    field.update(
        note="",
        review=[],
        answers=[dict(text="Информация о рынке " * 250 + "Конец", file="Анкета", place="стр. 2")],
    )
    report["sections"][0]["fields"] = [field]
    deck = Presentation(BytesIO(export(report, "presentation", {0})))
    assert len(deck.slides) > 1
    for slide in deck.slides:
        assert "Анкета · стр. 2" in " ".join(shape.text for shape in slide.shapes)
        assert all(shape.top + shape.height <= deck.slide_height for shape in slide.shapes)
    assert "Конец" in " ".join(shape.text for shape in deck.slides[-1].shapes)


def test_minutes_leave_decisions_blank_instead_of_reusing_report(report):
    values = dict(
        date=date(2026, 12, 16), participants="Участник", decisions="", tasks="Уточнить прогноз"
    )
    doc = Document(BytesIO(export(report, "minutes", set(), values)))
    text = " ".join(p.text for p in doc.paragraphs)
    assert "16.12.2026" in text and "Участник" in text and "Уточнить прогноз" in text
    assert "Решения ___" in text
    assert "Оценка в проекте" not in text


@pytest.mark.asyncio
async def test_http_export_validates_snapshot_and_fields(monkeypatch, report):
    result = dict(report=report, state="", stale=False, error="")

    async def session(key):
        return result

    monkeypatch.setattr(materials.documents, "session", session)
    app = FastAPI()
    app.include_router(materials.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        url = "/api/v1/pitchdeck/projects/id/materials"
        body = dict(version=3, kind="presentation", sections=[0])
        ok = await client.post(url, json=body)
        assert ok.status_code == 200
        assert ok.headers["cache-control"] == "no-store"
        assert ".pptx" in ok.headers["content-disposition"]
        assert Presentation(BytesIO(ok.content)).slides
        for changes in (
            dict(sections=[]),
            dict(sections=[1, 1]),
            dict(sections=[2]),
            dict(kind="minutes", minutes={}),
            dict(minutes={}),
            dict(text="подмена"),
        ):
            assert (await client.post(url, json=body | changes)).status_code == 422
        assert (await client.post(url, json=body | dict(version=1))).status_code == 409
        result["stale"] = True
        assert (await client.post(url, json=body)).status_code == 409
