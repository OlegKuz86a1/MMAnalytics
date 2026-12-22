from io import BytesIO

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn

from osint_agent.pitchdeck.project_export import export


def build(**extra):
    report = dict(
        name="Проект.pdf",
        version=2,
        date="2026-12-19T13:00:00Z",
        sections=[dict(title="Общая информация", note="", fields=[])],
        files=[],
        appendix=[],
        **extra,
    )
    doc = Document(BytesIO(export(report)))
    return doc, "\n".join(p.text for p in doc.paragraphs)


def test_investment_without_form_with_evidence_and_action():
    slide = dict(file="Проект.pdf", part=3, place="Слайд 3", quote="Прошёл пилот.")
    link = dict(url="https://example.org/case", place="Отзыв", quote="Новая установка")
    doc, text = build(
        investment=dict(
            title="Инвестиционное заключение",
            decision="Запросить акт.",
            thesis="Заказчик испытывает продукт.",
            sources=[slide, slide],
            metrics=[dict(label="Контракты", value="5 млн ₽", context="План", sources=[slide])],
            strengths=[dict(title="Опыт", text="Есть пилот.", sources=[link])],
            weaknesses=[dict(title="Оплата", text="Объём продаж неизвестен.", sources=[])],
            risks=[
                dict(
                    title="Спрос",
                    text="Заказчик может отказаться.",
                    level="high",
                    action="Уточнить бюджет.",
                    sources=[link],
                )
            ],
            questions=[dict(title="Сделка", text="Кто принимает решение?", sources=[])],
            topics=[dict(title="Права", text="Нужна лицензия.", sources=[slide])],
            method="Оценка по презентации и отзыву.",
        )
    )
    assert not doc.tables
    assert "Инвестиционное заключение" in text and "Общая информация" not in text
    for fragment in (
        "Запросить акт.",
        "Заказчик испытывает продукт.",
        "Контракты · 5 млн ₽",
        "План",
        "Сильные стороны",
        "Слабые стороны",
        "Высокий · Спрос",
        "Уточнить бюджет.",
        "Кто принимает решение?",
        "Нужна лицензия.",
        "Оценка по презентации и отзыву.",
    ):
        assert fragment in text
    assert text.count("Проект.pdf · Слайд 3") == 3
    assert [r.target_ref for r in doc.part.rels.values() if r.reltype == RT.HYPERLINK] == [
        link["url"]
    ]
    assert len(list(doc.element.iter(qn("w:shd")))) == 2


def test_empty_groups_and_unsafe_links_do_not_leak():
    doc, text = build(
        investment=dict(
            title="Тест",
            decision="Запросить материалы.",
            thesis="Нужны данные.",
            sources=[
                dict(url="javascript:alert(1)", place="Опасная ссылка"),
                dict(url="https://example.org/?token=secret", place="Закрытая ссылка"),
            ],
            strengths=[],
            risks=[],
            metrics=[],
        )
    )
    assert "Запросить материалы." in text
    assert "Основные показатели" not in text and "Риски и рекомендации" not in text
    assert "ссылка" not in text
    assert not any(r.reltype == RT.HYPERLINK for r in doc.part.rels.values())


def test_experiment_keeps_only_comparison_and_legacy_reports_unchanged():
    _, legacy = build()
    assert "Инвестиционное заключение" not in legacy
    comparison = dict(
        label="Astra",
        method="Отдельный прогон",
        metrics=[],
        note="Проверка",
        audit=[],
        memo=[],
        rivals=[],
        visuals=[],
    )
    doc, text = build(comparison=comparison, investment=dict(title="Дублирующий вывод"))
    assert "Заключение · Astra" in text
    assert "Дублирующий вывод" not in text
    assert len(doc.tables) == 1


