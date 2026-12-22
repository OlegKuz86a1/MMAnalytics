from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import eis_market
from osint_agent.pitchdeck import technical_match as tm
from osint_agent.pitchdeck import technical_profile as tp
from osint_agent.pitchdeck import technical_sources as ts

QUOTE = "Диаметр корпуса датчика 100 мм"
ROW = dict(kind="product", quote="Датчик давления")
FACT = dict(quote=QUOTE, place="стр. 1", label="Параметр", fit=dict(status="missing"))
SOURCE = dict(quote=QUOTE, place="стр. 4", ocr=False, part=4, file="deck.pdf")
CARD = dict(kind="spec", scope="project", source=SOURCE, model="", relation="Продукт проекта")
DOCS = [
    dict(
        name="deck.pdf",
        pages=[
            dict(number=4, text=QUOTE),
            dict(number=9, text="Конкурентный анализ. Диаметр 150 мм"),
        ],
    )
]


def test_contiguous_quotes_and_model():
    def read(q, **extra):
        return tp.parse(
            {"items": [dict(id=1, kind="spec", model="ABC", quote=q)]}, [dict(SOURCE, **extra)]
        )

    assert not read("Диаметр корпуса датчика 10")
    assert not read("Диаметр корпуса датчика 150 мм")
    assert not read("Диаметр корпуса датчика 100 мм", quote="Диаметр корпуса датчика 100 мм2")
    assert read(QUOTE)[0]["model"] == ""
    assert not read(QUOTE + " [...] заявка", quote=QUOTE + " [...] заявка")
    assert read(QUOTE, copy=True, heading="## ABC – ПРИБОР Типовой лист ABC-74")[0][
        "model"
    ].endswith("ABC-74")
    assert not read("Модели RX-1 и AX-35 включены", quote="Модели RX-1 и AX-35 включены")


def test_extra_file_and_ambiguous_page():
    other = dict(
        name="samples.docx", pages=[dict(number=3, text="Таблица 1\nДиаметр корпуса датчика 80 мм")]
    )
    local, site = tp.pool([*DOCS, other], [], "Датчик", [])
    assert not site
    assert {(x["file"], x["part"]) for x in local} == {("deck.pdf", 4), ("samples.docx", 3)}


@pytest.mark.asyncio
async def test_public_scope_and_fallback(monkeypatch):
    host = "company.example"
    results = [
        dict(
            provider="tavily_search",
            items=[
                dict(url="https://company.example.evil.org/", passage="мусор" * 100),
                dict(url="https://company.example/login?action=delete", passage="мусор" * 100),
                dict(url="https://company.example/tech", passage=QUOTE * 10),
            ],
        )
    ]
    get = AsyncMock(return_value=dict(status="unavailable"))
    monkeypatch.setattr(ts.reader, "read", get)
    pages = await ts.gather(host, None, results, "изделия")
    assert len(pages) == 1 and pages[0]["format"] == "copy"
    assert {a.args[0] for a in get.await_args_list} == {
        "https://company.example/",
        "https://company.example/tech",
    }
    assert await ts.collect({}, "тема") == []


@pytest.mark.asyncio
async def test_no_purchases(monkeypatch):
    monkeypatch.setattr(
        eis_market,
        "ask",
        AsyncMock(
            side_effect=[
                dict(items=[dict(id=1, kind="spec", model="", quote=QUOTE)]),
                dict(items=[dict(id=1, scope="project")]),
            ]
        ),
    )
    result = await tp.enrich({}, dict(topic="Датчик"), None, DOCS, lambda s: None)
    profile = result["technical_profile"]
    assert profile["items"][0]["source"]["quote"] == QUOTE and "comparison" not in profile


