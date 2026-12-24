"""No customer data or network requests. Registry replies and slides are synthetic."""

from unittest.mock import AsyncMock, Mock

import pytest

from osint_agent.pitchdeck import identity_links as links
from osint_agent.pitchdeck import identity_review as ir
from osint_agent.pitchdeck import identity_search as search
from osint_agent.pitchdeck import identity_web as web

INN = "7707083893"
OGRN = "1027700132195"
COMPANY = "ООО «Морской компас»"
SITE = "https://north-view.ru/contacts"
LEI = "00000000000000000012"


def deck(*lines):
    return dict(slides=[dict(number=n, text=x) for n, x in enumerate(lines, 1)])


def example():
    return deck(
        "Контроль навигации",
        "Платформа North View",
        "Модули «Морской компас» работают на кораблях.",
        "Инженеры «Морской компас» разработали новые датчики.",
        "Контакты https://north-view.ru, почта info@northview.com",
    )


def card(**fields):
    row = dict(
        ИНН=INN,
        ОГРН=OGRN,
        Статус=dict(Код="001"),
        НаимСокр=COMPANY,
        Контакты=dict(ВебСайт="north-view.ru"),
        ОКВЭД=dict(Наим="Разработка навигационных приборов"),
    )
    row.update(fields)
    return row


def options(doc, sources):
    row = card()
    entity = web.russian.identify(INN, dict(data=row))
    f = search.facts(doc, dict(brand="North View"))
    return search.evidence(f, {INN: (entity, row)}, sources)


def source(**fields):
    result = dict(text=f"North View. {COMPANY} ИНН {INN}", read=True, related=True, url=SITE)
    return {**result, **fields}


async def test_project_link_requires_registry_owner_site_and_model_concurrence():
    doc = example()
    (c,) = options(doc, [source(text="Другие компании"), source()])
    assert c["owner_pages"] == [2, 3, 4, 5]
    assert c["legal_url"] == SITE and c["registry_site"]
    snap = dict(group=False, candidates=[c], recommendation=INN)
    assert ir.consistent(doc, snap)
    assert not ir.consistent(doc, dict(snap, recommendation=""))
    assert not ir.consistent(doc, dict(snap, candidates=[c, c]))
    for field in ("foreign", "historical", "incomplete", "group", "cautions"):
        assert not ir.consistent(doc, dict(snap, **{field: True}))
    model = Mock(chat_json=AsyncMock(return_value=dict(inn=INN)))
    assert await search.recommend(search.facts(doc, {}), [c], model) == INN
    prompt = model.chat_json.await_args.args[0]
    assert "разработали" in prompt and "info@" not in prompt


@pytest.mark.parametrize(
    "index, replacement",
    [
        (1, "Другой бренд"),
        (2, "Сравнение с «Морской компас»"),
        (3, "Наш клиент «Морской компас» разработал датчики."),
        (3, "Заказ передали «Морской компас»."),
        (4, "Контакты https://north-view.ru и https://southview.com"),
        (0, "Заявитель ООО «Другая фирма»"),
        (0, "Генеральный директор Петров Иван Иванович"),
    ],
)
def test_product_or_domain_alone_cannot_authorize(index, replacement):
    doc = example()
    doc["slides"][index]["text"] = replacement
    assert not any(c["owner_pages"] for c in options(doc, [source()]))


def test_conflicting_domain_or_mixed_page_rejected():
    assert not options(example(), [source(read=False)])
    mixed = source(text=f"{COMPANY} ИНН {INN}, ООО «Партнер»")
    assert not options(example(), [mixed])[0]["owner_pages"]
    conflict = source(text="ИНН 5905062274", url="https://northview.com/about")
    assert not options(example(), [source(), conflict])[0]["owner_pages"]


