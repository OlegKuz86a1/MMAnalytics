"""Independent, in-memory drafts for the fund. No investment analysis or external calls."""

import datetime
from decimal import Decimal
from io import BytesIO

from docx import Document
from docx.shared import Cm, Pt, RGBColor

from ..fund_docs.mfti_report import deviation
from . import materials
from .documents import clean
from .project_export import citation
from .project_form import MISSING

# The fund owns the fixed fields. Analyst-defined headings can only extend a form.
FORMS = {
    "summary": (
        "Резюме проекта",
        "Продукт, рынок, команда и условия вложения.",
        {
            "intro": "Что предлагает компания и кому",
            "terms": "Условия вложения",
            "risks": "Риски и открытые вопросы",
            "source": "Источники и дата проверки",
        },
    ),
    "ic1": (
        "Материалы для ИК1",
        "Первое заседание инвестиционного комитета.",
        {
            "proposal": "Предложение к рассмотрению",
            "terms": "Предварительные условия",
            "checks": "Что проверить до второго заседания",
            "source": "Основания и приложения",
        },
    ),
    "ic2": (
        "Материалы для ИК2",
        "Исполнение поручений и условия сделки.",
        {
            "tasks": "Поручения первого заседания и результаты",
            "risks": "Результаты проверки и оставшиеся риски",
            "terms": "Условия сделки и права фонда",
            "proposal": "Проект решения для обсуждения",
            "source": "Основания и приложения",
        },
    ),
    "presentation": (
        "Презентация",
        "Слайды с тезисами и источниками.",
        {
            "intro": "О проекте",
            "performance": "Результаты и показатели",
            "proposal": "Предложение",
            "source": "Источники",
        },
    ),
    "lp": (
        "Отчёт для инвесторов фонда (LP)",
        "План и факт по компаниям за выбранный период.",
        {
            "changes": "Изменения в портфеле",
            "funds": "Вложения и выплаты инвесторам",
            "risks": "Риски и действия фонда",
            "next": "Следующие шаги",
            "source": "Источники комментариев",
        },
    ),
    "bulletin": (
        "Информационный бюллетень",
        "События, результаты и планы компании.",
        {
            "events": "События периода",
            "performance": "Изменения показателей",
            "next": "Ближайшие задачи",
            "source": "Источники",
        },
    ),
    "ballot": (
        "Бюллетень для голосования",
        "Именной бланк с пустыми полями для голоса.",
        {
            "number": "Номер заседания",
            "person": "Член комитета",
            "deadline": "Срок приёма голосов и часовой пояс",
            "agenda": "Вопросы для голосования",
        },
    ),
    "minutes": (
        "Протокол заседания",
        "Повестка, состав участников, решения и поручения.",
        {
            "number": "Номер заседания",
            "participants": "Участники",
            "agenda": "Повестка",
            "votes": "Итоги голосования по вопросам",
            "decisions": "Принятые решения",
            "tasks": "Поручения, ответственные и сроки",
            "source": "Основания и приложения",
        },
    ),
}
ATTACHABLE = {"ic1", "ic2", "summary", "bulletin", "presentation"}
MEETINGS = {"minutes", "ballot"}


def forms():
    return {
        key: dict(
            title=title,
            description=description,
            fields=fields,
            attach=key in ATTACHABLE,
            meeting=key in MEETINGS,
        )
        for key, (title, description, fields) in FORMS.items()
    }


def _amount(number: Decimal | None):
    if number is None:
        return "Нет данных"
    return format(number, ",f").replace(",", "\u00a0").replace(".", ",")


