from copy import deepcopy

import pytest

from osint_agent.pitchdeck import depth_chapters, independent_sources
from osint_agent.pitchdeck import trade_claims as claims
from osint_agent.pitchdeck import trade_review as review
from osint_agent.pitchdeck import trade_search as search

PROFILE = dict(brand="Orion", domain="orion.ru", topic="датчики ускорения", en="accelerometers")
BUYER = "АО «Вектор»"
SOLD = "Orion поставил 18 датчиков для АО «Вектор» в 2024 году."
VERDICT = dict(matched=True, exact=True, partial=False, outside=True)


def event(kind="delivered", text=SOLD):
    src = dict(
        url="https://operator.ru/news/123", quote=text, retrieved="original", place="Новости"
    )
    return dict(kind=kind, buyer=BUYER, text=text, sources=[src], role="buyer")


def test_confirm_exact_only():
    card = event()
    assert claims.grade(SOLD, card, VERDICT, PROFILE) == "confirmed"
    for altered in ("18", "Вектор", "2024"):
        changed = SOLD.replace(altered, "Дельта" if altered == "Вектор" else "19")
        assert claims.grade(changed, card, VERDICT, PROFILE) != "confirmed"
    assert claims.grade(SOLD, card, dict(VERDICT, outside=False), PROFILE) == "insufficient"
    card["sources"][0]["url"] = "https://shop.orion.ru/page"
    assert claims.grade(SOLD, card, VERDICT, PROFILE) == "insufficient"


@pytest.mark.parametrize("kind", ["award", "trial", "requirement", "use"])
def test_buyer_context_is_not_receipt(kind):
    card = event(kind, "У АО «Вектор» прошли испытания Orion.")
    assert claims.grade(SOLD, card, VERDICT, PROFILE) == "context"
    assert claims.grade(SOLD, dict(card, role="peer"), VERDICT, PROFILE) == "insufficient"
    card["sources"][0]["retrieved"] = "index"
    assert claims.grade(SOLD, card, VERDICT, PROFILE) == "insufficient"


def test_public_search_and_aliases():
    web = dict(
        topic=dict(PROFILE, quote="Компания Секрет 79001234567", brand="Секрет"),
        pages=[dict(body="Orion MX42 установлен на заводе.", url="https://operator.ru/x")],
    )
    tasks = search.plan(web, [])
    assert any("MX42" in q for _, _, q in tasks)
    assert all("Секрет" not in q and "7900" not in q for _, _, q in tasks)
    assert search.delivery_plan(PROFILE, [event()], [])
    assert not search.delivery_plan(PROFILE, [dict(event(), buyer="АО «Альфа»")], [])
    q = event()
    q["sources"][0]["retrieved"] = "index"
    assert not search.delivery_plan(PROFILE, [q], [])


def test_wrong_product_and_planned_shipment_are_not_deliveries():
    card = event()
    raw = dict(card, refs=[1])
    assert review.accept(raw, card["sources"])
    for q in (
        "Orion поставит 18 датчиков для АО «Вектор» в 2024 году.",
        "Orion не поставил 18 датчиков для АО «Вектор» в 2024 году.",
        "Orion поставил 17 датчиков для АО «Вектор» в 2024 году.",
        "Orion поставил 18 датчиков для АО «Другой» в 2024 году.",
        SOLD + " Это пилот.",
    ):
        assert not review.accept(raw, event(text=q)["sources"])
    assert not review.accept(dict(raw, refs=[0]), card["sources"])
    assert not review.accept(dict(raw, kind="paid"), card["sources"])


def test_publish_requires_exact_same_claims():
    data = dict(claim_check=dict(items=[dict(claim=SOLD, refs=[dict(file="one", part=2)])]))
    row = event("trial", "АО «Вектор» провело испытания датчиков Orion в 2024 году.")
    link = claims.bind(data, [], [row], {"c0_0": "context"}, {})
    ch = dict(id="traction", lines=[])
    claims.insert(ch, data, link)
    assert ch["lines"][0]["sources"][-1]["part"] == 2
    assert "испытания" in ch["lines"][0]["text"].lower()
    ch["lines"] = []
    claims.insert(ch, dict(claim_check={}), link)
    assert not ch["lines"]