def test_analysis_keeps_source_pairs_but_omits_internal_benchmark():
    slide = dict(file="Проект.pdf", part=4, place="Слайд 4", quote="Прошёл пилот.")
    extra = dict(file="Приложение.pdf", part=8, place="Страница 8", quote="План на год.")
    names = [
        "Продукт",
        "Проблема",
        "Покупатели",
        "Рынок",
        "Аналоги",
        "Команда",
        "Финансы",
        "Риски",
        "Сделка",
    ]
    states = ["ready", "limited", "missing", "unavailable", "review"]
    sections = [
        dict(
            id=f"s{i}",
            title=title,
            status=states[i % len(states)],
            evidence="Прошёл пилот." if i == 0 else "",
            conclusion="Пилот не подтверждает выручку." if i == 0 else "",
            question="Кто заплатил за внедрение?" if i == 0 else "",
            sources=[slide] if i == 0 else [],
        )
        for i, title in enumerate(names)
    ]
    checks = [
        dict(
            left="s2",
            right="s6",
            status=status,
            text=issue,
            action="Проверить акт.",
            sources=[slide, extra],
        )
        for status, issue in (
            ("conflict", "Суммы за один год разные."),
            ("boundary", "Прогноз и выручку сравнивать нельзя."),
            ("gap", "Нет договора."),
        )
    ]
    analysis = dict(
        model="qwen4",
        method="Оценка по документам.",
        sections=sections,
        cross=dict(status="complete", checked=6, items=checks),
        benchmark=dict(
            title="Сравнение с образцом",
            note="Один проект.",
            items=[
                dict(
                    label="Спрос",
                    reference="Есть заказчик.",
                    ours="Нужен акт.",
                    sources=[dict(url="https://internal.example.org/review")],
                )
            ],
        ),
    )
    doc, text = build(
        investment=dict(
            analysis=analysis, topics=[dict(title="Старый блок", text="Лишняя копия", sources=[])]
        )
    )
    assert not doc.tables
    assert "Старый блок" not in text
    assert text.count("Разбор проекта") == 1
    for i, title in enumerate(names, 1):
        assert text.count(f"{i}. {title}") == 1
    for fragment in (
        "Модель qwen4",
        "Оценка по документам.",
        "Разбор выполнен",
        "Данные неполные",
        "В материалах нет данных",
        "Не удалось выполнить анализ",
        "Нужна проверка аналитика",
        "Прошёл пилот.",
        "Пилот не подтверждает выручку.",
        "Кто заплатил за внедрение?",
        "Проверено пар разделов — 6",
        "Сверка завершена.",
        "Противоречие · Покупатели · Финансы",
        "Риск подмены показателя · Покупатели · Финансы",
        "Пробел в данных · Покупатели · Финансы",
    ):
        assert fragment in text
    for fragment in (
        "Сравнение с образцом",
        "Один проект.",
        "ФРИИ",
        "Есть заказчик.",
        "Нужен акт.",
    ):
        assert fragment not in text
    assert not any(r.reltype == RT.HYPERLINK for r in doc.part.rels.values())
    for row in checks:
        p = next(p.text for p in doc.paragraphs if row["text"] in p.text)
        assert row["action"] in p
        assert "Проект.pdf · Слайд 4" in p and "Приложение.pdf · Страница 8" in p
    assert text.index("Проверка противоречий") < text.index("1. Продукт")
    assert "Общая информация" not in text


@pytest.mark.parametrize(
    ("status", "checked", "message"),
    [
        ("complete", 3, "Сверка завершена."),
        ("partial", 1, "Сверка выполнена частично."),
        ("unavailable", 0, "Не удалось выполнить проверку противоречий."),
        ("complete", 0, "Не удалось выполнить проверку противоречий."),
    ],
)
def test_empty_checks_are_not_a_clean_bill_of_health(status, checked, message):
    cross = dict(status=status, checked=checked, items=[])
    _, text = build(investment=dict(analysis=dict(sections=[], cross=cross)))
    assert message in text
    assert ("расхождений не выявлено" in text) == (status == "complete" and checked > 0)
    assert "Сравнение с образцом" not in text


