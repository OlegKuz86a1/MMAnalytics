"""Report evidence boundaries. No network or provider keys required."""

from copy import deepcopy
from datetime import date

from osint_agent.pitchdeck import intelligence as m


def test_evidence_stays_with_product_and_domain(tmp_path):
    p = {"ru": "эвакуация", "en": "fire safety", "domain": "example.org"}
    rec = dict(result={"slides": []}, verification={"profile": p})
    summary = m.snapshot(tmp_path, rec)
    assert not summary["metrics"] and not summary["rivals"]
    p["en"] = "towing services"
    summary = m.snapshot(tmp_path, rec)
    assert summary["metrics"] and not summary["rivals"]
    rec["verification"]["from_cache"] = True
    assert not m.snapshot(tmp_path, rec)


def test_separate_scope_past_and_prediction():
    item = m.measure(
        dict(
            value=100,
            period=2023,
            end=2025,
            forecast=121,
            label="Объём",
            kind="Оценка",
            unit="млн руб.",
            note="",
            url="https://test.org",
            source="Test",
        )
    )
    assert item["title"] == "100 млн руб."
    assert "21%" in item["forecast"] and "10%" in item["forecast"]
    year = date.today().year - 1
    items = [
        dict(
            url="https://example.org/base",
            quote=f"Российский рынок оптики составил 25 млрд руб. за {year} год",
        ),
        dict(
            url="https://forecast.org/news",
            quote=f"Global optics market to reach USD 500 million by {year}",
        ),
        dict(
            url="https://data.test/part",
            quote=f"In {year} the optics share in the global market was USD 10 million.",
        ),
    ]
    actual, more = m.measured(items, {"ru": "Оптика"}, set())
    assert len(actual) == 1 and actual[0]["title"] == "25 млрд руб"
    assert len(more) == 2


def test_balanced_sources_and_no_automatic_promotion():
    both = dict(
        product="Оптика",
        buyers="Заводы",
        region="РФ",
        business="Завод",
        feature="Стекло",
        example="Выпускает линзы",
    )
    a = dict(url="https://one.org/", name="Первый", **both)
    b = dict(url="https://second.org/", name="Второй", **both)
    entry = {"offers": [a, b]}
    v = dict(profile={"domain": "one.org"})
    (direct,) = m.rivals(v, entry)
    assert direct["probable"] and len(direct["sources"]) == 2
    b["region"] = "Польша"
    assert not m.rivals(v, entry)[0]["probable"]
    b["region"] = "РФ"
    v["competitor"] = [dict(url=b["url"], fit={"axes": {"buyers": {"state": "different"}}})]
    assert not m.rivals(v, entry)[0]["probable"]
    b["feature"] = "Пластик"
    assert not m.rivals(v, entry)


def test_no_self_link_or_incomplete_audit():
    def proof(host):
        return dict(url="https://" + host, quote=host + " evidence", value="Optics")

    axis = dict(state="match", subject=proof("one.test"), candidate=proof("other.test"))
    v = dict(
        profile=dict(domain="one.test"),
        competitor=[
            dict(
                url="https://other.test/",
                fit=dict(
                    kind="direct",
                    reviewed=True,
                    audited=True,
                    axes={key: deepcopy(axis) for key in m.AXES},
                ),
            )
        ],
    )
    assert m.rivals(v, {})[0]["probable"]
    fit = v["competitor"][0]["fit"]
    fit["indexed_subject"] = True
    assert not m.rivals(v, {})[0]["probable"]
    fit["axes"]["buyers"]["candidate"] = proof("one.test")
    assert not m.rivals(v, {})


def test_column_geometry_not_concatenated_digits():
    def w(x, y, t):
        return {"top": y, "x0": x, "text": t}

    rows = [w(5, 0, "Бренд"), w(100, 0, "Количество"), w(153, 0, "штук"), w(212, 0, "Объем")]
    for y, name in enumerate("АБВГ", 1):
        rows.extend(
            [
                w(5, 10 * y, name),
                w(100, 10 * y, str(y)),
                w(110, 10 * y, "200"),
                w(212, 10 * y, "700"),
            ]
        )
    assert sum(m.quantity_table(rows).values()) == 10800
    rows[-2]["text"] = "?20"
    assert not m.quantity_table(rows)


def test_no_arithmetic_with_missing_year_or_foreign_market():
    f = dict(
        metric="market_size",
        verdict="correct",
        value_in_text=True,
        label="Мировой рынок",
        amount=1e9,
        unit_kind="USD",
        quote="Мировой рынок эвакуации 1 млрд $",
        slide=3,
        value_raw="1",
        unit_raw="млрд $",
        needs_review=True,
    )
    rec = {"filename": "Test.pdf", "result": {"slides": [{"number": 3}], "facts": [f]}}
    entry = m.LIBRARY["sectors"][-1]
    (result,) = m.contrasts(rec, entry)
    assert "год не указан" in result["note"] and "%" not in result["note"]
    assert result["sources"][0]["part"] == 3
    f["label"] = "Рынок США"
    assert not list(m.contrasts(rec, entry))


def test_more_recent_other_product_is_never_compared():
    f = dict(
        metric="market_size",
        verdict="correct",
        value_in_text=True,
        label="Объём рынка РФ",
        amount=2e9,
        unit_kind="RUB",
        quote="Рынок РФ аддитивного оборудования 2 млрд руб.",
        slide=2,
        value_raw="2",
        unit_raw="млрд руб.",
        years=[2020],
    )
    right = dict(
        f, slide=1, value_raw="4", years=[2019], quote="Рынок РФ промышленных роботов 4 млрд руб."
    )
    rec = {
        "filename": "Test.pdf",
        "result": {"slides": [{"number": 1}, {"number": 2}], "facts": [right, f]},
    }
    (result,) = m.contrasts(rec, m.LIBRARY["sectors"][1])
    assert "2019" in result["note"] and "2020" not in result["note"]
    assert result["sources"][0]["part"] == 1
