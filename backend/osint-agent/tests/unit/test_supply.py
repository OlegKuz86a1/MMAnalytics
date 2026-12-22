from datetime import date
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import supply as s
from osint_agent.pitchdeck import supply_eis as se
from osint_agent.pitchdeck import supply_search as search

BUYER = "7000000934"
SELLER = "7017252288"
REG = "2700000093418000127"
N = "32300000001"


def xml(text):
    return se.wire.parse(text.encode())


def notice():
    return xml(f"""<purchaseNotice><body><item><purchaseNoticeData>
    <registrationNumber>{N}</registrationNumber><name>Поставка систем контроля</name>
    <publicationDateTime>2023-02-01</publicationDateTime>
    <version>1</version><status>P</status><lots><lot/></lots>
    <customer><mainInfo><inn>{BUYER}</inn><name>Завод</name></mainInfo></customer>
    </purchaseNoticeData></item></body></purchaseNotice>""")


def award(v=1, buyer=BUYER, status="P", num=N):
    return xml(f"""<purchaseContract><body><item><purchaseContractData>
    <registrationNumber>{num}-01</registrationNumber><purchaseInfo>
    <purchaseNoticeNumber>{num}</purchaseNoticeNumber></purchaseInfo>
    <customerInfo><inn>{buyer}</inn></customerInfo>
    <supplier><mainInfo><inn>{SELLER}</inn><name>Поставщик {v}</name></mainInfo></supplier>
    <version>{v}</version><status>{status}</status>
    <lot><subject>Испытания приборов</subject></lot>
    <contractCreateDate>2023-03-01</contractCreateDate>
    </purchaseContractData></item></body></purchaseContract>""")


def test_current_edition_and_legal_parties():
    x = se.notice([notice(), award(2), award()], N)
    assert x["stage"] == "contract" and x["inn"] == SELLER and x["supplier"] == "Поставщик 2"
    assert x["buyer"] == BUYER and N in x["url"]
    for bad in (
        [award(buyer=SELLER)],
        [award(), award(2, status="I")],
        [award(), award()],
        [award(num="32300000002")],
        [],
    ):
        assert se.notice([notice(), *bad], N)["stage"] == "notice"
    assert se.notice([notice(), award(), xml("<purchaseCancel/>")], N) is None


def act(day="2023-03-06", qty="1", v="1", number=REG):
    return xml(f"""<export><contractProcedure><versionNumber>{v}</versionNumber>
    <regNum>{number}</regNum><sid>9</sid><currentContractStage>E</currentContractStage>
    <executions><execution><paid>1200</paid><docAcceptance>
    <deliveryAcceptDate>{day}</deliveryAcceptDate><documentNum>55</documentNum></docAcceptance>
    <quantityContractSubjects><quantityContractSubject><quantity>{qty}</quantity>
    <nomenclature>Лазерный дальномер Д-5</nomenclature></quantityContractSubject>
    </quantityContractSubjects></execution></executions></contractProcedure></export>""")


def test_itemised_receipt_no_mixing_stages_or_versions():
    row = dict(law="44", date="2023-03-01", inn=SELLER, reg=REG)
    assert se.receipt([act()], row)["quote"] == "Лазерный дальномер Д-5"
    for docs in [
        [act(day="")],
        [act(qty="0")],
        [act(), act(v="2", qty="0")],
        [act(number=REG + "1")],
        [act(day="2022-01-01")],
        [act(day="2099-12-01")],
        [act(), xml("<export><contractProcedureCancel/></export>")],
    ]:
        assert not se.receipt(docs, row)
    assert not se.receipt([act()], dict(row, multiple=True))
    assert not se.receipt([act()], dict(row, inn=""))


