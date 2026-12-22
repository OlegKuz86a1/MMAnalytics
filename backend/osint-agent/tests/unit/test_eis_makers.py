from datetime import date
from itertools import islice
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import eis_223 as more
from osint_agent.pitchdeck import eis_history, eis_index
from osint_agent.pitchdeck import eis_makers as mk


def test_history_weight_and_daily_priority(tmp_path):
    db = eis_index.connect(tmp_path / "m")
    end = date(2026, 1, 1)
    jobs = list(islice(eis_history.remaining(db, end), 178 + 480))
    assert all(r[2] == end for r in jobs[:178])
    assert len(set(jobs)) == len(jobs)
    assert sum(r[1] == "223" for r in jobs[178:]) == 360
    assert sum(r[1] == "44" for r in jobs[178:]) == 120
    db.close()


def order(reg="1", quote="Датчик ВК-203"):
    return dict(
        reg=reg,
        quote=quote,
        kind="product",
        url="https://zakupki.gov.ru/card",
        law="223",
        inn="123",
        buyer="321",
    )


def test_groups_technical_variants_standards_and_equivalents():
    a = order()
    a["spec"] = dict(
        url="https://zakupki.gov.ru/file",
        facts=[
            dict(place="лист 3", quote="ВК 203 или эквивалент"),
            dict(place="лист 4", quote="ДМ-401Ф", warning="другая версия"),
        ],
    )
    data = mk.extract(
        dict(
            entries=[
                a,
                order("2", "ВК-203А"),
                dict(order("3", "АВ-9000"), own=True),
                order("4", "ГОСТ-123 IP54 ISO9001 М20 100 мм 2026 г."),
            ]
        )
    )
    assert len(data) == 2
    assert data[0]["code"] == "ВК-203" and len(data[0]["refs"]) == 2
    assert data[0]["refs"][1]["equivalent"] and not data[0]["refs"][0]["equivalent"]
    assert not mk.occurrence("ВК-203", "ВК-203А")
    assert mk.occurrence("ВК-203", "модель ВК – 203")
    assert mk.occurrence("МП3-Уф", "МП3 -Уф")
    assert not mk.valid("https://test.com/") and not mk.valid("test@org.ru")
    assert not mk.valid("ИНН-1234567890")


def test_proof_and_site_count_distinguish_catalogue_and_seller():
    group = mk.extract(dict(entries=[order()]))[0]
    p = dict(
        name="Пример",
        kind="manufacturer",
        quote="ВК-203. Производитель: Пример",
        role="",
        copy=False,
        url="https://zavod.ru/model",
    )
    assert mk.supports(p, "Пример", "manufacturer")
    assert not mk.supports(dict(p, quote="ВК-203. Поставщик: Пример"), "Пример", "manufacturer")
    assert not mk.supports(p, "Неизвестный", "manufacturer")
    assert not mk.supports(p, "Пример", "developer")
    assert (
        mk.describe(group, [p, dict(p, url="https://cdn.zavod.ru/file")], {})["makers"][0]["status"]
        == "single"
    )
    assert (
        mk.describe(group, [p, dict(p, url="https://other.ru/")], {})["makers"][0]["status"]
        == "corroborated"
    )
    assert mk.describe(group, [dict(p, copy=True)], {})["makers"][0]["status"] == "snippet"
    b = dict(p, name="Другое", quote="ВК-203. Производитель: Другое", url="https://other.ru/")
    assert all(m["status"] == "conflict" for m in mk.describe(group, [p, b], {})["makers"])
    assert not mk.describe(
        group, [dict(p, quote="ВК-203", role="Датчик СС-987. Производитель: Пример")], {}
    )["makers"]


@pytest.mark.asyncio
async def test_second_check_required():
    group = mk.extract(dict(entries=[order()]))[0]
    page = dict(
        quote="ВК-203. Производитель: Завод", role="", copy=False, url="https://zavod.ru/model"
    )
    model = AsyncMock()
    model.chat_json.side_effect = [
        dict(items=[dict(id=1, name="Завод", kind="manufacturer")]),
        dict(items=[dict(id=1, confirmed=False)]),
    ]
    rows, ok = await mk.attribute(model, group, [page])
    assert ok and not rows