async def test_many_homonyms_scoped_to_applicant_city_but_no_financial_binding(monkeypatch):
    doc = deck(
        "Презентация",
        f"О компании. {COMPANY}. Разработка навигационных приборов",
        "Контакты г. Омск, https://north-view.ru",
    )
    row = card(ЮрАдрес=dict(НасПункт="г. Омск"), Контакты={})
    f = search.facts(doc, dict(applicant=1))
    hits = {str(n): dict(name=COMPANY, address="г. Иркутск") for n in range(60)}
    hits[INN] = dict(name=COMPANY, address="г. Омск", ogrn=OGRN)
    lookup = AsyncMock(return_value=dict(data=row))
    monkeypatch.setattr(search.russian, "registry", lookup)
    found, partial = await search.details(None, "test", hits, {i: {"name"} for i in hits}, f)
    lookup.assert_awaited_once_with(None, "test", INN)
    assert partial
    (c,) = search.evidence(f, found, [])
    assert c["local_profile"] and c["slides"] == [2, 3]
    assert not ir.consistent(doc, dict(group=False, candidates=[c], recommendation=INN))
    assert not links.local_profile(f, search.name_key(COMPANY), row, "Продажа мебели")
    row["ЮрАдрес"]["Недост"] = True
    assert not search.evidence(f, found, [])
    doc["slides"][2]["text"] += ", г. Томск"
    assert not search.facts(doc, dict(applicant=1))["cities"]


def test_registration_not_inferred_from_an_officer_flagged_as_unreliable():
    f = search.facts(deck("Проект", f"О компании {COMPANY}"), dict(applicant=1))
    f["people"] = {"Иван Иванович Петров": 3}
    row = card(Руковод=[dict(ФИО="Петров Иван Иванович", Недост=True)])
    records = {INN: (web.russian.identify(INN, dict(data=row)), row)}
    assert not search.evidence(f, records, [])
    row["Руковод"][0]["Недост"] = False
    assert search.evidence(f, records, [])[0]["director"]


def test_foreign_applicant_must_be_named_in_two_places_and_not_a_partner():
    cover = "BRN — платформа Bright Network Limited"
    doc = deck(cover, "Заявитель проекта ▪ Bright Network Limited Участники проекта")
    result = web.foreign_name(search.facts(doc, dict(brand="BRN")))
    assert result == dict(company="Bright Network Limited", slides=[1, 2], applicant=True)
    doc["slides"][1]["text"] = "Партнёры Bright Network Limited"
    assert not web.foreign_name(search.facts(doc, dict(brand="BRN")))


def gleif():
    return dict(
        id=LEI,
        attributes=dict(
            lei=LEI,
            entity=dict(
                legalName=dict(name="Northstar SE"), status="ACTIVE", registeredAs="101 345 111"
            ),
            registration=dict(status="ISSUED", corroborationLevel="FULLY_CORROBORATED"),
        ),
    )


def register(*rows, last=1):
    r = Mock()
    r.json.return_value = dict(
        data=list(rows), meta=dict(pagination=dict(total=len(rows), lastPage=last))
    )
    return Mock(get=AsyncMock(return_value=r))


async def test_lookup_public_only_and_never_grants_recipient(tmp_path):
    doc = deck("Northstar", "Northstar SE. Условия сделки 99 млн")
    f = search.facts(doc, dict(brand="Northstar"))
    src = source(url="https://northstar.org/legal", text="Company Northstar SE. 101345111")
    label = web.foreign_evidence(f, [src])
    client = register(gleif())
    assert not await web.registry_evidence(client, f, label, [dict(src, read=False)])
    assert not await web.registry_evidence(client, dict(f, text={1: "confidential"}), label, [src])
    client.get.assert_not_awaited()
    data = await web.registry_evidence(client, f, label, [src])
    assert data["number_match"] and data["url"].endswith(LEI)
    assert client.get.await_args.kwargs["params"] == {
        "filter[entity.legalName]": "Northstar SE",
        "page[size]": 10,
    }
    ir.save(
        tmp_path,
        dict(
            digest=web.verification.digest(doc),
            foreign=dict(label, gleif=data),
            checked="2026-01-03",
            candidates=[],
        ),
    )
    summary = dict(name="deck")
    ir.view(tmp_path, doc, None, summary)
    note = summary["identity_review"]["foreign"]
    assert note["sources"][-1]["url"] == data["url"]
    assert "регистрационный номер" in note["text"] and "не установлен" in note["text"]
    assert "bound" not in summary["identity_review"]
    src["text"] = "Northstar SE"
    assert not (await web.registry_evidence(client, f, label, [src]))["number_match"]


