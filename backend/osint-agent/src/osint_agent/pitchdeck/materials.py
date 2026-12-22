"""Word and PowerPoint downloads. No model calls, filesystem writes or network clients."""

from datetime import datetime
from io import BytesIO
from textwrap import wrap
from urllib.parse import urlsplit

from docx import Document
from docx.shared import Cm
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt

from ..research.evidence import public_url
from .documents import clean
from .project_export import citation
from .project_form import MISSING


def _version(report):
    if report.get("manual"):
        return "Материалы аналитика"
    day = datetime.fromisoformat(report["date"].replace("Z", "+00:00")).strftime("%d.%m.%Y")
    return f"Версия {report['version']} от {day}"


def _points(field):
    """Retain the origin and warning on every statement. Never fill gaps from another field."""
    if field.get("note"):
        yield "Уточнение аналитика — " + field["note"], None
    if not field["answers"]:
        yield MISSING, None
    for answer in field["answers"]:
        prefix = "Нужно проверить. " if answer.get("public") or answer.get("url") else ""
        if answer.get("literal"):
            prefix += "Цитата. "
        yield prefix + answer["text"], answer
    for review in field.get("review", []):
        yield "Нужно проверить подписи к числам в оригинале.", review


def _source(answer):
    if not answer:
        return "", None
    place = answer.get("place", "")
    if answer.get("public") or answer.get("url"):
        url = public_url(answer.get("url") or "")
        if url and urlsplit(url).hostname:
            return " · ".join(filter(None, [urlsplit(url).hostname, place])), url
        return "Нужно проверить адрес источника.", None
    return " · ".join(filter(None, [answer.get("file"), place])), None


def _word(report, sections, minutes):
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2)
    kind = "Протокол встречи" if minutes is not None else "Бюллетень проекта"
    page.header.paragraphs[0].add_run("MMA    /    ЧЕРНОВИК").bold = True
    doc.add_heading(kind, 0)
    doc.add_paragraph(report["name"] + " · " + _version(report))
    if minutes is not None:
        # Decisions and assignments must never be inferred from claims in the report.
        day = minutes.get("date")
        for heading, value in (
            ("Дата встречи", day.strftime("%d.%m.%Y") if day else ""),
            ("Участники", minutes["participants"]),
            ("Решения", minutes["decisions"]),
            ("Поручения, ответственные и сроки", minutes["tasks"]),
        ):
            doc.add_heading(heading, 1)
            doc.add_paragraph(clean(value) or "____________________________")
        return doc
    doc.add_paragraph(
        "Сведения из документов отражают заявления авторов. Внешние данные требуют проверки."
    )
    for section in sections:
        doc.add_heading(section["title"], 1)
        if section.get("note"):
            doc.add_paragraph(section["note"])
        for field in section["fields"]:
            doc.add_heading(field["question"], 2)
            for text, answer in _points(field):
                para = doc.add_paragraph(text)
                cite, url = _source(answer)
                if url:
                    citation(para, dict(url=url, place=answer.get("place", "")))
                elif cite:
                    para.add_run(" · " + cite).italic = True
    return doc


def _box(slide, lines, top, size, leading, *, bold=False, muted=False, url=None):
    """Line height and box height are fixed in points, independent of client auto-fit."""
    h = len(lines) * leading
    frame = slide.shapes.add_textbox(Pt(44), Pt(top), Pt(872), Pt(h)).text_frame
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = False
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = Pt(0)
    for i, line in enumerate(lines):
        para = frame.add_paragraph() if i else frame.paragraphs[0]
        para.line_spacing = Pt(leading)
        para.space_before = para.space_after = Pt(0)
        run = para.add_run()
        run.text = line
        run.font.name = "Arial"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = RGBColor.from_string("545D69" if muted else "141A22")
        if url:
            run.hyperlink.address = url
    return top + h


def _lines(text, width):
    # Reflow only whitespace. Keep the complete evidence and links on continuation slides.
    # All-caps company names and identifiers need extra width in Arial.
    if sum(c.isupper() for c in text) > len(text) / 3:
        width = int(width * 0.72)
    return wrap(" ".join(text.split()), width=width, break_on_hyphens=False) or [""]


def _slide(deck, report, title):
    if len(deck.slides) >= 150:
        raise ValueError("Too many slides")
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label = f"MMA    /    {_version(report)}    /    Черновик    /    {len(deck.slides)}"
    _box(slide, [label], 19, 12, 17, muted=True)
    y = _box(slide, _lines(title, 49), 47, 26, 34, bold=True)
    name = report["name"]
    if len(name) > 68:
        name = name[:47] + "…" + name[-20:]
    _box(
        slide,
        [name, "Документы отражают заявления авторов. Внешние данные требуют проверки."],
        481,
        11,
        15,
        muted=True,
    )
    return slide, y + 15


def _presentation(report, sections):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Pt(960), Pt(540)
    for section in sections:
        title = section["title"]
        slide, y = _slide(deck, report, title)
        fields = section["fields"]
        if section.get("note"):
            fields = [{"question": "Примечание", "answers": [{"text": section["note"]}]}] + fields
        for field in fields:
            question = _lines(field["question"], 68)
            for text, answer in _points(field):
                cite, url = _source(answer)
                if url:
                    cite = "Нужно проверить · " + cite
                source = _lines(cite, 88) if cite else []
                rest = _lines(text, 71)
                while rest:
                    extra = 24 * len(question) + 17 * len(source) + 9
                    if y + extra + 23 * min(len(rest), 3) > 465:
                        slide, y = _slide(deck, report, title + " (продолжение)")
                    count = (465 - y - extra) // 23
                    if count <= 0:
                        raise ValueError("Oversized source")
                    y = _box(slide, question, y, 18, 24, bold=True)
                    y = _box(slide, rest[:count], y + 3, 17, 23)
                    if source:
                        y = _box(slide, source, y + 5, 12, 17, muted=True, url=url)
                    rest = rest[count:]
                    y += 16
    return deck


def export(report, kind, selected, minutes=None):
    sections = [s for i, s in enumerate(report["sections"]) if i in selected]
    doc = (
        _presentation(report, sections)
        if kind == "presentation"
        else _word(report, sections, minutes)
    )
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
