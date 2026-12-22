"""Cross-sector comparison and failure modes, without network access."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import verification as v
from osint_agent.research import rival_fit as f


def fixture():
    return dict(
        profile=dict(ru="Оптические датчики", en="optical sensors", domain="prism.example"),
        rival_stats=dict(pages=2),
        competitor=[dict(url="https://sensor.example/products", label="Demo")],
        reviewed=[dict(note="private")],
    )


def page(url, geo="Доставка в Вологде", role="Производим датчики на заказ"):
    who = "Линейка А" if "prism" in url else "Серия Б"
    return dict(
        url=url,
        pages=[
            "\n".join(
                [
                    who + " позволяет измерять толщину стекла с точностью 1 мм.",
                    who + " для стекольных заводов и лабораторий.",
                    geo,
                    role,
                ]
            )
        ],
    )


class Reviewer:
    def __init__(self, reject=None):
        self.reject = reject

    async def chat_json(self, prompt, **kwargs):
        assert "private" not in prompt
        if kwargs["schema"] is f.AUDIT_SCHEMA:
            if self.reject == "timeout":
                raise TimeoutError
            row = {k: k != self.reject for k in f.AXES}
            return {"reviews": [dict(site=0, **row)]}
        d = json.loads(prompt.removeprefix(f.PROMPT))

        def index(rows, term):
            return next(int(k) for k, v in rows.items() if term in v)

        a, b = d["A"], d["B"][0]["quotes"]
        return {
            "pairs": [
                dict(
                    site=0,
                    product_a=index(a, "толщину"),
                    product_b=index(b, "толщину"),
                    buyers_a=index(a, "заводов"),
                    buyers_b=index(b, "заводов"),
                )
            ]
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("reject", [None, "region", "business", "buyers", "product", "timeout"])
async def test_second_check_can_only_remove(reject):
    data = fixture()
    reader = AsyncMock(side_effect=lambda u, d: page(u))
    await f.enrich(data, Reviewer(reject), reader)
    fit = data["competitor"][0]["fit"]
    assert fit["reviewed"]
    assert (fit["kind"] == "direct") == (reject is None)
    if reject in f.AXES:
        assert fit["axes"][reject]["state"] == "unknown"
    if not reject:
        for axis in fit["axes"].values():
            assert axis["subject"]["url"] == "https://prism.example/"
            assert axis["candidate"]["url"] == "https://sensor.example/products"
            for side in ("subject", "candidate"):
                row = axis[side]
                assert row["quote"] in page(row["url"])["pages"][0]
    assert data["reviewed"] == [dict(note="private")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "geo,role,state",
    [
        ("Офис в Вологде", "Производим датчики для лабораторий", "possible"),
        ("Доставка в Вологде", "Официальный дилер компании", "alternative"),
        ("Не работаем в Вологде", "Производим датчики на заказ", "possible"),
        ("Доставка в Казани", "Производим датчики на заказ", "possible"),
    ],
)
async def test_model_cannot_override_missing_places_or_different_roles(geo, role, state):
    result = await f.evaluate(
        "optical sensors",
        [[page("https://prism.example/")], [page("https://b.example/", geo, role)]],
        Reviewer(),
    )
    assert result[0]["kind"] == state


@pytest.mark.asyncio
async def test_block_self_redirect_cache_and_failure():
    r = fixture()
    r["competitor"].append(dict(url="https://news.prism.example/"))
    reader = AsyncMock(side_effect=lambda u, d: page("https://foreign.example/"))
    await f.enrich(dict(r, from_cache=True), None, reader)
    reader.assert_not_called()
    await f.enrich(r, None, reader)
    assert all(x["fit"]["kind"] == "insufficient" for x in r["competitor"])
    assert all("news.prism" not in call.args[0] for call in reader.await_args_list)
    assert not r["rival_stats"]["comparison"]["pages"]


@pytest.mark.asyncio
async def test_invalid_indexes_and_duplicate_votes():
    a = [dict(quote="Продукт для покупателей", url="https://one.example")]
    row = dict(site=0, product_a=-1, product_b=0, buyers_a=True, buyers_b=0)
    assert all(x["state"] == "unknown" for x in f.select(a, a, row).values())
    model = AsyncMock()
    model.chat_json.return_value = dict(pairs=[row, row])
    assert await f.semantic("test", a, [(0, a)], model) == {}


def test_site_boundaries():
    assert not f.coverage("Услуги автоэвакуацииГород Москва, вн.тер.г.")
    assert not f.coverage("Планируем поставки в Москву")
    assert not f.coverage("Доставка в офис в Москве")
    assert not f.business("Скачайте наше приложение")
    assert not f.business("Качество выпускаемой продукции")
    doc = dict(
        links=[
            ("Продукция", "https://bad.example/k"),
            ("О компании", "https://one.example/about"),
            ("Наши датчики", "https://one.example/sensors"),
            ("География", "https://one.example/login"),
        ]
    )
    assert f.links(doc, "one.example", 2, "датчики") == [
        "https://one.example/sensors",
        "https://one.example/about",
    ]


@pytest.mark.asyncio
async def test_audit_has_no_other_candidates_or_previous_answers():
    model = AsyncMock()
    vote = dict(site=0, product=True, buyers=True, region=True, business=True)
    model.chat_json.side_effect = [
        {"reviews": [vote]},
        {"reviews": [dict(vote, region=False)]},
        {"reviews": [vote, vote]},
    ]

    def row(label):
        pair = dict(state="match", subject=dict(quote="subject"), candidate=dict(quote=label))
        return dict(kind="direct", reviewed=True, axes={k: pair.copy() for k in f.AXES})

    labels = ["GlassAlpha", "GlassBeta", "GlassGamma"]
    fits = [row(label) for label in labels]
    await f.audit("sensors", fits, model)
    assert [x["kind"] for x in fits] == ["direct", "possible", "possible"]
    for ix, call in enumerate(model.chat_json.await_args_list):
        assert [x for x in labels if x in call.args[0]] == [labels[ix]]


@pytest.mark.parametrize(
    "a,b,reason",
    [
        (
            "Мы работаем с промышленными предприятиями.",
            "15 manufacturing plants that span 12 countries",
            "facilities",
        ),
        (
            "Заказчики получают документы только после завершения всех работ.",
            "Частые вопросы. Заказчики получают документы только после завершения всех работ.",
            "duplicate",
        ),
    ],
)
def test_customer_veto_over_positive_votes(a, b, reason):
    def evidence(x, y):
        return dict(state="match", subject=dict(quote=x), candidate=dict(quote=y))

    axes = {k: evidence("Left", "Right") for k in f.AXES}
    axes["buyers"] = evidence(a, b)
    fit = dict(kind="direct", axes=axes, reviewed=True, audited=True)
    f.finalize(fit)
    assert fit["kind"] == "alternative"
    assert fit["axes"]["buyers"]["reason"] == reason


@pytest.mark.asyncio
async def test_fallback_only_to_the_scoped_subject_homepage():
    data = fixture()
    product = "https://prism.example/discontinued"
    data["product"] = dict(url=product, quote="private")

    async def get(url, domain):
        assert f.industry_reader.scoped(url, domain)
        return None if url == product else page(url)

    reader = AsyncMock(side_effect=get)
    await f.enrich(data, Reviewer(), reader)
    assert ("https://prism.example/", "prism.example") in [
        call.args for call in reader.await_args_list
    ]
    assert ("https://sensor.example/", "sensor.example") not in [
        call.args for call in reader.await_args_list
    ]
    fit = data["competitor"][0]["fit"]
    assert fit["kind"] == "direct"
    assert fit["axes"]["product"]["subject"]["url"] == "https://prism.example/"


class SlowReviewer(Reviewer):
    def __init__(self, *, slow_batch=None, slow_audit=None):
        super().__init__()
        self.batches = 0
        self.audits = 0
        self.slow_batch = slow_batch
        self.slow_audit = slow_audit

    async def chat_json(self, prompt, **kwargs):
        if kwargs["schema"] is f.AUDIT_SCHEMA:
            self.audits += 1
            if self.audits == self.slow_audit:
                await asyncio.sleep(10)
            return await super().chat_json(prompt, **kwargs)
        self.batches += 1
        if self.batches == self.slow_batch:
            await asyncio.sleep(10)
        pair = (await super().chat_json(prompt, **kwargs))["pairs"][0]
        sites = json.loads(prompt.removeprefix(f.PROMPT))["B"]
        return {"pairs": [dict(pair, site=x["site"]) for x in sites]}


def multiple(n):
    data = fixture()
    data["competitor"] = [dict(url=f"https://c{i}.example/products") for i in range(n)]
    data["profile"]["inn"] = "7707083893"
    data["alerts"] = ["Сохранить предупреждения о рынке."]
    return data


@pytest.mark.asyncio
async def test_slow_second_batch_keeps_first_and_only_retries_missing_pairs():
    data = multiple(5)
    reader = AsyncMock(side_effect=lambda u, d: page(u))
    slow = SlowReviewer(slow_batch=2)
    result = await v.retry_rival_fit(data, slow, timeout=0.5, reader=reader)
    stats = result["rival_stats"]["comparison"]
    assert stats["partial"] and stats["timed_out"] and stats["pending"] == 1
    assert stats["reviewed"] == stats["audited"] == 4
    assert all(x["fit"]["kind"] == "direct" for x in result["competitor"][:4])
    assert result["competitor"][-1]["fit"]["kind"] != "direct"
    assert "1 из 5" in result["alerts"][-1]
    assert "fit" not in data["competitor"][0]
    reader.reset_mock()
    updated = await v.retry_rival_fit(result, Reviewer(), reader=reader)
    assert {c.args[0] for c in reader.await_args_list} == {
        "https://prism.example/",
        "https://c4.example/products",
    }
    assert updated["competitor"][:4] == result["competitor"][:4]
    assert updated["alerts"] == data["alerts"]
    assert updated["reviewed"] == data["reviewed"]
    assert not updated["rival_stats"]["comparison"]["partial"]
    assert updated["rival_stats"]["comparison"]["pages"] == 6


@pytest.mark.asyncio
async def test_slow_audit_reuses_only_verified_public_pairs():
    data = multiple(2)
    data["alerts"].append(v.RIVAL_FAILURE)
    reader = AsyncMock(side_effect=lambda u, d: page(u))
    result = await v.retry_rival_fit(data, SlowReviewer(slow_audit=2), timeout=0.4, reader=reader)
    first, second = result["competitor"]
    assert first["fit"]["kind"] == "direct"
    assert second["fit"]["kind"] == "possible" and not second["fit"].get("audited")
    assert result["rival_stats"]["comparison"]["pending"] == 1
    assert result["rival_stats"]["comparison"]["timed_out"]
    assert v.RIVAL_FAILURE not in result["alerts"]
    reader.reset_mock()
    model = SlowReviewer()
    updated = await v.retry_rival_fit(result, model, reader=reader)
    reader.assert_not_called()
    assert model.batches == 0 and model.audits == 1
    assert updated["competitor"][0] == first
    assert updated["competitor"][1]["fit"]["kind"] == "direct"
    assert updated["rival_stats"]["comparison"]["pages"] == 3
    assert updated["alerts"] == ["Сохранить предупреждения о рынке."]
    assert await v.retry_rival_fit(updated, model, reader=reader) == updated
    assert model.audits == 1
    reader.assert_not_called()


@pytest.mark.asyncio
async def test_cached_data_and_exhausted_budget_never_trigger_external_work():
    data = multiple(1)
    reader = AsyncMock()
    model = AsyncMock()
    with pytest.raises(ValueError):
        await v.retry_rival_fit(dict(data, from_cache=True), model, reader=reader)
    updated = await v.retry_rival_fit(data, model, reader=reader, timeout=0)
    assert updated["rival_stats"]["comparison"]["timed_out"]
    assert updated["rival_stats"]["comparison"]["pending"] == 1
    assert updated["competitor"][0]["fit"]["kind"] == "insufficient"
    reader.assert_not_called()
    model.chat_json.assert_not_called()


@pytest.mark.asyncio
async def test_retry_does_not_send_unknown_source_to_auditor():
    result = multiple(1)
    reader = AsyncMock(side_effect=lambda u, d: page(u))
    await f.enrich(result, Reviewer("timeout"), reader)
    fit = result["competitor"][0]["fit"]
    fit["axes"]["product"]["subject"].update(url="https://other.example/", quote="private")
    model = SlowReviewer()
    updated = await v.retry_rival_fit(result, model, reader=reader)
    assert model.batches == 1
    assert updated["competitor"][0]["fit"]["kind"] == "direct"


@pytest.mark.asyncio
async def test_verification_preserves_registry_and_marks_audit_timeout(monkeypatch):
    data = multiple(1)
    profile = v.PublicProfile(**data["profile"])
    report = dict(slides=[dict(number=1, text="ИНН " + profile.inn + " private")])
    lookup = dict(
        domain=profile.domain, company="Prism", legal_name="Prism", registry="https://example.org/"
    )
    monkeypatch.setattr(v, "registry_data", AsyncMock(return_value=(lookup, "1027700132195")))
    monkeypatch.setattr(v, "library_hits", AsyncMock(return_value=[]))
    monkeypatch.setattr(v, "cross_ids", AsyncMock(return_value=[]))
    finance = dict(years=[dict(year=2025, revenue=128)], report_links={})
    monkeypatch.setattr(v, "finances", AsyncMock(return_value=finance))
    search = dict(
        cutoff="2026-01-01",
        attempts=[dict(status="ok", received=3, provider="search")],
        deep=dict(sources=[]),
        rivals=dict(
            stats=dict(pages=2), cards=[dict(label="Sensor", url="https://sensor.example/products")]
        ),
    )
    monkeypatch.setattr(v, "collect_public", AsyncMock(return_value=search))
    monkeypatch.setattr(f.industry_reader, "read", AsyncMock(side_effect=lambda u, d: page(u)))
    result = await v.verify(report, profile, {"CHECKO_API_KEY": "fake"}, model=Reviewer("timeout"))
    assert result["years"][0]["revenue"] == 128
    assert result["competitor"][0]["fit"]["kind"] == "possible"
    assert result["rival_stats"]["comparison"]["timed_out"]
    assert v.RIVAL_FAILURE not in result["alerts"]
    assert any("1 из 1" in alert for alert in result["alerts"])


@pytest.mark.asyncio
async def test_copy_from_index_can_never_prove_direct_competition():
    data = fixture()
    reader = AsyncMock(side_effect=lambda u, d: None if "prism" in u else page(u))
    indexed = AsyncMock(return_value=[page("https://prism.example/")])
    await f.enrich(data, Reviewer(), reader, indexed=indexed)
    assert data["competitor"][0]["fit"]["kind"] == "possible"
    assert data["competitor"][0]["fit"]["indexed_subject"]
    v._rival_alert(data)
    assert v.INDEXED_SUBJECT in data["alerts"]
    indexed.assert_awaited_once_with(data["profile"])


@pytest.mark.asyncio
async def test_copy_requires_confirmed_domain_and_real_text(monkeypatch):
    profile = dict(fixture()["profile"], inn="7707083893")
    monkeypatch.setenv("MMA_DECK_EXA_API_KEY", "dummy")
    payload = "Оптические датчики под заказ. " * 15
    good = "https://prism.example/sensors"
    fetch = AsyncMock(return_value=dict(items=[
        dict(url="https://prism.example.other.test/", document_text=payload),
        dict(url="https://prism.example/news", passage=payload),
        dict(url="https://prism.example/path?key=a", document_text=payload),
        dict(url=good, document_text=payload),
    ]))
    monkeypatch.setattr(v.deep, "fetch", fetch)
    assert [r["url"] for r in await v.indexed_subject(profile)] == [good]
    assert fetch.await_args.args[-1] == "site:prism.example оптические датчики"
