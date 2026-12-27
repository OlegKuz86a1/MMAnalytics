"""Synthetic data only. No model or internet access."""

import json
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import product_tracks as tracks
from osint_agent.pitchdeck import report_schedule as schedule
from osint_agent.pitchdeck import section_review as review


@pytest.fixture(autouse=True)
def experiment(monkeypatch):
    for flag in ("STABLE", "CONTINUITY", "FOCUSED", "LEDGER", "PRODUCTS"):
        monkeypatch.setenv("MMA_REPORT_" + flag, "1")
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v3")
    for flag in ("MMA_DEMO_SPACE", "MMA_WORKSPACE_ENABLED"):
        monkeypatch.delenv(flag, raising=False)


def test_local_only(monkeypatch):
    assert schedule.products()
    monkeypatch.setenv("MMA_DEMO_SPACE", "1")
    assert not schedule.products()
    monkeypatch.delenv("MMA_DEMO_SPACE")
    monkeypatch.setattr(schedule.analysis_profile, "cloud", lambda: True)
    assert not schedule.products()


def source():
    rows = [
        dict(ru="датчики давления", en="pressure sensors", slide=1,
             quote="Производим датчики давления для гидравлики."),
        dict(ru="регуляторы температуры", en="temperature controllers", slide=2,
             quote="Поставляем регуляторы температуры в сборе."),
    ]
    pages = {"1": "Тестбренд " + rows[0]["quote"], "2": rows[1]["quote"]}
    return dict(brand="Тестбренд", domain="testbrand.ru"), pages, rows


def test_reject_ungrounded_competitors_and_duplicate_categories():
    profile, pages, rows = source()
    pages["3"] = "Конкуренты " + pages["2"]
    raw = dict(items=[rows[0], rows[0], dict(rows[1], slide=3), dict(rows[1], quote="Чужой текст")])
    selected = tracks.products(profile, pages, raw)
    assert [r["ru"] for r in selected] == [rows[0]["ru"]]
    assert len(tracks.products(profile, pages, dict(items=rows))) == 2


async def test_two_queries_per_product_isolated_judgments(monkeypatch):
    profile, pages, rows = source()
    rec = dict(filename="Тест.pdf", result=dict(
        slides=[dict(number=int(k), text=v) for k, v in pages.items()]))
    query = AsyncMock(side_effect=[dict(items=rows), {"0": [1], "1": [2]}])
    lookup = AsyncMock(return_value=[("offer", {"status": "ok"})])

    async def read(topic, profile, answers, prior):
        url = "https://sensors.ru/prod" if topic.ru == rows[0]["ru"] else "https://control.ru/prod"
        text = f"Поставляем {topic.ru} с гарантией и доставкой."
        return [dict(kind="offer", url=x, quotes=[text], title=topic.ru)
                for x in ("https://testbrand.ru/prod", url)]

    monkeypatch.setattr(tracks.u, "query", query)
    monkeypatch.setattr(tracks.d, "lookup", lookup)
    monkeypatch.setattr(tracks.d, "read_public", read)
    res = await tracks.research(rec, None, profile, {})
    assert lookup.await_count == 2
    for call in lookup.await_args_list:
        assert [x[1] for x in call.args[2]] == ["ru", "en"]
        assert "Тестбренд" not in str(call.args[2])
    lines = list(tracks.lines(res))
    assert [x["sources"][0]["part"] for x in lines] == [1, 2]
    assert [x["sources"][1]["place"] for x in lines] == ["sensors.ru", "control.ru"]
    assert all(x["lead_only"] for x in lines)


async def test_cross_product_reference_is_not_a_match(monkeypatch):
    _, _, rows = source()
    monkeypatch.setattr(tracks.u, "query", AsyncMock(return_value={"0": [2], "1": [2]}))
    one, two = dict(quote="первый"), dict(quote="второй")
    assert await tracks.match(None, rows, [[one], [two]]) == {1: [two]}


def test_amount_bound_to_same_scale_and_sign():
    assert review.supported("Объём 3,5 млн", ["Объём 3.5 миллиона рублей"])
    assert not review.supported("Прибыль 2 млн", ["Убыток −2 млн руб."])
    assert not review.supported("Рынок 5 млрд", ["Рынок 5 млн", "Экспорт 8 млрд"])
    assert not review.supported("Рост 7%", ["В 7 регионах рост на 11%"])
    assert not review.supported("SAM 8 млн", ["TAM 8 млн и SAM 5 млн"])
    assert review.supported("Доля 2,5 %", ["Доля 2.5%"])


async def test_grouped_decisions_share_evidence_but_not_votes(monkeypatch):
    shared = ("Слайд", "Заявление", "Общая цитата")
    claims = {k: dict(question=k, text="Заявление", sources=[shared])
              for k in ("team.c1", "finance.c1")}
    expected = {"team.c1": True, "finance.c1": False}
    ask = AsyncMock(return_value=expected)
    monkeypatch.setattr(review.u, "query", ask)
    assert await review.assess(None, "Методика", dict(team="", finance=""), claims, {}) == expected
    assert ask.await_count == 1
    assert ask.await_args.args[1].count(shared[2]) == 1
    assert json.dumps(claims)