def test_exact_line_and_second_opinion_required():
    item = dict(
        stage="contract",
        reg=REG,
        inn=SELLER,
        subject="Поставка дальномера",
        acceptance={"quote": "Измеритель расстояния"},
        spec=dict(name="ТЗ", url="u", digest="h"),
    )
    yes = dict(match="exact", line=1, delivery=True)
    lines = [["п. 2", "Дальность от 100 м"]]
    result = s.resolve(item, lines, yes, yes)
    assert result["stage"] == "accepted" and result["requirement"]["quote"] == lines[0][1]
    result = s.resolve(item, lines, yes, dict(yes, line=2, match="near"))
    assert result["stage"] == "contract" and not result.get("requirement")
    for value in (
        dict(item, stage="prices"),
        dict(item, subject="Поставка для испытаний"),
        dict(item, acceptance=None),
    ):
        assert s.resolve(value, lines, yes, yes)["stage"] != "accepted"
    assert not s.resolve(item, lines, yes, {})
    assert not s.resolve(item, lines, yes, dict(match="other"))


def test_no_supply_from_performance_message_or_repeated_notice():
    data = dict(
        stage="contract",
        subject="Датчики",
        number=N,
        reg=REG,
        date="2023-02-01",
        buyer_name="Университет",
        performance=True,
        url="https://zakupki.gov.ru/one",
    )
    p = s.evidence({}, [data, data, dict(data, reg="", stage="notice")], [], [])
    assert len(p) == 1 and p[0]["reg"] == REG
    view = s.report([dict(p[0], match="near")], {"checked_count": 1})
    assert view["accepted"] == 0 and "акт" in view["items"][0]["detail"]


def test_buyer_evidence_must_be_named_and_not_self_published():
    ref = dict(name="АО ИЗМЕРИТЕЛЬ", url="https://supplier.ru/")
    page = dict(
        url="https://buyer.ru/1",
        pages=["Завод «Измеритель» установил новые датчики на городской станции."],
    )
    assert s.reports([page], ref, ["датчики"])[0]["quote"] == page["pages"][0]
    assert not s.reports([dict(page, url=ref["url"])], ref, ["датчики"])
    assert not s.reports([page], dict(ref, name="Другая фирма"), ["датчики"])


def test_search_never_uses_deck_name_or_contacts():
    topic = "оборудование для измерения"
    docs = [dict(pages=[dict(text="Заказчик КлиентПример sales@client.test")])]
    payload = search.queries(search.expand(topic, docs, [topic]))
    assert "КлиентПример" not in str(payload) and "sales" not in str(payload)
    assert search.queries(["ООО X @example.org"]) == []


def test_new_supplier_can_close_only_one_missing_criterion():
    src = dict(url="https://maker.ru/dev", quote="Продажа приборов")
    axes = [
        dict(k=x, state="same", project=dict(quote="Продажа"), supplier=src)
        for x in ("buyers", "business", "product", "region")
    ]
    offer = dict(domain="maker.ru", name="Фабрика", status="likely", evidence=axes)
    intel = dict(commercial={"items": [offer]})
    row = dict(
        stage="accepted",
        match="exact",
        inn=SELLER,
        url="https://zakupki.gov.ru/epz/",
        proof=dict(
            compared=True, inn=SELLER, product=src, registry=dict(url="https://checko.ru/company/1")
        ),
        acceptance=dict(date=date.today().isoformat(), quote="Прибор"),
    )
    assert s.competitive(intel, [dict(row)])["commercial"]["items"][0]["status"] == "direct"
    for wrong in [
        dict(row, inn=BUYER),
        dict(row, stage="contract"),
        dict(row, match="near"),
        dict(row, acceptance=dict(date="2017-01-01")),
    ]:
        assert s.competitive(intel, [wrong]) == intel
    axes.pop()
    assert s.competitive(intel, [row]) == intel


@pytest.mark.asyncio
async def test_empty_automatic_search_works_offline(monkeypatch):
    docs = [dict(name="file.pdf", pages=[dict(number=1, text="Промышленное оборудование")])]
    monkeypatch.setattr(s.verification, "credentials", lambda: {})
    monkeypatch.setattr(search, "archive", lambda terms: [])
    monkeypatch.setattr(search, "phrases", AsyncMock(return_value=["измерительные приборы"]))
    result = await s.enrich({}, docs, dict(topic="измерительные приборы"), None, lambda x: None)
    assert result["supply"]["accepted"] == 0 and result["supply"]["partial"]
