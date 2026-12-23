"""Purely synthetic organisation charts. The registry and the model are mocked."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import automatic as auto
from osint_agent.pitchdeck import identity_review as ir
from osint_agent.pitchdeck import identity_search as search
from osint_agent.pitchdeck import team_search
from osint_agent.pitchdeck import verification as v

PARENT = "7707083893"
CHILD = "5905062274"
CODE = "1027700132195"
SUB = "1195958036482"


def report():
    return dict(
        slides=[
            dict(number=1, text="Инвестиции в группу компаний «Полярис»"),
            dict(number=7, text="Структура компании. ГК «Полярис». ООО «Полярис-Юг». 2020 г."),
        ]
    )


def payload(inn, ogrn, name):
    return dict(
        data=dict(
            ИНН=inn,
            ОГРН=ogrn,
            НаимСокр=name,
            Статус=dict(Код="001"),
            ДатаРег="2023-01-15",
            ОКВЭД=dict(Наим="Производство приборов"),
        )
    )


def records():
    group = payload(PARENT, CODE, 'АО "ГК "ПОЛЯРИС"')
    sub = payload(CHILD, SUB, 'ООО "ПОЛЯРИС-ЮГ"')
    sub["data"]["Учред"] = dict(РосОрг=[dict(ОГРН=CODE, ИНН=None)])
    return {
        inn: (search.russian.identify(inn, d), d["data"])
        for inn, d in [(PARENT, group), (CHILD, sub)]
    }


def case():
    deck = report()
    options = search.evidence(search.facts(deck, {}), records(), [])
    return dict(
        digest=v.digest(deck),
        brand="Полярис",
        group=True,
        candidates=options,
        recommendation=PARENT,
        checked="2026-03-20",
        incomplete=False,
    )


def test_group_registry_edges_and_date_do_not_grant_financial_binding():
    state = case()
    first = state["candidates"][0]
    assert first["inn"] == PARENT and first["later"]
    assert first["slides"] == [1, 7] and first["members"][0]["inn"] == CHILD
    assert {x["url"].split("/")[-1] for x in first["sources"]} == {CODE, SUB}
    assert not ir.consistent(report(), state)
    graph = records()
    graph[CHILD][1]["Учред"]["РосОрг"][0]["Недост"] = True
    assert [c["inn"] for c in search.evidence(search.facts(report(), {}), graph, [])] == [CHILD]


def test_visual_only_and_untrusted_output_do_not_invent_entities():
    deck = report()
    deck["_images"] = {"7": {"text": [deck["slides"][1]["text"]]}}
    deck["slides"][1]["text"] = ""
    f = search.facts(
        deck,
        dict(
            product="Выдумка",
            brand="Посторонние",
            people=[dict(name="Петров Кирилл Сергеевич", slide=1)],
        ),
    )
    assert f["brand"] == "Полярис" and not f["people"] and not f["product"]
    assert search.evidence(f, records(), [])[0]["slides"] == [1, 7]
    assert search.public_queries(f, {}) == []
    assert all(
        "Петров" not in q for q in search.public_queries(f, {PARENT: dict(name='АО "ГК "ПОЛЯРИС"')})
    )


async def test_last_page_survives_and_partial_is_explicit(monkeypatch):
    def number(n):
        prefix = str(520000000 + n)
        return prefix + str(
            sum(int(c) * w for c, w in zip(prefix, [2, 4, 10, 3, 5, 9, 4, 6, 8], strict=True))
            % 11
            % 10
        )

    ids = [number(n) for n in range(10)]

    async def lookup(self, key, params, client):
        part = ids[:7] if params["page"] == 1 else ids[7:]
        return SimpleNamespace(
            success=True,
            data=dict(total_pages=2, total_records=10, results=[dict(inn=i) for i in part]),
        )

    monkeypatch.setattr(team_search.CheckoConnector, "_search", lookup)
    found, partial = await team_search.find_candidates(None, "test", "Полярис", {})
    assert found == ids and not partial
    fail = AsyncMock(return_value=SimpleNamespace(success=False))
    monkeypatch.setattr(team_search.CheckoConnector, "_search", fail)
    assert await team_search.find_candidates(None, "test", "Полярис", {}) == ([], True)


async def test_recommendation_is_closed_and_group_cannot_update_finances(monkeypatch):
    model = SimpleNamespace(chat_json=AsyncMock(return_value={"inn": "1111111111"}))
    assert not await search.recommend(search.facts(report(), {}), case()["candidates"], model)
    monkeypatch.setattr(search, "research", AsyncMock(return_value=(case(), records())))
    verify = AsyncMock()
    monkeypatch.setattr(v, "verify", verify)
    with pytest.raises(auto.UnresolvedError) as caught:
        await auto.automatic(report(), dict(CHECKO_API_KEY="test"), model)
    assert caught.value.evidence["recommendation"] == PARENT
    verify.assert_not_awaited()


async def test_explicit_recipient_precedes_group_inference(monkeypatch):
    d = report()
    d["slides"].append(dict(number=9, text="Получатель инвестиций ИНН " + CHILD))
    bind = auto.Binding(records()[CHILD][0], SUB, [9], "Договор", "https://example.org")
    monkeypatch.setattr(auto, "resolve", AsyncMock(return_value=bind))
    searchfn = AsyncMock()
    monkeypatch.setattr(search, "research", searchfn)
    result = await ir.select(d, {"CHECKO_API_KEY": "test"}, None)
    assert result["review"]["bound"] == CHILD
    searchfn.assert_not_awaited()


def test_single_candidate_requires_independent_signals_and_complete_results():
    doc = dict(slides=[dict(number=1, text="Полярис. Контакты https://polyaris.ru")])
    state = dict(
        group=False,
        candidates=[dict(inn=CHILD, direct=True, director=True, domain_match=True, later=False)],
        recommendation=CHILD,
        incomplete=False,
    )
    assert ir.consistent(doc, state)
    assert not ir.consistent(doc, dict(state, incomplete=True))
    assert not ir.consistent(doc, dict(state, recommendation=""))
    assert not ir.consistent(doc, dict(state, candidates=state["candidates"] * 2))
    doc["slides"][0]["text"] += " ИНН " + PARENT
    assert not ir.consistent(doc, state)


async def test_manual_choice_is_report_scoped_and_reversible(tmp_path, monkeypatch):
    ir.save(tmp_path, case())
    original = dict(name="sample", revision="digest", version=1)

    def read():
        result = original.copy()
        ir.view(tmp_path, report(), None, result)
        return result

    initial = read()
    assert initial["identity_review"]["editable"]
    revision = initial["identity_review"]["revision"]
    assert not ir.current(tmp_path, dict(slides=[]), None)
    assert not ir.current(tmp_path, report(), dict(profile=dict(inn=PARENT)))
    monkeypatch.setattr(
        search.russian, "registry", AsyncMock(return_value=dict(data=records()[PARENT][1]))
    )

    async def choose(inn, key=revision):
        return await ir.decide(tmp_path, report(), None, original.copy(), key, inn, "test")

    with pytest.raises(ValueError):
        await choose("1111111111")
    await choose(PARENT)
    with pytest.raises(ValueError):
        await choose(CHILD)
    selected = read()
    assert selected["recipient"]["state"] == "analyst"
    assert not (tmp_path / "verification.json").exists()
    assert selected["recipient"]["inn"] == PARENT
    await choose("", selected["identity_review"]["revision"])
    assert "recipient" not in read()
    original["recipient"] = dict(state="named", inn=CHILD)
    assert not read()["identity_review"].get("editable")


def test_shorter_trademark_is_not_an_exact_legal_name():
    text = "На площадке ООО «Полярис-Север» открыли производство."
    assert search.mentions(text, 'ООО "ПОЛЯРИС-СЕВЕР"')
    assert not search.mentions(text, 'ООО "ПОЛЯРИС"')
    assert not search.mentions(text, 'АО "ПОЛЯРИС-СЕВЕР"')
