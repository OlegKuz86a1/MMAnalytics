import json
from datetime import date, timedelta

import pytest

from osint_agent.pitchdeck import verification as v

P = v.PublicProfile(inn="7707083893", domain="example.org", ru="датчики", en="sensors")
REPORT = dict(
    slides=[dict(number=1, text="ИНН 7707083893"), dict(number=2, text="оборот 3405523580")],
    entities=[dict(kind="inn", text="7707083893"), dict(kind="inn", text="3405523580")],
)
FIN = dict(years=[dict(year=2023, revenue=9000000, net_profit=1000000)])
F = dict(
    years=[2023],
    amount=8000000,
    unit_kind="RUB",
    period_raw="2023",
    label="Выручка",
    slide=1,
    metric="revenue",
    status="forecast",
    verdict="correct",
    value_in_text=True,
)


def test_wrong_profile_and_unlabelled_id():
    r = dict(REPORT)
    v.clean_legacy(r)
    assert [i["text"] for i in r["entities"]] == [P.inn]
    assert v.anchors(r, P) == ([1], [])
    assert v.anchors(dict(slides=[dict(number=1, text="evil-example.org example.org.xyz")]), P) == (
        [],
        [],
    )
    with pytest.raises(ValueError):
        v.PublicProfile(**P.model_dump(), slides="do not send")


def test_forecast_does_not_count_as_misstatement():
    rows = v.financial_rows(dict(facts=[F]), FIN, "")
    assert rows[0]["kind"] == "plan" and "выше на 1 млн" in rows[0]["external"]


@pytest.mark.parametrize(
    "change",
    [
        dict(years=[]),
        dict(metric="gmv"),
        dict(label="Доход"),
        dict(period_raw="1 кв. 2023"),
        dict(entity="Филиал"),
        dict(unit_kind="USD"),
        dict(needs_review=True),
        dict(amount_high=100),
        dict(verdict="wrong"),
    ],
)
def test_no_misleading_comparison(change):
    assert not v.financial_rows(dict(facts=[dict(F, **change)]), FIN, "")


def test_private_cache_is_bound_to_slides(tmp_path):
    v.write_bound(tmp_path, dict(digest=v.digest(REPORT)))
    assert v.read_bound(tmp_path, REPORT)
    assert not v.read_bound(tmp_path, dict(REPORT, slides=[]))


def test_cache_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(v, "root", lambda: tmp_path)
    folder = tmp_path / ".pitch-public"
    folder.mkdir()
    path = folder / v.cache_name(P)
    data = dict(
        cutoff=date.today().isoformat(),
        profile=P.model_dump(),
        attempts=[],
        deep=dict(
            sources=[
                dict(
                    kind="market",
                    status="matched",
                    host="news.com",
                    title="Sensors",
                    quote="Public information",
                    url="https://news.com/topic",
                )
            ]
        ),
    )
    path.write_text(json.dumps(data))
    assert v.cached_search(P)
    assert not v.cached_search(P.model_copy(update={"ru": "газ"}))
    for patch in [dict(profile={}), dict(cutoff=(date.today() - timedelta(days=31)).isoformat())]:
        path.write_text(json.dumps(dict(data, **patch)))
        assert not v.cached_search(P)


@pytest.mark.asyncio
async def test_failure_does_not_blend_companies(monkeypatch):
    async def lookup(*args):
        return dict(domain="unrelated.com", company="Other"), "1027700132195"

    monkeypatch.setattr(v, "registry_data", lookup)
    with pytest.raises(ValueError, match="нет выбранных"):
        await v.verify(dict(REPORT, slides=[]), P, {"CHECKO_API_KEY": "fake"})


@pytest.mark.asyncio
async def test_failed_live_search_uses_public_material_only(monkeypatch):
    async def lookup(*args):
        return dict(
            domain=P.domain,
            company="Example",
            legal_name="Example",
            registry="https://example.org/",
        ), "1027700132195"

    async def finance(*args):
        return dict(FIN, report_links={})

    async def offline(*args):
        raise TimeoutError

    monkeypatch.setattr(v, "registry_data", lookup)
    monkeypatch.setattr(v, "finances", finance)
    monkeypatch.setattr(v, "collect_public", offline)
    monkeypatch.setattr(
        v,
        "cached_search",
        lambda p: dict(
            cutoff=date.today().isoformat(),
            attempts=[dict(status="ok", received=3, provider="search")],
            deep=dict(sources=[]),
        ),
    )
    result = await v.verify(
        REPORT, P, {"CHECKO_API_KEY": "hidden"}, {"digest": "wrong", "rows": ["private"]}
    )
    assert result["from_cache"] and not result["reviewed"] and "hidden" not in str(result)


