from unittest.mock import AsyncMock, Mock

import pytest

from osint_agent.pitchdeck import agent_review as ar
from osint_agent.pitchdeck import cross_review as cr
from osint_agent.pitchdeck import discovery, investment_case, underwriting
from osint_agent.pitchdeck.llm import LocalTextClient


def setup():
    strings = [
        "Рынок приборов в стране в 2024 году. Проект оценивает рынок в 20 млн руб.",
        "Конкуренты. Аналог для лабораторий предлагают в аренду.",
        "Команда испытала опытный образец прибора на точность в лаборатории.",
        "Команда. Директор отвечает за производство, инженеры за монтаж.",
        "Инвестиции в производство. Средства требуются на сборку партии приборов.",
    ]
    doc = dict(
        name="demo.pdf",
        pages=[dict(text=s, ocr=False, number=i + 1) for i, s in enumerate(strings)],
    )
    refs = discovery.review_sources(
        [
            dict(
                mode="page",
                kind="market",
                title="Оценка",
                quotes=["Мировой рынок приборов оценивают в 31 млн руб. за 2024 год."],
                url="https://stats.example/data",
            ),
            dict(
                mode="page",
                kind="offer",
                title="Поставщик",
                quotes=["Поставщик предлагает лабораторные приборы в аренду."],
                url="https://device.example/product",
            ),
            dict(
                mode="snippet",
                kind="market",
                title="Пусто",
                quotes=["Только реклама"],
                url="https://spam.example/",
            ),
        ]
    )
    report = dict(intelligence=dict(review_sources=refs), revision="d", version=1)
    return [doc], report, ar.Researcher([doc], {}, report)


def test_typed_retrieval_never_mixes_publisher_and_vendor():
    _, _, r = setup()
    pools = cr.analyst(r.tools)
    assert set(pools) == set(cr.TOPICS)
    assert 6 in pools["market"] and 6 not in pools["competitors"]
    assert 7 in pools["competitors"] and 7 not in pools["team"]
    assert len(r.tools.rows) == 7
    match = cr.checked(
        r.tools,
        "market",
        dict(
            refs=[1, 6], text="Оценка команды в 20 млн руб. относится к стране. Мировой рынок шире."
        ),
        [1, 6],
    )
    assert match["basis"] == "compared" and match["sources"][0]["part"] == 1
    assert match["sources"][1]["url"] == "https://stats.example/data"
    only = cr.checked(
        r.tools,
        "team",
        dict(refs=[4], text="По презентации директор отвечает за производство. Нужен план найма."),
        [4],
    )
    assert only["basis"] == "documents"


@pytest.mark.parametrize(
    ("topic", "ids", "text"),
    [
        ("market", [1, 6], "Объём рынка в стране составляет 99 млн руб. по версии команды."),
        ("market", [1, 6], "Объём рынка в стране составляет 20 млрд руб. по версии команды."),
        ("market", [1, 7], "Команда приводит оценку, которую надо сверить с географией."),
        ("technology", [3, 3], "Команда описывает испытание прибора в лаборатории."),
        ("competitors", [2, 7], "Это прямой конкурент. Продукты полностью взаимозаменяемы."),
        ("market", [6], "Оценка рынка отрасли требует уточнения географии."),
        ("scenarios", [5], "Сборка партии приборов гарантирует инвестору возврат капитала."),
        ("team", [True], "Директор работает в производстве. Требуется уточнить стаж."),
        ("team", [4], "Директор отвечает за производство. Подробнее на https://foreign.example"),
    ],
)
def test_bad_proof_is_rejected(topic, ids, text):
    _, _, r = setup()
    assert cr.checked(r.tools, topic, dict(refs=ids, text=text), list(range(1, 8))) is None


