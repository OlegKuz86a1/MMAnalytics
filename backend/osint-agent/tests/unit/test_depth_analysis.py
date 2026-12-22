from copy import deepcopy

import pytest

from osint_agent.pitchdeck import depth_chapters as depth
from osint_agent.pitchdeck import depth_facts as facts
from osint_agent.pitchdeck import depth_peers as peers
from osint_agent.pitchdeck import depth_search as search
from osint_agent.pitchdeck.reader import verified_text


def test_product_words_are_not_money():
    assert verified_text("Покрытие для защиты труб", "Protective tubing coating")
    assert not verified_text("Стоимость 12 руб.", "12 pieces")
    assert not verified_text("Стоимость 12 рублей", "12 pieces")


def test_topic_not_confidential_slide():
    quote = "датчики ускорения для станков"
    rec = dict(
        result=dict(slides=[dict(number=1, text="SecretMark " + quote + " Телефон 89991111111")])
    )
    profile = dict(
        quote=quote, brand="SecretMark", slide=1, ru="датчики ускорения", en="accelerometers"
    )
    report = dict(sector=dict(profile=profile))
    tasks, _ = search.plan(rec, report)
    assert tasks
    assert all("SecretMark" not in q and "8999" not in q for _, _, q in tasks)
    profile["ru"] = "датчики SecretMark"
    assert not search.plan(rec, report)[0]
    profile["ru"] = "датчики ускорения"
    profile["quote"] = "датчики ускорения и ещё что-то"
    assert not search.plan(rec, report)[0]
    assert not search.allowed(dict(url="https://news.vendor.ru/company"), dict(domain="vendor.ru"))


def test_ratio_is_not_achievement():
    src = dict(file="declaration", part=3)
    p = dict(unit="тыс.т", source=src, year=2020, region="регионе")
    a = dict(p, label="Прогноз продаж Atlas", values={"2019": "1", "2021": "3"})
    b = dict(p, label="Прогноз рынка", values={"2019": "4", "2021": "6"})
    field = dict(charts=[a, b], brand="Atlas")
    text = facts.implied(field)["text"]
    assert "25,0 %" in text and "50,0 %" in text and "План" in text
    b["region"] = "другой стране"
    assert not facts.implied(field)
    b["region"] = a["region"]
    b["values"]["2021"] = "0"
    assert not facts.implied(field)


def test_premium_requires_same_units_and_positive_reference():
    assert "50,0 %" in facts.premium("$150 /шт на $50 /шт выше")
    for x in ("$5 /шт на $12 /шт выше", "$150 /шт на $50 /кг выше", "$150 /шт на €50 /шт выше"):
        assert not facts.premium(x)


def test_one_trial_is_not_a_causal_effect():
    body = (
        "20 шт от края — первая группа. 11 шт от центра — вторая группа. "
        "Износ поверхности на 20 образцах без защиты — 30 %. "
        "Износ поверхности на 11 образцах с защитой — 9 %."
    )
    page = dict(number=4, text=body)
    docs = [dict(name="План", pages=[page])]
    row = facts.paired_sample(docs)
    assert row["sources"][0]["part"] == 4 and "различались" in row["text"]
    page["text"] = body.replace("9 %", "900 %")
    assert not facts.paired_sample(docs)


def test_potential_customer_is_not_a_guaranteed_purchase():
    assert not peers.buyer_segment("Для эксплуатации при комнатной температуре")
    assert not peers.buyer_segment("Guests from the petroleum industry")
    assert peers.buyer_segment("Для производственных предприятий")
    pairs = {k: [{}, {}] for k in peers.AXES}
    verdict = dict.fromkeys(peers.AXES, True)
    verdict["same"] = True
    assert peers.grade(dict(pairs=pairs), verdict)["category"] == "direct"
    for axis in peers.AXES:
        row = peers.grade(dict(pairs=pairs), {**verdict, axis: False})
        assert not row or row["category"] != "direct"


def test_binding_protects_report_and_sources():
    data = dict(version=1, revision="first")
    memo = dict(chapters=[], lead=dict(text="Уточнить сроки", sources=[]))
    base = dict(base=depth.signature(data, memo))
    record = depth.bind(base, {}, {}, {}, [])
    assert depth.current(data, memo, record)
    assert not depth.current(dict(data, version=2), memo, record)
    changed = deepcopy(record)
    changed["orders"].append(dict(text="вставка"))
    assert not depth.current(data, memo, changed)
    memo["lead"]["text"] = "Новый документ"
    assert not depth.current(data, memo, record)


