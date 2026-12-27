"""Offline checks. No external requests or project storage."""

from types import SimpleNamespace

import pytest

from osint_agent.pitchdeck import identity_review
from osint_agent.pitchdeck import printed_identity as pi

NAME = "ООО «Маяк Синтез»"
HOST = "mayak-sintez.ru"
INN, OGRN = "7707083893", "1027700132195"
ADDRESS = "123456 город Пример улица Условная дом 15"
DOC = f"{NAME} ИНН {INN} ОГРН {OGRN}"


def deck(name=NAME):
    lines = [
        "Системы контроля",
        "Технология",
        "Сервис",
        "За год " + name + " поставило оборудование",
    ]
    return dict(slides=[dict(number=i, text=line + "\n" + HOST) for i, line in enumerate(lines, 1)])


@pytest.fixture
def offline(monkeypatch):
    state = SimpleNamespace(
        terms=[],
        docs=[DOC],
        active=True,
        host=HOST,
        read=True,
        hits=[dict(name=NAME, inn=INN, ogrn=OGRN)],
    )

    async def lookup(self, key, params, client):
        state.terms.append((params["by"], params["query"]))
        return SimpleNamespace(success=True, data={"results": state.hits, "total_pages": 10})

    async def pages(f, sources):
        return [
            dict(
                url=f"https://{HOST}/company/documents/{i}",
                text=text,
                read=state.read,
                related=True,
            )
            for i, text in enumerate(state.docs)
        ]

    async def registry(client, key, inn):
        assert inn == INN
        return dict(
            data=dict(
                ИНН=INN,
                ОГРН=OGRN,
                НаимСокр=NAME,
                Контакты=dict(ВебСайт=state.host, Емэйл=getattr(state, "emails", [])),
                ЮрАдрес=dict(АдресРФ=ADDRESS),
                Статус=dict(Код="001" if state.active else "003"),
            )
        )

    monkeypatch.setattr(pi.CheckoConnector, "_search", lookup)
    monkeypatch.setattr(pi.identity_web, "pages", pages)
    monkeypatch.setattr(pi.russian, "registry", registry)
    return state


@pytest.mark.asyncio
async def test_inner_slide_and_repeated_domain_without_cover_or_model(offline):
    result = await identity_review.select(deck(), {"CHECKO_API_KEY": "fake"}, None)
    assert offline.terms == [("name", "Маяк Синтез")]
    assert result["review"]["bound"] == INN
    assert result["review"]["url"] == f"https://{HOST}/company/documents/0"
    assert 4 in result["review"]["slides"]
    assert result["binding"]["team_match"]


@pytest.mark.asyncio
async def test_name_lookup_missing_still_check_site_inn(offline):
    offline.hits = []
    binding = await pi.resolve(deck(), "fake")
    assert binding.identity["inn"] == INN


@pytest.mark.asyncio
async def test_registry_address_with_domain(offline):
    offline.docs = [NAME + " " + ADDRESS]
    binding = await pi.resolve(deck(), "fake")
    assert "юридический адрес" in binding.basis
    offline.docs = [NAME + " город Пример"]
    assert not await pi.resolve(deck(), "fake")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        "role",
        "different domain",
        "liquidation",
        "mixed site",
        "snippet",
        "group",
        "mismatch",
        "ocr id",
    ],
)
async def test_conflicting_clues_do_not_link_accounts(offline, bad):
    data = deck()
    if bad == "role":
        data = deck("наш заказчик " + NAME)
    if bad == "different domain":
        offline.host = "different.ru"
    if bad == "liquidation":
        offline.active = False
    if bad == "mixed site":
        offline.docs.append("ИНН 7700000009")
    if bad == "snippet":
        offline.read = False
    if bad == "group":
        data["slides"][0]["text"] += " Группа компаний"
    if bad == "mismatch":
        offline.docs = [DOC.replace(NAME, "ООО «Другое»")]
    if bad == "ocr id":
        data["_images"] = {"3": {"text": ["ИНН " + INN]}}
    assert not await pi.resolve(data, "fake")


async def test_fallback_keeps_the_exact_candidate_without_attach(offline):
    from osint_agent.pitchdeck import identity_search as search

    data = deck()
    data["slides"][0]["text"] = "Комплектующие для заводов"
    data["slides"][-1]["text"] += " заказчику АО «Проверка»"
    f = search.facts(data, {"brand": "Комплектующие", "applicant": 1})
    assert f["brand"] == "Маяк Синтез"
    assert f["literal"] == {"company": NAME, "slides": [4]}
    offline.host = ""
    row = await pi.russian.registry(None, "fake", INN)
    records = {INN: (pi.russian.identify(INN, row), row["data"])}
    items = search.evidence(f, records, [])
    assert len(items) == 1 and items[0]["name_only"]
    assert items[0]["inn"] == INN and items[0]["slides"] == [4]
    assert items[0]["sources"][0]["url"].endswith(OGRN)
    assert not identity_review.consistent(
        data, dict(group=False, candidates=items, recommendation=INN)
    )


