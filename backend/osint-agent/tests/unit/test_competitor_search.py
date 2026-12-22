"""Public websites only. No live model or external search needed."""

from unittest.mock import AsyncMock

import pytest

from osint_agent.research import competitors as c
from osint_agent.research.service import Topic

T = Topic(
    company="ООО Спектр", domain="spectra.example", ru="оптические датчики", en="optical sensors"
)
A = Topic(
    company="Клиент", domain="app-1.example", ru="доставка цветов", en="flower delivery services"
)
S = Topic(
    company="Компания",
    domain="code.example",
    ru="платформа учета затрат",
    en="cost accounting software",
)
URL = "https://prism.example/products"
TEXT = (
    "Компания Prism предлагает оптические датчики. "
    "Мы производим оптические датчики для лабораторий и клиник."
)


def doc(text=TEXT, title="Prism | Оптические датчики", url=URL):
    return dict(pages=[text], title=title, url=url, format="html")


def batch(*urls):
    return dict(
        status="ok",
        provider="provider",
        items=[dict(url=u, title="Optical sensors", passage=TEXT) for u in urls],
    )


def test_plan_distinguishes_roles():
    def queries(t):
        return " ".join(q for _, q in c.plan(t))

    assert "производитель" in queries(T)
    assert "приложение" in queries(A) and "производитель" not in queries(A)
    assert "demo" in queries(S) and "производитель" not in queries(S)
    for t in (T, A, S):
        assert len(c.plan(t)) == 4 and t.company not in queries(t)
        assert t.ru in queries(t) and t.en in queries(t)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.spectra.example/products",
        "https://foo.spectra.example/a",
        "https://press.example/blog/products",
        "https://some.example/news/posts",
        "https://news.portal.example/page",
        "file:///local",
        "https://127.0.0.1/admin",
        "https://vendor.example:8443/data",
        "https://user@domain.example/",
    ],
)
def test_exclude_bad_origins(url):
    assert not c.shortlist(T, [batch(url)])


def test_same_product_and_offer_required():
    assert c.offers(T, doc())
    assert not c.offers(
        T,
        doc(
            "Мы производим промышленные насосы для лабораторий и предлагаем их клиникам и заводам."
        ),
    )
    assert not c.offers(
        T, doc("Мы не производим оптические датчики, но используем их в своих светильниках.")
    )
    assert not c.offers(T, doc(title="Рейтинг производителей оптических датчиков"))
    assert not c.offers(T, doc(title="Продукция Спектр"))
    assert not c.offers(
        T, doc("Для проекта мы закупили оптические датчики для обработки проб в лаборатории.")
    )


@pytest.mark.asyncio
async def test_real_text_only_same_publisher_no_doubles():
    pages = {
        URL: doc(),
        URL + "/other": doc(url=URL + "/other"),
        "https://closed.example/": dict(url="https://closed.example/", pages=[], status="http_403"),
        "https://redirect.example/": doc(),
    }

    async def read(url, domain):
        return pages[url]

    pool, stats = await c.inspect(T, [batch(*pages), batch(URL)], reader=read)
    assert stats == dict(pages=4, unread=2, duplicates=1)
    assert len(pool) == 1
    assert pool[0]["brand"] == "Prism"
    assert all(x["quote"] in TEXT for x in pool[0]["options"])
    assert c.cards(T, pool, None)[0]["label"] == "Prism"
    assert not c.cards(T, pool, {0: dict(quote=0, role="reject")})
    assert not c.cards(T, pool, {0: dict(quote=999, role="catalog")})
    assert not c.cards(T, pool, {0: dict(quote=0, role="platform")})
    result = c.cards(
        T,
        pool,
        {0: dict(quote=0, role="manufacturer", name="Invented", url="https://fake.example/")},
    )
    assert result[0]["label"] == "Prism" and result[0]["url"] == URL
    assert c.attach(
        dict(slides=[dict(number=5, text="Другой бренд"), dict(number=8, text="Prism")]), result
    )[0]["pages"] == [8]


@pytest.mark.asyncio
async def test_service_works_without_manufacturing_vocabulary(monkeypatch):
    text = (
        "В приложении Flora вы можете заказать доставку цветов в любой район города. "
        "Доступна оплата картой."
    )
    page = doc(text, title="Flora — доставка цветов", url="https://flora.example/")
    monkeypatch.setattr(c.industry_reader, "read", AsyncMock(return_value=page))
    model = AsyncMock()
    model.chat_json.return_value = {"choices": [dict(id=0, quote=0, role="platform", name="Flora")]}
    result = await c.discover(A, [], AsyncMock(return_value=batch(page["url"])), model)
    assert result["stats"]["pages"] == 1
    assert result["cards"][0]["label"] == "Flora"
    assert result["cards"][0]["quote"] in text
    assert len(result["attempts"]) == 4


@pytest.mark.asyncio
async def test_provider_down_no_unverified_candidates(monkeypatch):
    read = AsyncMock(return_value=dict(pages=[]))
    monkeypatch.setattr(c.industry_reader, "read", read)
    result = await c.discover(T, [batch(URL)], AsyncMock(side_effect=TimeoutError()))
    assert not result["cards"] and result["stats"]["unread"] == 1
    assert all(a["status"] == "timeout" for a in result["attempts"])


@pytest.mark.asyncio
async def test_broader_search_never_uses_unrelated_or_private_terms():
    model = AsyncMock()
    for ru in ["Семена", "сервис телефон +7", "датчики ооо секрет", "example.com"]:
        model.chat_json.return_value = {"ru": ru, "en": "sensors", "kind": "goods"}
        assert await c.broader_category(T, model) is None
    model.chat_json.return_value = {"ru": "доставка", "en": "delivery", "kind": "service"}
    updated = await c.broader_category(A, model)
    assert updated.en == "delivery" and updated.domain == A.domain
    assert "заказ" in c.plan(updated)[0][1]
    assert A.company not in model.chat_json.await_args.args[0]


@pytest.mark.asyncio
async def test_broader_discovery_checks_original_product_and_has_a_hard_limit(monkeypatch):
    model = AsyncMock()
    model.chat_json.return_value = {"ru": "датчики", "en": "sensors", "kind": "goods"}
    inspect = AsyncMock(side_effect=[([], {"pages": 3}), (["candidate"], {"pages": 2})])
    classify = AsyncMock(return_value={})
    monkeypatch.setattr(c, "inspect", inspect)
    monkeypatch.setattr(c, "classify", classify)
    monkeypatch.setattr(c, "cards", lambda topic, pool, decisions: [])
    query = AsyncMock(return_value=batch(URL))
    data = await c.discover(T, [], query, model)
    assert not data["cards"] and data["stats"]["expanded"]["ru"] == "датчики"
    assert query.await_count == 8 and inspect.await_count == 2
    assert classify.await_args.args[0] == T