@pytest.mark.asyncio
async def test_no_web_and_no_evidence(monkeypatch):
    monkeypatch.setattr(search.d.v, "credentials", lambda: {})
    memo = dict(chapters=[dict(id="market", title="Рынок", checks=[], lines=[])])
    data = dict(field_review={}, chapter_research=dict(peers={}))
    record = await depth.prepare(None, {}, [], data, memo, lambda x: None)
    assert record["stats"]["queries"] == 0 and depth.attach(data, memo, record)
    assert not memo["chapters"][0]["alternatives"]


def test_buyer_evidence_cannot_transfer_to_another_offer(monkeypatch):
    def item(category, text):
        ref = dict(url="https://vendor.ru/catalog", quote=text)
        pair = [dict(file="spec", part=3), ref]
        return dict(
            domain="vendor.ru",
            name="Vendor",
            category=category,
            pairs={"product": pair, "buyers": pair},
            text=text,
        )

    existing = item("likely", "Решение для производственных предприятий")
    other = item("likely", "На выставке присутствовали представители предприятий")
    monkeypatch.setattr(peers.peers, "comparison", lambda data, study: study["items"])
    result = peers.alternatives({}, [existing], [other])
    assert len(result) == 1 and result[0] == existing
    weak = peers.alternatives({}, [], [other])[0]
    assert weak["category"] == "technical" and "buyers" not in weak["pairs"]
    assert other["category"] == "likely"


def test_trial_and_sales_are_different():
    page = dict(
        source="vendor.ru",
        url="https://vendor.ru/tech/article",
        place="Новая установка для ГЭС",
        body="Компания провела монтаж. Опытная установка для ГЭС работает в регионе. "
        "Полевые испытания длились 90 дней.",
    )
    web = dict(topic=dict(topic="установка для ГЭС", domain="other.ru"))
    item = dict(domain="vendor.ru", pairs=dict(product=[{}, dict(quote="Установка для ГЭС")]))
    rows = peers.trial_notices(dict(items=[item]), dict(pages=[page]), web)
    assert rows[0]["status"] == "trial" and rows[0]["supplier"]
    assert rows[0]["sources"][0]["quote"] in page["body"]
    item["pairs"]["product"][1]["quote"] = "Покрытие"
    assert not peers.trial_notices(dict(items=[item]), dict(pages=[page]), web)


def test_bind_earnings_to_consecutive_years():
    a = dict(url="https://checko.ru/company/123", year=2023, revenue=200, net_profit=40)
    b = dict(a, year=2024, revenue=202, net_profit=20)
    text = facts.earnings(dict(years=[a, b]))["text"]
    assert "50,0 %" in text and "1,0 %" in text
    assert not facts.earnings(dict(years=[a, dict(b, year=2025)]))


def test_unlinked_evidence_cannot_authorize_numbers():
    q = "Фактические продажи за период составили 18 млн рублей."
    assert peers.text_ok(q, [dict(quote=q)])
    assert not peers.text_ok(q.replace("18", "81"), [dict(quote=q)])
    assert peers.select([{}], True) is None
    assert peers.select([{}], 0) is None


def test_division_name_requires_a_matching_product_site():
    item = dict(
        domain="works.ru",
        name="works.ru",
        pairs={"product": [{}, {"url": "https://lab.works.ru/one"}]},
    )
    notice = dict(
        domain="works.ru",
        supplier=True,
        sources=[dict(url="https://works.ru/news", place="Дивизион «Река» получил заказ")],
    )
    peers.vendor_identity(item, notice)
    assert item["name"] == "works.ru"
    notice["sources"][0]["place"] = "Дивизион «ЛАБ групп» получил заказ"
    peers.vendor_identity(item, notice)
    assert item["name"] == "ЛАБ групп"


def test_team_citation_keeps_seal_after_save_and_reopen():
    import json

    from osint_agent.pitchdeck import publication

    ref = dict(url="https://checko.ru/company/123", place="Реестр")
    data = dict(
        company_check=dict(profile=dict(inn="42"), registry=ref["url"]),
        officers={"42": [dict(role="Руководитель", name="Иван Петров")]},
    )
    ch = dict(
        id="team",
        title="Команда",
        checks=[],
        lines=[
            dict(
                title="Кто руководит компанией",
                text="Руководителем указан Иван Петров.",
                sources=[ref],
            )
        ],
    )
    memo = dict(chapters=[ch])
    before = deepcopy(memo)
    # The same reference can occur in two model responses and the old report.
    result = dict(passed=[dict(text="Ответ по источнику", title="Роли", number=0, sources=[ref])])
    record = depth.bind(
        dict(base=depth.signature(data, memo), computed={}, chapters=dict(team=result)),
        dict(cases=[], items=[]),
        {},
        {},
        [],
    )
    assert depth.attach(data, memo, record)
    assert "quote" not in ref
    restored = json.loads(json.dumps(record))
    assert depth.current(data, before, restored)
    assert depth.attach(data, before, restored)
    assert publication.indexed(before) == publication.indexed(memo)
