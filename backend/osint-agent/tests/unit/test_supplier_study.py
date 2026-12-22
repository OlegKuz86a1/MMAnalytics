from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import diligence as d
from osint_agent.pitchdeck import workflow
from osint_agent.research.service import Topic

T = Topic(ru="промышленные датчики", en="industrial sensors")
URL = "https://sensor.test/"


def supplier():
    q = dict(
        product="Промышленные датчики контроля качества",
        buyers="Заказчики — промышленные предприятия",
        deployment="Завод внедрил шесть датчиков на участке в Перми",
        business="Производим датчики на заказ с гарантией 3 года.",
        region="Доставка по России на заводы заказчиков",
    )
    return dict(
        name="Датчики",
        domain="sensor.test",
        urls=[URL],
        read=[URL],
        findings={k: dict(url=URL, quote=v) for k, v in q.items()},
        rows=[dict(url=URL, quote=v, keys=[k]) for k, v in q.items()],
        assessment=dict.fromkeys(q, 2),
    )


def test_seed_domains_merge_and_reject_self():
    rec = {
        "verification": {
            "profile": {"domain": "subject.test"},
            "competitor": [
                {"url": URL},
                {"url": "https://shop.subject.test/product"},
                {"url": URL + "cost"},
            ],
        }
    }
    intel = {
        "rivals": [
            dict(
                name="S",
                domain="sensor.test",
                sources=[dict(url=URL), dict(url="https://other.test/")],
            )
        ]
    }
    assert d.seeds(rec, intel) == [dict(name="S", domain="sensor.test", urls=[URL, URL + "cost"])]


async def test_pages_never_mix_sites_or_follow_queries():
    reader = AsyncMock(
        side_effect=[
            dict(
                url=URL,
                links=[
                    ("Продукция", "https://other.test/p"),
                    ("Тарифы", URL + "price?u=1"),
                    ("Кейсы", URL + "cases"),
                ],
                pages=["Промышленные датчики для предприятий по всей России."],
            ),
            dict(url="https://wrong.test/", pages=["Внедрили 20 датчиков на заводе."]),
        ]
    )
    items = [dict(name="S", domain="sensor.test", urls=[URL])]
    out = await d.collect(items, T, {}, reader)
    assert out[0]["read"] == [URL] and reader.await_count == 2
    assert all(r["url"] == URL for r in out[0]["rows"])


def test_quote_indices_must_belong_to_field_and_supplier():
    row = supplier()
    answer = dict(items=[dict(id=1, product=1, buyers=1, business=99, region=True)])
    assert d.decisions([row], answer) == {1: {"product": row["findings"]["product"]}}
    row["rows"][0]["url"] = "https://other.test/"
    assert d.decisions([row], answer) == {1: {}}


@pytest.mark.parametrize("axis", list(d.LABELS))
def test_new_supplier_needs_all_evidence(axis):
    row = supplier()
    assert d.compare_one(row, None, False, [])["probable"]
    assert not d.compare_one(row, None, True, [])["probable"]
    del row["assessment"][axis]
    assert not d.compare_one(row, None, False, [])["probable"]


def test_price_does_not_confirm_business_and_heading_is_not_case():
    row = supplier()
    for k, q in [
        ("deployment", "Ниже приведены ссылки на наши внедрения"),
        ("business", "Стоимость оборудования от 500 рублей."),
    ]:
        row["findings"][k]["quote"] = q
        next(r for r in row["rows"] if k in r["keys"])["quote"] = q
    a = d.compare_one(row, None, False, [])
    assert not a["probable"] and "business" not in a["values"]
    assert "deployment" not in a["study"]["findings"]


def test_refresh_preserves_notes_and_never_uses_prior_model_votes():
    row = supplier()
    old = d.compare_one(row, None, False, [])
    row["assessment"] = {}
    assert not d.compare_one(row, old, False, [])["probable"]
    intel = dict(rivals=[dict(**old, secondary=False)], diligence={"pages": 1})
    source = dict(file="A", text="local")
    report = dict(
        version=3, sections=[dict(fields=[dict(id="potential", note="note", answers=[source])])]
    )
    changed = d.refresh(report, intel)
    field = changed["sections"][0]["fields"][0]
    assert field["note"] == "note" and field["answers"][0] == source
    assert changed["version"] == 4 and field["answers"][1]["url"] == URL
    assert len(report["sections"][0]["fields"][0]["answers"]) == 1


def test_progress(tmp_path):
    assert workflow.status({"status": "done"}, tmp_path, None)["stage"] == "idle"
    assert (
        workflow.status({"status": "done"}, tmp_path, "Конкуренты · Сайты")["stage"] == "checking"
    )


async def test_empty_batch_entry_retried_separately():
    item = supplier()
    del item["findings"]
    model = AsyncMock()
    model.chat_json.side_effect = [{"items": []}, {"items": [{"id": 1, "product": 1}]}]
    await d.select_all([item], model, "Датчики", lambda _: None)
    assert item["findings"]["product"]["url"] == URL
    assert model.chat_json.await_count == 2


def test_prior_evidence_needs_same_page_and_does_not_promote():
    row = supplier()
    ref = row["findings"].pop("deployment")
    row["assessment"].pop("deployment")
    old = {"deployment": ref}
    assert d.recheck({URL: {"pages": ["Другой заказчик"]}}, old) == {}
    assert not d.recheck({URL + "wrong": {"pages": [ref["quote"]]}}, old)
    row["rechecked"] = d.recheck({URL: {"pages": [ref["quote"]]}}, old)
    assert d.facts(row)["deployment"]["rechecked"]
    assert not d.compare_one(row, None, False, [])["probable"]


def test_generic_sales_claim_is_not_a_case():
    row = supplier()
    q = "Наши приборы много лет успешно работают по всему миру."
    row["findings"]["deployment"]["quote"] = q
    row["rows"][2]["quote"] = q
    assert "deployment" not in d.facts(row)
