from unittest.mock import AsyncMock

from osint_agent.pitchdeck import discovery as d
from osint_agent.research.service import Topic

T = Topic(ru="промышленные датчики", en="industrial sensors")
P = {
    "ru": T.ru,
    "en": T.en,
    "brand": "Sample",
    "slide": 1,
    "quote": "Sample поставляет промышленные датчики заводам.",
}


def test_only_generic_grounded_terms_in_queries():
    s = {"1": P["quote"]}
    assert d.safe_topic(P, s) == P
    for term in (
        "sample датчики",
        "ООО датчики",
        "датчики 7700880022",
        "датчики test@private.com",
        "перекачивание воздуха",
    ):
        assert not d.safe_topic(dict(P, ru=term, en="air pumps"), s)
    assert not d.safe_topic(dict(P, slide=2), s)
    assert all("Sample" not in q and P["quote"] not in q for _, _, q in d.plan(T))
    assert d.self_match(P, "https://www.sample.org/", "Catalog")


def test_units_forecasts_and_multiple_years():
    s = "В России рынок вырос с 1,5 млрд руб. в 2020 г. до 3 млрд руб. в 2024 г."
    assert "100%" in d.growth(s)
    assert d.associated(s, "3 млрд руб.", 2024)
    assert not d.associated(s, "3 млрд руб.", 2020)
    assert not d.growth(s.replace("1,5 млрд", "1,5 млн"))


def test_private_deck_share_guards():
    base = dict(slide=5, verdict="correct", value_in_text=True, unit_kind="RUB", unit_raw="руб.")
    facts = [
        dict(base, label="SAM", amount=1000, value_raw="1000"),
        dict(base, label="SOM", amount=60, value_raw="60"),
    ]
    rec = dict(
        filename="private.pdf", result=dict(facts=facts, slides=[dict(number=5, text="8% от SAM")])
    )
    assert d.share(rec)["title"] == "6% вместо 8%"
    facts[0]["unit_kind"] = "USD"
    assert d.share(rec) is None
    facts[0].update(slide=6, unit_kind="RUB")
    assert d.share(rec) is None


def test_hosting_and_vendor_address_do_not_prove_customer_geography():
    assert not d.credible_axis("region", "Сервер в России", "Сбыт в России")
    assert not d.credible_axis("region", "Российская платформа", "Сбыт в России")
    assert not d.credible_axis("region", "Заказчик просит устранения проблем", "Продажи в РФ")
    assert not d.credible_axis("region", "Москва, ул. Садовая", "Продажи в РФ")
    assert not d.credible_axis(
        "business", "Общие условия лицензионных договоров", "Продажа лицензий"
    )
    assert not d.credible_axis("buyers", "Выгрузка документов", "Целевые покупатели")
    assert d.credible_axis("region", "Заказчик завода в России", "Продажи в РФ")


def test_sale_terms_need_more_than_a_platform_or_implementation():
    lines = [
        "Платформа для управления",
        "Без рисков внедрения",
        "за лицензию в год",
        "Тарифы и лицензии на модули системы для производства",
    ]
    row = dict(quotes=lines, origins={s: "https://one.test/price" for s in lines[2:]})
    item = dict(doc=row, anchors=dict(business=1))
    assert d.strongest(item, "business", {"1": "Готовый программный продукт"}) == 4
    row["quotes"] = lines[:2]
    assert d.strongest(item, "business", {"1": "Готовый программный продукт"}) is None


async def test_amount_is_bound_to_the_sentence_and_period():
    row = dict(
        url="https://public.test/news",
        kind="market",
        mode="page",
        quotes=["Российский рынок датчиков может достигнуть 12 млрд рублей в 2025 году."],
    )
    x = dict(id=0, amount="12 млрд рублей", scope="Датчики", year=2025, geo="Россия")
    model = AsyncMock()
    model.chat_json.return_value = {
        "items": [dict(x, year=2023), dict(x, amount="27 млрд рублей"), dict(x, geo="Мир"), x]
    }
    metrics, selected = await d.markets(T, [row], model)
    assert len(metrics) == 1 and "прогноз" in metrics[0]["context"]
    assert selected == [row]


async def test_highlights_are_not_source_documents(monkeypatch):
    item = dict(
        url="https://vendor.test/",
        title="Промышленные датчики",
        passage="Мы предлагаем промышленные датчики заводам по всей России",
    )
    monkeypatch.setattr(d.industry_reader, "read", AsyncMock(return_value={"pages": []}))
    assert not await d.read_public(T, P, [("offer", dict(items=[item]))], [])


async def test_index_recovery_checks_name_before_promoting(monkeypatch):
    row = dict(url="https://one.test/", mode="index")
    options = [dict(doc=row, name="Сенсор")]
    live = dict(url=row["url"], mode="page", title="Новый сайт", quotes=["Продукция"])
    monkeypatch.setattr(d, "read_public", AsyncMock(return_value=[live]))
    await d.recover_pages(options, dict(ru=T.ru, en=T.en))
    assert row["mode"] == "index"
    live["title"] = "Сенсор"
    await d.recover_pages(options, dict(ru=T.ru, en=T.en))
    assert row["mode"] == "page"


async def test_archived_evidence_cannot_confirm_new_direct_competitor():
    source = dict(
        url="https://vendor.test/",
        title="Завод датчиков",
        kind="offer",
        mode="archive",
        quotes=["Завод датчиков поставляет оборудование заказчикам в России"],
    )
    model = AsyncMock()
    model.chat_json.side_effect = [
        dict(
            items=[
                dict(
                    id=0,
                    name="Завод датчиков",
                    summary="Поставка",
                    product=1,
                    buyers=1,
                    business=1,
                    region=1,
                )
            ]
        ),
        dict(
            items=[dict(id=0, product=True, buyers=True, business=True, region=True, summary=True)]
        ),
    ]
    rec = dict(
        filename="private.pdf",
        result=dict(
            slides=[dict(number=1, text="Предприятиям в России мы поставляем промышленные датчики")]
        ),
    )
    result, proof = await d.compare(rec, P, [source], model)
    assert len(result) == 1 and not result[0]["probable"]
    assert "private.pdf" not in str(proof)


async def test_second_page_is_cited_without_mixing_sites(monkeypatch):
    x = dict(
        url="https://one.test/",
        mode="page",
        quotes=[],
        links=[("Тарифы", "https://other.test/price"), ("Цены", "https://one.test/prices")],
    )
    sentence = "Для крупных предприятий доступны годовые лицензии на готовое решение."
    reader = AsyncMock(return_value=dict(url=x["links"][1][1], pages=[sentence]))
    monkeypatch.setattr(d.industry_reader, "read", reader)
    await d.supplements([dict(doc=x)])
    reader.assert_awaited_once_with("https://one.test/prices", "one.test")
    assert x["origins"][sentence] == x["links"][1][1]