def test_223_exact_history_is_disjoint(tmp_path):
    path = tmp_path / "archive"
    db = eis_index.connect(path)
    when = date(2026, 1, 2)

    def row(reg, law="223"):
        return dict(
            order(reg),
            law=law,
            positions=["ВК203"],
            codes={},
            subject="Товар",
            date="2025-12-01",
            version=1,
            excluded=False,
        )

    eis_index.ingest(db, "01", "223", when, [([row(str(i)) for i in range(1, 5)], 0)])
    eis_index.ingest(db, "01", "44", when, [([row("5", "44")], 0)])
    db.close()
    base = dict(
        entries=[order()], reviewed_regs=["2"], reverse=dict(reviewed_regs=["3"]), phrases=[]
    )
    scope, found = more.lookup(path, base, when)
    assert scope["years"] == {"2025": 4}
    assert [r["reg"] for r in found] == ["4"]
    result = more.summary(base, dict(entries=[order("4")]))
    assert result["combined"] == 2 and result["buyers"] == 1


@pytest.mark.asyncio
async def test_no_service_codes_do_not_request_network(monkeypatch):
    net = AsyncMock()
    monkeypatch.setattr(mk, "collect", net)
    result = await mk.research(
        dict(market_contracts=dict(entries=[order(quote="Услуги перевозки")])), None, lambda s: None
    )
    assert result["total"] == 0 and not net.called


def test_original_catalogue_is_not_a_producer_claim():
    intel = dict(rivals=[dict(domain="maker.ru", name="Фабрика")])
    group = mk.extract(dict(entries=[order()]))[0]
    source = dict(copy=False, url="https://maker.ru/page", quote="ВК-203")
    assert mk.catalogues(intel, group, [source])[0]["name"] == "Фабрика"
    assert not mk.catalogues(intel, group, [dict(source, copy=True)])
    assert not mk.catalogues(intel, group, [dict(source, url="https://notmaker.ru")])
    assert not mk.describe(group, [], intel)["makers"]


def test_identical_trade_name_is_not_a_legal_identity():
    group = mk.extract(dict(entries=[order()]))[0]
    a = dict(
        copy=False,
        url="https://example.ru/page",
        quote="ВК-203 Производитель: ПО Пример",
        kind="manufacturer",
        name="ПО Пример",
        role="",
    )
    b = dict(a, url="https://other.ru/1", name="Пример", quote="ВК-203 Производитель: Пример")
    r = mk.describe(group, [a, b], {})
    assert len(r["makers"]) == 1 and r["makers"][0]["sites"] == 2
    assert "inn" not in r["makers"][0]
    assert not mk.describe(group, [dict(a, quote="ВК-203А Производитель: ПО Пример")], {})["makers"]


def test_registry_role_from_single_purchase_only():
    quote = "Датчик ВК-203. Производитель: Пример Артикул: 1020"
    evidence = [dict(name="Пример", kind="manufacturer")]
    for text, ok in [
        (quote, True),
        (quote + " или эквивалент", False),
        (quote.replace("Производитель", "Поставщик"), False),
        (quote.replace("Пример", "Пример Про"), False),
        ("ВК-100 " + quote, False),
    ]:
        group = next(
            g for g in mk.extract(dict(entries=[order(quote=text)])) if g["code"] == "ВК-203"
        )
        assert bool(mk.registry_evidence(group, evidence)) == ok


def test_preserve_numeric_suffix_and_exclude_regulations():
    codes = list(mk.find_codes("Робот RBTAB14-10 и КАМАЗ 4308. ПБ-03-273-99 и РД 03-495-02"))
    assert codes == ["RBTAB14-10", "КАМАЗ 4308"]
    assert mk.occurrence("RBTAB14-10", "RBT-AB14-10, robot")
    assert not mk.occurrence("RBTAB14-10", "RBT-AB14-100, robot")
    assert not mk.occurrence("RBTAB14", "RBTAB14-10")


def test_unresolved_sku_offers_only_exact_references():
    row = dict(url="https://robot.ru/catalog", quote="Робот RBT-AB14-10. Паспорт", copy=True)
    other = dict(row, url="https://different.ru/catalog", quote="Робот RBT-AB14-10-W")
    result = mk.unverified_sources(dict(code="RBTAB14-10"), [other, row, row])
    assert len(result) == 1 and result[0]["url"] == row["url"] and result[0]["copy"]


def test_range_not_a_model():
    assert list(mk.find_codes("Манометр МП3-Уф исп ЭКО 0-1,6 МПа")) == ["МП3-Уф"]