async def test_partial_votes_need_fresh_review(monkeypatch):
    claims = {k: dict(question=k, text="Вывод", sources=[("Файл", "Статус", "Цитата")])
              for k in ("team.c1", "finance.c1")}
    ask = AsyncMock(side_effect=[{"team.c1": True}, {"team.c1": False}, {"finance.c1": 1}])
    monkeypatch.setattr(review.u, "query", ask)
    result = await review.assess(None, "Методика", dict(team="", finance=""), claims, {})
    assert result == {"team.c1": False, "finance.c1": False}
    assert ask.await_count == 3


def test_descriptive_suffix_does_not_change_category():
    profile, pages, _ = source()
    sentence = "Датчики давления, выполненные в защищённом корпусе."
    pages["3"] = sentence
    raw = dict(items=[dict(ru="датчики давления, выполненные в", en="pressure sensors with",
                           slide=3, quote=sentence)])
    result = tracks.products(profile, pages, raw)
    assert result[0]["ru"] == "датчики давления" and result[0]["ru_only"]
    assert tracks.products(profile, pages, dict(items=123)) == []


async def test_declared_lineup_recovers_only_supported_headings(monkeypatch):
    profile, pages, rows = source()
    pages["2"] = "Два ключевых продукта. " + pages["2"]
    rec = dict(filename="Тест.pdf", result=dict(
        slides=[dict(number=int(k), text=v) for k, v in pages.items()]))
    query = AsyncMock(side_effect=[dict(items=rows[:1]), dict(items=rows)])
    lookup = AsyncMock(side_effect=[[], None])
    monkeypatch.setattr(tracks.u, "query", query)
    monkeypatch.setattr(tracks, "find", lookup)
    result = await tracks.research(rec, None, profile, {})
    assert query.await_count == 2 and lookup.await_count == 2
    assert [r["complete"] for r in result] == [True, False]
    assert all(not r["candidates"] for r in result)


def test_partial_note_does_not_erase_a_checked_answer():
    from osint_agent.pitchdeck import depth_chapters

    row = dict(text="Покупатели заказывают датчики.", status="По данным проекта",
               sources=[dict(file="Тест.pdf", part=2, quote="Заказчики датчиков")])
    chapter = dict(id="problem", checks=[dict(row)])
    data = dict(chapter_research=dict(approved={"problem.c0": row},
                                      verification=dict(decisions={"problem.c0": "yes"}),
                                      cross=dict(conflicts=[])),
                claim_check=dict(items=[dict(claim="потенциальные заказчики",
                                             refs=[dict(file="Тест.pdf", part=3)])]))
    depth_chapters.observations(chapter, data, dict(computed={}, keep_verified=True))
    assert chapter["checks"][0] == row


async def test_group_reviewer_uses_real_draft_schema(monkeypatch):
    from osint_agent.pitchdeck import chapter_research as chapters

    claim = "Прибор контролирует давление при бурении."
    pool = {4: dict(kind="deck", status="declared", text=claim, sources=[])}
    data = dict(underwriting=dict(sections={}))
    query = AsyncMock(return_value=dict(c0=dict(text=claim, refs=[4])))
    monkeypatch.setattr(chapters.u, "query", query)
    draft = await chapters.study(None, "product", data, pool, defer=True)
    assert list(draft["submitted"]) == ["c0"]
    assert draft["submitted"]["c0"]["sources"][0][2] == claim


async def test_itemized_headings_need_local_ownership_vote(monkeypatch):
    profile, _, _ = source()
    text = ("Тестбренд. Датчики давления (ДД) • Разработка и производство. "
            "Регуляторы температуры (ТР) • Предлагаем к поставке. "
            "Системы управления (СУ) • Возможное направление развития.")
    pages = {"1": text}
    assert tracks.catalog_labels({"1": "Датчики давления (ДД)"}) == []
    assert tracks.catalog_labels({"1": "Датчики давления (КД) Регуляторы температуры (РТ)"}) == []
    assert len(tracks.catalog_labels(pages)) == 3
    query = AsyncMock(return_value={
        "0": dict(own=True, en="pressure sensors"),
        "1": dict(own=True, en="temperature controllers"),
        "2": dict(own=False, en="control systems"),
    })
    monkeypatch.setattr(tracks.u, "query", query)
    monkeypatch.setattr(tracks, "find", AsyncMock(return_value=[]))
    rec = dict(filename="Тест.pdf", result=dict(slides=[dict(number=1, text=text)]))
    rows = await tracks.research(rec, None, profile, {})
    assert query.await_count == 1
    assert [r["product"] for r in rows] == ["датчики давления", "регуляторы температуры"]
    assert all(r["source"]["quote"] in text for r in rows)
