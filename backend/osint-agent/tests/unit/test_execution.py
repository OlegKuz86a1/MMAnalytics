from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import execution_memo as memo
from osint_agent.pitchdeck import execution_records as docs
from osint_agent.pitchdeck import execution_review as review
from osint_agent.pitchdeck import execution_search as search

REG = "2700000093418000127"
BUYER = "7000000934"
SELLER = "7017252288"
ACT = dict(
    date="2024-06-05",
    maker="Завод Астра",
    quantity="3",
    unit="шт",
    price="320 RUB",
    location="Склад 1",
    doc="А-8",
    label="Датчики Д-7",
    code="22.01-20",
)
BASE = dict(
    reg=REG,
    law="44",
    buyer=BUYER,
    buyer_name="ООО «Маяк»",
    mode="goods",
    subject="Датчики Д-7",
    supplier="Дистрибьютор",
    inn=SELLER,
    date="2024-02-01",
    url="https://zakupki.gov.ru/card",
    amount="960 RUB",
    act=ACT,
    messages=[],
)


def xml(text):
    return docs.wire.parse(text.encode())


def act(qty="3", day="2024-05-04", maker="", rev=2, unit="шт", issue="Нет"):
    return xml(f"""<export><contractProcedure>
    <regNum>{REG}</regNum><sid>5</sid><currentContractStage>E</currentContractStage>
    <versionNumber>{rev}</versionNumber><executions><execution>
    <docAcceptance><documentNum>А-8</documentNum><deliveryAcceptDate>{day}</deliveryAcceptDate>
    </docAcceptance><improperExecutionText>{issue}</improperExecutionText>
    <currency><code>RUB</code></currency>
    <quantityContractSubjects><quantityContractSubject>
    <product><name>Датчики</name><manufacturerName>{maker}</manufacturerName>
    <KTRU><code>22.01-20</code></KTRU><OKEI><nationalCode>{unit}</nationalCode></OKEI></product>
    <quantity>{qty}</quantity><unitPrice>320.00</unitPrice><nomenclature>Датчик Д-7</nomenclature>
    </quantityContractSubject></quantityContractSubjects></execution></executions>
    </contractProcedure></export>""")


def test_unit_inside_product_and_no_manufacturer_inference():
    (receipt,) = docs.receipts([act()], BASE)
    assert receipt["price"] == "320.00 RUB" and receipt["unit"] == "шт"
    assert receipt["maker"] == ""
    assert docs.receipts([act(maker="Завод Астра")], BASE)[0]["maker"] == "Завод Астра"


@pytest.mark.parametrize(
    "bad",
    [
        act(qty="0"),
        act(qty="-5"),
        act(day="2023-01-01"),
        act(issue="Есть замечания"),
        act(unit=""),
        act(day=""),
        act(day="2100-01-02"),
        xml("<export><contractProcedureCancel/></export>"),
    ],
)
def test_old_version_cannot_resurrect_acceptance(bad):
    assert not docs.receipts([act(rev=1), bad], BASE)


def test_contract_number_and_ambiguous_revision():
    assert not docs.receipts([act(), act()], BASE)
    assert not docs.receipts([act()], dict(BASE, reg="1" * 19))


def test_223_publication_not_an_acceptance():
    reg = "5" + BUYER + "150000120000"
    root = xml(f"""<export><contractData><version>1</version>
    <contractRegNumber>{reg}</contractRegNumber>
    <contractDate>2024-01-10</contractDate><status>P</status>
    <urlEIS>https://zakupki.gov.ru/example?id=415</urlEIS>
    <customer><mainInfo><inn>{BUYER}</inn><name>ООО Завод</name></mainInfo></customer>
    <subjectContract>Датчики</subjectContract><contractPositions><contractPosition>
    <qty>99</qty><okei><code>796</code></okei></contractPosition></contractPositions>
    </contractData></export>""")

    def message(buyer):
        return xml(f"""<export><performanceContract>
        <contractRegistrationNumber>{reg}</contractRegistrationNumber><status>P</status>
        <publicationDate>2024-02-02</publicationDate><placer><inn>{buyer}</inn></placer>
        </performanceContract></export>""")

    seed = dict(law="223", reg=reg, buyer=BUYER)
    row = docs.inspect([root, message(BUYER), message(BUYER)], seed)
    assert row["messages"] == ["2024-02-02"] and not row["acts"] and not row["inn"]
    assert row["order"]["quantity"] == "99"
    assert not docs.inspect([root, message(SELLER)], seed)["messages"]
    assert not docs.inspect([root], dict(seed, inn=SELLER))


def other(**changes):
    return dict(BASE, reg="2" * 19, act=dict(ACT, maker="Другой завод") | changes)


@pytest.mark.parametrize(
    "second",
    [
        other(maker=""),
        other(maker="ООО Завод Астра"),
        other(unit="кг"),
        other(code="22.01-21"),
        other(date="2017-01-01"),
        dict(other(), mode="pilot"),
        dict(other(), buyer=SELLER),
        dict(other(), act=None),
        dict(other(), reg=REG),
    ],
)
def test_comparison_exclusions(second):
    assert not review.compatible(BASE, second)


