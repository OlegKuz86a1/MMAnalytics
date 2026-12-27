"""Private search tests with fictitious suppliers and contracts only."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from osint_agent.pitchdeck import checkpoints, discovery, eis_market, report_schedule


@pytest.fixture(autouse=True)
def experiment(monkeypatch):
    for key in ("MMA_REPORT_STABLE", "MMA_REPORT_CONTINUITY", "MMA_REPORT_CACHE"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("MMA_REPORT_SCHEDULE", "shared-v3")
    for key in ("MMA_WORKSPACE_ENABLED", "MMA_DEMO_SPACE"):
        monkeypatch.delenv(key, raising=False)


def test_private_only(monkeypatch):
    assert report_schedule.stable()
    for flag in ("MMA_WORKSPACE_ENABLED", "MMA_DEMO_SPACE"):
        monkeypatch.setenv(flag, "1")
        assert not report_schedule.stable()
        monkeypatch.delenv(flag)
    monkeypatch.setattr(report_schedule.analysis_profile, "cloud", lambda: True)
    assert not report_schedule.stable()


def lead(reg, **kwargs):
    return dict(
        dict(
            reg=reg,
            subject="Поставка датчиков",
            lines=["Датчик давления"],
            explicit=True,
            date="2025-02-01",
        ),
        **kwargs,
    )


async def test_two_deliveries_share_review_but_keep_buyers_and_dates():
    rows = [
        lead("a", buyer="A", amount=10),
        lead("b", buyer="B", amount=20, date="2026-03-01"),
        lead("c", lines=["Услуги монтажа"]),
    ]
    chat = AsyncMock(side_effect=[{"1": "product:1", "2": "reject"}, {"1": True}])
    checked, selected = await eis_market.review(SimpleNamespace(chat_json=chat), "Датчики", rows)
    assert checked == 3 and chat.await_count == 2
    assert [(r["reg"], r["buyer"], r["amount"]) for r in selected] == [
        ("b", "B", 20),
        ("a", "A", 10),
    ]
    assert all(r["quote"] == "Датчик давления" and r["kind"] == "product" for r in selected)


@pytest.mark.parametrize(
    "first,second",
    [("product:2", True), ("product:1", "true"), ("product:1", 1), ("reject:1", False)],
)
async def test_uncertain_vote_is_not_rejection_or_confirmation(first, second):
    chat = AsyncMock(side_effect=[{"1": first}, {"1": second}])
    result = await eis_market.review(SimpleNamespace(chat_json=chat), "", [lead("x")])
    assert result == (0, [])


async def test_implicit_description_cannot_be_a_direct_product():
    chat = AsyncMock(side_effect=[{"1": "product:1", "2": "product:1"}, {"1": False}])
    result = await eis_market.review(
        SimpleNamespace(chat_json=chat), "", [lead("x", explicit=False), lead("y")]
    )
    assert result == (1, [])


def test_relevance_independent_of_completion_order():
    profile = dict(ru="Датчики давления", en="Pressure sensors", domain="own.example")

    def doc(url):
        return dict(
            kind="offer", url="https://" + url, title="Датчики", quotes=["Датчики давления"]
        )

    items = list(map(doc, ["b.example", "own.example", "a.example/2", "a.example/1"]))
    result = discovery.ordered_offers(items, profile)
    assert result == discovery.ordered_offers(reversed(items), profile)
    assert [r["url"] for r in result] == [
        "https://a.example/1",
        "https://b.example",
        "https://a.example/2",
    ]


def record(text="Измеряем давление"):
    return {"result": {"slides": [{"number": 1, "text": text}]}}


async def test_only_plan_reused_registry_is_read_again(tmp_path, monkeypatch):
    ask = AsyncMock(return_value={"phrases": ["Датчики давления"], "industry": []})
    lookup = Mock(side_effect=[["old"], ["new"], ["changed"], ["revised"]])
    monkeypatch.setattr(eis_market, "ask", ask)
    monkeypatch.setattr(eis_market, "lookup", lookup)
    catalogs = []
    for edition, revision, doc in [
        (1, "rev", record()),
        (2, "rev", record()),
        (3, "rev", record("Измеряем давление воды")),
        (4, "rev2", record("Измеряем давление воды")),
    ]:
        intel = dict(topic="Датчики давления", rivals=[str(edition)])
        with checkpoints.Journal(tmp_path, edition, revision, "qwen4").activate() as job:
            _, _, _, catalog = await eis_market.prepare_search(doc, intel, None)
            assert job.reused == int(edition == 2)
            catalogs.extend(catalog)
    assert catalogs == ["old", "new", "changed", "revised"]
    assert ask.await_count == 3 and lookup.call_count == 4


async def test_plan_failures_do_not_poison_next_edition(tmp_path, monkeypatch):
    ask = AsyncMock(side_effect=[{}, {"phrases": ["Датчики давления"]}])
    monkeypatch.setattr(eis_market, "ask", ask)
    monkeypatch.setattr(eis_market, "lookup", Mock(return_value=[]))
    for edition in (1, 2):
        with checkpoints.Journal(tmp_path, edition, "rev", "qwen4").activate():
            await eis_market.prepare_search(record(), dict(topic="Датчики давления"), None)
    assert ask.await_count == 2


async def test_contract_qualifiers_at_end_do_not_share_confirmation():
    prefix = "Закупка по спецификации " * 22
    rows = [lead("a", subject=prefix + "оборудование"), lead("b", subject=prefix + "ремонт")]
    chat = AsyncMock(side_effect=[{"1": "product:1", "2": "product:1"}, {"1": True, "2": False}])
    checked, selected = await eis_market.review(SimpleNamespace(chat_json=chat), "", rows)
    assert checked == 2 and [r["reg"] for r in selected] == ["a"]
    assert all("ремонт" in call.args[0] for call in chat.await_args_list)


async def test_specific_search_requires_a_literal_specialization_and_skips_clear_cases():
    from osint_agent.pitchdeck import sector_focus

    quote = "ПримерТест создаёт систему мониторинга давления в трубопроводах."
    original = dict(
        ru="цифровая платформа автоматизации", en="automation platform", brand="ПримерТест"
    )
    rec = record(quote)
    choice = dict(ru="мониторинг давления", en="pressure monitoring", slide=1, quote=quote)
    chat = AsyncMock(
        return_value=dict(
            items=[
                dict(choice, ru="мониторинг давления мостов"),
                dict(choice, slide=2),
                choice,
            ]
        )
    )
    client = SimpleNamespace(model="qwen4", chat_json=chat)
    sector = await sector_focus.narrow(rec, client, dict(profile=original))
    assert sector["profile"]["ru"] == choice["ru"]
    assert sector["profile"]["quote"] == quote
    assert await sector_focus.narrow(rec, client, sector) == sector
    assert chat.await_count == 1


async def test_invalid_refinement_never_replaces_initial_route():
    from osint_agent.pitchdeck import sector_focus

    quote = "ПримерТест создаёт систему мониторинга давления."
    sector = dict(profile=dict(ru="система автоматизации", brand="ПримерТест"))
    choice = dict(
        ru="мониторинг давления ПримерТест", en="pressure monitoring", slide=1, quote=quote
    )
    client = SimpleNamespace(model="qwen4", chat_json=AsyncMock(return_value=dict(items=[choice])))
    assert await sector_focus.narrow(record(quote), client, sector) == sector


def test_recurring_anchors_require_two_distinct_pages_and_public_phrases():
    rec = record("Первая серия. Датчики давления ДД для производства.")
    pages = rec["result"]["slides"]
    pages.append(dict(number=2, text=pages[0]["text"]))
    terms = ["датчики давления", "ДД", "давления", "производства", "продажи"]
    assert not eis_market.recurring_terms(rec, terms)
    pages.append(dict(number=3, text="Поставка датчиков давления ДД в регионы производства."))
    assert eis_market.recurring_terms(rec, terms) == eis_market.recurring_terms(
        rec, list(reversed(terms))
    )
    assert len(eis_market.recurring_terms(rec, terms)) == 2


def test_recurring_quota_preserves_exploration_and_never_duplicates_a_contract():
    primary = {str(i): "Датчик давления" for i in range(60, 100)}
    leads = [lead(str(i)) for i in range(100)]
    picked = eis_market.prioritize_recurring(leads, primary)
    assert len(picked) == len({x["reg"] for x in picked}) == eis_market.REVIEW_LIMIT
    assert len([x for x in picked if x["reg"] in primary]) == eis_market.REVIEW_LIMIT // 2
    assert all(x["lines"] == ["Датчик давления"] for x in picked)


def test_supplement_never_evicts_previous_results_or_increases_unique_review_budget():
    limit = eis_market.REVIEW_LIMIT
    base = [lead(str(i), subject=str(i)) for i in range(limit)]
    extra = [lead("a", subject="A"), lead("b", subject="B"), lead("c", subject="1")]
    result = eis_market.supplement_recurring(base, extra)
    assert result[:limit] == base and result[limit:] == [extra[2]]
    base[-1] = lead("dup", subject="1")
    result = eis_market.supplement_recurring(base, [base[0], *extra])
    assert result[:limit] == base and result[limit:] == [extra[0], extra[2]]
    assert len({eis_market.review_key(x) for x in result}) == limit
    assert len({x["reg"] for x in result}) == len(result)
    assert eis_market.summary(dict(hits=90, review_size=len(result)), limit, [], "", {})[
        "incomplete"
    ]


async def test_supply_disagreement_is_distinct_from_missing_vote(monkeypatch):
    from osint_agent.pitchdeck import supply

    monkeypatch.setattr(supply, "context", lambda *args: {})
    rows = [lead(str(i)) for i in range(3)]
    first = {"items": [dict(id=i, match="other") for i in (1, 2, 3)]}
    second = {"items": [dict(id=1, match="other"), dict(id=2, match="near")]}
    ask = AsyncMock(side_effect=[first, second])
    monkeypatch.setattr(eis_market, "ask", ask)
    counts = {}
    reviewed = await supply.review(None, [], ["датчики"], rows, diagnostics=counts)
    assert counts == {"missing_vote": 1, "disputed": 1}
    assert ask.await_count == 2 and reviewed == [{"rejected": True, "reg": "0"}]


async def test_failed_vote_group_retries_in_parts_and_never_adopts_partial_vote(monkeypatch):
    from osint_agent.pitchdeck import criterion_review as cr

    ask = AsyncMock(side_effect=[{"a": "yes"}, {"a": "reject", "b": "partial"}, {"c": "yes"}])
    monkeypatch.setattr(cr.u, "query", ask)
    assert await cr.audit(None, {"a": 1, "b": 2, "c": 3}, "criteria") == {
        "a": "reject",
        "b": "partial",
        "c": "yes",
    }
    assert ask.await_count == 3


async def test_failed_criterion_recovery_is_bounded_and_fails_closed(monkeypatch):
    from osint_agent.pitchdeck import criterion_review as cr

    ask = AsyncMock(side_effect=[{}, {"a": "yes"}, {}, {}, {}])
    monkeypatch.setattr(cr.u, "query", ask)
    assert await cr.audit(None, {"a": 1, "b": 2}, "criteria") == {}
    assert await cr.audit(None, {"c": 3}, "criteria") == {}
    assert ask.await_count == 5


def test_rephrasing_a_generic_activity_is_not_specialization():
    from osint_agent.pitchdeck import sector_focus

    assert not sector_focus.specific("платформа оптимизации бизнес-процессов")
    assert sector_focus.specific("система мониторинга давления")
