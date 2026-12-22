from io import BytesIO
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from osint_agent.pitchdeck import eis_files as files
from osint_agent.pitchdeck import eis_fit as fit
from osint_agent.pitchdeck import eis_market as market
from osint_agent.pitchdeck import eis_specs as spec


def archive(items):
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for name, value in items.items():
            z.writestr(name, value)
    return buf.getvalue()


def test_read_archive_member():
    raw = archive({"content.xml": "<doc><p>Поставка манометров до конца года</p></doc>"})
    payload = archive({"../ТЗ.odt": raw, "ТЗ.zip": archive({"ТЗ.odt": raw}), "docs/ТЗ.odt": raw})
    assert files.read(payload, "архив.zip") == (
        [["ODT · абзац 1", "Поставка манометров до конца года"]],
        "docs/ТЗ.odt",
    )
    with pytest.raises(ValueError):
        files.read(archive({str(n): "" for n in range(201)}), "архив.zip")


def test_legacy_attachment():
    url = "https://zakupki.gov.ru/223/purchase/public/download/download.html?id=256781"
    assert spec.FILE.fullmatch(url)
    assert not spec.FILE.fullmatch(url + "&redirect=https://example.com")
    assert not spec.FILE.fullmatch(url.replace("gov.ru", "gov.ru.test"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Диаметр корпуса 100 мм", "supported"),
        ("Диаметр корпуса 100 см", "partial"),
        ("Диаметр корпуса 50 мм", "partial"),
        ("Конкурентный анализ. Диаметр корпуса 100 мм", "review"),
    ],
)
def test_guard(text, expected):
    fact = dict(place="стр. 1", quote="Диаметр корпуса 100 мм")
    source = dict(quote=text, ocr=False, comparison=fit.comparison(text))
    yes = dict(status="supported")
    row = dict(kind="product")
    assert fit.decide(row, fact, yes, yes, source)["status"] == expected
    assert fit.decide(row, fact, yes, yes, None)["status"] == "missing"
    assert fit.decide(row, fact, yes, {}, source)["status"] == "unchecked"
    assert fit.decide(row, fact, yes, yes, dict(source, ocr=True))["status"] == "review"
    assert fit.decide(row, dict(fact, place="стр. 1 · OCR"), yes, yes, source)["status"] == "review"
    assert fit.decide(row, fact, yes, dict(status="missing"), source)["status"] == "missing"
    assert (
        fit.decide(dict(kind="related"), fact, yes, yes, dict(source, comparison=False))["status"]
        == "adjacent"
    )


@pytest.mark.asyncio
async def test_two_pass(monkeypatch):
    docs = [dict(name="A.pdf", pages=[dict(number=5, text="Диаметр корпуса 100 мм")])]
    fact = dict(label="Параметр", place="стр. 2", quote="Диаметр корпуса 100 мм")
    other = dict(fact, quote="Диапазон рабочих температур")
    data = dict(
        entries=[
            dict(
                kind="product",
                quote="прибор",
                spec=dict(
                    facts=[fact, dict(fact), other, dict(fact, quote="версия", warning="проверить")]
                ),
            )
        ]
    )
    ask = AsyncMock(
        side_effect=[
            dict(
                items=[
                    dict(id=1, status="supported", source=1),
                    dict(id=2, status="supported", source=9, question="Какой диапазон температур?"),
                ]
            ),
            dict(
                items=[
                    dict(id=1, status="supported"),
                    dict(id=2, status="supported", question_ok=True),
                ]
            ),
        ]
    )
    monkeypatch.setattr(market, "ask", ask)
    await fit.analyze(data, None, docs, lambda s: None)
    assert ask.await_count == 2
    assert data["fit"] == dict(
        total=2, checked=2, complete=True, counts=dict(supported=1, missing=1)
    )
    assert fact["fit"]["source"]["place"] == "стр. 5"
    assert "source" not in other["fit"]
    assert other["fit"]["question"] == "Какой диапазон температур?"


def test_warning_without_model_selection():
    row = dict(quote="Обновление программы контроля качества версии 25 за год", spec=dict(facts=[]))
    stats = {}
    spec.detect_conflicts(
        stats, [row], [dict(lines=[["стр. 1", row["quote"].replace("25", "26")]])]
    )
    assert "26" in row["spec"]["facts"][0]["warning"]
    assert not fit.selection(dict(entries=[row]))
