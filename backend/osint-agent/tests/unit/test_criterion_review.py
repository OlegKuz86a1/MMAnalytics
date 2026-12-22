"""Synthetic evidence only. A citation is not automatically an answer."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import chapter_research as chapters
from osint_agent.pitchdeck import criterion_review as cr
from osint_agent.pitchdeck import peer_review as pr


def test_exact_spans_require_the_same_page_and_the_whole_number():
    q = "Команда запрашивает 37 млн на доработку продукта."
    pool = {3: q, 4: "Данные о потребности в деньгах отсутствуют."}

    def extract(i, text=q):
        return cr.evidence("deal.c1", dict(source=i, quote=text), pool, chapters)

    assert extract(3, q.replace(" млн", " \nмлн"))["quote"] == q
    assert not extract(True)
    assert not extract(4)
    assert not extract(3, q.replace("37", "73"))
    assert not extract(3, q.replace("млн", "млн рублей"))
    assert not extract(3, q[q.index("7") :])


@pytest.mark.parametrize(
    "code,text",
    [
        ("finance.c2", "План производства 15 тыс. тонн, прогноз 13 тыс. тонн. Это не выручка."),
        ("finance.c3", "Прогноз производства на предприятии на основе расчёта мощности."),
        ("business.c6", "Общий бюджет инвестиций 12 млн рублей."),
        ("deal.c5", "Партнёрство и интеграция технологий с заказчиком."),
        ("traction.c5", "В расчёте нет некоторых регионов продаж."),
        ("product.c4", "Штатная численность составляет 16 человек."),
        ("solution.c6", "Применение новой функции в режиме онлайн."),
        ("problem.c3", "Намечена оптимизация производственного процесса."),
    ],
)
def test_presence_of_source_is_not_support(code, text):
    assert not cr.answers_question(code, text)


def test_declared_amount_cannot_replace_observed_revenue_or_change_grade():
    q = "Команда привлекает 37 млн на запуск производства."
    ref = dict(file="deck.pdf", part=7, quote=q)
    row = dict(id=2, kind="deck", text=q, sources=[ref])
    audit = dict(
        decisions={}, candidates={"deal.c1": dict(quote=q, source=2)}, accepted={"deal.c1": "yes"}
    )
    items = {}
    cr.apply(items, [row], audit)
    assert items["deal.c1"]["sources"] == [ref]
    assert items["deal.c1"]["status"] == "Заявление команды"
    result = {}
    cr.apply(result, [dict(row, text="Чужой текст")], audit)
    assert not result
    cr.apply(result, [row], dict(audit, accepted={"deal.c1": "reject"}))
    assert not result


def test_survey_boundaries_and_no_unlabelled_percentage_table():
    source = "Результаты опроса\n21%\nПокупатели тратят время на ручной поиск данных\n43%\nСотрудникам не хватает надёжной информации о продукции"
    obs = cr.survey_rows([dict(kind="deck", id=4, text=source)])
    assert len(obs) == 2 and "43%" not in obs[1]["quote"]
    assert obs[2]["quote"].startswith("43%") and obs[2]["source"] == 4
    assert not cr.survey_rows([dict(kind="deck", id=4, text="Доли компании\n21%\n24%\n20%")])


def peer():
    refs = dict(
        product="Прибор для контроля расхода воды GammaX.",
        buyers="Заказчики GammaX — предприятия промышленного сектора.",
        region="Прибор GammaX установлен в России на водозаборах.",
        business="Поставка оборудования GammaX по договору.",
        deployment="Завод «Север» внедрил прибор GammaX.",
    )
    pairs = {
        k: [
            dict(file="spec.pdf", part=2, quote=v) if k != "deployment" else {},
            dict(url="https://devices.example/catalog", quote=v, place="GammaX"),
        ]
        for k, v in refs.items()
    }
    return dict(
        name="GammaX",
        domain="devices.example",
        text=refs["product"],
        pairs=pairs,
        category="direct",
    )


def level(h):
    rows = pr.comparison({}, dict(items=[h]))
    return rows[0]["category"] if rows else None


def test_direct_requires_all_five_and_a_real_use():
    hit = peer()
    assert level(hit) == "direct"
    for axis in hit["pairs"]:
        other = deepcopy(hit)
        del other["pairs"][axis]
        assert level(other) != "direct"
    hit["pairs"]["deployment"][1]["quote"] = "Пилот GammaX планируется на осень."
    assert level(hit) == "likely"


def test_reject_foreign_domain_and_publisher_false_positive():
    hit = peer()
    hit["pairs"]["product"][1]["url"] = "https://other.example/sales"
    assert level(hit) is None
    for host in ("tadviser.ru", "cyberleninka.ru"):
        assert not pr.supplier_url(dict(url="https://" + host + "/project"), {})
    assert not pr.supplier_url(
        dict(url="https://devices.example/product"), {"domain": "devices.example"}
    )


def test_do_not_mix_products_or_count_an_office_as_sales():
    h = peer()
    second = dict(url="https://devices.example/news", place="BetaY", quote="Завод внедрил BetaY.")
    h["pairs"]["deployment"][1] = second
    assert level(h) == "likely"
    h["pairs"]["region"][1]["quote"] = "Офис в России, доступна доставка."
    h["pairs"]["business"][1]["quote"] = "Аренда вместо продажи в будущем."
    row = pr.comparison({}, dict(items=[h]))[0]
    assert "region" not in row["pairs"] and "deployment" not in row["pairs"]


def test_mixed_commercial_data_never_produces_a_direct_match():
    item = peer()
    same = dict(
        domain=item["domain"],
        name="Other",
        status="review",
        source=item["pairs"]["product"][1],
        evidence=[dict(k="region", state="different")],
    )
    result = pr.comparison(
        dict(intelligence=dict(commercial=dict(items=[same]))), dict(items=[item])
    )
    assert len(result) == 1 and result[0]["category"] == "technical"


@pytest.mark.asyncio
async def test_recheck_requires_valid_original_packet(monkeypatch):
    prior = dict(chapters={}, digest="changed")
    monkeypatch.setattr(chapters, "current", lambda data: prior)
    check = AsyncMock()
    monkeypatch.setattr(chapters, "finish", check)
    with pytest.raises(ValueError, match="Source collection"):
        await chapters.recheck(None, [], {}, {}, lambda message: None, dict(_prior_study={}))
    check.assert_not_awaited()


def test_unbound_implication_not_displayed():
    q = "Проект выпускает датчики влажности."
    row = dict(id=4, kind="deck", text=q, sources=[dict(file="doc.pdf", part=4, quote=q)])
    output = {}
    cr.expose(
        output,
        [row],
        dict(
            insights={
                "product": dict(refs=[4], text=q, sources=[dict(file="doc.pdf", part=3, quote=q)])
            }
        ),
    )
    assert not output
