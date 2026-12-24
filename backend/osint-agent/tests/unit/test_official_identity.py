"""Only synthetic companies, documents and locally mocked registry responses."""

from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import identity_review, official_documents, project
from osint_agent.pitchdeck import official_identity as oi
from osint_agent.pitchdeck import official_sources as sites

HOST = "polaris-lab.ru"
SITE = "https://" + HOST
INN, OGRN = "7707083893", "1027700132195"
NAME = "ООО «Полярис»"
DETAILS = f"{NAME} ИНН {INN} ОГРН {OGRN}"


def case(**changes):
    report = dict(
        slides=[
            dict(number=1, text=f"{NAME} https://{HOST}/"),
            dict(number=2, text="Команда. Директор Иван Петров. Анна Жукова"),
        ]
    )
    roles = dict(
        mentions=[
            dict(role="applicant", name=NAME, slide=1, context=NAME),
            dict(role="team", name="Иван Петров", slide=2, context="Директор"),
            dict(role="team", name="Анна Жукова", slide=2, context="Команда"),
        ]
    )
    row = dict(
        ИНН=INN,
        ОГРН=OGRN,
        НаимСокр=NAME,
        Статус=dict(Код="001"),
        Руковод=[dict(ФИО="Петров Иван Сергеевич")],
        Контакты=dict(ВебСайт=SITE),
    )
    row.update(changes)
    return report, roles, dict(candidates=[], group=False), row


def page(text=DETAILS, path="/contacts", **changes):
    doc = dict(
        url=SITE + path, pages=[text], title="", status="read", format="html", sha="test", links=[]
    )
    doc.update(changes)
    return doc


async def run(monkeypatch, args, docs):
    report, roles, review, row = args
    monkeypatch.setattr(
        sites, "origins", AsyncMock(return_value=([HOST], {HOST: {1}}, {"Полярис": {1}}))
    )
    monkeypatch.setattr(sites, "crawl", AsyncMock(return_value=docs))
    monkeypatch.setattr(oi.russian, "registry", AsyncMock(return_value=dict(data=row)))
    return await oi.research(report, roles, review, sites.Session(), {"CHECKO_API_KEY": "test"})


@pytest.mark.asyncio
async def test_exact_contact_and_public_record(monkeypatch, tmp_path):
    data = case()
    binding, proof = await run(monkeypatch, data, [page()])
    assert binding.identity["inn"] == INN and proof["numbered"]
    assert binding.slides == [1] and "отдельной" in binding.basis
    record = identity_review.verified(data[0], binding)
    identity_review.save(tmp_path, dict(record, official=proof))
    target = dict(name="deck")
    identity_review.view(tmp_path, data[0], dict(profile=dict(inn=INN), ogrn=OGRN), target)
    sources = target["identity_review"]["sources"]
    assert {s.get("url") for s in sources} == {None, binding.source, binding.identity["registry"]}
    assert sources[-1]["part"] == 1
    other = dict(name="deck")
    identity_review.view(tmp_path, data[0], dict(profile=dict(inn="5905062274")), other)
    assert "identity_review" not in other


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        dict(Статус=dict(Код="117")),
        dict(ИНН="5905062274"),
        dict(ОГРН="1195958036482"),
        dict(Контакты=dict(ВебСайт="https://another.ru")),
        dict(НаимСокр="ООО «Глобус»"),
    ],
)
async def test_reject_mismatch_or_inactive(monkeypatch, change):
    assert not await run(monkeypatch, case(**change), [page()])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "docs",
    [
        [page(path="/privacy.pdf")],
        [page("Политика обработки персональных данных " + DETAILS)],
        [page(), page("ИНН 5905062274", path="/second")],
        [page(DETAILS + " ОГРН 1195958036482")],
        [page("ООО «Глобус» ИНН " + INN)],
        [page("ИНН 7707083894")],
        [page(DETAILS + " ОГРН 1027700132194")],
        [page(url="https://external.ru/contacts")],
        [page(path="/agreement", text=DETAILS + " Условия использования")],
    ],
)
async def test_weak_or_mixed_sources(monkeypatch, docs):
    assert not await run(monkeypatch, case(), docs)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["parent", "partner", "customer", "employer", "competitor"])
async def test_third_party_is_never_an_applicant(monkeypatch, role):
    args = case()
    args[1]["mentions"][0]["role"] = role
    assert not await run(monkeypatch, args, [page()])


@pytest.mark.asyncio
async def test_actual_second_name_stops_binding_but_bad_ocr_does_not(monkeypatch):
    args = case()
    args[1]["mentions"].append(dict(name="ООО «Поллярис»", role="applicant", slide=1))
    assert await run(monkeypatch, args, [page()])
    args[0]["slides"][0]["text"] += " ООО «Поллярис»"
    assert not await run(monkeypatch, args, [page()])


@pytest.mark.asyncio
async def test_scanned_page_numbers_and_hash(monkeypatch):
    scan = AsyncMock(return_value=[(1, "Титул"), (7, DETAILS)])
    monkeypatch.setattr(official_documents, "scan", scan)
    doc = page(path="/details.pdf", status="needs_ocr", format="pdf")
    binding, proof = await run(monkeypatch, case(), [doc])
    assert binding.source.endswith("#page=7")
    assert proof["sources"][0]["scanned"]