def _metrics(doc, metrics):
    doc.add_heading("Показатели компаний", 1)
    names = {m.name for m in metrics}
    complete = {m.name for m in metrics if m.actual is not None}
    doc.add_paragraph(
        f"Фактические данные есть по {len(complete)} из {len(names)} выбранных компаний. "
        "Показатели внесены аналитиком или перенесены из карточек портфеля. "
        "Перед выпуском сверьте их с оригиналами."
    )
    doc.add_paragraph(
        "Отклонение равно разности факта и плана. Для расчёта процента делим "
        "отклонение на модуль ненулевого плана и умножаем на 100. "
        "Процент округляем до двух знаков."
    )
    for item in metrics:
        doc.add_heading(item.name, 2)
        doc.add_paragraph(f"{item.indicator}, {item.unit}")
        change = deviation(item.actual, item.plan)
        # A monitoring record can carry six decimal places, e.g. a share in millions.
        # Preserve its original precision when the report helper would round the delta.
        if change["delta"] is not None and change["delta"] != item.actual - item.plan:
            change["delta"] = item.actual - item.plan
        table = doc.add_table(rows=2, cols=4)
        table.style = "Table Grid"
        for i, (heading, value) in enumerate(
            (
                ("План", _amount(item.plan)),
                ("Факт", _amount(item.actual)),
                ("Отклонение", _amount(change["delta"])),
                (
                    "В процентах",
                    _amount(change["percent"]) + " %"
                    if change["percent"] is not None
                    else "Нет расчёта",
                ),
            )
        ):
            table.cell(0, i).paragraphs[0].add_run(heading).bold = True
            table.cell(1, i).text = value
        if change["note"]:
            doc.add_paragraph(change["note"].capitalize() + ".")
        if item.note:
            doc.add_paragraph(clean(item.note))
        doc.add_paragraph("Источник. " + (clean(item.source) or MISSING)).runs[0].italic = True


def _appendix(doc, report, sections):
    doc.add_heading("Данные из резюме проекта", 1)
    doc.add_paragraph(f"{report['name']}. {materials._version(report)}.")
    doc.add_paragraph("Документы отражают позицию авторов. Внешние сведения требуют проверки.")
    for section in sections:
        doc.add_heading(section["title"], 2)
        if section.get("note"):
            doc.add_paragraph(section["note"])
        for field in section["fields"]:
            doc.add_paragraph(field["question"]).runs[0].bold = True
            for text, answer in materials._points(field):
                para = doc.add_paragraph(text)
                ref, url = materials._source(answer)
                if url:
                    citation(para, dict(url=url, place=answer.get("place", "")))
                elif ref:
                    para.add_run("  " + ref).italic = True


def _word(body, entries, report, sections):
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2)
    for style, size in (("Title", 24), ("Heading 1", 15), ("Heading 2", 12), ("Normal", 11)):
        font = doc.styles[style].font
        font.name, font.size, font.color.rgb = "Arial", Pt(size), RGBColor.from_string("202023")
    header = page.header.paragraphs[0]
    header.add_run(clean(body.fund) or "MacroMind").bold = True
    header.add_run("     Черновик для проверки")
    doc.add_heading(FORMS[body.kind][0], 0)
    doc.add_paragraph(body.subject).runs[0].bold = True
    if body.period:
        label = "Отчётный период" if body.kind in {"lp", "bulletin"} else "Дата"
        value = (
            datetime.date.fromisoformat(body.period).strftime("%d.%m.%Y")
            if body.kind not in {"lp", "bulletin"}
            else body.period
        )
        doc.add_paragraph(f"{label}. {value}")
    if body.kind == "lp":
        _metrics(doc, body.metrics)
    for key, title, value in entries:
        doc.add_heading(clean(title), 1)
        if key == "agenda" and body.kind == "ballot":
            for i, item in enumerate(filter(None, map(str.strip, value.splitlines())), 1):
                doc.add_paragraph(f"{i}. {item}").paragraph_format.keep_with_next = True
                doc.add_paragraph("☐ За          ☐ Против          ☐ Воздержался")
        else:
            doc.add_paragraph(clean(value) or ("_" * 32 if body.kind in MEETINGS else MISSING))
    if body.kind == "ballot":
        doc.add_paragraph("Особое мнение  _______________________________")
        doc.add_paragraph("Подпись  __________________     Дата  ______________")
    if body.kind == "minutes":
        doc.add_paragraph("Председатель  _________________     Секретарь  _________________")
    if report:
        _appendix(doc, report, sections)
    return doc


def export(body, report=None):
    sections = [] if not report else [report["sections"][i] for i in body.reference.sections]
    entries = [(key, title, body.fields.get(key, "")) for key, title in FORMS[body.kind][2].items()]
    entries.extend(("", field.title, field.value) for field in body.extra)
    if body.kind == "presentation":
        manual = [
            {
                "title": title,
                "fields": [{"question": "Материал аналитика", "answers": [{"text": clean(value)}]}],
            }
            for _, title, value in entries
            if value
        ]
        label = " / ".join(filter(None, (body.fund, body.subject, body.period)))
        deck = {**(report or {}), "name": label, "manual": not bool(report)}
        result = materials._presentation(deck, manual + sections)
    else:
        result = _word(body, entries, report, sections)
    data = BytesIO()
    result.save(data)
    return data.getvalue()
