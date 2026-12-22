from unittest.mock import Mock

import pytest

from osint_agent.pitchdeck import company_memo as cm
from osint_agent.pitchdeck import investment_case as ic
from osint_agent.pitchdeck import underwriting as u
from osint_agent.pitchdeck import underwriting_math as calc
from osint_agent.pitchdeck.llm import LocalTextClient


def sample(**edits):
    return dict(
        dict(
            fact="Авторы предлагают датчики.",
            effect="Проверьте точность измерений.",
            gap="Протокол измерений.",
            ask="Есть ли акт приёмки?",
            signal="basic",
            refs=[1],
        ),
        **edits,
    )


source = dict(file="sensor.pdf", part=1, place="стр. 1", quote="Авторы предлагают датчики.")


@pytest.mark.parametrize(
    "changes",
    [
        dict(fact="Авторы получили 44 млн руб."),
        dict(fact="Авторы подписали договор."),
        dict(fact="Основатель Сидоров предлагает датчики."),
        dict(refs=[-1]),
        dict(refs=[2]),
        dict(refs=[True]),
        dict(signal="excellent"),
        dict(ask="См. https://not-from-document.org"),
    ],
)
def test_untraceable_findings(changes):
    assert not u.validate(sample(**changes), {1: source})


def test_no_plan_as_agreement_or_cost_share_as_margin():
    s = {1: dict(source, quote="Ожидания от партнёрства. Предоставление объекта.")}
    assert not u.admissible("deal", sample(fact="Партнёр предоставляет объект."), s)
    s = {1: dict(source, quote="Структура издержек. На договоры приходится 50%.")}
    assert not u.admissible("finance", sample(effect="Доля расходов 50% определяет маржу."), s)
    assert u.admissible("team", sample(), {1: source})


def sections():
    return {k: dict(sample(), sources=[source]) for k in cm.CHAPTERS}


def named():
    return dict(
        recipient=dict(state="named", inn="11", text="Указан получатель.", sources=[source]),
        company_check=dict(profile=dict(inn="11"), registry_record=dict(inn="11", active=True)),
    )


def test_dont_score_missing_profit_or_treat_third_party_supply_as_payment():
    s = sections()
    s["finance"]["signal"] = "positive"
    s["traction"]["signal"] = "positive"
    r = named()
    r["intelligence"] = dict(supply=dict(items=[dict(stage="accepted", url="https://example.org")]))
    result = ic.rating(r, s)
    assert result["total"] is None and result["business"] == 5
    assert {f["id"] for f in result["factors"] if f["score"] is None} == {"finance", "deal"}
    del s["team"]
    assert ic.rating(r, s)["business"] is None


def test_same_number_of_filled_fields_different_evidence_and_decision():
    s = sections()
    s["finance"].update(
        signal="positive",
        sources=[dict(source, quote=("Выручка 300 руб. Прямые затраты 150 руб. Маржа 50%."))],
    )
    s["deal"]["sources"] = [dict(source, quote="Инвестиции 20 млн руб. на оборудование.")]
    r = named()
    assert ic.rating(r, s)["total"] == 5.45
    r["underwriting"] = dict(metrics=[dict(topic="market", calculation="volume", sources=[source])])
    assert ic.rating(r, s)["business"] == 6
    r["recipient"]["inn"] = "22"
    assert ic.rating(r, s)["total"] is None
    r["recipient"]["inn"] = "11"
    r["claim_check"] = dict(
        items=[dict(status="conflict", claim="План.", reason="Иное.", refs=[source])]
    )
    assert ic.rating(r, s)["total"] is None
    r["company_check"]["registry_record"]["active"] = False
    assert "Приостановить" in ic.rating(r, s)["decision"]


def test_conflicting_audit_invalidates_claim():
    r = named()
    r["investment"] = dict(
        analysis=dict(
            cross=dict(
                items=[
                    dict(
                        status="conflict",
                        sources=[source],
                        action="Уточнить.",
                        text="Разные цифры.",
                    )
                ]
            )
        )
    )
    assert ic.records(r)[0]["level"] == "high"


def test_recompute_market_and_target_for_matching_units_only():
    page = """100 этапов ежегодно
Цена за этап — 50 000 руб.
Объем рынка — 5 млн руб.
Целевая доля 10 % (0 млн руб.)"""
    assert len(calc.market_check(page, source)) == 1
    assert not calc.market_check(page.replace("за этап", "за объект"), source)
    assert not calc.market_check(page.replace("5 млн", "7 млн"), source)
    res = calc.market_check(page.replace("10 % (0", "20 % (1"), source)
    assert len(res) == 2 and "20 " in res[1]["context"]