async def test_conflict_blocks_publish_and_retry_is_bounded(monkeypatch):
    docs, report, r = setup()
    counts = []

    async def ask(client, stage, items, shape, **opts):
        counts.append(stage)
        if stage == "critic":
            return {
                k: dict(deck=i + 1, other=0, risk="Риск", query="Точность")
                for i, k in enumerate(cr.TOPICS)
            }
        if stage == "writer":
            return {
                k: dict(text="Директор отвечает за производство. Запросите план найма.", refs=[4])
                for k in items
                if k == "team"
            }
        return {"team": dict(result="conflict", reason="Роли различаются")}

    monkeypatch.setattr(cr, "ask", ask)
    lines, packet = await cr.review(None, r, lambda _: None)
    assert not lines
    assert packet["outcomes"]["team"] == "conflict"
    assert "team" not in packet["attempts"][-1]["audit"]
    assert counts.count("writer") == 2


async def test_live_orchestrator_routes_new_findings_and_invalidates_changed_input(monkeypatch):
    docs, report, r = setup()
    monkeypatch.setattr(ar.Analyst, "run", AsyncMock(return_value={}))
    u = dict(
        method=underwriting.VERSION,
        model="qwen4",
        input_hash=underwriting.binding(ar.scope(report, {})),
        sections={
            k: dict(
                fact="Проект собирает датчики.",
                effect="Уточните результат.",
                signal="basic",
                ask="Есть акт?",
                gap="",
                sources=[r.tools.rows[1]["sources"][0]],
            )
            for k in ["team", "product"]
        },
        metrics=[],
        cards={},
    )
    report["underwriting"] = u
    line = cr.checked(
        r.tools,
        "team",
        dict(refs=[4], text="Команда указала директора производства. Уточните полномочия."),
        [4],
    )
    monkeypatch.setattr(
        cr, "review", AsyncMock(return_value=({"team": line}, dict(outcomes={"team": "documents"})))
    )
    await ar.run(Mock(spec=LocalTextClient), docs, {}, report, None, lambda _: None)
    data = ar.scope(report, {})
    assert ar.current(data)["lines"]["team"] == line
    assert not ar.current(dict(data, officers={"business": []}))
    assert not ar.current(dict(data, intelligence={}))
    assert investment_case.valid(data)
    from osint_agent.pitchdeck import company_memo

    memo = company_memo.assemble(data, lambda *args: None)
    chapter = next(c for c in memo["chapters"] if c["id"] == "team")
    assert chapter["lines"][-1]["basis"] == "documents"
    assert "по документам проекта" in chapter["lines"][-1]["title"]


@pytest.mark.parametrize("forged", [True, False])
async def test_second_check_binds_quotes_to_separate_records(monkeypatch, forged):
    _, _, research = setup()

    async def ask(client, stage, items, shape, **opts):
        if not items:
            return {}
        if stage == "critic":
            return {"market": dict(deck=1, other=0, risk="", query="")}
        if stage == "writer":
            return {}
        if stage in ("scope", "logic"):
            return {"market": dict(result="ok", fragment="", absence="", proof="")}
        if stage == "compare":
            return {
                "market": dict(
                    project="Рынок приборов в стране",
                    publication="Рынок приборов в стране" if forged else "Мировой рынок приборов",
                    text=(
                        "Проект оценивает рынок приборов в стране. "
                        "Мировой объём нельзя перенести на продажи."
                    ),
                )
            }
        return {"market": dict(result="supported", reason="Границы указаны в обоих фрагментах.")}

    monkeypatch.setattr(cr, "ask", ask)
    lines, audit = await cr.review(None, research, lambda _: None)
    assert len(audit["attempts"]) == 2
    assert audit["attempts"][0]["selected"]["market"]["pair"] == [1]
    if forged:
        assert not lines
    else:
        assert lines["market"]["basis"] == "compared"
        assert lines["market"]["refs"] == [1, 6]
        assert audit["outcomes"]["market"] == "compared"