def finance_sample():
    slide = dict(file="Проект.pdf", part=3, place="Слайд 3", quote="Выручка за год")
    extra = dict(file="План.xlsx", part=1, place="Продажи, B3", quote="90")

    def metric(label, value, status, detail, *refs):
        return dict(label=label, value=value, status=status, detail=detail, sources=refs)

    return dict(
        method="Берём расходы и выручку за один год.",
        summary="Уточните расходы на запуск.",
        blocks=[
            dict(
                id="finance",
                title="Выручка и расходы",
                conclusion="Данные за один период расходятся.",
                items=[
                    metric("Выручка", "1,8 млн ₽", "reported", "За 2025 год.", slide),
                    metric("План продаж", "90 шт.", "forecast", "На 2026 год.", extra),
                    metric(
                        "Расходы", "50 или 70 тыс. ₽", "conflict", "Сверить период.", slide, extra
                    ),
                ],
                question="Какие расходы учтены?",
                sources=[slide, extra],
            ),
            dict(
                id="unit",
                title="Экономика продажи",
                conclusion="Предполагаем постоянную цену.",
                items=[
                    metric("Цена", "20 тыс. ₽", "assumption", "Без скидки.", slide),
                    metric("Доход", "1 800 тыс. ₽", "calculated", "90 × 20 тыс. ₽.", extra, slide),
                ],
                question="Как меняется скидка?",
                sources=[slide],
            ),
            dict(
                id="investment",
                title="Условия сделки",
                conclusion="В документе нет условий привлечения средств.",
                items=[metric("Размер раунда", "0 ₽", "missing", "Нужны условия сделки.")],
                question="Есть предложение инвестору?",
                sources=[],
            ),
        ],
        scenarios=[
            dict(
                title="Снижение объёма",
                condition="Продажи снизятся до 70 шт.",
                result="Доход составит 1,4 млн ₽.",
                check="Сверить цены в договорах.",
                sources=[extra, slide],
            )
        ],
        benchmark=dict(
            title="Сравнение финансовой оценки",
            note="Сопоставляем один период.",
            items=[
                dict(label="Цена", reference="Средний чек.", ours="Условная цена.", sources=[slide])
            ],
        ),
    )


def test_finance_precedes_analysis_with_statuses_and_scenario_sources():
    finance = finance_sample()
    doc, text = build(
        investment=dict(
            finance=finance,
            analysis=dict(sections=[]),
            thesis=finance["summary"],
            method=finance["method"],
        )
    )
    assert not doc.tables
    assert text.index("Финансы и сценарии") < text.index("Разбор проекта")
    assert text.count("Финансы и сценарии") == 1
    assert text.count(finance["summary"]) == text.count(finance["method"]) == 1
    for block in finance["blocks"]:
        assert all(block[k] in text for k in ("title", "conclusion", "question"))
    for fragment in (
        "Выручка · 1,8 млн ₽ · По документу",
        "План продаж · 90 шт. · Прогноз",
        "Цена · 20 тыс. ₽ · Допущение",
        "Доход · 1 800 тыс. ₽ · Расчёт",
        "90 × 20 тыс. ₽.",
        "Размер раунда · Нет данных",
        "Расходы · 50 или 70 тыс. ₽ · Расхождение",
    ):
        assert fragment in text
    for fragment in (
        "Сравнение финансовой оценки",
        "Сопоставляем один период.",
        "ФРИИ",
        "Средний чек.",
        "Условная цена.",
    ):
        assert fragment not in text
    assert "Размер раунда · 0 ₽" not in text
    for anchor in ("Данные за один период", "Сверить период.", "Снижение объёма"):
        paragraph = next(p.text for p in doc.paragraphs if anchor in p.text)
        assert "Проект.pdf · Слайд 3" in paragraph and "План.xlsx · Продажи, B3" in paragraph
    assert all(finance["scenarios"][0][k] in paragraph for k in ("condition", "result", "check"))


def test_finance_only_has_no_form_no_old_checks_and_no_other_sections():
    finance = finance_sample()
    finance["blocks"].append(dict(id="empty", title="Пустая секция", items=[]))
    finance["scenarios"].append(dict(title="Пустой сценарий"))
    doc, text = build(
        finance_only=True,
        investment=dict(
            finance=finance,
            thesis="Общий тезис.",
            topics=[dict(title="Старая тема", text="Другой вывод.")],
            analysis=dict(sections=[]),
        ),
        source_notes=["Анализ поставщиков."],
        intelligence=dict(issue="Предыдущий поиск."),
        claim_check=dict(note="Старая проверка.", items=[]),
    )
    assert not doc.tables
    for fragment in ("Финансовый отчёт", "Финансы и сценарии", "Снижение объёма", "Слайд 3"):
        assert fragment in text
    for fragment in (
        "Резюме проекта",
        "Общая информация",
        "Общий тезис.",
        "Старая тема",
        "Разбор проекта",
        "Предыдущий поиск.",
        "Старая проверка.",
        "Анализ поставщиков.",
        "Пустая секция",
        "Пустой сценарий",
        "ФРИИ",
        "Сравнение финансовой оценки",
        "Средний чек.",
        "Условная цена.",
    ):
        assert fragment not in text


def test_finance_absent_and_finance_requested_but_unavailable():
    doc, text = build(investment=dict(thesis="Тезис."))
    assert "Финансы и сценарии" not in text
    assert not doc.tables and "Резюме проекта" in text
    doc, text = build(finance_only=True)
    assert not doc.tables
    assert "Недостаточно данных для финансового анализа." in text
