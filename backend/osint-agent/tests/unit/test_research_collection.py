from datetime import date

import httpx
import pytest

from osint_agent.market.providers.base import SearchPage, SourceStatus
from osint_agent.market.providers.exa_search import ExaSearchProvider
from osint_agent.market.providers.openalex import OpenAlexProvider
from osint_agent.market.providers.tavily_search import TavilySearchProvider
from osint_agent.market.research_budget import ResearchBudget
from osint_agent.research.collector import collect, plan
from osint_agent.research.ops import OpsProvider, parse_biblio

TOPIC = ("мембраны", "separation membranes", date(2026,1,1))
XML = b"""<ops:world-patent-data xmlns:ops="http://ops.epo.org">
<exchange-document country="EP" doc-number="123" kind="A1" family-id="45">
<publication-reference><document-id><date>20001231</date></document-id></publication-reference>
<priority-claim><date>19990705</date></priority-claim>
<invention-title>Test membrane</invention-title>
<applicant-name><name>Test Co</name></applicant-name></exchange-document></ops:world-patent-data>"""


def test_plan():
    tasks = plan(*TOPIC)
    assert len({r.text for r in tasks}) == len(tasks)
    assert {(r.section,r.lang) for r in tasks if not r.second_pass} == {
        (k,lang) for k in ("technology","patents","competitors","market","demand") for lang in ("ru","en")}
    with pytest.raises(ValueError):
        plan("пример","",TOPIC[-1])


@pytest.mark.asyncio
async def test_default_deny_and_limit():
    seen = []
    def handler(req):
        seen.append(req)
        return httpx.Response(200,json={"results":[]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        src = {"web":ExaSearchProvider(api_key="mock",client=client)}
        out = await collect(*TOPIC,src,ResearchBudget())
        assert not seen and out["attempts"][0]["status"] == "blocked"
        out = await collect(*TOPIC,src,ResearchBudget(max_search_queries=2),allow=lambda *_: True)
        assert len(seen)==2 and not out["leads"]
        assert {a["status"] for a in out["attempts"]} >= {"budget_exhausted","not_configured","empty"}


@pytest.mark.asyncio
@pytest.mark.parametrize("web",[ExaSearchProvider,TavilySearchProvider])
async def test_real_clients_with_simulated_http(web):
    def handler(req):
        if req.url.host=="ops.epo.org":
            assert req.headers["x-ops-range"]=="1-8" and req.url.params["q"].startswith("ta=")
            return httpx.Response(200,content=XML)
        if req.url.host=="api.openalex.org":
            assert req.url.params["filter"]=="to_publication_date:2026-01-01"
            return httpx.Response(200,json={"results":[{"doi":"https://doi.org/10.demo/x",
                "abstract_inverted_index":{"test":[1],"sample":[0]}}]})
        return httpx.Response(200,json={"results":[
            {"url":"https://one.example/p?utm_source=x","title":"A","published_date":"2025-01-01"},
            {"url":"https://one.example/p#fragment","title":"A","published_date":"2025-01-01"},
            {"url":"https://two.example/p","title":"B","published_date":"2025-10-12"},
            {"url":"https://later.example/","title":"C","published_date":"2026-01-02"},
        ]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        src = {"web": web(api_key="mock",client=client),
               "science":OpenAlexProvider(api_key="mock",client=client),
               "ops":OpsProvider("mock",client)}
        result = await collect(*TOPIC,src,ResearchBudget(),allow=lambda *_:True)
    items = {d["url"]:d for d in result["leads"]}
    assert len(items)==4 and "https://one.example/p" in items
    assert items["https://doi.org/10.demo/x"]["freshness"]=="undated"
    assert items["https://doi.org/10.demo/x"]["matches"][0]["record"]["abstract"]=="sample test"
    assert any(d["freshness"]=="historical" and d["matches"][0]["record"]["family"]=="45" for d in items.values())
    assert result["attempts"][0]["after_cutoff"]==1
    assert any(a["status"]=="enough_recent_hosts" for a in result["attempts"])
    assert all(v["status"]=="candidate" for v in items.values())


@pytest.mark.asyncio
async def test_second_pass_and_distinct_failures():
    class Web:
        name="web"
        async def search(self,*args,**kwargs):
            raise RuntimeError("private message")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(429))) as client:
        ops = OpsProvider("mock",client)
        assert (await OpsProvider("",client).search("test")).status == SourceStatus.not_configured
        result=await collect(*TOPIC,{"web":Web(),"ops":ops},ResearchBudget(),allow=lambda *_:True)
        assert result["attempts"][6]["status"]=="rate_limited"
        assert result["attempts"][-1]["status"]=="provider_error" and "private message" not in repr(result)


def test_biblio_only():
    item=parse_biblio(XML)[0]
    assert item["publication"]=="EP.123.A1" and item["priority_dates"]==["1999-07-05"]
    assert item["publication_date"]=="2000-12-31" and item["read_level"]=="bibliography"
    assert item["applicants"]==["Test Co"] and "claims" not in item
    with pytest.raises(ValueError):
        parse_biblio(b"<error/>")
    with pytest.raises(ValueError):
        parse_biblio(b'<!DOCTYPE test><test/>')