@pytest.mark.parametrize("problem", ["duplicate", "inactive", "lapsed", "incomplete", "other"])
async def test_ambiguous_or_expired_lei_is_not_confirmation(problem):
    doc = deck("Northstar", "Northstar SE")
    f = search.facts(doc, dict(brand="Northstar"))
    src = source(url="https://northstar.org/legal", text="Northstar SE. 101345111")
    row = gleif()
    if problem == "inactive":
        row["attributes"]["entity"]["status"] = "INACTIVE"
    if problem == "lapsed":
        row["attributes"]["registration"]["status"] = "LAPSED"
    if problem == "other":
        row["attributes"]["entity"]["legalName"]["name"] += " Ltd"
    client = register(
        *([row] * 2 if problem == "duplicate" else [row]), last=2 if problem == "incomplete" else 1
    )
    assert not await web.registry_evidence(client, f, web.foreign_evidence(f, [src]), [src])


async def test_team_ceo_does_not_assign_recipient_or_bypass_financial_controls(
    monkeypatch, tmp_path
):
    doc = example()
    doc["slides"].append(dict(number=6, text="Команда. Директор продукта, CEO и CTO"))
    sources = [
        source(text=f"{COMPANY} ИНН {INN}"),
        source(url="https://north-view.ru/products", text=f"North View. ИНН {INN}"),
    ]
    (candidate,) = options(doc, sources)
    assert candidate["owner_pages"] and candidate["product_url"] != candidate["legal_url"]
    assert not options(doc, sources[:1])[0]["owner_pages"]
    assert not options(
        doc,
        [
            sources[0],
            source(url="https://north-view.ru/products", text=f"info@north-view.ru ИНН {INN}"),
        ],
    )[0]["owner_pages"]
    snap = dict(group=False, candidates=[candidate], recommendation=INN)
    row = card()
    entity = web.russian.identify(INN, dict(data=row))
    monkeypatch.setattr(ir.identity_probe, "select", AsyncMock(return_value=None))
    monkeypatch.setattr(
        ir.automatic, "resolve", AsyncMock(side_effect=ir.automatic.UnresolvedError("Нет"))
    )
    monkeypatch.setattr(search, "research", AsyncMock(return_value=(snap, {INN: (entity, row)})))
    selection = await ir.select(doc, {"CHECKO_API_KEY": "test"}, Mock())
    binding = ir.automatic.Binding(**selection["binding"])
    assert binding.identity["maker"]["source"] == sources[1]["url"]
    assert binding.team_match and "получатель инвестиций" in binding.basis
    verify = AsyncMock(return_value={})
    monkeypatch.setattr(ir.v, "verify", verify)
    await ir.automatic.verify_binding(doc, {}, None, None, binding)
    assert isinstance(verify.await_args.args[1], ir.v.RegistryOnly)
    ir.save(tmp_path, selection["review"])
    view = dict(name="deck")
    ir.view(tmp_path, doc, dict(profile=dict(inn=INN)), view)
    assert "recipient" not in view
    assert {s["url"] for s in view["identity_review"]["sources"] if "url" in s} == {
        entity["registry"],
        SITE,
        sources[1]["url"],
    }


def test_overseas_applicant_does_not_hide_unverified_local_company(tmp_path):
    doc = deck(
        "BRN Bright Network Limited",
        "Заявитель проекта Bright Network Limited",
        f"Проект {COMPANY}",
    )
    foreign = web.foreign_name(search.facts(doc, dict(brand="BRN")))
    snap = dict(
        digest=web.verification.digest(doc),
        foreign=foreign,
        candidates=[],
        literal=dict(company=COMPANY, slides=[3]),
        checked="2026-01-03",
    )
    ir.save(tmp_path, snap)
    view = dict(name="deck")
    ir.view(tmp_path, doc, None, view)
    first, second = view["identity_review"]["notes"]
    assert "заявитель" in first["text"] and first["sources"][1]["part"] == 2
    assert second["company"] == COMPANY and second["sources"][0]["part"] == 3