def test_numeric_growth_and_zero_base():
    f = dict(F, metric="growth_rate", unit_kind="percent", amount=130)
    years = [*FIN["years"], dict(year=2022, revenue=10000000)]
    rows = v.financial_rows(dict(facts=[f]), dict(years=years), "")
    assert "-10 %" in rows[0]["external"] and rows[0]["kind"] == "review"
    years[1]["revenue"] = 0
    assert not v.financial_rows(dict(facts=[f]), dict(years=years), "")


def test_research_filter_and_period_guard():
    source = dict(
        host="research.com",
        kind="market",
        url="https://research.com/news",
        quote="The U.S. sensors market was estimated at USD 45 million in 2024.",
        title="Sensors",
        status="matched",
    )
    topic = v.Topic(**P.model_dump(), company="Example")
    search = dict(
        deep=dict(
            sources=[
                source,
                dict(source, status="lead", host="example.org"),
                dict(source, kind="competitor", role="context"),
            ]
        )
    )
    groups = v.materials(
        dict(slides=[dict(number=1, text="Sensors")], insights=[dict(section="market", slide=1)]),
        topic,
        search,
    )
    assert len(groups["market"]) == 1 and not groups["competitor"]
    fact = dict(
        F, years=[], label="Рынок США", metric="market_size", unit_kind="USD", quote="Рынок США"
    )
    assert v.compare_public(dict(facts=[fact]), groups)[0]["kind"] == "scope"

    assert not v.compare_public(dict(facts=[dict(fact, slide=12)]), groups)


def test_scope_does_not_merge_industrial_products():
    t = v.Topic(
        inn=P.inn,
        company="Plant",
        domain="example.org",
        ru="промышленные роботы",
        en="industrial robots",
    )
    r = dict(
        slides=[
            dict(number=1, text="Рынок промышленных роботов в РФ"),
            dict(
                number=2, text="Рынок насосов в РФ " + "описание " * 30 + "промышленные установки"
            ),
        ],
        facts=[
            dict(slide=n, label="Рынок РФ", metric="market_size", verdict="correct") for n in (1, 2)
        ],
    )
    s = dict(
        kind="market",
        url="https://research.com/topic",
        status="matched",
        host="research.com",
        title="Рынок",
        quote="В РФ рынок промышленных роботов составил 10 млрд рублей в 2025 году.",
    )
    assert v.materials(r, t, dict(deep=dict(sources=[s])))["market"][0]["pages"] == [1]


def test_keep_citations_separate_only_for_same_subject():
    now = date.today()
    link = {"url": "https://example.org/cat", "selected": True}
    old = dict(
        digest="abc",
        profile=P.model_dump(),
        ogrn="1027700132195",
        research_date=now.isoformat(),
        market=[link],
        competitor=[dict(link, url="https://example.org/robot")],
    )
    new = dict(old, market=[link], competitor=[], alerts=[], attempts=[dict(status="ok")])
    for change in (
        dict(ogrn="other"),
        dict(digest="other"),
        dict(profile={}),
        dict(from_cache=True),
        dict(attempts=[dict(status="error")]),
    ):
        mismatch = dict(new, **change)
        v.retain_sources(old, mismatch)
        assert "previous_sources" not in mismatch
    assert v.lost_sources(old, new)
    v.retain_sources(old, new)
    assert not v.lost_sources(old, new)
    assert new["competitor"] == [] and "market" not in new["previous_sources"]
    assert new["previous_sources"]["competitor"][0]["selected"]
    assert new["alerts"]
    expired = dict(old, research_date=(now - timedelta(days=31)).isoformat())
    live = dict(new)
    del live["previous_sources"]
    v.retain_sources(expired, live)
    assert not live.get("previous_sources")