@pytest.mark.asyncio
async def test_do_not_scan_changed_bytes(monkeypatch):
    monkeypatch.setenv("MMA_LOCAL_TOOLS", "/tmp")
    doc = page(path="/details.pdf", status="needs_ocr", format="pdf")
    monkeypatch.setattr(
        sites.reader, "download", AsyncMock(return_value=(doc["url"], b"%PDF-x", "pdf"))
    )
    monkeypatch.setattr(official_documents, "image_pages", lambda data: pytest.fail("changed PDF"))
    assert not await official_documents.scan(doc, HOST)


@pytest.mark.asyncio
async def test_legal_pages_only_on_original_site(monkeypatch):
    home = page(
        path="/",
        links=[
            ("Контакты", "https://foreign.ru/contacts"),
            ("Ссылка", SITE + "/docs/"),
            ("Компания", SITE + "/logout/contacts"),
            ("Реквизиты", SITE + "/contact?token=x"),
        ],
    )
    read = AsyncMock(side_effect=[home, page(path="/docs/")])
    monkeypatch.setattr(sites.reader, "read", read)
    with sites.collect() as state:
        await sites.read(SITE + "/", HOST)
        await sites.read(SITE + "/", HOST)
        docs = await sites.crawl([HOST], state, {})
    assert {d["url"] for d in docs} == {SITE + "/", SITE + "/docs/"}
    assert read.await_count == 2
    with sites.collect() as other:
        assert not other.docs


def test_company_contact_requires_different_people():
    report, roles, _, row = case()
    rows = [oi.Page(SITE + "/contacts", "Полярис. info@" + HOST, "sha")]
    row["Учред"] = dict(ФЛ=[dict(ФИО="Петров Иван Сергеевич")])
    assert not oi.contacts_match(report, roles, row, rows, HOST, "Полярис")
    row["Учред"] = dict(ФЛ=[dict(ФИО="Жукова Анна Олеговна")])
    assert oi.contacts_match(report, roles, row, rows, HOST, "Полярис")
    assert not oi.contacts_match(report, roles, row, rows, "other.ru", "Полярис")


def test_only_registry_cited_for_number_if_website_lacks_inn():
    rows = project.public_rows(
        dict(
            company=NAME,
            profile=dict(inn=INN),
            ogrn=OGRN,
            registry="https://checko.ru/company/" + OGRN,
            profile_only=True,
            binding_url=SITE,
            binding="Совпал профиль",
        )
    )
    facts = [entry for kind, entry in rows if kind == "legal" and entry["url"] == SITE]
    assert len(facts) == 1 and INN not in facts[0]["text"]


def test_same_domain_is_not_proof():
    assert not sites.safe_host("127.0.0.1")
    assert not sites.safe_host("mail.ru")
    assert not sites.safe_host("checko.ru")
    assert not sites.safe_host("host.local")
    assert not list(
        oi.maker_mentions(
            [oi.Page(SITE, "Заказчик " + NAME + " — производитель Полярис", "sha")],
            {"Полярис": {1}},
        )
    )


@pytest.mark.asyncio
async def test_confidential_mark_does_not_leave_app(monkeypatch):
    report = dict(
        slides=[dict(number=i, text="Только для нас. Конфиденциально. PolarMax") for i in [1, 2]]
    )
    lookup = AsyncMock()
    monkeypatch.setattr(sites.deep, "fetch", lookup)
    hosts, _, _ = await sites.origins(
        report, dict(mentions=[]), {}, sites.Session(), {"EXA_API_KEY": "key"}
    )
    assert hosts == []
    lookup.assert_not_called()


@pytest.mark.asyncio
async def test_production_statement_distinct_from_group_finances(monkeypatch):
    args = case()
    args[2]["group"] = True
    page1 = page(DETAILS)
    page2 = page(NAME + " — производитель оборудования Полярис", path="/about")
    origins = AsyncMock(return_value=([HOST], {HOST: {1}}, {"polaris-lab": {1}}))
    monkeypatch.setattr(sites, "origins", origins)
    monkeypatch.setattr(sites, "crawl", AsyncMock(return_value=[page1, page2]))
    monkeypatch.setattr(oi.russian, "registry", AsyncMock(return_value=dict(data=args[3])))

    async def resolve():
        return await oi.research(*args[:3], sites.Session(), {"CHECKO_API_KEY": "test"})

    assert not await resolve()
    page2["pages"] = [NAME + " — производитель оборудования под брендом polaris-lab"]
    binding, record = await resolve()
    assert record["role"] == "maker"
    assert binding.identity["maker"]["source"] == SITE + "/about"
    assert not binding.team_match


@pytest.mark.asyncio
async def test_agreement_must_associate_specific_service_with_contact_domain(monkeypatch):
    args = case()
    service = "Платформа теплового моделирования для промышленных площадок"
    args[0]["slides"][0]["text"] = service
    args[1]["mentions"] = [dict(name=service, role="product", slide=1)]
    text = "Пользовательское соглашение " + DETAILS + " Платформа теплового моделирования — "
    assert not await run(monkeypatch, args, [page(text + SITE + ".external.ru", path="/terms")])
    result = await run(monkeypatch, args, [page(text + SITE, path="/terms")])
    assert result[1]["role"] == "service"


@pytest.mark.asyncio
async def test_session_keeps_leads_separate_from_primary_evidence(monkeypatch):
    report, roles, review, row = case()
    with sites.collect() as state:
        sites.suggest(SITE + "/contacts")
        sites.remember_card(oi.russian.identify(INN, dict(data=row)), row)
        monkeypatch.setattr(sites, "crawl", AsyncMock(return_value=[]))
        assert not await oi.research(report, roles, review, state, {"CHECKO_API_KEY": "test"})
    with sites.collect() as other:
        assert not other.records and not other.leads
