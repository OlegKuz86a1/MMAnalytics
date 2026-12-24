"""Role proposals are untrusted. Registry checks use synthetic documents and local doubles."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import checkpoints
from osint_agent.pitchdeck import identity_review as review
from osint_agent.pitchdeck import identity_roles as ner
from osint_agent.pitchdeck import role_match as match

INN, OGRN = "7707083893", "1027700132195"
OTHER, OTHER_OGRN = "5905062274", "1195958036482"
TITLE = "ООО «Полярис»"


def slide_case():
    return dict(
        slides=[
            dict(number=1, text=TITLE + " основано в 2012 году"),
            dict(number=3, text="Команда. Генеральный директор Иван Петров"),
            dict(number=4, text="Заказчик ООО «Север»"),
        ]
    )


def mentions():
    return dict(
        cover=TITLE,
        logo="Полярис",
        mentions=[
            dict(
                id=1,
                kind="organization",
                slide=1,
                name=TITLE,
                context=slide_case()["slides"][0]["text"],
            ),
            dict(id=2, kind="person", slide=3, name="Иван Петров", context="Генеральный директор"),
            dict(
                id=3,
                kind="organization",
                slide=4,
                name="ООО «Север»",
                context="Заказчик ООО «Север»",
            ),
        ],
    )


def answer(**changes):
    values = {key: [] for key in ner.ROLES}
    values.update(applicant=[1], team=[2], customer=[3], logo="Полярис", brand="Выдумка")
    return dict(values, **changes)


def evidence():
    return ner.validate(mentions(), answer())


def case(inn=INN, ogrn=OGRN):
    return dict(inn=inn, ogrn=ogrn, name=TITLE)


def payload(hit, **changes):
    data = dict(
        ИНН=hit["inn"],
        ОГРН=hit["ogrn"],
        НаимСокр=TITLE,
        Статус=dict(Код="001"),
        ДатаРег="2012-01-01",
        Руковод=[dict(ФИО="Петров Иван Сергеевич")],
    )
    return dict(data=dict(data, **changes))


def test_span_sources_and_boundaries():
    report = slide_case()
    name = "Иван Петров"
    start = report["slides"][1]["text"].index(name)
    span = dict(slide=3, kind="person", start=start, end=start + len(name))
    items = ner.mentions(
        report,
        [span, dict(span, end=200), dict(span, slide=99)],
        [dict(kind="person", text=name, slides=[3])],
    )
    people = [i for i in items if i["kind"] == "person"]
    assert len(people) == 1 and people[0]["slide"] == 3
    assert set(people[0]["sources"]) == {"gliner", "natasha"}


@pytest.mark.parametrize(
    "changes",
    [
        dict(applicant=[True]),
        dict(team=[1]),
        dict(customer=[2]),
        dict(owner=[-1]),
        dict(investor=[4]),
        dict(applicant="ООО"),
        dict(partner=[3] * 11),
    ],
)
def test_untrusted_ids(changes):
    assert ner.validate(mentions(), answer(**changes)) is None


def test_role_conflict_and_invented_label():
    roles = ner.validate(mentions(), answer(competitor=[1]))
    assert "brand" not in roles
    assert roles["mentions"][0]["role"] == "conflict"
    assert not match.labels(roles)


@pytest.mark.parametrize("role", [*ner.EXTERNAL, "parent", "owner", "conflict"])
def test_other_roles_never_fundraise_by_name(role):
    roles = evidence()
    roles["mentions"][0]["role"] = role
    assert match.unsafe_binding(roles, TITLE)
    row = match.match_card(slide_case(), roles, case(), payload(case()))
    assert not row or not row[2]


def test_customer_context_overrules_bad_model_role():
    roles = ner.validate(mentions(), answer(applicant=[3], customer=[]))
    assert match.negative(roles, "ООО Север")
    assert all(term != "север" for _, term in match.leads(slide_case(), roles))


def test_registry_independent_signals():
    hit = case()

    def verify(**changes):
        return match.match_card(slide_case(), evidence(), hit, payload(hit, **changes))

    c, identity, strong = verify()
    assert strong and c["slides"] == [1, 3] and identity["inn"] == INN
    assert not verify(Руковод=[])[2]
    assert not verify(Руковод=[dict(ФИО="Петров Иван Сергеевич", Недост=True)])[2]
    assert not verify(ДатаРег="2011-01-01")[2]
    assert verify(Статус=dict(Код="117")) is None
    with pytest.raises(ValueError):
        verify(ОГРН=OTHER_OGRN)
    with pytest.raises(ValueError):
        verify(ИНН=OTHER)


def test_different_contact_domain_blocks_binding():
    deck = slide_case()
    deck["slides"][0]["text"] += " https://polaris.ru"
    result = match.match_card(
        deck, evidence(), case(), payload(case(), Контакты=dict(ВебСайт="other.ru"))
    )
    assert result[0]["contradiction"] and not result[2]


def test_independent_cover_check_requires_director_and_domain():
    deck = slide_case()
    deck["slides"][0]["text"] += "\nДиректор Петров Иван Сергеевич\nhttps://polaris.ru"
    identity = dict(
        inn=INN,
        legal_name=TITLE,
        domain="polaris.ru",
        registry_record=dict(active=True, company=TITLE, inn=INN),
    )
    assert not match.corroborated_cover(deck, identity)
    identity["cover_director_verified"] = True
    assert match.corroborated_cover(deck, identity)
    identity["domain"] = "other.ru"
    assert not match.corroborated_cover(deck, identity)


@pytest.mark.asyncio
@pytest.mark.parametrize("partial,duplicate", [(True, False), (False, True), (False, False)])
async def test_uniqueness_and_pagination(monkeypatch, partial, duplicate):
    hits = [case(), case(OTHER, OTHER_OGRN)][: 2 if duplicate else 1]
    result = SimpleNamespace(success=True, data=dict(results=hits, total_pages=2 if partial else 1))
    monkeypatch.setattr(match.CheckoConnector, "_search", AsyncMock(return_value=result))
    registry = AsyncMock(
        side_effect=lambda client, key, inn: payload(next(h for h in hits if h["inn"] == inn))
    )
    monkeypatch.setattr(match.russian, "registry", registry)
    opts, selected, incomplete = await match.investigate(slide_case(), evidence(), "unused")
    assert len(opts) == len(hits) and incomplete is partial
    assert bool(selected) == (not partial and not duplicate)


@pytest.mark.asyncio
async def test_journal_retries_partial_then_reuses_only_complete_evidence(monkeypatch, tmp_path):
    monkeypatch.setenv("MMA_GLINER_DIR", "unused")
    gliner = AsyncMock(return_value=[])
    monkeypatch.setattr(ner, "gliner", gliner)
    monkeypatch.setattr(ner, "native", lambda slides: [])
    monkeypatch.setattr(ner, "packet", lambda report, items: mentions())
    model = SimpleNamespace(model="qwen4", chat_json=AsyncMock(return_value=answer()))
    deck = slide_case()
    _, ident, _ = match.match_card(deck, evidence(), case(), payload(case()))
    chosen = match.automatic.Binding(ident, OGRN, [1, 3], "test", ident["registry"])
    lookup = AsyncMock(side_effect=[([], None, True), ([], chosen, False)])
    monkeypatch.setattr(match, "investigate", lookup)
    monkeypatch.setattr(review, "_select_registry", AsyncMock(return_value=dict(message="retry")))
    job = checkpoints.Journal(tmp_path, 1, "synthetic", "qwen4")
    with job.activate():
        first, second, third = [
            await review.select(deck, {"CHECKO_API_KEY": "unused"}, model) for _ in range(3)
        ]
    assert first["review"]["role_partial"] and not first.get("binding")
    assert second == third and second["review"]["bound"] == INN
    assert lookup.await_count == 2
    gliner.assert_awaited_once()
    model.chat_json.assert_awaited_once()


@pytest.mark.asyncio
async def test_long_list_recheck_may_correct_roles_without_promoting_a_buyer():
    names = ["Север", "Восток", "Запад"]
    report = dict(slides=[dict(number=1, text="Наши заказчики. " + " ".join(names))])
    roles = dict(
        mentions=[
            dict(role="competitor", name=name, slide=1, id=i) for i, name in enumerate(names, 1)
        ]
    )
    answer = {str(i): "customer" for i in range(1, 4)}
    client = SimpleNamespace(
        chat_json=AsyncMock(side_effect=[answer, dict(answer, **{"2": "applicant"})])
    )
    checked = await ner.refine(report, roles, client)
    assert all(x["role"] == "customer" for x in checked["mentions"])
    assert all(x["initial_role"] == "competitor" for x in checked["mentions"])
    assert await ner.refine(report, roles, client) == roles
    assert "Наши заказчики" in client.chat_json.await_args.args[0]


@pytest.mark.asyncio
async def test_two_applicants_require_a_second_read():
    roles = ner.validate(mentions(), answer(applicant=[1, 3], customer=[]))
    model = SimpleNamespace(chat_json=AsyncMock(return_value={"1": "applicant", "3": "other"}))
    result = await ner.refine(slide_case(), roles, model)
    assert result["rechecked"]
    assert match.unsafe_binding(result, "ООО Север")
    assert not match.unsafe_binding(result, TITLE)