async def test_late_retry_keeps_first_accepted_line(monkeypatch):
    _, _, research = setup()

    async def ask(client, stage, items, shape, **opts):
        if stage == "critic":
            return {
                k: dict(deck=i, other=0, risk="", query="") for k, i in (("team", 4), ("market", 1))
            }
        if stage == "writer":
            return {
                "team": dict(
                    text="Директор отвечает за производство. Запросите план найма.", refs=[4]
                )
            }
        if stage == "verifier":
            return {"team": dict(result="supported", reason="Роль указана.")}
        if stage in ("scope", "logic"):
            return {"team": dict(result="ok", fragment="", absence="", proof="")}
        raise AssertionError(stage)

    monkeypatch.setattr(cr, "ask", ask)
    monkeypatch.setattr(cr, "REVIEW_SECONDS", 1)
    lines, audit = await cr.review(None, research, lambda _: None)
    assert list(lines) == ["team"]
    assert audit["outcomes"]["market"] == "unavailable"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Целевая доля 9%, средний темп роста 27%.", "multiple_rates"),
        (
            "В презентации выручка 300 млн руб. Если объёмы вырастут, нужен новый расчёт.",
            "missing_period",
        ),
        ("Если выручку в 300 млн руб. за 2022 год подтвердят, проверим затраты.", ""),
        ("Заказчик планирует от 10 до 15% от общего объёма.", ""),
    ],
)
def test_confusing_financial_series_never_becomes_a_scenario(text, reason):
    _, _, r = setup()
    r.tools.rows[5]["text"] = "Выручка 2021 2022 2023 100 млн руб. 300 млн руб. 600 млн руб."
    line = dict(text=text, refs=[5])
    lines, audit = cr.screen({"scenarios": line}, {"outcomes": {"scenarios": "documents"}}, r.tools)
    assert bool(lines) == (not reason)
    assert audit["withheld"].get("scenarios", "") == reason
    assert audit["outcomes"]["scenarios"] == ("ambiguous" if reason else "documents")


@pytest.mark.parametrize(
    ("reply", "outcome"),
    [
        (
            {
                "result": "ok",
                "fragment": "",
                "absence": "план невыполним",
                "proof": "фрагмент из другого документа",
            },
            "overstatement",
        ),
        ({"result": "consequence", "fragment": "план невыполним"}, "overstatement"),
        ({"result": "attribution", "fragment": "таких слов в тексте нет"}, "unavailable"),
        ({"result": "ok", "fragment": "лишний ответ"}, "unavailable"),
        ({}, "unavailable"),
    ],
)
async def test_scope_veto_never_rewrites_the_conclusion(monkeypatch, reply, outcome):
    _, _, r = setup()
    line = dict(text="Если не представят договор, план невыполним.", refs=[5])
    monkeypatch.setattr(
        cr,
        "ask",
        AsyncMock(
            side_effect=[{"scenarios": {"result": "ok", "fragment": ""}}, {"scenarios": reply}]
        ),
    )
    lines, audit = await cr.check_scope(
        None, r.tools, dict(scenarios=line), dict(outcomes={}, withheld={})
    )
    assert lines == {}
    assert audit["outcomes"]["scenarios"] == outcome
    assert line["text"] == "Если не представят договор, план невыполним."


async def test_second_check_cannot_override_a_logical_veto(monkeypatch):
    _, _, r = setup()
    line = dict(text="Если не представят договор, план невыполним.", refs=[5])
    logic = dict(result="consequence", fragment="план невыполним")
    scope = dict(result="ok", fragment="", absence="", proof="")
    monkeypatch.setattr(
        cr, "ask", AsyncMock(side_effect=[{"scenarios": logic}, {"scenarios": scope}])
    )
    lines, audit = await cr.check_scope(
        None, r.tools, dict(scenarios=line), dict(outcomes={}, withheld={})
    )
    assert lines == {}
    assert audit["withheld"] == {"scenarios": "consequence"}
    assert audit["scope"]["scenarios"] == scope and audit["logic"]["scenarios"] == logic
