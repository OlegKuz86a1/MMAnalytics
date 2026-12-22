from datetime import date
from io import BytesIO
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from osint_agent.pitchdeck import eis_client as e
from osint_agent.pitchdeck import eis_history as hist
from osint_agent.pitchdeck import eis_index as idx
from osint_agent.pitchdeck import eis_market as market
from osint_agent.pitchdeck import eis_specs as spec

TODAY = date(2026, 12, 18)
LINK = "https://zakupki.gov.ru/223/filestore/public/1.0/download/fz223/file.html?uid=" + "0" * 32


def test_sweep(tmp_path):
    days = list(hist.calendar(TODAY))
    assert len(days) == len(set(days)) == (TODAY - hist.START).days + 1
    assert len(hist.REGIONS) == 89 and date(2024, 2, 29) in days
    db = idx.connect(tmp_path / "data.db")
    assert len(list(hist.remaining(db, TODAY))) == len(days) * 178
    idx.ingest(db, "01", "44", TODAY, [])
    assert next(hist.remaining(db, TODAY)) == ("01", "223", TODAY)
    db.close()


def test_y2024(tmp_path):
    path = tmp_path / "db"
    db = idx.connect(path)
    row = dict(
        reg="1",
        date="2024-01-01",
        region="01",
        version=1,
        subject="Термометр",
        excluded=False,
        positions=[],
        codes={},
    )
    idx.ingest(
        db, "01", "44", date(2024, 1, 1), [([row, dict(row, reg="2", date="2023-12-31")], 0)]
    )
    idx.ingest(db, "02", "223", TODAY, [])
    stats, rows = market.lookup(path, ["Термометр"], TODAY)
    assert stats["represented"] == 1 and stats["regions"] == ["01", "02"]
    assert stats["annual"][0]["contracts"] == len(rows) == 1
    assert stats["annual"][1]["contracts"] == 0
    db.close()


def test_notice_match():
    xml = f"""<purchaseNoticeZK><body><item><guid>23</guid><purchaseNoticeZKData>
    <registrationNumber>32616568977</registrationNumber><version>3</version><status>P</status>
    <attachments><attachment><fileName>Техническое_задание.docx</fileName><url>{LINK}</url></attachment></attachments>
    <lots><lot/></lots></purchaseNoticeZKData></item></body></purchaseNoticeZK>"""

    def parse(data, reg="32616568977"):
        return spec.notice_ref(e.parse(data.encode()), "223", reg)

    assert parse(xml) == (3, [("Техническое_задание.docx", LINK)])
    assert parse(xml, "32616568978") is None
    assert parse(xml.replace("<lot/>", "<lot/><lot/>")) == (3, [])
    assert parse(xml.replace("zakupki.gov.ru", "evil.invalid")) == (3, [])
    assert parse(xml.replace("purchaseNotice", "purchaseProtocol")) is None
    assert parse(xml.replace("Техническое_задание", "Протокол")) == (3, [])


def test_notice_44():
    url = LINK.replace("223/filestore", "44fz/filestore").replace("fz223", "priz")
    doc = e.parse(
        f"""<export><epNotificationEF><versionNumber>1</versionNumber>
    <commonInfo><purchaseNumber>0123400000000000001</purchaseNumber></commonInfo>
    <attachment><fileName>ТЗ.pdf</fileName><url>{url}</url></attachment>
    </epNotificationEF></export>""".encode()
    )
    assert spec.notice_ref(doc, "44", "0123400000000000001")[1][0][0] == "ТЗ.pdf"
    assert not spec.notice_ref(doc, "44", "0123400000000000002")


def test_docx_and_evidence():
    stream = BytesIO()
    sentence = "Диапазон рабочих температур от 20 до 45 градусов"
    with ZipFile(stream, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f'<document xmlns="urn:demo"><body><p><t>{sentence}</t></p></body></document>',
        )
    lines = spec.passages(stream.getvalue(), "../../test.docx")
    assert lines[0][1] == sentence
    item = spec.extract(
        dict(lines=lines),
        lines,
        dict(
            items=[
                dict(line=0, type="object"),
                dict(line=1, type="requirement", quote="fake"),
                dict(line=1, type="delivery"),
                dict(line=999, type="object"),
            ]
        ),
    )
    assert len(item["facts"]) == 1 and item["facts"][0]["quote"] == sentence and "lines" not in item


@pytest.mark.asyncio
async def test_failed_specs_do_not_erase_contracts(monkeypatch):
    monkeypatch.setenv("MMA_DECK_EIS_TOKEN", "test")
    monkeypatch.setattr(spec, "collect", AsyncMock(return_value=[None]))
    result = dict(entries=[dict(kind="related", quote="Термометр")])
    await spec.analyze(result, AsyncMock(), "", lambda msg: None)
    assert result["specs"]["read"] == 0 and result["entries"][0]["spec_unavailable"]


def test_snapshot_comparison_same_project():
    def report(revision, reg):
        result = dict(
            total=23,
            contracts=1,
            related=0,
            buyers=1,
            checked=5,
            entries=[dict(kind="product", reg=reg)],
        )
        return dict(version=1, revision=revision, intelligence=dict(market_contracts=result))

    first = report("a", "12")
    second = report("b", "34")
    data = second["intelligence"]["market_contracts"]
    market.compare(second, first)
    assert "before" not in data
    second["revision"] = "a"
    market.compare(second, first)
    assert data["before"]["added"] == data["before"]["left"] == 1


@pytest.mark.asyncio
async def test_mixed_order_mismatch():
    item = dict(
        multiple=True,
        quote="Лицензия на программу специального назначения 26",
        spec=dict(
            facts=[
                dict(quote="Лицензия на программу специального назначения 25"),
                dict(quote="Поставка изделия в другом лоте"),
            ]
        ),
    )
    model = AsyncMock()
    model.chat_json.return_value = dict(
        items=[dict(id=1, confirmed=True), dict(id=2, confirmed=False)]
    )
    m = dict(entries=[item], specs={})
    await spec.validate(m, model)
    facts = item["spec"]["facts"]
    assert len(facts) == 1 and "26" in facts[0]["warning"] and "25" in facts[0]["warning"]
    assert m["specs"]["analyzed"] == 1
    assert not spec.numeric_difference(item["quote"], item["quote"])


def test_archive_progress(tmp_path, monkeypatch):
    file = tmp_path / "archive.sqlite"
    monkeypatch.setenv("MMA_DECK_EIS_DB", str(file))
    assert idx.coverage() is None
    db = idx.connect(file)
    idx.ingest(db, "01", "44", TODAY, [])
    assert idx.coverage() == 1
    db.close()


@pytest.mark.asyncio
async def test_platform_supply_needs_evidence_in_the_actual_item():
    model = AsyncMock()
    model.chat_json.return_value = dict(
        items=[
            dict(id=1, confirmed=False, evidence=""),
            dict(id=2, confirmed=True, evidence="доступ к платформе"),
            dict(id=3, confirmed=True, evidence="доступ к платформе"),
        ]
    )
    rows = [
        dict(kind="product", quote=quote)
        for quote in ("Подача машины", "Предоставить доступ к платформе", "Водитель с машиной")
    ]
    await market.validate_kind({}, model, "сервис распределения заявок", rows)
    assert [r["kind"] for r in rows] == ["related", "product", "related"]
