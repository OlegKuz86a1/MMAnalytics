"""Synthetic documents only. No live credentials, contacts, sites or project data."""

import asyncio
from collections import defaultdict
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import identity_review as review
from osint_agent.pitchdeck import identity_search as search
from osint_agent.pitchdeck import identity_web as web

INN = "7707083893"
OGRN = "1027700132195"
COMPANY = 'ООО "ПРИБОРЫ"'
URL = "https://pribory.ru/contacts"


def deck(*lines):
    return dict(slides=[dict(number=i, text=t) for i, t in enumerate(lines, 1)])


def company(**extra):
    return dict(
        ИНН=INN,
        ОГРН=OGRN,
        НаимСокр=COMPANY,
        Статус=dict(Код="001"),
        Контакты=dict(ВебСайт="pribory.ru"),
        **extra,
    )


def facts():
    return search.facts(
        deck("Проект Приборы", 'О компании ООО "ПРИБОРЫ"', "Контакты https://pribory.ru"),
        dict(brand="Приборы", applicant=1),
    )


def page(**extra):
    return dict(
        dict(url=URL, text=f"{COMPANY} ИНН {INN} ОГРН {OGRN}", read=True, related=True), **extra
    )


def test_empty_registry_allows_public_mark_but_not_private_text():
    report = deck("Lumina. Оценка 400 млн", "Lumina. Организатор Петров Иван Иванович")
    f = search.facts(report, dict(brand="Lumina", product="Оценка 400 млн"))
    terms = web.public_queries(f, {})
    assert len(terms) == 2 and all("Lumina" in q for q in terms)
    assert not any(w in str(terms) for w in ("Петров", "400", "Оценка", "Организатор"))
    for mark in ("Петров", "Office@company.ru", "продажи 1200", "Пример № 456"):
        assert not web.public_queries(dict(f, brand=mark), {})
    assert not web.public_queries(dict(f, text={1: "Lumina confidential", 2: "Lumina"}), {})


def test_acronym_needs_a_matching_literal_applicant():
    doc = deck("KRT", "Проект KRT", "О компании ООО «KRT Системы»")
    f = search.facts(doc, dict(brand="KRT", applicant=1))
    assert len(web.public_queries(f, {})) == 2
    assert not web.public_queries(dict(f, applicant={}), {})


async def test_lookup_in_parallel_after_empty_registry(monkeypatch):
    queries_started = asyncio.Event()
    search_started = asyncio.Event()
    doc = deck("Проект Приборы", 'О компании ООО "ПРИБОРЫ"', "Контакты https://pribory.ru")

    async def lookup(*args):
        queries_started.set()
        await search_started.wait()
        return {}, defaultdict(set), False

    async def fetch(*args):
        search_started.set()
        await queries_started.wait()
        return dict(status="ok", items=[dict(url=URL, title="Приборы", passage="Контакты")])

    mock = AsyncMock(return_value=dict(data=company()))
    monkeypatch.setattr(
        search, "extract", AsyncMock(return_value=dict(brand="Приборы", applicant=1))
    )
    monkeypatch.setattr(search, "registry_hits", lookup)
    monkeypatch.setattr(search, "historical_record", AsyncMock(return_value=None))
    monkeypatch.setattr(web.deep, "fetch", fetch)
    monkeypatch.setattr(web.russian, "registry", mock)
    monkeypatch.setattr(
        web.industry_reader,
        "read",
        AsyncMock(
            side_effect=lambda url, domain: dict(
                url=url, pages=[page()["text"] if url == URL else "Компания"], links=[]
            )
        ),
    )
    snapshot, _ = await asyncio.wait_for(
        search.research(doc, dict(CHECKO_API_KEY="test", EXA_API_KEY="test"), None), 3
    )
    mock.assert_awaited_once()
    (candidate,) = snapshot["candidates"]
    assert snapshot["hits"] == 0 and candidate["public_id"]
    assert candidate["inn"] == INN and candidate["sources"][1]["url"] == URL
    assert not review.consistent(doc, snapshot)


@pytest.mark.parametrize(
    "bad",
    [
        page(read=False),
        page(text=f"{COMPANY} ИНН 1234567890"),
        page(text=f"{COMPANY} ИНН {INN} ОГРН 1195958036482"),
        page(text=f"ООО «Другая» ИНН {INN}"),
        page(url="https://other.ru/contacts"),
    ],
)
def test_bad_proof_never_authorizes_auto_link(bad):
    ident = web.russian.identify(INN, dict(data=company()))
    assert not web.corporate_link(facts(), ident, company(), [bad])


def test_conflicting_inns_on_same_site_block_attribution():
    ident = web.russian.identify(INN, dict(data=company()))
    assert not web.corporate_link(facts(), ident, company(), [page(), page(text="ИНН 5905062274")])
    assert not web.address_pages(facts(), {"ЮрАдрес": {"АдресРФ": "Москва"}}, "ооо приборы")


async def test_conflicting_registry_status_stays_visible_and_unselectable(monkeypatch, tmp_path):
    row = company()
    row["Статус"] = dict(Код="003", Наим="Требуется проверка")
    monkeypatch.setattr(web.russian, "registry", AsyncMock(return_value=dict(data=row)))
    cautions = {}
    records, partial = await search.details(
        None, "test", {INN: dict(ogrn=OGRN, name=COMPANY)}, {INN: {"name"}}, facts(), cautions
    )
    assert partial and not records and INN in cautions
    doc = deck("Приборы", 'ООО "ПРИБОРЫ"')
    review.save(
        tmp_path,
        dict(
            digest=web.verification.digest(doc),
            checked="2026-01-03",
            cautions=list(cautions.values()),
            candidates=[],
        ),
    )
    summary = dict(name="file")
    review.view(tmp_path, doc, None, summary)
    (item,) = summary["identity_review"]["notes"]
    assert item["sources"][0]["url"].endswith(OGRN)
    assert not summary["identity_review"].get("editable")