def test_concentration_checks_total_and_scope():
    page = "Структура доходов\nАренда 41%\nСервис 35%\nОборудование 24%"
    assert calc.stated_metrics(page, source)[0]["value"] == "76 %"
    assert not calc.stated_metrics(page.replace("41%", "71%"), source)
    assert not calc.stated_metrics(page.replace("доходов", "расходов"), source)
    segment = "Оценка доступного рынка поставок составляет до 5-6 млрд руб."
    assert calc.stated_metrics(segment, source)[0]["value"] == "до 5-6 млрд руб"
    assert not calc.stated_metrics(segment.replace("5-6", "6-5"), source)


def test_forecast_does_not_confirm_revenue_or_use_nonadjacent_years():
    def label(text, x, y):
        return dict(text=text, x0=x, x1=x + 12, top=y, bottom=y + 10)

    words = [label(str(2020 + i), i * 60, 40) for i in range(3)]
    words.extend([label("5%", 60, 10), label("+20%", 120, 10)])
    check = dict(
        years=[dict(year=2021, revenue=100, url="a"), dict(year=2022, revenue=90, url="b")]
    )
    result = calc.forecast(words, check, source)
    assert "120" in result["context"] and "-10 %" in result["reference"]
    assert len(result["sources"]) == 3
    assert not calc.forecast(words + [label("15%", 67, 30)], check, source)
    check["years"][0]["year"] = 2019
    assert not calc.forecast(words, check, source)


async def test_real_flow_does_not_use_past_memos_or_accept_an_unapproved_card():
    prompts = []
    client = Mock(spec=LocalTextClient, model="qwen4")

    async def respond(prompt, *, schema, max_tokens):
        prompts.append(prompt)
        keys = schema["properties"]
        if schema == u.AUDIT:
            return dict(accepted=list(range(1, 10)), contradicted=[])
        if set(keys) == set(cm.CHAPTERS):
            return dict.fromkeys(keys, [1])
        if set(keys) <= set(u.HEADINGS):
            return {
                k: dict(text="Заявлены продажи на 800 млрд руб.", title="", refs=[1]) for k in keys
            }
        return {k: sample() for k in keys}

    client.chat_json = respond
    r = dict(
        files=[dict(name="sensor.pdf")],
        revision="v",
        editorial={"decision": "FORBIDDEN"},
        comparison={"memo": "FORBIDDEN"},
    )
    docs = [dict(name="sensor.pdf", pages=[dict(number=1, ocr=False, text=source["quote"])])]
    x = await u.evaluate(client, docs, None, r, None, lambda _: None)
    assert x["model"] == "qwen4" and not x["cards"] and len(x["sections"]) == 9
    assert "FORBIDDEN" not in "\n".join(prompts)
    r["underwriting"] = x
    assert ic.valid(r)
    memo = cm.assemble(r, lambda keys: None)
    assert memo["automatic"] and memo["coverage"] == 9 and "FORBIDDEN" not in str(memo)
    for change in (
        dict(revision="other"),
        dict(files=[]),
        dict(recipient=dict(inn="x")),
        dict(company_check=dict(years=[dict(year=2024)])),
        dict(sections=[dict(fields=[dict(note="Изменения")])]),
    ):
        assert not ic.valid(dict(r, **change))


async def test_reviewer_rejection_beats_acceptance(monkeypatch):
    async def fake(*args):
        return dict(accepted=[1, 2], contradicted=[2])

    monkeypatch.setattr(u, "query", fake)
    assert list(await u.judge(None, dict(team=sample(), product=sample()), {1: source})) == ["team"]