@pytest.mark.asyncio
async def test_two_acts_one_buyer_different_makers_even_if_distributor_is_the_same(monkeypatch):
    judge = AsyncMock(return_value={"p0": {"same": True}})
    monkeypatch.setattr(review, "ask", judge)

    async def compare(row):
        return await review.compare(None, [BASE, row], SELLER, ["Завод Астра"])

    result = await compare(other())
    assert result[0]["direct"]
    (linked,) = memo.pair_lines(result)
    assert len(linked["sources"]) == 2 and "Другой завод" in linked["title"]
    assert not (await compare(other(location="Склад 2")))[0]["direct"]
    assert not (await compare(other(price="")))[0]["direct"]
    judge.return_value = {"p0": {"same": False}}
    assert not await compare(other())


def test_public_search_does_not_send_deck_or_private_contact():
    profile = dict(topic="Датчик давления", quote="Личный текст", brand="Секрет")
    plan = search.public_queries(profile, [BASE])
    assert len(plan) == 2
    assert "Секрет" not in repr(plan) and "Личный" not in repr(plan)
    assert not search.public_queries(profile, [dict(BASE, buyer_name="Сергей Сергеевич")])
    assert not search.public_queries(dict(profile, topic="owner@domain.ru"), [BASE])


def test_common_publisher_date_does_not_come_from_footer():
    page = dict(
        url="https://example.org/1",
        place="Новости",
        body=(
            "22.01.2019 Север поставит приборы ABC DE предприятиям Маяк и Исток. "
            "В 2018 году те же компании получили приборы ABC DE. Новости 01.02.2025"
        ),
    )
    entry = dict(name="Север", kind="planned", text="Приборы ABC DE", buyer="Маяк")

    def result():
        return review.supplier_notice([dict(originals=[page])], entry, {"example.org"})

    notice = result()
    assert notice["year"] == "2018" and notice["published"] == "2019"
    page["body"] = page["body"].split(" ", 1)[1]
    assert not result()


@pytest.mark.asyncio
async def test_group_order_not_given_to_one_customer(monkeypatch):
    async def inline(fn, *args):
        return fn(*args)

    monkeypatch.setattr(review.asyncio, "to_thread", inline)
    text = "Фирма Север поставит 15 тонн оборудования компаниям Маяк и Луч."
    ref = dict(quote=text, place="Объявление", url="https://example.org/1")
    monkeypatch.setattr(
        review, "public_candidates", lambda *a: [dict(buyer="Маяк", source=ref, reg=REG)]
    )
    monkeypatch.setattr(
        review,
        "ask",
        AsyncMock(
            return_value={
                "n0": dict(
                    name="Север",
                    kind="planned",
                    text="Фирма Север поставит 15 тонн оборудования компании Маяк.",
                )
            }
        ),
    )
    assert not await review.leads(None, [], [], dict(topic="Оборудование"))


def test_acronym_guards_other_application():
    words = (["покрыт", "защитн", "втп"], [["высок", "температур", "прибор"]])
    assert not search.score("Покрытие защитное подшипника", words)
    assert search.score("Покрытие ВТП", words)


def test_archive_retries_only_the_slow_group(tmp_path, monkeypatch):
    import json
    import sqlite3

    path = tmp_path / "contracts.db"
    path.touch()
    raw = json.dumps(dict(BASE, subject="Насосы дозаторы", positions=[]))
    calls = []

    def interrupted(db, expr):
        calls.append(expr)
        if len(calls) in (2, 4):
            raise sqlite3.OperationalError("interrupted")
        return [(raw,)]

    monkeypatch.setattr(search, "_ranked", interrupted)
    result = search.archive_result(path, (["насос", "дозатор", "добавки"], []), {BUYER})
    assert not result["complete"]
    assert [row["reg"] for row in result["items"]] == [REG]
    assert len(calls) == 4 and calls[1] == calls[2] and calls.count(calls[0]) == 1
    calls.clear()
    result = search.archive_result(path, (["насос", "дозатор"], []), set())
    assert result["complete"] and len(result["items"]) == 1
    monkeypatch.undo()
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        search.local(path, (["насос", "дозатор"], []), set())


def test_ranked_archive_filters_before_limiting(tmp_path):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(tmp_path / "contracts.db")) as db:
        db.executescript("""
        CREATE TABLE contracts(id INTEGER PRIMARY KEY, excluded INT, signed TEXT, data TEXT);
        CREATE VIRTUAL TABLE terms USING fts5(title,lines,sector);
        """)
        for i in range(60):
            db.execute("INSERT INTO contracts VALUES(?,?,?,?)",
                       (i, int(i < 6), "2099-01-01" if i == 6 else "2025-01-01", str(i)))
            db.execute("INSERT INTO terms(rowid,title) VALUES(?,?)", (i, "Насосы дозаторы"))
        rows = search._ranked(db, '"насос"* AND "дозатор"*')
        assert [int(r[0]) for r in rows] == list(range(7, 57))
