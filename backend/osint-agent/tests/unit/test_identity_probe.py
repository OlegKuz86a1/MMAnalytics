"""Exercise the local model contract with synthetic slides and registry records."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import identity_probe as ip
from osint_agent.pitchdeck import identity_review as ir
from osint_agent.pitchdeck import identity_search as search
from osint_agent.pitchdeck import verification as v
from osint_agent.pitchdeck import workflow

INN, OGRN = "7707083893", "1027700132195"
OTHER, OTHER_OGRN = "5905062274", "1195958036482"


def deck():
    return dict(
        slides=[
            dict(number=1, text="Проект: Полярис"),
            dict(number=4, text="История. ООО «Полярис» основано в 2012 году."),
            dict(number=12, text="Команда проекта. Генеральный директор Иван Петров"),
            dict(number=16, text="ООО «Полярис» Офис в г. Казань"),
            dict(number=17, text="Наши клиенты. ООО «Север»"),
        ]
    )


def selection(**changes):
    return dict(
        dict(
            organizations=[1, 2],
            director="Иван Петров",
            director_slide=12,
            title="Генеральный директор",
            city="Казань",
            city_slide=16,
        ),
        **changes,
    )


def company(inn=INN, ogrn=OGRN):
    return dict(
        ИНН=inn,
        ОГРН=ogrn,
        НаимСокр='ООО "ПОЛЯРИС"',
        Статус=dict(Код="001"),
        ДатаРег="2012-08-20",
        ЮрАдрес=dict(НасПункт="г. Казань"),
        Руковод=[dict(ФИО="ПЕТРОВ ИВАН СЕРГЕЕВИЧ")],
    )


@pytest.fixture
def case(monkeypatch):
    model = SimpleNamespace(model="qwen4", chat_json=AsyncMock(return_value=selection()))
    records = {INN: company()}
    hits = {
        INN: dict(name=records[INN]["НаимСокр"], ogrn=OGRN),
        OTHER: dict(name="ООО «Полярис-Сервис»", ogrn=OTHER_OGRN),
    }
    lookup = AsyncMock(return_value=(hits, False))
    monkeypatch.setattr(ip.team_search, "search_pages", lookup)
    monkeypatch.setattr(
        ip.russian,
        "registry",
        AsyncMock(side_effect=lambda client, key, inn: dict(data=records[inn])),
    )
    money = dict(inn=INN, ogrn=OGRN, years=[dict(year=2025, revenue=120, net_profit=0)])
    monkeypatch.setattr(v, "finances", AsyncMock(return_value=money))
    return SimpleNamespace(model=model, records=records, hits=hits, lookup=lookup, money=money)


@pytest.mark.asyncio
async def test_early_result_reused_after_image_reading(case, tmp_path):
    report = deck()
    slides = [SimpleNamespace(**p) for p in report["slides"]]
    await ip.prime(tmp_path, slides, case.model, "key")
    assert case.lookup.await_args.args[2:] == ("name", "Полярис")
    assert "Север" not in case.model.chat_json.await_args.args[0]
    assert len(ip.russian.registry.await_args_list) == 1
    status = workflow.status(dict(status="running", done_slides=1, total_slides=17), tmp_path)
    assert status["candidate"]["inn"] == INN
    assert status["candidate"]["years"] == [dict(case.money["years"][0], url=None)]
    report.update(_identity_hint=ip.cached(tmp_path), _images={"2": {"text": ["Логотип"]}})
    result = await ir.select(report, {"CHECKO_API_KEY": "key"}, case.model)
    assert result["review"]["bound"] == INN
    assert result["review"]["slides"] == [1, 4, 12, 16]
    assert result["review"]["extraction"]["person"] == "Иван Петров"
    case.model.chat_json.assert_awaited_once()
    assert (
        await v.verified_accounts(None, "key", v.RegistryOnly(inn=INN), OGRN, report) == case.money
    )
    v.finances.assert_awaited_once()
    await v.verified_accounts(None, "key", v.RegistryOnly(inn=OTHER), OTHER_OGRN, report)
    assert v.finances.await_count == 2
    assert "candidate" not in workflow.status(dict(status="failed"), tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", ["duplicate", "partial", "director", "year", "city", "ogrn", "uncertain", "name"]
)
async def test_conflicting_or_incomplete_cards_never_bind(case, change):
    row = case.records[INN]
    if change == "duplicate":
        case.records[OTHER] = company(OTHER, OTHER_OGRN)
        case.hits[OTHER]["name"] = row["НаимСокр"]
    elif change == "partial":
        case.lookup.return_value = (case.hits, True)
    elif change == "director":
        row["Руковод"][0]["ФИО"] = "Петров Николай Иванович"
    elif change == "year":
        row["ДатаРег"] = "2023-08-20"
    elif change == "city":
        row["ЮрАдрес"]["НасПункт"] = "г. Набережные Челны"
    elif change == "ogrn":
        row["ОГРН"] = OTHER_OGRN
    elif change == "uncertain":
        row["Руковод"][0]["Недост"] = True
    elif change == "name":
        row["НаимСокр"] = "ООО «Изменённое название»"
    assert await ip.probe(deck(), "key", case.model) is None


@pytest.mark.parametrize(
    "changes",
    [
        dict(organizations=[3]),
        dict(organizations=[]),
        dict(organizations=1),
        dict(director_slide=1),
        dict(director="Иван Петрович"),
        dict(director="Пётр Иванов"),
        dict(title="Директор по продажам"),
    ],
)
def test_untrusted_answer_must_point_to_literal_slides(changes):
    report = deck()
    assert not ip.validate(report, ip.snippets(report), selection(**changes))


@pytest.mark.parametrize(
    "title",
    [
        "Технический директор Иван Петров",
        "Иван Петров директор по развитию",
        "Директор Иван Петров Иванович",
    ],
)
def test_truncated_job_or_name(title):
    report = deck()
    report["slides"][2]["text"] = "Команда. " + title
    assert not ip.validate(report, ip.snippets(report), selection(title="директор"))


@pytest.mark.asyncio
async def test_short_name_alone_does_not_bind(case):
    report = deck()
    report["slides"][1]["text"] = "ООО «Полярис»"
    case.model.chat_json.return_value = selection(city="")
    assert await ip.probe(report, "key", case.model) is None
    assert not search.officer_matches("Иван Петрович Петров", "Петров Иван Сергеевич")
    assert search.officer_matches("Иван Сергеевич Петров", "Петров Иван Сергеевич")
    assert search.officer_matches("Петров Иван", "Петров Иван Сергеевич")


@pytest.mark.parametrize(
    "extra",
    [
        "Получатель инвестиций — ООО «Факел»",
        "Структура группы. ООО «Полярис» и ООО «Факел»",
        "ИНН " + OTHER,
    ],
)
@pytest.mark.asyncio
async def test_later_evidence_overrides_preview(case, extra):
    report = deck()
    report["_identity_hint"] = await ip.probe(report, "key", case.model)
    report["_images"] = {"16": dict(text=[extra])}
    assert (await ip.select(report, "key", case.model))["blocked"]


@pytest.mark.asyncio
async def test_wrong_director_is_not_overridden_by_older_name_only_path(case, monkeypatch):
    case.records[INN]["Руковод"][0]["ФИО"] = "Иванов Пётр Иванович"
    weaker = AsyncMock()
    monkeypatch.setattr(ip.automatic, "resolve", weaker)
    snapshot = dict(group=False, candidates=[], incomplete=False)
    monkeypatch.setattr(search, "research", AsyncMock(return_value=(snapshot, {})))
    decision = await ir.select(deck(), dict(CHECKO_API_KEY="key"), case.model)
    assert "binding" not in decision and decision.get("message")
    weaker.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_or_different_document_preview(case, tmp_path):
    report = deck()
    await ip.precheck(tmp_path, report, case.model, "key")
    hint = ip.cached(tmp_path)
    report["_identity_hint"] = hint
    report["slides"][0]["text"] = "Другой проект"
    assert not await ip.select(report, "key", case.model)
    ip.documents.store(tmp_path / ip.FILE, dict(hint, created=0))
    assert ip.preview(tmp_path) is None


@pytest.mark.asyncio
async def test_legal_cover_must_be_unique_when_no_city_domain_or_year(case):
    a = deck()
    a["slides"][0]["text"] = "ООО «Полярис»"
    a["slides"][1]["text"] = "ООО «Полярис»"
    case.model.chat_json.return_value = selection(city="")
    assert (await ip.probe(a, "key", case.model))["binding"]["identity"]["inn"] == INN
    case.records[OTHER] = company(OTHER, OTHER_OGRN)
    case.records[OTHER]["Руковод"] = []
    case.hits[OTHER]["name"] = case.records[INN]["НаимСокр"]
    assert not await ip.probe(a, "key", case.model)


@pytest.mark.asyncio
async def test_explicit_tax_id_preview_never_replaces_final_check(case, tmp_path, monkeypatch):
    a = deck()
    a["slides"][0]["text"] = "ИНН " + INN
    ident = ip.russian.identify(INN, dict(data=case.records[INN]))
    binding = ip.automatic.Binding(ident, OGRN, [1], "ИНН в документе", ident["registry"])
    monkeypatch.setattr(ip.automatic, "resolve", AsyncMock(return_value=binding))
    await ip.precheck(tmp_path, a, case.model, "key")
    assert ip.preview(tmp_path)["inn"] == INN
    a["_identity_hint"] = ip.cached(tmp_path)
    assert not await ip.select(a, "key", case.model)
    case.model.chat_json.assert_not_called()


@pytest.mark.asyncio
async def test_officer_and_single_registry_domain_when_cover_names_only_product(case):
    a = deck()
    a["slides"][0]["text"] = "Новый продукт"
    a["slides"].append(dict(number=20, text="Контакты https://polaris.ru"))
    row = case.records[INN]
    row["Контакты"] = dict(ВебСайт="polaris.ru")
    assert (await ip.probe(a, "key", case.model))["binding"]["slides"] == [4, 12, 16, 20]
    row["Контакты"] = dict(ВебСайт="unrelated.ru")
    assert not await ip.probe(a, "key", case.model)


@pytest.mark.asyncio
async def test_domain_and_full_director_without_company_name(case):
    a = dict(
        slides=[
            dict(number=1, text="Новый продукт"),
            dict(number=12, text="Команда. Генеральный директор Петров Иван Сергеевич"),
            dict(number=16, text="Наш сайт https://polaris.ru"),
        ]
    )
    row = case.records[INN]
    row["Контакты"] = dict(ВебСайт="polaris.ru")
    case.model.chat_json.return_value = selection(
        organizations=[], director="Петров Иван Сергеевич", city=""
    )
    case.hits.pop(OTHER)
    result = await ip.probe(a, "key", case.model)
    assert result["binding"]["slides"] == [12, 16]
    assert case.lookup.await_args.args[2:] == ("leader-name", "Петров Иван Сергеевич")
    row["Контакты"] = dict(ВебСайт="unrelated.ru")
    assert not await ip.probe(a, "key", case.model)
    a["slides"][1]["text"] = "Команда. Генеральный директор Петров Иван"
    case.model.chat_json.return_value = selection(organizations=[], director="Петров Иван", city="")
    case.lookup.reset_mock()
    assert not await ip.probe(a, "key", case.model)
    case.lookup.assert_not_awaited()


@pytest.mark.asyncio
async def test_fallback_keeps_short_names_only_as_corroboration(case):
    report = deck()
    f = search.facts(report, dict(brand="Полярис", people=[dict(name="Иван Петров", slide=12)]))
    assert f["short_people"] == {"Иван Петров": 12} and not f["people"]
    await search.registry_hits(None, "key", f)
    case.lookup.assert_awaited_once_with(None, "key", "name", "Полярис")
    row = case.records[INN]
    ident = ip.russian.identify(INN, dict(data=row))
    (candidate,) = search.evidence(f, {INN: (ident, row)}, [])
    assert candidate["slides"] == [1, 12] and not candidate["director"]
    row["Руковод"][0]["Недост"] = True
    assert not search.evidence(f, {INN: (ident, row)}, [])
