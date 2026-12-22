import json
from unittest.mock import AsyncMock

import httpx
import pytest

from osint_agent.api import pitchdeck
from osint_agent.pitchdeck import automatic as a
from osint_agent.pitchdeck import project, team_search
from osint_agent.research import industry_reader

BRAND = "Spektr"
PERSON = "Петров Сергей Александрович"
OTHER = "Иванова Анна Викторовна"
INN = "7707083893"
OLD = "5905062274"
OGRN = "1027700132195"
ALT = "1195958036482"


def deck():
    return dict(
        slides=[
            dict(number=1, text=f"Проект: {BRAND} Radar\nПромышленная автоматизация"),
            dict(number=2, text="Команда Spektr\nФИО: " + PERSON + "\nФИО: " + OTHER),
            dict(number=3, text="Отзывы клиентов\nДиректор Иванов Иван Иванович"),
        ]
    )


def test_enabled_with_key_unless_disabled(monkeypatch):
    monkeypatch.delenv("MMA_DECK_AUTO", raising=False)
    monkeypatch.setenv("MMA_DECK_CHECKO_API_KEY", "test")
    assert pitchdeck.auto_enabled()
    monkeypatch.setenv("MMA_DECK_AUTO", "0")
    assert not pitchdeck.auto_enabled()


def test_explicit_project_and_team_only():
    assert team_search.signals(deck()) == (BRAND, {PERSON: 2, OTHER: 2})
    d = deck()
    d["slides"][0]["text"] = "Презентация клиента"
    assert team_search.signals(d) == ("", {})


def test_footer_kept_separate():
    doc = industry_reader.parse(
        "https://spektr.test/",
        (
            "<html><body>Main<footer><p>ИНН " + INN + "</p><p>Лишнее</p></footer></body></html>"
        ).encode(),
        "text/html",
    )
    assert doc["legal_labels"] == ["ИНН " + INN]
    assert INN not in "".join(doc["pages"])


def registry(monkeypatch):
    queries = []
    maker = httpx.AsyncClient

    def handler(req):
        body = json.loads(req.content)
        assert req.url.host == "api.checko.ru"
        if req.url.path.endswith("/search"):
            queries.append((body["by"], body["query"]))
            hits = (
                [dict(ИНН=OLD), dict(ИНН=INN)] if body["by"] == "founder-name" else [dict(ИНН=INN)]
            )
            if body["by"] == "name" and body["query"] == "СПЕКТР ГРУПП":
                hits = [dict(ИНН=n, НаимСокр='ООО "СПЕКТР ГРУПП"') for n in (OLD, INN)]
            data = dict(Записи=hits, ЗапВсего=len(hits))
        else:
            inn = body["inn"]
            data = dict(
                ИНН=inn,
                ОГРН=OGRN if inn == INN else ALT,
                НаимСокр='ООО "СПЕКТР ГРУПП"',
                Контакты=dict(ВебСайт="spektr.test"),
                Статус=dict(Код="001"),
                Руковод=[dict(ФИО=PERSON)] if inn == INN else [],
                Учред=dict(ФЛ=[dict(ФИО=PERSON), dict(ФИО=OTHER)]),
            )
        return httpx.Response(200, json=dict(meta=dict(status="ok"), data=data))

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: maker(transport=httpx.MockTransport(handler), **kw)
    )
    return queries


async def test_same_legal_title_disambiguated_from_team_and_site(monkeypatch):
    queries = registry(monkeypatch)
    sample = deck()
    sample["slides"][0]["text"] = 'ООО "СПЕКТР ГРУПП"'
    sample["slides"][1]["text"] = "Команда\n" + PERSON.upper()
    site = AsyncMock(return_value=({INN}, set(), {INN: "https://spektr.test/requisites"}, {}))
    monkeypatch.setattr(a, "site_identity", site)
    binding = await a.resolve(sample, "key")
    assert binding.identity["inn"] == INN and binding.team_match
    assert queries == [("name", "СПЕКТР ГРУПП"), ("leader-name", PERSON), ("founder-name", PERSON)]


async def test_two_entities_share_site_and_team(monkeypatch):
    queries = registry(monkeypatch)
    site = "https://spektr.test"

    async def read(url, domain):
        pages = ["Компания"]
        links = {
            site + "/": [("Contacts", site + "/contacts")],
            site + "/ru": [("Контакты", site + "/ru/contacts")],
        }
        return dict(
            url=url,
            pages=pages,
            links=links.get(url, []),
            legal_labels=["ИНН " + INN] if url.endswith("/ru/contacts") else [],
        )

    reader = AsyncMock(side_effect=read)
    monkeypatch.setattr(industry_reader, "read", reader)
    binding = await a.resolve(deck(), "key")
    assert binding.team_match and binding.identity["inn"] == INN
    assert binding.slides == [1, 2] and binding.source == site + "/ru/contacts"
    assert reader.await_count == 3
    assert set(queries) == {
        ("name", BRAND),
        ("leader-name", PERSON),
        ("founder-name", PERSON),
        ("leader-name", OTHER),
        ("founder-name", OTHER),
    }


@pytest.mark.parametrize("ids", [set(), {INN, OLD}, {"7812014560"}])
async def test_conflict_requires_review(monkeypatch, ids):
    registry(monkeypatch)
    monkeypatch.setattr(
        a,
        "site_identity",
        AsyncMock(return_value=(ids, set(), {i: "https://spektr.test" for i in ids}, {})),
    )
    with pytest.raises(a.UnresolvedError):
        await a.resolve(deck(), "key")


def test_report_distinguishes_secondary_product_research():
    v = {"alerts": ["Уточнить заявителя"], "market": [], "competitor": []}
    evidence = dict(metrics=[dict(sources=[dict(url="https://example.test/")])], rivals=[{}])
    assert project.source_notes(v, evidence) == v["alerts"]
