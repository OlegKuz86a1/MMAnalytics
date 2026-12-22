from datetime import date
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import eis_index, eis_market
from osint_agent.pitchdeck import eis_reverse as er

TODAY = date(2026, 12, 18)
OWN = "7017252288"
SUPPLIER = "4719015564"
CARDS = [
    dict(scope="project", source=dict(quote="Измеритель давления 10 МПа")),
    dict(scope="plan", source=dict(quote="Контроль температуры")),
    dict(scope="line", source=dict(quote="Исполнение IP54")),
]
EVIDENCE = er.cards(dict(items=CARDS))


def row(reg, **kw):
    r = dict(
        reg=reg,
        version=1,
        subject="Поставка оборудования",
        positions=["Измеритель давления 10 МПа"],
        codes={},
        buyer="7000000934",
        supplier="Завод",
        inn=SUPPLIER,
        region="77",
        url="https://zakupki.gov.ru/card",
        date="2026-03-15",
        excluded=False,
    )
    return dict(r, **kw)


def base():
    a = eis_market.summary(
        dict(hits=0, phrases=["измеритель"], as_of=TODAY.isoformat()), 0, [], OWN, {}
    )
    return dict(
        topic="измеритель давления",
        technical_profile=dict(items=CARDS),
        market_contracts=a,
        rivals=[],
    )


def test_queries_bound_to_source():
    result = er.queries(
        dict(
            items=[
                dict(id=True, phrase="чужая запись"),
                dict(id=2, phrase="термометр"),
                dict(id=17, phrase="ошибка"),
                dict(id=3, phrase="датчик;измеритель,датчик"),
                dict(id=1, phrase='* OR "danger"'),
                dict(id=1, phrase=2),
            ]
        ),
        EVIDENCE,
    )
    assert result == [dict(ref=3, phrase="датчик"), dict(ref=3, phrase="измеритель")]
    assert er.queries({}, EVIDENCE, "Измерители давления") == [
        dict(ref=1, phrase="Измерители давления")
    ]
    assert er.queries({}, EVIDENCE, "другая отрасль") == []


def test_catalogue_search(tmp_path):
    path = tmp_path / "proof.db"
    db = eis_index.connect(path)
    eis_index.ingest(
        db,
        "77",
        "44",
        TODAY,
        [
            (
                [
                    row("1"),
                    row("1"),
                    row("2", excluded=True),
                    row("3", date="2023-12-31"),
                    row("4", date="2027-01-01"),
                    row("5", positions=["Измеритель", "давление"]),
                    row("6", positions=["другое"], codes={"13": "Измеритель давления"}),
                    row("7"),
                ],
                0,
            )
        ],
    )
    db.close()
    stats, found = er.lookup(
        path, [dict(phrase="измеритель давления", ref=1)], EVIDENCE, {"7"}, TODAY
    )
    assert stats["hits"] == 1 and found[0]["reg"] == "1"
    assert found[0]["probes"]["Измеритель давления 10 МПа"]["markers"] == {1: ["10мпа"]}


def test_supplier_requires_proof_and_identity():
    intel = base()
    intel.update(
        procurement=dict(people=[dict(name="Марка", inn=SUPPLIER, url="https://official.ru")])
    )
    intel["rivals"] = [
        dict(name="Марка", category="direct", category_ref=dict(url="https://official.ru/product"))
    ]
    order = row("1", kind="product")
    assert er.supplier_check(intel, [order], OWN)[0]["orders"] == ["1"]
    assert not er.supplier_check(intel, [order], SUPPLIER)
    assert not er.supplier_check(intel, [dict(order, kind="related")], OWN)
    assert not er.supplier_check(intel, [dict(order, inn="")], OWN)
    intel["rivals"][0]["category"] = "likely"
    assert not er.supplier_check(intel, [order], OWN)


@pytest.mark.asyncio
async def test_search_reviews_exact_lines_and_deduplicates(tmp_path, monkeypatch):
    path = tmp_path / "proof.db"
    db = eis_index.connect(path)
    eis_index.ingest(db, "77", "44", TODAY, [([row("1"), row("2")], 0)])
    db.close()
    intel = base()
    intel["market_contracts"]["reviewed_regs"] = ["2"]
    monkeypatch.setattr(eis_market, "context", lambda *a: "описание")
    model = AsyncMock()
    model.chat_json.side_effect = [
        dict(items=[dict(id=1, phrase="измеритель давления")]),
        dict(items=[dict(id=1, kind="product", evidence=1)]),
        dict(items=[dict(id=1, confirmed=True)]),
        dict(items=[dict(id=1, confirmed=True, evidence="Измеритель давления")]),
    ]
    updated = await er.search(
        dict(verification=dict(profile=dict(inn=OWN))), intel, model, lambda s: None, path
    )
    assert updated["contracts"] == updated["buyers"] == 1
    assert updated["reverse"]["new_suppliers"] == [SUPPLIER]
    assert updated["reverse"]["direct"] == []
    assert updated["entries"][0]["probe"]["ref"] == 1
    assert updated["entries"][0]["reg"] == "1"
    assert updated["reverse"]["before"]["contracts"] == intel["market_contracts"]["contracts"] == 0


@pytest.mark.asyncio
async def test_empty_profile_or_failure_preserves_control(monkeypatch):
    intel = base()
    intel["technical_profile"] = dict(items=CARDS[1:])
    first = await er.enrich({}, intel, None, lambda s: None)
    assert first["market_contracts"]["reverse"]["error"]
    monkeypatch.setattr(er, "search", AsyncMock(side_effect=RuntimeError()))
    failed = await er.enrich({}, base(), None, lambda s: None)
    assert failed["market_contracts"]["contracts"] == 0
    assert failed["market_contracts"]["reverse"]["error"]


def test_catalogue_model_does_not_identify_seller():
    record = row("1", kind="product", own=False, quote="Клапан КЛ-235 тип А", inn="")
    proof = dict(url="https://catalog.ru", quote="Клапан КЛ-235, ISO9001")
    intel = dict(rivals=[dict(name="Марка", domain="catalog.ru", category_ref=proof)])
    assert er.catalogue_links(intel, [record])[0]["code"] == "КЛ-235"
    assert not er.catalogue_links(intel, [dict(record, kind="related")])
    assert not er.catalogue_links(intel, [dict(record, quote="Клапан КЛ-235А ISO9001")])
    assert not er.supplier_check(intel, [record], OWN)


def test_different_application_same_word(tmp_path):
    path = tmp_path / "ground.db"
    db = eis_index.connect(path)
    db.close()
    terms = [dict(phrase="Контроль доступа", ref=1), dict(phrase="Управление активами", ref=2)]
    source = {
        1: dict(source=dict(quote="Контроль доступа в здание"), scope="project"),
        2: dict(source=dict(quote="Цифровой актив"), scope="line"),
    }
    assert er.grounded(path, source, terms) == {"Контроль доступа": 1}
