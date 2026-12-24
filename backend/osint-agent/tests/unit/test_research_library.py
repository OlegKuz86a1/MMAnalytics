import json
import sqlite3
import uuid
from types import SimpleNamespace

import pytest

from osint_agent.research import library, memo, review, service
from osint_agent.research.memo_sources import make_sources


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.setenv("MMA_PUBLIC_FUND", "demo-a")
    service.root().mkdir(parents=True)
    (service.root() / "topics.json").write_text(
        json.dumps({"test": {"ru": "насосы", "en": "pumps"}})
    )


def sample(n=1, amount=3):
    market = [
        dict(
            title="Pumps",
            url=f"https://source{i}.example/report",
            date="2025-01-01",
            excerpt=f"Global pumps market reached USD {value} billion in 2024.",
            level="Текст из поиска",
            label="Показатель для сверки",
        )
        for i, value in enumerate([amount, 4, 5, 6])
    ]
    return dict(
        id=str(n) * 32,
        ru="насосы",
        en="pumps",
        cutoff="2026-01-01",
        created_at=f"2026-01-0{n}T10:00:00+00:00",
        sections={"market": market},
        review="NOT_FOR_MODEL",
        deal="SECRET",
    )


def test_separate_instances_and_same_version(monkeypatch):
    rid = uuid.uuid4()
    one = service.save("test", rid.hex, sample())
    path = service.library_path()
    assert library.load(path, one)[1]["indexed"]
    assert review.snapshot(rid) == one
    monkeypatch.setenv("MMA_PUBLIC_FUND", "demo-b")
    assert not service.topics() and not service.library_path().exists()
    with pytest.raises(FileNotFoundError):
        review.snapshot(rid)
    assert not review.memo_file(one).exists()
    two = service.save("test", rid.hex, sample(amount=9))
    assert path != service.library_path()
    assert library.load(service.library_path(), two)[0]["market"]["M1"]["usd_m"] == "9000"
    assert library.load(path, one)[0]["market"]["M1"]["usd_m"] == "3000"
    assert not library.load(service.library_path(), one)[1]["indexed"]
    assert b"NOT_FOR_MODEL" not in path.read_bytes() and b"SECRET" not in path.read_bytes()


@pytest.mark.parametrize("fund", ["", "../test", "/absolute", "a/b", "a.b"])
def test_invalid_fund_is_never_public(monkeypatch, fund):
    monkeypatch.setenv("MMA_PUBLIC_FUND", fund)
    with pytest.raises(ValueError):
        service.root()


def test_version_history_and_deduplication():
    path = service.library_path()
    before, after = sample(), sample(2, 7)
    assert library.index(path, after)
    assert library.index(path, before)
    assert not library.index(path, before)
    assert library.load(path, before)[1]["previous"] is None
    packet, info = library.load(path, after)
    assert info == dict(
        indexed=True,
        previous=before["id"],
        total=4,
        selected=3,
        new=0,
        changed=1,
        repeated=3,
        missing=0,
        issues=[],
        updates=[dict(section="market", ref="M1", change="changed", card=packet["market"]["M1"])],
    )
    assert packet == make_sources(after)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM cards").fetchone() == (5,)
        db.execute("UPDATE cards SET card='{}'")
    packet, info = library.load(path, after)
    assert not info["indexed"] and packet == make_sources(after)
    with pytest.raises(ValueError):
        library.index(path, sample(2, 8))


def test_other_topic_and_future_cutoff_not_compared():
    path = service.library_path()
    library.index(path, {**sample(), "cutoff": "2026-12-01"})
    library.index(path, {**sample(2), "ru": "фильтры"})
    library.index(path, sample(3))
    assert library.load(path, sample(3))[1]["previous"] is None


@pytest.mark.asyncio
async def test_two_pass_memo_uses_compact_current_evidence(monkeypatch):
    report = sample()
    library.index(service.library_path(), report)
    seen = []

    async def links(groups):
        return {"M1": "matched", "M2": "gone", "M3": "blocked"}

    monkeypatch.setattr(memo, "inspect_links", links)

    class Model:
        async def complete(self, system, payload, **kw):
            seen.append(json.dumps(payload))
            row = dict(
                fact="Обзор приводит оценку объёма рынка насосов.",
                implication="Недостоверно",
                action="Проверить 99 публикаций.",
                refs=["M1"],
            )
            result = (
                dict(market=row, priority="market")
                if len(seen) == 1
                else dict(
                    market=dict(
                        fact=True,
                        implication=False,
                        action=True,
                        relation="contradiction",
                    )
                )
            )
            return SimpleNamespace(
                ok=True, text=json.dumps(result), prompt_tokens=1, completion_tokens=2
            )

    result = await memo.compose(Model(), report)
    assert len(seen) == 2
    for payload in seen:
        assert "M1" in payload and not any(
            s in payload for s in ("M2", "M3", "M4", "SECRET", "NOT_FOR_MODEL", "https:")
        )
    assert set(result["rows"]["market"]) == {"refs", "fact", "relation"}
    assert result["rows"]["market"]["relation"] == "none"
    view = memo.display(
        report,
        dict(
            **result,
            proof=memo.fingerprint(report),
            snapshot=report["id"],
            created_at="2026-01-01",
        ),
    )
    assert view["checked"] == 1 and view["comparisons"] == []
    assert not memo.display(sample(1, 7), dict(proof=memo.fingerprint(report)))["generated"]


