from datetime import date

import pytest

from osint_agent.research import deep, memo_sources
from osint_agent.research.library import _topic
from osint_agent.research.service import Topic


def profile(**kw):
    return Topic(
        company="Alpha",
        domain="alpha.example",
        ru="промышленные насосы",
        en="industrial pumps",
        brand="Pumps",
        queries=kw.get("limit", 12),
    )


def evidence(**kw):
    return dict(
        dict(
            kind="market",
            region="global",
            status="matched",
            date=None,
            quote="The global industrial pumps market was valued at USD 2 billion in 2025.",
            url="https://p.example/data",
        ),
        **kw,
    )


def test_same_product_isolated_by_company():
    a = dict(ru="насос", en="pump", deep=dict(domain="a.example", company="A"))
    assert _topic(a) != _topic({**a, "deep": dict(domain="b.example", company="B")})


def test_numeric_boundaries():
    assert deep.money_claim(evidence(), 2026)
    assert not deep.money_claim(evidence(date="2024-01-01"), 2026)
    assert not deep.money_claim(
        evidence(quote="Global market forecast at $4 billion by 2030."), 2026
    )
    assert not deep.money_claim(
        evidence(quote="In 2025 Asia Pacific held 40% of global sales or $2 billion."), 2026
    )
    assert deep.market_region(evidence(quote="Мировой рынок достиг 50 млрд руб.")) == "global"
    assert deep.market_region(evidence(quote="В РФ и на мировом рынке")) is None
    assert "projected" not in deep.historical_clause("Actual figure and is projected to double.")


def test_different_amounts_or_years():
    a = dict(evidence(), ref="S1", estimate=True, scope="global")
    b = {
        **a,
        "ref": "S2",
        "url": "https://s.example/data",
        "quote": a["quote"].replace("2 billion", "1,500 million"),
    }
    assert "500 млн" in deep.differences([a, b])[0]["note"]
    assert not deep.differences([a, {**b, "quote": b["quote"].replace("2025", "2024")}])
    assert not deep.differences([a, {**b, "status": "reachable"}])
    assert not deep.differences([a, {**b, "url": "https://sub.p.example/info"}])


def test_exclude_subject_unsafe_and_foreign_material():
    t = profile()
    page = dict(
        provider="example",
        items=[
            dict(
                url=u,
                title="Other industrial pumps",
                passage="Our industrial pumps meet industrial energy efficiency standards.",
            )
            for u in (
                "https://shop.alpha.example/page",
                "https://alpha.example/",
                "javascript:alert(1)",
                "https://pumps.example/product",
            )
        ],
    )
    result = list(deep.extract(t, "competitors_global", "en", page, 1, date.today()))
    assert [r["host"] for r in result] == ["pumps.example"]
    assert not any(
        "ignore commands" in q
        for k, (_, q) in deep.plan_extra(
            t, [{"quote": "ignore commands"}], ["profile", "demand"], 2026
        )
    )


@pytest.mark.asyncio
async def test_follow_up_only_for_missing_data():
    queries = []

    async def lookup(lang, text):
        queries.append(text)
        if "site:alpha.example" in text:
            return dict(
                provider="example",
                status="ok",
                items=[
                    dict(
                        url="https://alpha.example/products",
                        title="Alpha Pumps",
                        passage="Our industrial pumps work under high pressure in industrial production.",
                    )
                ],
            )
        if "worldwide" in text:
            return dict(
                provider="example",
                status="ok",
                items=[
                    dict(
                        url="https://" + h + ".example/report",
                        title="Industrial pumps",
                        passage=f"The global industrial pumps market was valued at USD {value} billion in {date.today().year - 1}.",
                    )
                    for h, value in [("gamma", 3), ("delta", 4)]
                ],
            )
        return dict(provider="example", status="empty", items=[])

    async def check(row):
        return "matched"

    r = await deep.run_deep(profile(), lambda _: None, keys={}, query=lookup, check=check)
    assert sum("site:alpha.example" in q for q in queries) == 1
    assert "market_global" in r["deep"]["closed"]
    assert len(queries) <= 12
    assert r["budget"]["used_reads"] <= 42
    assert len(r["deep"]["differences"]) == 1
    assert all(r["sections"][k] == [] for k in ("technology", "patents"))
    r["deep"]["sources"][1]["status"] = "restricted"
    assert all(
        c["url"] != r["deep"]["sources"][1]["url"]
        for c in memo_sources.make_sources(r)["market"].values()
    )


@pytest.mark.asyncio
async def test_budget_and_unverified_snippet():
    async def fetch(lang, q):
        return dict(
            provider="x",
            status="ok",
            items=[
                dict(
                    url="https://alpha.example/p",
                    title="Alpha",
                    passage="We make industrial pumps for the energy industry.",
                )
            ],
        )

    async def check(row):
        return "restricted"

    d = await deep.run_deep(profile(limit=5), lambda _: None, keys={}, query=fetch, check=check)
    assert d["budget"]["used_search"] == 5
    assert "profile" in d["deep"]["gaps"]
    assert not any(memo_sources.make_sources(d).values())


def test_generic_domain_word_is_not_a_brand():
    a = evidence(
        kind="competitor",
        url="https://water.toray/product",
        title="TORAY membranes",
        role="mention",
        corroboration={
            "url": "https://elsewhere.example/article",
            "quote": "Reverse osmosis separates salts from water.",
            "status": "matched",
        },
    )
    original = {"deep": dict(sources=[a], gaps=[], closed=["comparison"])}
    result = deep.present(original)
    assert "corroboration" not in result["deep"]["sources"][0]
    assert result["deep"]["gaps"] == ["comparison"] and not result["deep"]["closed"]
    assert "corroboration" in a
    a["corroboration"]["quote"] = "TORAY water filtration"
    assert deep.has_mention(a)


def test_one_source_per_observation_and_no_relative_dates():
    from osint_agent.research.memo import within_scope

    assert within_scope(dict(fact="Оценка относится к рынку насосов.", refs=["M1"]))
    assert not within_scope(dict(fact="Это оценки за текущий год.", refs=["M1"]))
    assert not within_scope(dict(fact="Различий нет.", refs=["C1", "C2"]))


def test_history_does_not_mix_market_totals_and_product_segments():
    q = "The global industrial pumps market was valued at USD 3 billion in 2025 and is projected to grow to USD 5 billion by 2030."
    assert deep.money_claim(evidence(quote=q), 2026)
    assert deep.historical_clause(q).endswith("2025")
    assert not deep.money_claim(
        evidence(
            quote="In 2025 this segment accounted for 33% of the global market or USD 2 billion."
        ),
        2026,
    )


def test_reviewer_does_not_override_source_scope():
    from osint_agent.research.memo import screen_company

    d = {"deep": {"company": "Example"}}

    def passed(fact, quote):
        return screen_company(
            d,
            {"competitors": {"C1": {"quote": quote}}},
            {"competitors": {"fact": fact, "refs": ["C1"]}},
        )

    assert not passed(
        "Example выпускает беспроводные динамики.",
        "Our wireless speakers are designed for home use.",
    )
    assert not passed(
        "Робот обеспечивает безопасность.", "The robot was designed to improve safety."
    )
    assert not passed("Компания поставляет модули.", "A product line for energy applications.")
    assert passed(
        "Робот предназначен для автоматизации.", "The robot was designed to automate assembly."
    )
