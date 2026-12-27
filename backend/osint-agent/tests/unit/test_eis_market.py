from datetime import date
from io import BytesIO
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest

from osint_agent.pitchdeck import eis_client as e
from osint_agent.pitchdeck import eis_index as idx
from osint_agent.pitchdeck import eis_market as market

TODAY = date(2026, 12, 18)
INN = "7017252288"
REG = "2700000093418000127"
N223 = "58603087486180000260000"


def sample(version=1, phrase="Поставка датчиков температуры"):
    return f"""<export xmlns="urn:demo"><contract>
      <regNum>{REG}</regNum><versionNumber>{version}</versionNumber>
      <signDate>2026-11-30</signDate><contractSubject>{phrase}</contractSubject>
      <customer><inn>7000000934</inn><shortName>Завод</shortName><regNum>123</regNum></customer>
      <suppliersInfo><supplierInfo><legalEntityRF><EGRULInfo>
      <INN>{INN}</INN><shortName>Поставщик</shortName><address>Private</address>
      </EGRULInfo></legalEntityRF></supplierInfo></suppliersInfo>
      <priceInfo><price>100.12</price><currency><code>RUB</code></currency></priceInfo>
      <products><product><name>Автоэвакуатор</name></product><product>
      <OKPD2><code>20.2</code><name>Системы измерения</name></OKPD2>
      <name>Прибор</name></product></products><currentContractStage>E</currentContractStage>
      </contract></export>""".encode()


def test_envelope_and_zip():
    payload = idx.request("77", "44", TODAY, "fake")
    root = e.parse(payload)
    assert e.values(root, "exactdate") == ["2026-12-18+03:00"]
    assert e.values(root, "orgregion") == ["77"]
    assert e.values(root, "documenttype44") == ["contract"]
    assert not e.values(root, "reestrnumber")
    zipfile = BytesIO()
    with ZipFile(zipfile, "w") as z:
        z.writestr("a.xml", sample())
        z.writestr("b.xml", "<invalid/>")
    rows, bad = idx.unpack(zipfile.getvalue(), "44", "77")
    assert len(rows) == 1 and bad == 1
    row = rows[0]
    assert row["inn"] == INN and row["buyer_name"] == "Завод"
    assert row["amount"] == "100.12 RUB" and "Private" not in str(row)
    assert row["multiple"] and row["reg"] in row["url"]


def test_hidden_supplier_223():
    doc = e.parse(
        f"""<contractCutted><body><item><contractData>
    <urlEIS>https://lk.zakupki.gov.ru/223/card?id=42</urlEIS>
    <customer><mainInfo><inn>7000000934</inn></mainInfo></customer>
    <placer><inn>{INN}</inn></placer><contractRegNumber>{N223}</contractRegNumber>
    <subjectContract>Датчики</subjectContract><contractDate>2026-10-09</contractDate>
    <version>2</version><status>P</status></contractData></item></body></contractCutted>""".encode()
    )
    row = idx.contract(doc, "223", "50")
    assert row["inn"] == row["supplier"] == "" and row["url"].endswith("?id=42")
    assert not row["excluded"]


def test_query_coverage_revisions_and_retraction(tmp_path):
    path = tmp_path / "test.sqlite"
    db = idx.connect(path)

    def write(*docs):
        idx.ingest(
            db, "77", "44", TODAY, [([idx.contract(e.parse(d), "44", "77") for d in docs], 0)]
        )

    write(sample(2), sample(1, "Поставка манометров"), sample(2))
    scope, found = market.lookup(path, ["датчик температуры"], TODAY)
    assert scope["total"] == 1 and found[0]["version"] == 2
    assert market.lookup(path, ["эвакуатор"], TODAY)[1][0]["lines"] == ["Автоэвакуатор"]
    assert market.lookup(path, ["системы измерения"], TODAY)[1][0]["explicit"] is False
    assert not market.lookup(path, ["манометры"], TODAY)[1]
    write(sample(2, "Другая редакция"))
    assert not market.lookup(path, ["датчик температуры"], TODAY)[1]
    write(sample(3))
    assert market.lookup(path, ["датчик температуры"], TODAY)[1]
    db.close()


@pytest.mark.asyncio
async def test_bad_evidence_and_unconfirmed_never_count():
    model = AsyncMock()
    row = dict(subject="Запрос", lines=["датчик"], explicit=True, date="2026-01-01")
    model.chat_json.side_effect = [
        dict(
            items=[
                dict(id=1, evidence=2, kind="product"),
                dict(id=2, evidence=1, kind="related"),
                dict(id=3, evidence=1, kind="product"),
            ]
        ),
        dict(items=[dict(id=1, confirmed=False)]),
        dict(items=[dict(id=1, confirmed=True)]),
    ]
    n, items = await market.review(model, "abc", [row] * 3)
    assert n == 2 and [x["kind"] for x in items] == ["related"]


def test_supplier_is_not_automatically_a_rival():
    x = dict(inn=INN, reg=REG, buyer="1", supplier="Завод", kind="product", url="url")
    rows = [x, dict(x, reg="2", inn=""), dict(x, reg="3", kind="related", inn="3")]
    result = market.summary({}, 3, rows, INN, dict(items=[x]))
    assert result["contracts"] == 2 and result["related"] == result["new"] == 1
    assert result["repeat"] == 1 and len(result["suppliers"]) == 1
    assert result["suppliers"][0]["kind"] == "related"


def test_brand_cross_link_is_not_a_supplier_binding():
    intel = dict(
        topic="BIM", rivals=[dict(name="Example-BIM", domain="example.test", category="likely")]
    )
    hit = dict(
        kind="product",
        reg=REG,
        supplier="Dealer",
        own=False,
        url="https://zakupki.gov.ru/",
        date="2025-01-03",
        subject="Обновление EXAMPLE BIM",
        quote="ПО",
    )
    values = dict(
        entries=[
            hit,
            dict(hit, reg="2", kind="related"),
            dict(hit, reg="3", subject="TestExample-BIM"),
            dict(hit, reg="4", own=True),
        ]
    )
    result = market.mentions(values, intel)
    assert len(result) == 1 and result[0]["supplier"] == "Dealer"
    assert intel["rivals"][0]["category"] == "likely"


def test_recurring_lookup_combines_only_distinct_signed_contracts(tmp_path):
    path = tmp_path / "test.sqlite"
    db = idx.connect(path)
    try:
        row = idx.contract(e.parse(sample()), "44", "77")
        idx.ingest(db, "77", "44", TODAY, [([row], 0)])
    finally:
        db.close()
    terms = ["датчик температуры", "Автоэвакуатор"]
    scope, found = market.lookup(path, terms, TODAY, recurring=[market.stems(t) for t in terms])
    assert len(found) == scope["total"] == scope["hits"] == 1
    assert found[0]["reg"] == REG and found[0]["explicit"]
    assert found[0]["lines"][0] == "Поставка датчиков температуры"
