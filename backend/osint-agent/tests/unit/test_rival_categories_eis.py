import io
from unittest.mock import AsyncMock
from zipfile import ZipFile

import httpx
import pytest

from osint_agent.pitchdeck import eis
from osint_agent.pitchdeck import eis_client as e
from osint_agent.pitchdeck import rival_categories as cat

INN = "7017252288"
BUYER = "7000000934"
REG = "2700000093418000127"
REG223 = "58603087486180000260000"


def row():
    keys = ["product", "buyers", "business", "deployment", "region"]
    return dict(
        name="X",
        domain="supplier.test",
        probable=True,
        study=dict(
            pages=3,
            checked=True,
            findings={
                k: dict(url="https://supplier.test/catalog", quote=k + " 25 units") for k in keys
            },
        ),
        values=dict.fromkeys(cat.AXES, "Совпадает"),
    )


def test_group_safeguards():
    entry = row()
    vote = dict(relation="same", evidence=1)

    def group():
        return cat.classify(entry, vote, set())[0]

    assert group() == "direct"
    assert cat.classify(entry, vote, {"region"})[0] is None
    del entry["study"]["findings"]["deployment"]
    assert group() == "likely"
    entry["probable"] = False
    del entry["values"]["business"]
    assert group() == "likely"
    assert cat.classify(entry, vote, {"business"})[0] == "indirect"
    vote["evidence"] = 99
    assert group() is None
    vote.update(relation="technology", evidence=1)
    assert group() is None
    del entry["values"]["buyers"]
    assert group() == "technical"
    entry["study"]["findings"]["product"]["url"] = "https://applicant.test/"
    assert group() is None


@pytest.mark.asyncio
async def test_bad_reference_retry():
    model = AsyncMock()
    answers = [
        dict(items=[dict(id=i, relation="same", evidence=n) for i in ids])
        for ids, n in [([1, 2], 44), ([1], 2), ([1], 65)]
    ]
    model.chat_json.side_effect = answers
    result = await cat.judge(
        {"result": {"slides": []}},
        {
            "topic": "service",
            "rivals": [
                row(),
                dict(
                    row(),
                    domain="b.test",
                    study=dict(
                        pages=1, findings=dict(product=dict(quote="B", url="https://b.test"))
                    ),
                ),
            ],
        },
        model,
        lambda s: None,
    )
    assert list(result) == ["supplier.test"]


def archive(number=REG, inn=INN):
    b = io.BytesIO()
    with ZipFile(b, "w") as z:
        names = (
            ("contract", "regNum", "signDate")
            if number == REG
            else ("contractData", "contractRegNumber", "contractDate")
        )
        tag, reg, dt = names
        z.writestr(
            "source.xml",
            f"""<export xmlns="urn:contract"><{tag}>
        <customer><regNum>123</regNum><inn>{BUYER}</inn></customer>
        <supplierInfo><INN>{inn}</INN></supplierInfo><{reg}>{number}</{reg}>
        <{dt}>2024-01-19</{dt}><price>154.12</price><currency><code>RUB</code></currency>
        <products><product><OKPD2><name>class</name></OKPD2><name>robot</name></product></products>
        </{tag}></export>""",
        )
    return b.getvalue()


def reply(url):
    return f"""<s:Envelope xmlns:s="{e.SOAP}" xmlns:w="{e.WS}"><s:Body>
    <w:getDocsByReestrNumberResponse><dataInfo><archiveUrl>{url}</archiveUrl></dataInfo>
    </w:getDocsByReestrNumberResponse></s:Body></s:Envelope>""".encode()


