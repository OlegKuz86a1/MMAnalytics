from copy import deepcopy

import pytest

from osint_agent.pitchdeck import investment as inv


def case():
    text = "Май 2020\nРазработчики подготовили прототип.\n30 млрд ₽. SAM Затраты\n100 млрд ₽. TAM"
    doc = dict(name="Тест.pdf", sha="123", pages=[dict(number=1, ocr=False, text=text)])
    ref = dict(file=doc["name"], part=1, place="стр. 1", quote=text)
    fact = dict(
        metric="market_sam",
        value_raw="30",
        unit_raw="млрд ₽",
        slide=1,
        value_in_text=True,
        verdict="correct",
        needs_review=False,
        status="forecast",
        quote="SAM Затраты",
    )
    report = dict(
        name=doc["name"],
        revision="version",
        sections=[
            dict(
                fields=[
                    dict(
                        id="description",
                        answers=[dict(ref, text="Разработчики подготовили прототип.")],
                    ),
                    dict(
                        id="accounts",
                        answers=[
                            dict(url="https://tax.example", public=True, text="Выручка компании")
                        ],
                    ),
                ]
            )
        ],
    )
    return doc, ref, fact, report


def test_forecast_does_not_confirm_sales(tmp_path):
    doc, ref, fact, report = case()
    report["claim_check"] = dict(
        items=[dict(status="conflict", reason="Не совпадает.", refs=[ref])]
    )
    data = inv.compose(report, dict(facts=[fact]), [doc], tmp_path)
    assert data["cover"] == "Май 2020"
    assert data["risks"][0]["level"] == "high"
    assert data["metrics"][0]["context"] == "Прогноз"
    assert "Выручка компании" not in str(data)
    assert "Платный спрос" in str(data)
    assert "прототип" in data["thesis"]
    assert inv.cover_date(dict(pages=[dict(text="Рост в 2020 году")])) == ""
    for patch in [
        dict(value_raw="100"),
        dict(verdict="wrong"),
        dict(needs_review=True),
        dict(quote="Несуществующая цитата"),
        dict(status="fact", period_raw="2025"),
    ]:
        assert inv.metrics(dict(facts=[fact | patch]), doc) == []


def test_cache_bound_to_document_and_notes(tmp_path):
    doc, ref, fact, report = case()
    row = dict(kind="thesis", title="Анализ", text="Тезис модели", sources=[ref])
    inv.d.store(inv.checked_path(tmp_path, report, [doc]), [row])

    def view():
        return inv.compose(report, dict(facts=[fact]), [doc], tmp_path)

    assert view()["thesis"] == row["text"]
    other = deepcopy(doc)
    other["pages"][0]["text"] = "Другие данные"
    assert not inv.compose(report, {}, [other], tmp_path)["model"]
    report["sections"][0]["fields"][0]["note"] = "Исправлено аналитиком"
    assert not view()["model"] and row["text"] not in str(view())


def test_no_made_up_numbers_or_missing_sources():
    _, ref, _, _ = case()
    raw = dict(kind="thesis", title="Результат", text="Подготовили прототип.", refs=[1])
    assert len(inv.candidates(dict(items=[raw]), [ref])) == 1
    for patch in [
        dict(refs=[-1]),
        dict(refs=[True]),
        dict(refs=[]),
        dict(text="Есть 150 клиентов."),
    ]:
        assert not inv.candidates(dict(items=[raw | patch]), [ref])


@pytest.mark.asyncio
async def test_drop_unsupported_sentence_even_when_first_pass_approved():
    _, ref, _, _ = case()
    rows = [
        dict(
            kind="strength",
            text="Разработчики подготовили прототип. Внедрение бесплатно.",
            sources=[ref],
        )
    ]

    class Reviewer:
        async def chat_json(self, *a, **kw):
            return dict(
                items=[
                    dict(id=1, status="supported", quote="Разработчики подготовили прототип."),
                    dict(id=2, status="supported", quote="Несуществующая цитата."),
                ]
            )

    assert (await inv.screen(Reviewer(), rows))[0]["text"] == "Разработчики подготовили прототип."


def test_repeated_page_uses_next_source_for_team(tmp_path):
    doc, ref, _, report = case()
    doc["pages"].append(dict(number=2, text="Команда занималась продажей оборудования.", ocr=False))
    primary = dict(ref, text="Разработчики подготовили прототип.")
    secondary = dict(ref, part=2, quote=doc["pages"][1]["text"], text=doc["pages"][1]["text"])
    fields = report["sections"][0]["fields"]
    fields.extend(
        [dict(id="engineering", answers=[primary]), dict(id="management", answers=[secondary])]
    )
    rows = inv.compose(report, {}, [doc], tmp_path)["topics"]
    assert [row["sources"][0]["part"] for row in rows] == [1, 2]