def test_saved_version_cannot_be_replaced():
    rid = uuid.uuid4()
    original = service.save("test", rid.hex, sample())
    with pytest.raises(FileExistsError):
        service.save("test", rid.hex, sample(amount=99))
    assert review.snapshot(rid) == original


@pytest.mark.asyncio
@pytest.mark.usefixtures("local_review_profile")
async def test_memo_api_reopens_without_network_and_does_not_cross_funds(monkeypatch):
    import httpx
    from fastapi import FastAPI

    from osint_agent.api.research import router

    app = FastAPI()
    app.include_router(router)
    rid = uuid.uuid4()
    report = service.save("test", rid.hex, sample())
    calls = []

    async def links(groups):
        return {"M1": "matched", "M2": "matched", "M3": "gone"}

    def handler(req):
        calls.append(req.method)
        assert req.url.host == "127.0.0.1"
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "qwen4"}]})
        assert "NOT_FOR_MODEL" not in req.content.decode()
        if calls.count("POST") == 1:
            data = dict(
                priority="market",
                market=dict(
                    refs=["M1"],
                    fact="Обзор приводит оценку объёма рынка насосов.",
                    implication="",
                    action="Запросить методику расчёта.",
                ),
            )
        else:
            data = dict(market=dict(fact=True, implication=False, action=True, relation="none"))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})

    cls = httpx.AsyncClient
    monkeypatch.setattr(memo, "inspect_links", links)
    monkeypatch.setattr(
        review.httpx, "AsyncClient", lambda **kw: cls(transport=httpx.MockTransport(handler), **kw)
    )
    base = "/api/v2/research/" + rid.hex
    async with cls(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as api:
        confirm = {"X-MMA-Review": "confirm"}
        assert (await api.post(base + "/memo", headers=confirm)).status_code == 409
        review.approve(report, analytical=True)
        assert (await api.get(base + "/review")).json()["memo_enabled"]
        result = await api.post(base + "/memo", headers=confirm)
        assert result.status_code == 200, result.text
        assert result.json()["memo"]["checked"] == 2
        assert (await api.get(base + "/review")).json()["memo"]["generated"]
        assert (await api.post(base + "/memo", headers=confirm)).json()["memo"]["generated"]
        monkeypatch.setenv("MMA_PUBLIC_FUND", "demo-b")
        assert (await api.get(base + "/review")).status_code == 404
        assert calls == ["GET", "POST", "POST"]


def test_demand_requires_evidence_in_the_exact_excerpt():
    report = sample()
    report["sections"]["demand"] = [
        dict(
            title="Pumps",
            url=f"https://example.org/{i}",
            excerpt=excerpt,
            level="Текст из поиска",
            label="Упоминание закупки",
        )
        for i, excerpt in enumerate(
            [
                "How to specify pumps for an industrial facility",
                "Quality guidelines for installing pumps",
                "Procurement of industrial pumps",
            ]
        )
    ]
    library.index(service.library_path(), report)
    packet, info = library.load(service.library_path(), report)
    assert info["indexed"]
    assert list(packet["demand"]) == ["D3"]
    assert "Procurement of" in packet["demand"]["D3"]["quote"]


def test_wrong_date_quarantined_in_both_model_paths():
    from osint_agent.research.grounding import catalog

    report = sample()
    report["sections"]["market"][0]["date"] = "2020-01-02"
    library.index(service.library_path(), report)
    packet, info = library.load(service.library_path(), report)
    assert info["indexed"] and info["total"] == 4
    assert list(packet["market"]) == ["M2", "M3", "M4"]
    assert info["issues"][0]["reason"] == "date_conflict"
    assert "source0.example" not in repr(catalog(report))
    assert "USD 3 billion" not in repr(memo.model_data(report, packet))
    assert all("M1" not in pair["refs"] for pair in memo.display(report)["comparisons"])
    assert "source0.example" in repr(info["issues"])
    report["sections"]["market"] = report["sections"]["market"][:1]
    assert not catalog(report)["market"] and not make_sources(report)["market"]


def test_independent_host_preference_and_repeated_tender():
    report = sample()
    report["sections"]["demand"] = [
        dict(
            title="Pumps",
            url=f"https://{host}.example/{i}",
            excerpt=quote,
            level="Текст из поиска",
            label="Упоминание закупки",
        )
        for i, (host, quote) in enumerate(
            [
                ("one", "Tender 12345678 for pumps"),
                ("two", "Тендер № 12345678 на насосы"),
                ("one", "Procurement of additional pumps"),
                ("three", "Tender 12345679 for new pumps"),
            ]
        )
    ]
    packet, info = library.load(service.library_path(), report)
    assert [card["host"] for card in packet["demand"].values()] == ["one.example", "three.example"]
    assert len(info["issues"]) == 1 and info["issues"][0]["reason"] == "duplicate"


def test_identify_stock_and_flow_without_adding_figures():
    report = sample()
    for row, text in zip(
        report["sections"]["market"],
        [
            "The operational stock reached 12 units in 2024.",
            "The operational stock reached 20 units in 2024.",
            "Annual installations were 3 units in 2024.",
            "Shipments reached 14 units in 2024.",
        ],
    ):
        row["excerpt"] = text
    view = memo.display(report)
    assert view["measures"] == {"M1": "действующий парк", "M3": "установки", "M4": "отгрузки"}
    assert view["comparisons"] == []
    assert "отгрузки" in memo.model_data(report, view["sources"])["materials"]["market"]["M4"]


def test_missing_not_a_deletion_and_no_previous_text_in_packet():
    before, after = sample(), sample(2)
    after["sections"]["market"].pop()
    path = service.library_path()
    library.index(path, before)
    library.index(path, after)
    packet, info = library.load(path, after)
    assert info["missing"] == 1 and info["repeated"] == 3 and not info["updates"]
    assert "source3.example" not in repr((packet, info))
    with sqlite3.connect(path) as db:
        db.execute("UPDATE cards SET card='{}' WHERE url LIKE '%source3.example%'")
    packet, info = library.load(path, after)
    assert not info["indexed"] and packet == make_sources(after)


def test_demand_flags_variant_mismatch_and_machine_summary():
    report = sample()
    report["sections"]["demand"] = [
        dict(
            title="Tender for AB20e pumps",
            url=f"https://example.org/{i}",
            excerpt=quote,
            level="Текст из поиска",
            label="Упоминание закупки",
        )
        for i, quote in enumerate(
            [
                "Purchase of AB19e pumps",
                "AI Summary of procurement of AB20e pumps",
                "Procurement of AB20e pumps for station CD50",
            ]
        )
    ]
    packet, info = library.load(service.library_path(), report)
    assert [i["reason"] for i in info["issues"]] == ["model_mismatch", "machine_summary"]
    assert list(packet["demand"]) == ["D3"]
    assert "AB19e" not in repr(memo.model_data(report, packet))


def test_link_check_never_erases_numeric_sign_or_scale():
    from osint_agent.research.memo_links import matches, normalized

    quote = "Industrial robot shipments increased by +11.2% in 2025"
    assert matches(quote, normalized("Report: " + quote + "."))
    for other in ("-11.2%", "11.2%", "+11,2%", "+11.2"):
        assert not matches(quote, normalized(quote.replace("+11.2%", other)))
    assert not matches(quote, normalized(quote + "0"))


@pytest.mark.asyncio
async def test_no_generation_on_unverified_pages(monkeypatch):
    async def links(groups):
        return {"M1": "restricted", "M2": "reachable", "M3": "unavailable"}

    monkeypatch.setattr(memo, "inspect_links", links)
    with pytest.raises(ValueError, match="no_sources"):
        await memo.compose(None, sample())
    record = dict(
        proof=memo.fingerprint(sample()),
        snapshot=sample()["id"],
        created_at="test",
        status=await links(None),
        rows={"market": {"refs": ["M3"], "fact": "Скрытое утверждение модели."}},
    )
    view = memo.display(sample(), record)
    assert not view["rows"] and not view["sources"]["market"]
    assert len(view["unmatched"]) == 3


def test_measured_values_require_a_specific_indicator_and_matched_text():
    from osint_agent.research.selection import physical_indicators

    def card(text, status="matched"):
        return dict(quote=text, status=status, url="https://example.org", host="example.org")

    market = {
        "M1": card(
            "Парк промышленных роботов в России в 2025 году составил 21 857 шт. Прочие 4030 шт."
        ),
        "M2": card(
            "В 2025 году предприятия выпустили 414 промышленных роботов на 2,33 млрд рублей"
        ),
        "M3": card(
            "In 2025 shipment numbers went up, reaching a record level of 603,307 units/year."
        ),
        "M4": card("В 2025 году предприятия выпустили 400 промышленных роботов", "unavailable"),
        "M5": card("В 2024 и 2025 годах предприятия выпустили 400 промышленных роботов"),
        "M6": card("Прогноз на 2025 год. Парк промышленных роботов в России составил 90 шт."),
        "M7": card("В 2025 году предприятия выпустили 1,500 промышленных роботов"),
        "M8": card("В 2025 году предприятия выпустили 1.5 промышленных роботов"),
    }
    assert [(row["ref"], row["count"]) for row in physical_indicators(market)] == [
        ("M1", "21 857"),
        ("M2", "414"),
        ("M3", "603 307"),
    ]