def test_sealed_comparisons_and_deduplication():
    data = dict(version=1)
    memo = dict(chapters=[])
    original = dict(base=depth_chapters.signature(data, memo), seal="", stats={})
    checked = claims.seal(original, dict(stats={}, events=[event()]))
    assert depth_chapters.current(data, memo, checked)
    bad = deepcopy(checked)
    bad["trade"]["events"][0]["text"] += "Оплачено."
    assert not depth_chapters.current(data, memo, bad)
    assert len(search.corpus(dict(pages=2 * [dict(url="https://example.org/a", body=SOLD)]))) == 1


@pytest.mark.asyncio
async def test_failure_falls_back_but_an_empty_search_is_kept(monkeypatch):
    attempts = []

    async def fetch(c, keys, lang, q):
        attempts.append((q, lang))
        return dict(status="error" if lang == "ru" and q == "failed" else "ok", items=[])

    monkeypatch.setattr(independent_sources.deep, "fetch", fetch)
    monkeypatch.setattr(independent_sources.verification, "search_proxy", lambda: None)
    keys = {"TAVILY_API_KEY": "test", "EXA_API_KEY": "test"}
    result = await independent_sources.request(
        [("buyer", "ru", "empty"), ("buyer", "ru", "failed")], keys
    )
    assert len(result) == 2
    assert attempts == [("empty", "ru"), ("failed", "ru"), ("failed", "ru_exa")]


def test_receipt_not_rebound_to_same_named_customer_or_other_scale():
    card = event()
    for claim in (
        SOLD.replace("Вектор", "Вектор-Север"),
        SOLD.replace("18", "18 тыс."),
        SOLD.replace("поставил", "оплатил"),
        SOLD.replace("датчиков", "комплектов"),
        SOLD.replace("датчиков", "датчиков MX44"),
    ):
        assert claims.grade(claim, card, VERDICT, PROFILE) != "confirmed"


def test_offer_search_requires_public_names_and_bound_host():
    page = dict(
        url="https://vendor.ru/catalog", quote="Датчики ускорения для станков", place="Каталог"
    )
    row = dict(
        name="Закрытая марка", domain="vendor.ru", pairs=dict(product=[{}, page]), category="likely"
    )
    assert not search.delivery_plan(PROFILE, [], [row])
    row["name"] = "Датчики"
    assert search.delivery_plan(PROFILE, [], [row])
    row["domain"] = "other.ru"
    assert not search.delivery_plan(PROFILE, [], [row])


@pytest.mark.asyncio
async def test_second_pass_ignores_duplicate_and_trial(monkeypatch):
    x = dict(url="https://operator.ru/case", body=SOLD)
    other = dict(url="https://journal.ru/report", body="Испытания датчиков Orion завершены.")

    async def forbidden(*args, **kwargs):
        pytest.fail("No delivery to assess")

    monkeypatch.setattr(review, "originals", forbidden)
    assert not await review.additional_deliveries(
        None, dict(topic=PROFILE), [x], [x, other], [], print
    )


def test_multi_year_total_is_not_a_repeat_order_or_recurring_payment():
    src = dict(file="Пример", part=7, quote="За три года отгружено 50 изделий.")
    row = dict(text="Отгрузки за три года носили повторяющийся характер.", sources=[src])
    risk = dict(text="Объём подтверждает серийные поставки.", sources=[src])
    gap = dict(text="Объём не подтверждает серийные поставки.", sources=[src])
    memo = dict(risks=[risk, gap], chapters=[dict(id="business", lines=[], checks=[row])])
    claims.consistency(memo)
    assert row["missing"] and not row["sources"]
    assert "одному договору" in risk["text"]
    assert "не подтверждает" in gap["text"]


def test_keep_independent_repeat_order():
    src = dict(
        url="https://buyer.ru/contract", quote="В 2023 году покупатель оформил повторный заказ."
    )
    row = dict(text="Подтверждён повторный заказ.", sources=[src])
    memo = dict(chapters=[dict(id="business", lines=[], checks=[row])])
    claims.consistency(memo)
    assert row["text"] == "Подтверждён повторный заказ."