async def test_only_one_literal_name_survives_and_reason_saved(offline, monkeypatch):
    from unittest.mock import AsyncMock

    from osint_agent.pitchdeck import identity_search as search

    offline.docs = [NAME]
    offline.host = ""

    async def broad(*args):
        raise pi.automatic.UnresolvedError("Много одноимённых организаций. Сопоставляем источники.")

    monkeypatch.setattr(pi.automatic, "resolve", broad)
    monkeypatch.setattr(search, "historical_record", AsyncMock(return_value=None))
    monkeypatch.setattr(search, "public_sources", AsyncMock(return_value=([], "empty")))
    result = await identity_review.select(deck(), {"CHECKO_API_KEY": "fake"}, None)
    assert result["review"]["printed_check"]["result"] == "no_paired_identifiers"
    assert "совпало название" in result["message"] and "binding" not in result
    assert result["review"]["candidates"][0]["name_only"]


@pytest.mark.parametrize(
    "domains", [f"old-domain.ru, https://www.{HOST}/", [HOST, "old-domain.ru"]]
)
async def test_registry_lists_more_than_one_site(offline, domains):
    offline.host = domains
    result = await pi.resolve(deck(), "fake")
    assert result.identity["domain"] == HOST


async def test_registered_document_with_two_identifiers(offline):
    offline.docs = [f"Реквизиты. ИНН {INN} ОГРН {OGRN}"]
    trace = {}
    result = await pi.resolve(deck(), "fake", trace)
    assert trace["result"] == "verified" and "ИНН и ОГРН" in result.basis
    offline.host = ""
    assert not await pi.resolve(deck(), "fake")
    offline.docs = [f"ООО Маяк Синтез ИНН {INN} ОГРН {OGRN}"]
    assert await pi.resolve(deck(), "fake")


async def test_follow_pdf_from_second_page_without_external_links(monkeypatch):
    base = "https://" + HOST
    seen = []

    async def read(url, domain):
        seen.append(url)
        assert domain == HOST
        if url == base + "/":
            return dict(url=url, pages=["Описание"], links=[("Контакты", base + "/contacts")])
        if url == base + "/contacts":
            return dict(
                url=url,
                pages=["Наш адрес"],
                links=[
                    ("Реквизиты", base + "/card.pdf"),
                    ("Реквизиты", "https://external.ru/rekvizity.pdf"),
                    ("Реквизиты", base + "/card.pdf?token=test"),
                ],
            )
        return dict(url=url, pages=["Обложка", DOC], format="pdf")

    monkeypatch.setattr(pi.identity_web.industry_reader, "read", read)
    docs = await pi.identity_web.pages(dict(sites={HOST: {4}}), [])
    assert seen == [base + "/", base + "/contacts", base + "/card.pdf"]
    assert docs[-1]["url"] == base + "/card.pdf#page=2" and docs[-1]["text"] == DOC


async def test_block_conflicting_registry_and_site(offline):
    offline.docs = [DOC.replace(OGRN, "1195958036482")]
    trace = {}
    assert not await pi.resolve(deck(), "fake", trace)
    assert trace["result"] == "ogrn_conflict"
    assert INN not in str(trace) and NAME not in str(trace)


async def test_payment_bank_in_separate_block(offline):
    offline.docs = [DOC + " Банк ПАО «Финансы»"]
    assert await pi.resolve(deck(), "fake")
    offline.docs = [NAME + " Банк ПАО «Финансы» " + f"ИНН {INN} ОГРН {OGRN}"]
    assert not await pi.resolve(deck(), "fake")


async def test_product_domain_requires_two_identifiers_and_corporate_mail(offline):
    offline.host = "different-domain.ru"
    offline.emails = ["info@" + HOST]
    trace = {}
    result = await pi.resolve(deck(), "fake", trace)
    assert result and "другой сайт" in result.basis
    assert trace["mail_domain_match"] and not trace["registered_host"]
    assert "info@" not in str(trace) + result.basis
    offline.docs = [NAME + " ИНН " + INN]
    assert not await pi.resolve(deck(), "fake")
    offline.docs = [DOC]
    offline.emails = ["office@other-" + HOST]
    assert not await pi.resolve(deck(), "fake")
