from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import buyer_review as b
from osint_agent.pitchdeck import buyer_sources as s


def test_annual_requires_explicit_licence_tier():
    price = "9 600 ₽ за лицензию в год, от 10 до 40 лицензий"
    assert "96 000 ₽" in b.annual(price)
    assert "384 000 ₽" in b.annual(price)
    assert not b.annual("от " + price)
    assert not b.annual(price + " и 10 ₽")
    assert not b.annual(price.replace("год", "месяц"))
    assert not b.annual(price.replace("40", "9"))
    assert not b.annual("100 000 ₽ за всё")


def record(j=1, day="2025-01-02", buyer="1234567890", status="verified"):
    reg = str(j).zfill(19)
    return dict(
        reg=reg,
        law="44",
        url="https://zakupki.gov.ru/contract?reestrNumber=" + reg,
        date=day,
        inn="1234567891",
        name="Исполнитель",
        buyer=buyer,
        status=status,
        related=True,
        product="Поставка техники",
    )


def test_only_repeat_for_same_pair_and_distinct_dates():
    first = record()
    other = record(2, day="2026-02-01")

    def repeated(item):
        return b.registry(dict(procurement=dict(items=[first, item])))[1]

    assert len(repeated(other)[0]["refs"]) == 2
    for changes in (
        dict(buyer="1234567899"),
        dict(inn="1234567894"),
        dict(related=False),
        dict(status="pointer"),
        dict(reg=first["reg"]),
        dict(date=first["date"]),
        dict(url="https://invalid.org"),
    ):
        assert not repeated(dict(other, **changes))


def test_order_not_a_unit_price_or_reason():
    e = dict(
        record(),
        kind="product",
        amount="6600.59 RUB",
        quote="Десять единиц",
        multiple=True,
        spec=dict(
            url="https://zakupki.gov.ru/file",
            facts=[dict(label="Техническое требование", place="п.1", quote="Точность 1%")],
        ),
    )
    costs, repeats, terms = b.registry(
        dict(market_contracts=dict(entries=[e, e, dict(e, kind="related")]))
    )
    assert not repeats and len(costs) == len(terms) == 1
    assert "6 600,59 ₽" in costs[0]["title"] and terms[0]["kind"] == "requirement"


def test_private_data_not_sent_in_followup():
    item = dict(
        origin="deck",
        source=dict(file="A.pdf", quote="ЗАВОД внедрил продукт"),
        kind="use",
        buyer="ЗАВОД",
        person=0,
    )
    result = dict(found=[item], people=[dict(host="vendor.ru")])
    assert not list(s.followups(result))
    item.update(origin="external")
    item["source"]["url"] = "https://industry.ru/news"
    assert len(list(s.followups(result))) == 1
    item["buyer"] = "OTHER"
    assert not list(s.followups(result))
    assert not s.jobs(result["people"], "user@example.com")


def test_claim_label_limited_to_source():
    def extract(text):
        return b.document_claim([dict(name="A.pdf", pages=[dict(number=1, ocr=True, text=text)])])

    assert not extract("Пока не подписаны контракты с клиентами")
    x = extract("Подписаны контракты Согласование решения 850 млн руб.")
    assert x["kind"] == "claim" and "850" not in x["refs"][0]["quote"]


@pytest.mark.asyncio
async def test_bad_ref_and_bad_buyer():
    g = dict(
        person=0,
        key="case",
        origin="external",
        picks=[("Кейс", dict(quote="АО Завод внедрило оборудование"))],
    )
    for n, buyer in [(True, "Завод"), (2, "Завод"), (1, "Другая компания")]:
        model = AsyncMock(
            chat_json=AsyncMock(
                side_effect=[
                    dict(items=[dict(id=1, ref=n, kind="use")]),
                    dict(items=[dict(id=1, ok=True, buyer=buyer)]),
                ]
            )
        )
        items, _ = await b.judge([dict(name="Фирма", host="firm.ru")], [g], "оборудование", model)
        assert not items


@pytest.mark.parametrize(
    "kind,text",
    [
        ("price", "Комиссия водителя 300 ₽"),
        ("use", "Завод планирует пилотный проект внедрения"),
        ("use", "Завод внедрил прототип"),
        ("why", "Завод получил результат быстро"),
        ("why", "Завод выбрал предложение"),
    ],
)
def test_weak_evidence_rejected(kind, text):
    assert not b.public_card(
        dict(kind=kind, origin="vendor", source=dict(quote=text), buyer="Завод"),
        dict(name="А", role="Поставщик"),
    )


@pytest.mark.asyncio
async def test_no_web_keeps_orders(monkeypatch):
    monkeypatch.setattr(s, "collect", AsyncMock(return_value=None))
    monkeypatch.setattr(
        s, "follow", AsyncMock(return_value=dict(requests=0, responses=0, pages=[]))
    )
    e = dict(record(), quote="Приборы", kind="product", amount="100 RUB")
    data = await b.analyze(
        {}, dict(topic="прибор", market_contracts=dict(entries=[e])), [], None, lambda _: None
    )
    assert data["orders"] == 1 and not data["complete"]
    assert not data["uses"] and not data["motives"]


@pytest.mark.asyncio
async def test_no_false_second_site():
    x = dict(
        person=0,
        kind="use",
        origin="external",
        buyer="Завод",
        source=dict(url="https://press.ru/story", quote="Завод запустил установку от Helm"),
    )
    result = dict(people=[dict(host="helm.ru", name="Проект")], found=[x])
    doc = dict(
        buyer="Завод",
        host="helm.ru",
        url="https://www.press.ru/news",
        sha="123",
        pages=["Завод использует оборудование компании Helm на новой площадке"],
    )
    assert not b.witness_candidates(result, dict(pages=[doc]))
    doc["url"] = "https://other.ru/article"
    model = AsyncMock(chat_json=AsyncMock(return_value=dict(items=[dict(id=1, same=False)])))
    await b.corroborate(result, dict(pages=[doc]), model)
    assert model.chat_json.await_count == 1 and "also" not in x