def test_foreign_company_is_cited_and_never_treated_as_russian_recipient(tmp_path):
    doc = deck("Helioworks", "Legal notice Helioworks SE")
    f = search.facts(doc, dict(brand="Helioworks"))
    url = "https://helioworks.org/legal"
    src = page(url=url, text="Helioworks SE registered office")
    assert not web.foreign_evidence(f, [dict(src, read=False)]).get("url")
    assert not web.foreign_evidence(f, [dict(src, related=False)]).get("url")
    hit = web.foreign_evidence(f, [src])
    assert hit["url"] == url and hit["slides"] == [1, 2]
    snapshot = dict(
        digest=web.verification.digest(doc), checked="2026-01-03", foreign=hit, candidates=[]
    )
    assert not review.consistent(doc, snapshot)
    review.save(tmp_path, snapshot)
    view = dict(name="file")
    review.view(tmp_path, doc, None, view)
    note = view["identity_review"]["foreign"]
    assert "ИНН" not in note["text"] and "Получатель инвестиций не установлен" in note["text"]
    assert len(note["sources"]) == 3 and not view.get("company_check")


def test_unverified_or_ambiguous_suffix_is_not_a_legal_identity():
    doc = deck("Helioworks", "Helioworks SE и Helioworks GmbH")
    assert not web.foreign_name(search.facts(doc, dict(brand="Helioworks")))


def test_long_registered_name_requires_team_proof():
    f = facts()
    f["brand"] = "Иванов"
    f["people"] = {"Петров Иван Иванович": 5}
    row = company(Руковод=[dict(ФИО="Петров Иван Иванович")])
    ident = dict(legal_name='ООО "Бюро Иванов"')
    records = {INN: (ident, row)}
    assert web.verified_terms(f, records) == {"бюро иванов"}
    terms = web.public_queries(dict(f, registered_terms=web.verified_terms(f, records)), {})
    assert "бюро иванов" in terms[0] and "Петров" not in str(terms)
    row["Руковод"][0]["Недост"] = True
    assert not web.verified_terms(f, records)


def test_same_address_is_not_an_independent_identity_when_shared():
    f = facts()
    f["text"][2] += " г. Москва, ул. Опытная, д. 2"
    legal = "ооо приборы"
    row = company(ЮрАдрес=dict(АдресРФ="г Москва ул Опытная д 2"))
    assert web.address_pages(f, row, legal) == [2]
    f["text"][2] += " ООО «Подрядчик»"
    assert not web.address_pages(f, row, legal)


def test_verified_site_can_connect_different_product_and_company_not_a_group():
    doc = deck("Lumina", 'О компании ООО "ПРИБОРЫ"', "Контакты https://pribory.ru")
    c = dict(
        inn=INN,
        company=COMPANY,
        registry_site=True,
        legal_url=URL,
        domain_match=True,
        applicant=True,
        director=True,
        direct=False,
        public_id=True,
        later=False,
    )
    snap = dict(candidates=[c], group=False, incomplete=False, recommendation=INN)
    assert review.consistent(doc, snap)
    for key in ["foreign", "historical", "cautions", "incomplete", "group"]:
        assert not review.consistent(doc, dict(snap, **{key: True}))
    for key in ["registry_site", "director", "domain_match"]:
        assert not review.consistent(doc, dict(snap, candidates=[dict(c, **{key: False})]))


def test_name_only_and_closed_records_keep_references_without_finances(tmp_path):
    doc = deck("Приборы", 'ООО "ПРИБОРЫ"')
    snapshot = dict(
        digest=web.verification.digest(doc),
        checked="2026-01-03",
        literal=dict(company=COMPANY, slides=[2]),
        exact_hits=12,
        candidates=[],
    )
    for historical in (None, dict(company=COMPANY, url=URL, date="2024-01-01", slides=[2])):
        review.save(tmp_path, dict(snapshot, historical=historical))
        summary = dict(name="file")
        review.view(tmp_path, doc, None, summary)
        (record,) = summary["identity_review"]["notes"]
        assert record["sources"][-1]["part"] == 2
        assert ("2024-01-01" if historical else "12") in record["text"]
        assert not summary["identity_review"].get("editable")


def test_foreign_name_never_hides_an_archived_russian_match(tmp_path):
    doc = deck("Example", "Example SE", "ООО «Демо»")
    snapshot = dict(
        digest=web.verification.digest(doc),
        checked="2026-01-03",
        candidates=[],
        foreign=dict(company="Example SE", slides=[1, 2]),
        historical=dict(company="ООО «Демо»", url=URL, date="2024-01-01", slides=[3]),
    )
    review.save(tmp_path, snapshot)
    summary = dict(name="file")
    review.view(tmp_path, doc, None, summary)
    past, foreign = summary["identity_review"]["notes"]
    assert past["sources"][-1]["part"] == 3 and foreign["sources"][-1]["part"] == 2
    assert "2024-01-01" in past["text"] and "ИНН" not in foreign["text"]
