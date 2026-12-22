from pathlib import Path

import pytest

from osint_agent.pitchdeck.brief import SECTIONS, passages, read_brief
from osint_agent.pitchdeck.entities import _organization
from osint_agent.pitchdeck.extract import assess_fact, build_fact
from osint_agent.pitchdeck.layout import column_flags, sales_columns
from osint_agent.pitchdeck.models import DeckAnalysis, Metric, Slide, Verdict
from osint_agent.pitchdeck.reader import select_drafts
from osint_agent.pitchdeck.report import build_report, classify


def test_geo_and_terms():
    for value in (
        "Russia",
        "Saint-Petersburg",
        "БЛИЖНИЙ ВОСТОК",
        "Москва",
        "Human Resources",
        "LTV",
    ):
        assert not _organization(value)
    assert _organization("Яндекс")


@pytest.mark.parametrize("verdict", [Verdict.wrong, Verdict.unsure])
def test_bad_verdict_overrides_numeric_match(verdict):
    slide = Slide(number=1, text="Подписаны контракты на 42 млн рублей в прошлом году.")
    f = build_fact(
        dict(metric="revenue", value="42", label="Подписаны контракты"), 1, 1, slide.text
    )
    f.verdict = verdict
    assess_fact(f, slide.text)
    assert f.needs_review
    classify(f, slide)
    assert f.metric == Metric.revenue and f.needs_review and f.review_note
    from osint_agent.pitchdeck.report import highlights

    assert not highlights([f], [slide], [])


def test_sales_have_separate_units_and_totals():
    words = []

    def add(text, x, y):
        words.append(dict(text=text, x0=x, x1=x + 10, top=y))

    for j, title in enumerate(["Подписаны контракты", "Согласование решения"]):
        x = j * 200
        for n, w in enumerate(title.split()):
            add(w, x + 80 + n * 30, 10)
        for i, name in enumerate(["Альфа", "Бета", "Гамма"]):
            add(name, x + 30, 30 + i * 20)
            add(str(i + 1), x + 130, 30 + i * 20)
            add("млн", x + 145, 30 + i * 20)
            add("р", x + 160, 30 + i * 20)
        add("5" if j else "~7", x + 80, 100)
        add("млн", x + 100, 100)
        add("руб", x + 115, 100)
    checks = sales_columns(words, 2)
    assert [c["calculated"] for c in checks] == ["6", "6"]
    flags = column_flags(checks)
    assert len(flags) == 1 and "Согласование" in flags[0].detail
    assert sales_columns(words[:5], 2) == []


def test_citation_guards():
    source = passages([Slide(number=22, text="Платформа обрабатывает запросы клиентов.")])
    base = {"field": "product", "text": "Платформа обрабатывает запросы клиентов.", "source": 1}
    draft = list(
        select_drafts(
            [base, dict(base, source=55), dict(base, text="Выручка компании достигла 999 рублей.")],
            source,
            SECTIONS,
        )
    )
    assert len(draft) == 1 and draft[0][1]["part"] == 22


class Reader:
    async def chat_json(self, prompt, **kwargs):
        if "accepted" in kwargs["schema"]["properties"]:
            return {"accepted": [1]}
        if "1" in kwargs["schema"]["properties"]:
            return {"1": "supported"}
        if "items" in kwargs["schema"]["properties"]:
            return {
                "items": [
                    {
                        "field": "product",
                        "text": "Платформа обрабатывает запросы клиентов.",
                        "source": 1,
                        "question": "Какова стоимость заказа?",
                    }
                ]
            }
        return {}


@pytest.mark.asyncio
async def test_scan_report_and_no_loss_of_late_slides():
    slides = [
        Slide(
            number=22,
            text="Платформа обрабатывает запросы клиентов. Комиссия платформы с продаж ~8%",
            ocr_used=True,
        )
    ]
    insights, _ = await read_brief(Reader(), slides)
    assert insights[0].slide == 22 and insights[0].ocr
    commission = build_fact(
        dict(metric="commission", label="Комиссия", value="8", unit="%"), 22, 1, slides[0].text
    )
    commission.verdict = Verdict.correct
    deck = await build_report(
        DeckAnalysis(slides=slides, facts=[commission]), Path("demo.pptx"), Reader()
    )
    assert deck.summary.generated_by == "llm" and deck.insights[0].slide == 22
    assert deck.highlights and deck.facts[0].needs_review
    assert deck.facts[0].metric == Metric.commission
    assert deck.report_version == 2


@pytest.mark.asyncio
async def test_failed_judge_never_publishes_claims():
    class Judge(Reader):
        async def chat_json(self, prompt, **kwargs):
            if "accepted" in kwargs["schema"]["properties"]:
                return {"accepted": []}
            return await super().chat_json(prompt, **kwargs)

    assert (
        await read_brief(
            Judge(), [Slide(number=1, text="Платформа обрабатывает запросы клиентов.")]
        )
    )[0] == []


def test_scan_flags_find_financial_tables_not_just_gmv():
    from osint_agent.pitchdeck.report import _scan_flags

    nums = " ".join(str(i) for i in range(20))
    slides = [
        Slide(number=2, text="Project CF & Financial CF " + nums, ocr_used=True),
        Slide(number=3, text="GMV " + nums, ocr_used=True),
        Slide(number=4, text="GMV " + nums),
    ]
    assert _scan_flags(slides)[0].slides == [2, 3]


@pytest.mark.parametrize(
    "claim,quote",
    [
        ("Производство датчиков давления", "Продажа датчиков для производства"),
        ("Продукт запатентован", "Подана заявка на патент"),
        ("Компания производит приборы", "Закупка приборов для производства."),
        ("Компания производит приборы", "Компания не производит приборы."),
    ],
)
async def test_review_veto_cannot_be_undone(claim, quote):
    from unittest.mock import AsyncMock

    c = AsyncMock(model="test")
    c.chat_json.side_effect = [
        {"items": [dict(field="product", source=1, text=claim)]},
        {"accepted": [1]},
        {"1": "unsupported"},
    ]
    slides = [Slide(number=1, text=quote + " Комиссия платформы с продаж ~8%")]
    r = await build_report(DeckAnalysis(slides=slides), Path("demo.pptx"), c)
    assert quote in c.chat_json.await_args.args[0]
    assert not r.insights and not r.facts and not r.highlights
    assert r.summary.generated_by == "template"