async def test_generation_persists_automatic_pass_only_for_full_projects(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from osint_agent.api import documents as api
    from osint_agent.pitchdeck import documents as storage

    client = AsyncMock()
    monkeypatch.setattr(api, "local", lambda: client)
    monkeypatch.setattr(api, "_needs_deck_analysis", lambda *args: False)
    monkeypatch.setattr(api.investment, "prepare", AsyncMock())
    monkeypatch.setattr(api.investment_sections, "prepare", AsyncMock())
    monkeypatch.setattr(api, "_add_finance", AsyncMock())
    run = AsyncMock(return_value=dict(model="qwen4"))
    monkeypatch.setattr(u, "evaluate", run)
    docs = [dict(name="sensor.pdf")]
    for version, finance in enumerate((False, True), 1):
        monkeypatch.setattr(
            api.p, "build", AsyncMock(return_value=dict(version=version, finance_only=finance))
        )
        await api.generate("sample", dict(verification={"key": "registry"}), tmp_path, docs)
        saved = storage.load(tmp_path / "summary.json", {})
        assert saved["version"] == version
        assert ("underwriting" in saved) is not finance
    run.assert_awaited_once()
    assert run.call_args.args[2] == {"key": "registry"}
    assert run.call_args.args[4] == tmp_path / "deck.pdf"
    assert "sample" not in api.busy


async def test_editor_cannot_invent_numbers_or_change_signal(monkeypatch):
    async def fake(*args):
        return dict(
            team=dict(fact="Команда продала 100 проектов.", effect="Можно расширять продажи.")
        )

    monkeypatch.setattr(u, "query", fake)
    assert not await u.polish(None, dict(team=sample()), {1: source})


def test_no_rating_from_cost_breakdown_without_sales_or_direct_costs():
    data = sample(
        signal="positive", sources=[dict(source, quote="На выполнение работ ушло 40% затрат.")]
    )
    result = ic.rating(named(), {"finance": data})
    assert next(f["score"] for f in result["factors"] if f["id"] == "finance") is None


async def test_last_pass_rechecks_employer_instead_of_trusting_adjacent_logo(monkeypatch):
    x = dict(
        sample(fact="Штат института превышает 50 человек."),
        sources=[dict(source, quote="Институт. Команда из 50 человек.")],
    )
    assert u.weak_relation("team", x)

    async def fail(*args):
        return {}

    monkeypatch.setattr(u, "anchored", fail)
    client = Mock(spec=LocalTextClient, model="qwen4")
    assert await u.finish(client, {"team": x}, [], None, {}, lambda _: None) is None


def test_no_sales_inference_from_a_business_plan():
    x = dict(
        sample(fact="Доходы поступают от продажи оборудования."),
        sources=[dict(source, quote="Планируется продажа оборудования.")],
    )
    assert u.weak_relation("finance", x)


async def test_recover_domain_finding_combines_one_fragment_with_model_review(monkeypatch):
    s = dict(source, quote="Команда предлагает поставку за 300 000 руб.")

    async def fake(client, prompt, schema, limit):
        if schema == u.AUDIT:
            return dict(accepted=[1], contradicted=[])
        return sample(fact="Команда предлагает поставку по цене 300 000 руб.")

    monkeypatch.setattr(u, "query", fake)
    rule = u.RULES["anchors"]["business"]
    result = await u.anchored(None, "business", s, rule)
    assert result["sources"] == [s] and result["signal"] == "basic"
    assert not await u.anchored(None, "business", source, rule)


def test_negative_finding_outside_weighted_factors_blocks_investment():
    s = sections()
    s["problem"]["signal"] = "concern"
    r = ic.rating(named(), s)
    assert r["total"] is None and any(x["level"] == "high" for x in r["risks"])


def test_unavailable_review_must_be_named():
    memo = cm.assemble(dict(underwriting_unavailable=True), lambda k: None)
    assert "Нет актуального заключения" in memo["decision"]


def test_extract_roles_and_headcount_without_guessing_an_employer():
    rules = u.RULES["measurements"]["team"]
    src = dict(source, quote="Команда. Университет. Главный инженер. Технический директор.")
    row = u.direct_evidence("team", rules, {1: src})
    assert "инженер" in row["fact"] and "Университет" not in row["fact"]
    src = dict(source, quote="Штатная численность — 52 человека.")
    row = u.direct_evidence("team", rules, {1: src})
    assert "52 человека." in row["fact"]
    assert u.direct_evidence("team", rules, {1: src, 2: src}) is None


def test_rebuild_quoted_fields_and_reject_untraceable_compounds():
    docs = [
        dict(
            name="sensor.pdf",
            pages=[dict(number=1, ocr=False, text="Стоимость работ за один объект — 12 000 руб.")],
        )
    ]
    report = dict(
        sections={"business": dict(basis="quoted", fact="Случайная сумма.")},
        cards={"lead": dict(text="Новая экспериментально-вымышленная система.", sources=[source])},
    )
    sealed = u.seal(report, docs)
    assert not sealed["cards"]
    assert "12 000 руб" in sealed["sections"]["business"]["fact"]
