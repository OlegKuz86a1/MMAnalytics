import httpx

from osint_agent.pitchdeck.eis_summary import summarize
from osint_agent.research import independent, service, standalone


def test_company_and_related_contracts_are_not_double_counted():
    r = dict(
        reg="131",
        law="44",
        date="2025-12-01",
        amount="100 RUB",
        kind="product",
        url="https://zakupki.gov.ru/epz/contract/card",
        buyer_name="Заказчик",
    )
    intel = dict(
        procurement={"items": [dict(r, name="Компания проекта", status="verified")]},
        market_contracts={
            "entries": [
                r,
                r,
                dict(r, reg="132", date="2026-01-03"),
                dict(r, reg="136", amount=""),
                dict(r, reg="133", excluded=True),
                dict(r, reg="134", url="https://invalid.org"),
                dict(r, reg="135", date="2026-12-22"),
                dict(r, reg="111", kind="related", law="223"),
            ]
        },
    )
    goods, other = summarize(intel, "2026-12-21")
    assert goods["count"] == 3 and goods["own"] == 1 and other["count"] == 1
    assert [r["count"] for r in goods["annual"]] == [1, 2]
    assert goods["annual"][1]["total"] == "100 ₽" and goods["annual"][1]["priced"] == 1
    assert goods["annual"][0]["buyer"] == "Заказчик"


async def test_registry_only_search_preserves_links_and_does_not_forward_token():
    keys = {"ROSPATENT": True, "ROSPATENT_TOKEN": "dummy", "EXA_API_KEY": "unused"}
    topic = independent.PublicTopic(
        tool="patents", ru="мембранный насос", en="diaphragm pump", patent_only=True
    )
    _, t, requests, preview = independent.prepare(topic, keys)
    assert len(requests) == 2 and "dummy" not in str(preview)

    def send(request):
        if request.url.host == "patents.google.com":
            assert "Authorization" not in request.headers
            return httpx.Response(404)
        assert request.url.host == "searchplatform.rospatent.gov.ru"
        assert request.headers["Authorization"] == "Bearer dummy"
        country = "RU" if "насос" in request.content.decode() else "CA"
        common = dict(
            document_number="00123456",
            kind="A1",
            publishing_office=country,
            publication_date="2020.01.01",
        )
        return httpx.Response(
            200,
            json={
                "hits": [
                    dict(
                        id=country + "00123456A1_20200101",
                        common=common,
                        biblio={"en": {"title": "Diaphragm pump", "applicant": [{"name": "Lab"}]}},
                    )
                ]
            },
        )

    result = await service.run(
        t,
        lambda _: None,
        keys=keys,
        transport=httpx.MockTransport(send),
        approved_requests=requests,
    )
    items = list(standalone._patents(result))
    assert {x["number"] for x in items} == {"RU123456A1", "CA123456A1"}
    assert all(x["registry_url"] and x["applicants"] == ["Lab"] and not x["claims"] for x in items)