@pytest.mark.parametrize("law,number", [("44", REG), ("223", REG223)])
@pytest.mark.asyncio
async def test_direct_service(law, number):
    url = "https://int.zakupki.gov.ru/dstore/file"

    def handler(req):
        if req.method == "POST":
            assert str(req.url) == e.API
            assert e.parse(req.content).findtext(".//subsystemType") == e.SERVICES[law]
            assert e.parse(req.content).findtext(".//individualPerson_token") == "fake"
            return httpx.Response(200, content=reply(url))
        assert req.headers[e.TOKEN] == "fake" and str(req.url) == url
        return httpx.Response(200, content=archive(number))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        item = dict(law=law, reg=number, inn=INN, buyer=BUYER)
        status, result = await e.fetch(client, "fake", item)
        assert (
            status == "verified"
            and result["product"] == "robot"
            and result["amount"] == "154.12 RUB"
        )
        assert await e.fetch(client, "fake", dict(item, buyer=INN)) == ("review", None)
        assert "fake" not in str(result)


def test_reject_unsafe_and_mismatched_documents():
    for url in [
        "https://int.zakupki.gov.ru@outside.test/file",
        "http://int.zakupki.gov.ru/file",
        "https://127.0.0.1/",
    ]:
        with pytest.raises(ValueError):
            e.archive_urls(reply(url))
    with pytest.raises(ValueError):
        e.parse(b'<!DOCTYPE test [<!ENTITY x "test">]><test>&x;</test>')
    assert e.select(list(e.documents(archive(), REG, BUYER)), INN) == ("review", None)
    assert not list(e.documents(archive(), REG223, INN))
    assert e.select(list(e.documents(archive(inn=BUYER), REG, INN)), BUYER) == ("review", None)
    assert "ЕИС не проверена" in eis.summarize([], [], 0, 1, "", "test")["message"]


def test_record_must_identify_supplier():
    rec = {
        "РегНомер": REG,
        "Дата": "2023-02-01",
        "СтрЕИС": "https://zakupki.gov.ru/epz/contract/card?reestrNumber=" + REG,
        "Постав": [{"ИНН": INN}],
        "Заказ": {"ИНН": BUYER},
    }
    payload = {"company": {"ИНН": INN}, "data": {"Записи": [rec]}}
    person = dict(name="X", inn=INN)
    assert list(eis.pointers(person, "44", payload))[0]["status"] == "pointer"
    rec["Постав"] = []
    assert not list(eis.pointers(person, "44", payload))


def test_revisions_are_not_sales():
    rows = [dict(version=n, buyer=BUYER, amount=str(n)) for n in (3, 1, 2)]
    status, record = e.select(rows, BUYER)
    assert status == "verified" and record["amount"] == "3" and record["revisions"] == 3
    for bad in (None, dict(version=4, buyer=INN), dict(version=3, buyer=BUYER), dict(buyer=BUYER)):
        assert e.select(rows + [bad], BUYER) == ("review", None)


def test_inactive_supplier_removed_from_comparison():
    lead = dict(row(), sources=[])
    intel = {"rivals": [lead]}
    votes = {lead["domain"]: dict(relation="same", evidence=1)}
    info = dict(inn=INN, url="https://checko.ru/company/123", site="https://supplier.test/")
    proc = {"inactive": {lead["domain"]: info}}
    result = cat.finish({}, intel, votes, proc)
    assert result["classification"]["unresolved"] == 1
    assert not result["rivals"][0]["category"]
    assert not lead["sources"]


@pytest.mark.asyncio
async def test_same_name_needs_exact_domain(monkeypatch):
    from types import SimpleNamespace

    hits = [dict(inn=k, name='АО "ДАТЧИК"') for k in (INN, BUYER)]
    data = SimpleNamespace(success=True, data={"results": hits})
    monkeypatch.setattr(eis.CheckoConnector, "_search", AsyncMock(return_value=data))
    profile = dict(domain="s.test", inn=INN, registry="https://checko.ru", legal_name="Датчик")
    lead = dict(domain="s.test", name="Датчик")
    for sites, match in [(("s.test", "s.test"), False), (("s.test", "other.test"), True)]:
        fake = AsyncMock(side_effect=[(dict(profile, domain=x), "123") for x in sites])
        monkeypatch.setattr(eis.automatic, "lookup", fake)
        assert bool(await eis.by_name(None, "test", lead, [1, 2])) == match
