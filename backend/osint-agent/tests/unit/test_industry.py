from io import BytesIO

import pytest
from openpyxl import Workbook

from osint_agent.research import industry as ind
from osint_agent.research import industry_knowledge as kb
from osint_agent.research import industry_reader as reader
from osint_agent.research import russian
from osint_agent.research.service import Topic

T = Topic(ru="силовые кабели", en="power cables", domain="example.org", company="ООО Завод")
URL = "https://example.org/"


def book():
    wb = Workbook()
    tab = wb.active
    tab.title = "27"
    for row in [
        ["В Российской Федерации 2025"],
        ["Категория", "Код", "Всего за период"],
        ["Кабели силовые", "27.12", None],
        ["Километр", "008", 14],
        ["Тонна", "109", "…"],
        ["Штука", "796", 0],
    ]:
        tab.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_sheet_checks_period_and_distinguishes_zero():
    assert not list(kb.parse_book(book(), 2024))
    records = list(kb.parse_book(book(), 2025))
    assert [(r["value"], r["sheet"], r["row"]) for r in records] == [
        ("14", "27", 4),
        ("0", "27", 6),
    ]


@pytest.mark.parametrize(
    "subject,category",
    [
        ("гидрораспределители", "Гидромоторы"),
        ("грузовые автомобили", "Шины для автомобилей грузовых"),
        ("матрасы", "Основы матрасные"),
        (
            "грузовые железнодорожные перевозки",
            "Брусья для железнодорожных перевозок грузовых вагонов",
        ),
    ],
)
def test_adjacent_industries_do_not_prove_output(subject, category):
    assert kb.category(subject, category) is None


def test_classification():
    assert kb.category(T.ru, "Кабели силовые гибкие") == "match"
    assert (
        kb.category(
            "индустриальные лакокрасочные материалы", "Материалы лакокрасочные на основе полимеров"
        )
        == "related"
    )


def test_public_only():
    assert not reader.scoped("https://example.org.other.ru/", "example.org")
    assert not reader.safe_link(URL, "https://127.0.0.1/")
    assert not reader.safe_link(URL, "/login")
    assert not reader.safe_link(URL, "/product?secret=x")
    assert not reader.safe_link(URL, "https://[bad")
    assert reader.safe_link(URL, "/catalog.pdf") == URL + "catalog.pdf"
    assert reader.tls("rosstat.gov.ru").check_hostname
    assert reader.tls("other.gov.ru") is True


@pytest.mark.asyncio
async def test_redirect_never_leaves_domain(monkeypatch):
    import httpx

    used = []

    async def pin(url):
        used.append(url)
        return url, "example.org"

    client = httpx.AsyncClient
    monkeypatch.setattr(reader, "pinned", pin)
    monkeypatch.setattr(
        reader.httpx,
        "AsyncClient",
        lambda **kw: client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(302, headers={"Location": "https://other.ru/"})
            ),
            **kw,
        ),
    )
    with pytest.raises(ValueError, match="domain"):
        await reader.download(URL, T.domain)
    assert used == [URL]


@pytest.mark.asyncio
async def test_pdf_source_before_model(monkeypatch):
    phrase = "Мы производим силовые кабели для промышленного оборудования."
    monkeypatch.setattr(reader, "pdf_pages", lambda data: ["Обложка", phrase])
    home = reader.parse(
        URL,
        b'<script>Private</script><a href="/product.pdf">Catalog</a><a href="https://foreign.ru/file.pdf">Catalog</a>',
        "text/html",
    )
    assert "Private" not in home["pages"][0]

    async def get(url, d):
        assert reader.scoped(url, d)
        return home if url == URL else reader.parse(url, b"%PDF-example", "application/pdf")

    pages = await ind.primary({"domain": T.domain}, [], get)
    rows = russian.supported({"domain": T.domain}, pages, [dict(ru=T.ru, en=T.en, quote=phrase)])
    assert rows[0]["page"] == 2 and rows[0]["status"] == "matched"
    assert rows[0]["url"] == URL + "product.pdf"


def test_noise_and_promotional_toc():
    doc = dict(
        url=URL,
        sha="a",
        title="Рынок 2025",
        format="pdf",
        status="read",
        pages=[
            "Учебно-методический комплекс",
            "Мы производим силовые кабели для предприятия каждый год.",
        ],
    )
    assert not ind.excerpts(T, "catalog", "", doc, 2026)
    doc["pages"] = ["Таблица 22. Анализ рынка силовых кабелей в 2025 году, млн рублей."]
    assert not ind.excerpts(T, "analysis", "", doc, 2026)


def test_candidate_requires_exact_mention_and_different_host():
    card = dict(
        url="https://ranking.ru/x",
        quote="Крупные производители силовых кабелей — Вектор и Ток.",
        ref="I1",
        kind="rating",
        direct=True,
    )
    pack = dict(cards=[card], site_titles=["АО «Ток»"])
    names = [{"name": n, "ref": "I1"} for n in ["Мираж", "Вектор", "Ток", "Завод"]]
    result = ind.candidates(T, pack, names, [dict(card, url="https://www.ranking.ru/y")])
    assert [n["name"] for n in result] == ["Вектор"] and "second" not in result[0]
    other = dict(
        card, url="https://other.org/product", quote="Вектор выпускает силовые кабели с 2015 года."
    )
    assert ind.candidates(T, pack, names, [other])[0]["second"]["url"] == other["url"]


def test_attachment_bound_to_exact_report_and_fund(monkeypatch, tmp_path):
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.setenv("MMA_PUBLIC_FUND", "a")
    r = dict(id="a" * 32, deep=dict(identity={"inn": "example"}), ru="кабели")
    ind.publish(r, {"cards": []})
    assert ind.include(r)["industry"] == {"cards": []}
    assert "industry" not in ind.include(dict(r, ru="провода"))
    monkeypatch.setenv("MMA_PUBLIC_FUND", "b")
    assert "industry" not in ind.include(r)


@pytest.mark.asyncio
async def test_failure_does_not_remove_primary(monkeypatch, tmp_path):
    from osint_agent.api import research
    import uuid

    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.setattr(research, "credentials", lambda: {})
    rid = uuid.uuid4().hex
    monkeypatch.setattr(research, "jobs", {rid: {}})

    async def run(*a, **kw):
        return T.model_copy(update={"inn": "1234567890"}), {
            "deep": {"identity": {"inn": "1234567890"}}
        }

    async def boom(*a, **kw):
        raise TimeoutError()

    monkeypatch.setattr(russian, "run_inn", run)
    monkeypatch.setattr(ind, "supplement", boom)
    await research.worker("inn-1234567890", None, rid)
    assert research.jobs[rid]["stage"] == "done"
    assert list(tmp_path.glob("ru-*/" + rid + ".json"))