def test_cautious_relations():
    def rel(card, kind="product"):
        return tm.relation(dict(ROW, kind=kind), FACT, card, "supported", "supported")

    assert rel(CARD) == "supported"
    assert rel(dict(CARD, scope="plan")) is None
    assert rel(dict(CARD, scope="line")) == "review"
    assert rel(dict(CARD, source=dict(SOURCE, copy=True))) == "review"
    assert rel(dict(CARD, source=dict(SOURCE, ocr=True))) == "review"
    assert rel(CARD, "related") == "adjacent"
    assert rel(dict(CARD, source=dict(SOURCE, quote=QUOTE.replace("мм", "см")))) == "partial"
    assert tm.relation(ROW, FACT, CARD, "supported", "missing") is None
    notes = tm.notes(
        ROW,
        dict(FACT, quote="Диаметр 100 | Миллиметр | IP54"),
        dict(CARD, source=dict(SOURCE, quote="100 мм IP66")),
    )
    assert "IP54" in notes[0] and "IP66" in notes[0]
    assert "100 мм" in notes[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ref", "audit", "checked", "linked"),
    [(1, "partial", 1, 1), (1, "missing", 1, 0), (2, "supported", 0, 0), (True, "supported", 0, 0)],
)
async def test_match(monkeypatch, ref, audit, checked, linked):
    profile = dict(items=[CARD])
    fact = dict(FACT, profile_ref=5, profile_check="supported")
    market = dict(entries=[dict(ROW, spec=dict(facts=[fact]))])
    ask = AsyncMock(
        side_effect=[
            dict(items=[dict(id=1, source=ref, status="partial")]),
            dict(items=[dict(id=1, status=audit, location_ok=True)]),
        ]
    )
    monkeypatch.setattr(eis_market, "ask", ask)
    await tm.match(market, profile, None, lambda s: None)
    c = profile["comparison"]
    assert (c["checked"], c["linked"], c["added"]) == (checked, linked, linked)
    assert bool(fact.get("profile_ref")) == bool(linked)
    assert fact["fit"] == FACT["fit"]


def test_local_offer_requires_same_location():
    card = dict(CARD, source=dict(SOURCE, quote="Подадим автомобиль в Домодедове за час"))
    assert not tm.eligible((dict(ROW, region="50"), FACT), card)
    assert tm.eligible((dict(ROW, quote="Заказ на перевозку, Домодедово"), FACT), card)
    assert not tm.eligible((ROW, FACT), dict(CARD, scope="plan"))


@pytest.mark.asyncio
async def test_location_check_fails_closed(monkeypatch):
    fact = dict(FACT)
    ask = AsyncMock(
        side_effect=[
            dict(items=[dict(id=1, source=1, status="supported")]),
            dict(items=[dict(id=1, status="supported", location_ok=False)]),
        ]
    )
    monkeypatch.setattr(eis_market, "ask", ask)
    await tm.batch(None, [(ROW, fact)], [CARD])
    assert "profile_ref" not in fact and fact["profile_check"] == "missing"


@pytest.mark.asyncio
async def test_enrichment_without_token_or_domain(monkeypatch):
    monkeypatch.setattr(eis_market, "analyze", AsyncMock(return_value={"entries": []}))
    monkeypatch.setattr(
        eis_market,
        "ask",
        AsyncMock(
            side_effect=[
                dict(items=[dict(id=1, kind="spec", model="", quote=QUOTE)]),
                dict(items=[dict(id=1, scope="project")]),
            ]
        ),
    )
    result = await eis_market.enrich({}, dict(topic="Датчики"), None, lambda s: None, docs=DOCS)
    assert result["technical_profile"]["items"][0]["source"]["file"] == "deck.pdf"
    assert "fullpage" not in result["technical_profile"]["items"][0]["source"]


def test_hours_are_not_response_times():
    deadline = dict(quote="Обеспечить прибытие в течение 1 (одного) часа.")
    assert tm.no_duration(deadline, dict(source=dict(quote="Работаем круглосуточно 24/7")))
    assert not tm.no_duration(deadline, dict(source=dict(quote="Подача за 30 минут")))
    assert not tm.no_duration(dict(quote="Работаем круглосуточно"), CARD)


def test_national_claim_does_not_confirm_local_availability_or_deadline():
    offer = dict(
        CARD, source=dict(SOURCE, quote="Работаем 7 дней в неделю в сотнях городов России")
    )
    assert tm.no_duration(dict(quote="Прибытие в течение 1 (одного) часа"), offer)
    assert tm.no_duration(dict(quote="В течение 3 суток"), offer)
    assert not tm.eligible(
        (dict(ROW, kind="related"), dict(quote="Оказание услуг в Казани")), offer
    )
