from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import competitor_matrix as cm


def evidence(quote, scope="project", model=""):
    return dict(
        scope=scope,
        kind="spec",
        model=model,
        relation="Проект",
        source=dict(quote=quote, file="A.pdf", part=1, place="Лист 1"),
    )


def supplier(host, quote):
    return dict(
        name=host,
        domain=host,
        study=dict(
            checked=True, findings=dict(product=dict(url="https://" + host + "/x", quote=quote))
        ),
    )


def sample():
    return dict(
        technical_profile=dict(
            items=[
                evidence("Выпуск 30 тонн"),
                evidence("Будет 100", scope="plan"),
                evidence("Чужая таблица", scope="other"),
            ]
        ),
        rivals=[supplier("x.ru", "Завод выпускает 25 тонн"), supplier("y.ru", "Объём 40 тонн")],
    )


def reply(*args):
    return dict(items=[dict(id=j, **r) for j, r in enumerate(args, 1)])


def test_bounds_and_domain():
    data = sample()
    data["rivals"][1]["study"]["findings"]["product"]["url"] = "https://x.ru/"
    cols, refs = cm.candidates(data)
    assert len(cols) == 2 and len(refs) == 2
    assert (
        cm.parse(
            {
                "items": [
                    dict(title="<html>", refs=[1, 2]),
                    dict(title="Рейтинг 5", refs=[1]),
                    dict(title="Выпуск", refs=[True, 2, 100]),
                    None,
                ]
            },
            cols,
            refs,
        )
        == []
    )


@pytest.mark.asyncio
async def test_two_pass_citations_not_generated_values():
    model = AsyncMock()
    model.chat_json.side_effect = [
        reply(dict(title="Объём выпуска", refs=[1, 2, 99])),
        reply(dict(refs=[1, 3])),
        reply(dict(ok=True), dict(ok=False), dict(ok=True)),
        reply(dict(title="", a="", b="")),
    ]
    m = await cm.enrich(sample(), model, lambda _: None)
    assert m["complete"] and m["count"] == m["comparable"] == 1
    panel = m["tables"][0]
    assert [q["value"] for q in panel["rows"][0]["cells"]] == ["Выпуск 30 тонн", "Объём 40 тонн"]
    assert m["left_out"] == ["x.ru"] and panel["columns"][1]["domain"] == "y.ru"


@pytest.mark.asyncio
async def test_no_model_cannot_erase_measures_or_mix_models():
    data = sample()
    data["product_comparison"] = dict(
        specs=[
            dict(
                code="X",
                names=[],
                rows=[
                    dict(
                        field="Вес",
                        left=left,
                        right="5 кг",
                        common="",
                        project=evidence(left, model=label),
                        other=dict(quote="5 кг", url="https://v.ru"),
                    )
                ],
            )
            for label, left in [("A", "2 кг"), ("B", "8 кг")]
        ]
    )
    m = await cm.enrich(data, None, lambda _: None)
    assert not m["complete"] and m["comparable"] == 2
    assert [t["columns"][0]["title"] for t in m["tables"]] == ["A", "B"]


@pytest.mark.asyncio
async def test_quantities_must_be_exact_and_confirmed():
    a = sample()
    model = AsyncMock()
    model.chat_json.side_effect = [
        reply(
            dict(title="Вес", a="30 тонн", b="25 тонн"), dict(title="Вес", a="30 тонн", b="99 тонн")
        ),
        reply(dict(ok=False)),
    ]
    result = dict(columns=cm.candidates(a)[0], rows=[])
    await cm.quantities(a, result, model, lambda _: None)
    assert result["rows"] == []
    model.chat_json.side_effect = [
        reply(
            dict(title="выпуск", a="30 тонн", b="25 тонн"),
            dict(title="Выпуск", a="30 тонн", b="40 тонн"),
        ),
        reply(dict(ok=True), dict(ok=True)),
    ]
    await cm.quantities(a, result, model, lambda _: None)
    table = cm.pack(a, dict(result, complete=True))["tables"][0]
    assert len(table["rows"]) == 1
    assert [c["value"] for c in table["rows"][0]["cells"]] == ["30 тонн", "25 тонн", "40 тонн"]


def test_separate_project_questions_from_unsupported_claims():
    a = sample()
    cols, refs = cm.candidates(a)
    out = cm.assemble(
        cols,
        refs,
        [("Выпуск", {0: 1, 1: 2, 2: 3}), ("Объём", {0: 1, 2: 3})],
        {("Выпуск", 2), ("Выпуск", 3), ("Объём", 1)},
        True,
    )
    p = cm.pack(a, out)
    assert p["project_gaps"] == ["Выпуск"] and p["comparable"] == 0 and p["count"] == 1
    assert p["gaps"][0]["title"] == "Объём"


def test_merge_only_same_project_evidence():
    data = sample()
    hits = []
    for n, axis in enumerate(["Контроль качества", "Контроль качества изделий"]):
        hits.append(
            dict(
                domain=data["rivals"][n]["domain"],
                match=dict(
                    project=evidence("Контроль качества изделий"),
                    axis=axis,
                    strong=True,
                    other=dict(quote=axis, url="https://demo.ru"),
                ),
            )
        )
    data["product_comparison"] = dict(offers=hits)
    cols, _ = cm.candidates(data)
    assert len(cm.shared(data, cols)) == 1
    hits[1]["match"]["project"] = evidence("Другой продукт")
    assert len(cm.shared(data, cols)) == 2
