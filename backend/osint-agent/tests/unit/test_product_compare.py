from datetime import date
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import eis_index, eis_links
from osint_agent.pitchdeck import product_compare as pc


def card(q, scope="project", kind="spec", model="X-1", **kw):
    return dict(
        model=model, kind=kind, scope=scope, source=dict(quote=q, url="https://issuer.ru/doc", **kw)
    )


def group(text):
    return dict(
        code="ABC-12",
        related=False,
        makers=[],
        refs=[
            dict(
                quote=text,
                kind="product",
                reg="101",
                url="https://zakupki.gov.ru/card",
                card="https://zakupki.gov.ru/card",
                place="Позиция",
                equivalent=False,
            )
        ],
    )


def test_same_parameter_and_diameter_only():
    data = "Диаметр: 63 мм, 100 мм, 160 мм - Класс точности: 63 мм 1,5%; 2,5% 100 мм 1%; 1,6%; 2,5%"
    rows = pc.pair(data, "Диаметр корпуса - 100 мм Класс точности - 1,5")
    assert len(rows) == 2 and rows[0]["same"] and not rows[1]["same"]
    assert rows[1]["field"].endswith("100 мм")
    assert pc.pair(data, "Досягаемость 100 мм") == []
    assert pc.pair(data, "Класс точности - 1,5") == []


def test_units_threads_axes_and_limits():
    rows = pc.pair(
        "Количество осей | 4 | Досягаемость, мм | 3155 | М20×1,5 IP66",
        "М20х1.5 IP40 Рабочий радиус, мм: 1454 Количество осей 6",
    )
    assert [r["field"] for r in rows if r["same"]] == ["Резьба"]
    assert len(rows) == 4
    assert not pc.pair("Досягаемость 10 мм", "Досягаемость 10 м")
    assert not pc.pair("Грузоподъёмность до 180 кг", "Грузоподъемность 180 кг")[0]["same"]


def test_no_mixed_variants_or_plans():
    a = card("Количество осей 4")
    b = card("Досягаемость 1500 мм", model="X-2")
    g = group("ABC-12 Количество осей 4 Рабочий радиус 1500 мм")
    assert len(pc.numeric([a, b], g, {})) == 1
    assert not pc.numeric([a], dict(g, related=True), {})
    assert not pc.numeric([a], group("ABC-12A Количество осей 4"), {})
    assert not pc.numeric([a], group("ABC-12 и ABC-19 Количество осей 4"), {})
    assert not pc.profile(
        dict(technical_profile=dict(items=[dict(a, scope="plan"), card("X", comparison=True)]))
    )


@pytest.mark.parametrize("axis", ["сварка и окраска", "доставка", "подача эвакуатора"])
def test_guard_unsupported_function(axis):
    assert not pc.grounded(axis, "Сварка и окраска", "Система сварки")


@pytest.mark.asyncio
async def test_two_sided_review_and_commercial_gate():
    candidates = [
        dict(
            name="A",
            domain="a.ru",
            category="direct",
            study=dict(
                checked=True,
                findings={
                    "product": dict(quote="Ячейки автоматической сварки", url="https://a.ru/prod")
                },
            ),
        )
    ]

    def data(c):
        return dict(rivals=candidates, technical_profile=dict(items=[c]))

    async def verify(c, decision="same"):
        model = AsyncMock()
        model.chat_json.side_effect = [
            dict(items=[dict(id=1, axis="сварка", kind="same")]),
            dict(items=[dict(id=1, kind=decision)]),
        ]
        return (await pc.functions(data(c), model, lambda s: None))["offers"][0]

    c = card("Сварка металла", kind="function")
    assert (await verify(c))["verified"]
    assert not (await verify(c, "none"))["match"]
    assert not (await verify(dict(c, scope="line")))["verified"]
    candidates[0]["category"] = "likely"
    assert not (await verify(c))["verified"]


def test_links_are_public_deduplicated_and_version_bound(tmp_path):
    p = tmp_path / "registry.db"
    db = eis_index.connect(p)
    g = group("ABC-12 Товар. Производитель: Марка")
    row = dict(
        reg="101",
        version=1,
        excluded=0,
        date="2025-01-01",
        buyer="1",
        buyer_name="Buyer",
        supplier="Seller",
        inn="2",
        multiple=False,
        url=g["refs"][0]["url"],
        codes={},
        subject="ABC-12",
        positions=[g["refs"][0]["quote"]],
    )

    def insert(r):
        eis_index.ingest(db, "77", "223", date.today(), [([r], 0)])
        eis_links.scan(p)

    insert(row)
    src = dict(
        name="Марка",
        kind="manufacturer",
        quote=row["positions"][0],
        role="",
        url="https://example.org",
    )
    g["makers"] = [
        dict(name="Марка", status="single", registration=["101"], role="Производитель", proof=[src])
    ]
    intel = dict(eis_makers=dict(items=[g]), eis_223=dict(entries=[row]), topic="PRIVATE")
    for _ in range(2):
        hit = eis_links.catalogue(intel, p)[0]
        assert hit["buyers"] == hit["suppliers"] == hit["contracts"] == 1
        assert hit["examples"][0]["seller"] == "Seller"
        assert hit["origins"][0]["name"] == "Марка"
    assert "PRIVATE" not in str(list(db.iterdump()))
    insert(dict(row, version=2, excluded=1))
    hit = eis_links.catalogue(intel, p)[0]
    assert not hit["contracts"] and not hit["origins"]
    db.close()


def test_acronym_is_not_proof_of_target_application():
    from osint_agent.pitchdeck import eis_223

    assert eis_223.specific(dict(quote="BIM - система", kind="product"))["kind"] == "related"
    assert (
        eis_223.specific(dict(quote="BIM платформа управления строительством", kind="product"))[
            "kind"
        ]
        == "product"
    )


def test_maker_is_only_a_lead_even_with_two_common_features():
    intel = dict(rivals=[dict(name="Орбита", category="likely", reason="Уточнить регион")])
    item = dict(code="XR-22", names=["Орбита"], common=2)
    assert not pc.prospects(intel, [dict(item, common=1)])
    assert pc.prospects(intel, [item])[0]["name"] == "Орбита"
    assert intel["rivals"][0]["category"] == "likely"


@pytest.mark.asyncio
async def test_offers_still_compared_without_eis(monkeypatch):
    from osint_agent.pitchdeck import eis_market, eis_reverse, technical_profile

    intel = dict(
        topic="Приводы",
        rivals=[
            dict(
                name="A",
                domain="a.ru",
                category="likely",
                study=dict(
                    checked=True,
                    findings=dict(
                        product=dict(url="https://a.ru/", quote="Регулирование скорости привода")
                    ),
                ),
            )
        ],
    )

    async def unchanged(rec, data, *args, **kwargs):
        return data

    intel["technical_profile"] = dict(items=[card("Регулирование скорости", kind="function")])
    monkeypatch.setattr(eis_market, "analyze", AsyncMock(return_value={"error": "offline"}))
    monkeypatch.setattr(technical_profile, "enrich", unchanged)
    monkeypatch.setattr(eis_reverse, "enrich", unchanged)
    model = AsyncMock()
    model.chat_json.side_effect = [
        dict(items=[dict(id=1, axis="Регулирование скорости", kind="same")]),
        dict(items=[dict(id=1, kind="same")]),
    ]
    output = await eis_market.enrich({}, intel, model, lambda s: None)
    assert output["product_comparison"]["offers"][0]["match"]["strong"]
    assert not output["product_comparison"]["direct"]
