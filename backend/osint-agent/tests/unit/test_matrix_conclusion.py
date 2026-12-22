from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import matrix_conclusion as mc


def grid():
    cols = [
        dict(title="Проект"),
        dict(title="Альфа", domain="alpha.ru", role="Прямой конкурент"),
    ]
    text = "Согласование документов"
    cells = [
        dict(value=text, source=dict(file="A.pdf", part=1, quote=text)),
        dict(value=text, source=dict(url="https://alpha.ru/a", quote=text + " через интернет")),
    ]
    return dict(tables=[dict(kind="offers", columns=cols, rows=[dict(title=text, cells=cells)])])


def proposal(**kwargs):
    return dict(
        dict(
            id=1,
            partner=1,
            kind="overlap",
            finding="И проект, и Альфа позволяют согласовывать документы.",
        ),
        **kwargs,
    )


def model(pick=None, **vote):
    response = dict(dict(id=1, grounded=True, equal_basis=False, reason="Обе цитаты"), **vote)
    return AsyncMock(
        chat_json=AsyncMock(side_effect=[dict(items=[pick or proposal()]), dict(items=[response])])
    )


@pytest.mark.asyncio
async def test_two_sided_review():
    m = grid()
    bot = model()
    result = await mc.analyze(m, bot, lambda _: None)
    assert result["compared"] == 1 and result["lead"]["items"] == [0]
    assert [r["source"] for r in result["items"][0]["refs"]] == [
        c["source"] for c in m["tables"][0]["rows"][0]["cells"]
    ]
    assert bot.chat_json.await_count == 2
    for vote in (dict(grounded=False), dict(grounded="true"), dict(id=True), dict(reason=" ")):
        assert not (await mc.analyze(m, model(**vote), lambda _: None))["items"]


@pytest.mark.parametrize(
    "changes",
    [
        dict(partner=True),
        dict(partner=2),
        dict(finding="Альфа обрабатывает 100 документов."),
        dict(finding="И проект, и Альфа дают https://example.com"),
        dict(finding="Проект и Гамма позволяют согласовывать документы."),
        dict(finding="Проект и Альфа охватывают три региона."),
        dict(finding="Проект и Альфа работают круглосуточно."),
    ],
)
def test_bad_proposals(changes):
    rows, _ = mc.prepare(grid())
    assert mc.proposal(rows[0], proposal(**changes)) is None


@pytest.mark.asyncio
async def test_no_advantage_without_equal_basis_or_from_excerpt():
    m = grid()
    pick = proposal(kind="advantage", finding="Проект согласует документы быстрее, чем Альфа.")
    assert not (await mc.analyze(m, model(pick), lambda _: None))["directional"]
    m["tables"][0]["rows"][0]["cells"][1]["source"]["copy"] = True
    assert not (await mc.analyze(m, model(pick, equal_basis=True), lambda _: None))["items"]


@pytest.mark.asyncio
async def test_no_claim_when_missing_project_or_wrong_domain():
    m = grid()
    t = m["tables"][0]
    cells = t["rows"][0]["cells"]
    cells[1]["source"]["url"] = "https://example.org/a"
    assert not mc.prepare(m)[0]
    cells[1]["source"]["url"] = "https://alpha.ru/a"
    cells[0] = None
    t["columns"].append(dict(title="Бета", domain="beta.ru"))
    cells.append(dict(value="Тариф", source=dict(url="https://beta.ru", quote="Тариф")))
    result = await mc.analyze(m, None, lambda _: None)
    assert result["items"][0]["kind"] == "gap"
    assert result["lead"] is None and not result["compared"]


@pytest.mark.asyncio
async def test_timeout_keeps_reparsed_measurements_and_does_not_infer_compliance():
    t = dict(
        kind="measures",
        columns=[dict(title="A"), dict(title="B")],
        rows=[
            dict(
                title="Степень защиты",
                cells=[
                    dict(value="IP66", source=dict(file="A.pdf", part=1, quote="Защита IP66")),
                    dict(
                        value="IP40",
                        source=dict(
                            reg="123",
                            url="https://zakupki.gov.ru/order",
                            quote="Степень защиты IP40",
                        ),
                    ),
                ],
            )
        ],
    )
    m = grid()
    m["tables"].append(t)
    bot = AsyncMock(chat_json=AsyncMock(side_effect=TimeoutError()))
    result = await mc.analyze(m, bot, lambda _: None)
    assert not result["complete"] and result["compared"] == 1
    assert "нельзя подтвердить" in result["lead"]["meaning"]
    assert result["items"][0]["kind"] == "order"
    t["rows"][0]["cells"][1]["value"] = "IP55"
    assert not list(mc.measures(m))
    t["rows"][0]["cells"][1]["value"] = "IP40"
    t["rows"][0]["cells"][1]["source"]["url"] = "https://example.ru/fake"
    assert not list(mc.measures(m))


@pytest.mark.asyncio
async def test_line_compares_only_extracted_values():
    m = grid()
    row = m["tables"][0]["rows"][0]
    row["title"] = "Степень защиты оболочки"
    for c, v in zip(row["cells"], ["IP66", "IP40"], strict=True):
        c["source"].update(scope="line", quote=v)
        c["value"] = v
    result = await mc.analyze(m, model(), lambda _: None)
    assert result["accepted"] == 0 and result["compared"] == 1
    assert "IP66" in result["items"][0]["finding"]
    row["cells"][0]["source"]["quote"] = "IP66 или IP44"
    assert not (await mc.analyze(m, model(), lambda _: None))["items"]
