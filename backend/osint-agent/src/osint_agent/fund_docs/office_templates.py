"""Fill explicit OOXML slots in trusted blank forms. Never evaluate formulas here."""

import re
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.shared import Cm, Pt, RGBColor
from lxml import etree as xml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from ..pitchdeck import documents

SLOTS = {"title", "project", "period", "plan", "actual", "delta", "percent", "note"}
NUMBERS = {"plan", "actual", "delta", "percent"}
MARK = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
SPACE = "{http://www.w3.org/XML/1998/namespace}space"
MAX_TEMPLATE = 5 * 1024**2
TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@lru_cache(maxsize=2)
def blank(fmt):
    out = BytesIO()
    if fmt == "docx":
        doc = Document()
        section = doc.sections[0]
        section.page_width, section.page_height = Cm(21), Cm(29.7)
        section.left_margin = section.right_margin = Cm(2.2)
        normal = doc.styles["Normal"]
        normal.font.name, normal.font.size = "Calibri", Pt(12)
        head = section.header.paragraphs[0]
        head.add_run(
            "MACROMIND     /     МОНИТОРИНГ                                      {{period}}"
        ).bold = True
        for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
            border.set(W + "val", "nil")
        title = doc.add_heading("{{title}}", level=0)
        title.runs[0].font.color.rgb = RGBColor.from_string("20232A")
        doc.add_paragraph("{{project}}    /    {{period}}")
        table = doc.add_table(rows=0, cols=2)
        table.style = "Light Shading"
        for label, key in [
            ("Выручка за квартал", "Значение"),
            ("План, ₽", "{{plan}}"),
            ("Факт, ₽", "{{actual}}"),
            ("Отклонение, ₽", "{{delta}}"),
            ("Отклонение, %", "{{percent}}"),
        ]:
            a, b = table.add_row().cells
            a.text, b.text = label, key
            b.paragraphs[0].alignment = 2
        doc.add_paragraph().add_run("Комментарий").bold = True
        doc.add_paragraph("{{note}}")
        section.footer.paragraphs[0].text = "{{project}}    /    {{period}}"
        doc.save(out)
    elif fmt == "xlsx":
        book = Workbook()
        ws = book.active
        ws.title = "Отчёт"
        source = book.create_sheet("Данные")
        for sheet in book:
            sheet.sheet_view.showGridLines = False
            sheet.freeze_panes = "B5"
            sheet.column_dimensions["A"].width = 38
            sheet.column_dimensions["B"].width = 36
            sheet.merge_cells("A1:B1")
            sheet["A1"] = "{{title}}"
            sheet["A2"], sheet["B2"] = "{{project}}", "{{period}}"
            sheet["A4"], sheet["B4"] = "Выручка за квартал", "Рубли"
            sheet["A5"], sheet["A6"] = "План", "Факт"
            for row in range(1, 11):
                sheet.row_dimensions[row].height = 25
                for cell in sheet[row]:
                    dark = row == 4
                    cell.fill = PatternFill(
                        "solid",
                        fgColor="23262C" if dark else "F1F2F4" if row in (5, 7) else "FFFFFF",
                    )
                    cell.font = Font(
                        name="Calibri",
                        size=15 if row == 1 else 11,
                        bold=row in (1, 4, 6),
                        color="FFFFFF" if dark else "222428",
                    )
                    cell.alignment = Alignment(
                        vertical="center",
                        horizontal="right" if cell.column == 2 else "left",
                        indent=1,
                    )
            for cell in ("B5", "B6", "B7"):
                sheet[cell].number_format = "#,##0.00;[Red](#,##0.00);0.00"
            sheet.print_options.horizontalCentered = True
            sheet.print_area = "A1:B10"
        source["B5"], source["B6"] = "{{plan}}", "{{actual}}"
        for n in (5, 6):
            ws[f"B{n}"] = f"""=IF(ISNUMBER('Данные'!B{n}),'Данные'!B{n},"")"""
        ws["A7"], ws["A8"] = "Отклонение, ₽", "Отклонение, %"
        ws["B7"] = '=IF(COUNT(B5:B6)=2,B6-B5,"")'
        ws["B8"] = '=IF(AND(ISNUMBER(B7),B5<>0),B7/ABS(B5),"")'
        ws["B8"].number_format = "0.00%;[Red](0.00%);0.00%"
        ws["A9"] = "Комментарий"
        ws.merge_cells("A10:B10")
        ws["A10"] = "{{note}}"
        ws["A10"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[10].height = 110
        book.save(out)
    else:
        raise ValueError("Нужен DOCX или XLSX.")
    return out.getvalue()


def parse(data):
    return xml.fromstring(data, xml.XMLParser(resolve_entities=False, no_network=True))


def serialize(root):
    return xml.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def validate_archive(data, fmt, *, allow_collapsed=False):
    if fmt not in TYPES or not data or len(data) > MAX_TEMPLATE:
        raise ValueError("Выберите пустой DOCX или XLSX объёмом до 5 МБ.")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / ("template." + fmt)
        path.write_bytes(data)
        documents.inspect_file(path)
    with ZipFile(BytesIO(data)) as archive:
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("В бланке есть повторяющиеся части.")
        for path in archive.namelist():
            name = path.lower()
            if any(
                k in name
                for k in (
                    "../",
                    "externallinks/",
                    "embeddings/",
                    "activex/",
                    "connections.xml",
                    "querytables/",
                    "customui/",
                    "macrosheets/",
                    "_xmlsignatures/",
                    "pivotcache/",
                    "comments",
                    "threadedcomments",
                )
            ) or name.endswith((".bin", ".vml")):
                raise ValueError(
                    "Удалите из бланка вложения, подписи, комментарии и внешние подключения."
                )
            if not name.endswith((".xml", ".rels")):
                continue
            root = parse(archive.read(path))
            if name.endswith(".rels"):
                if any(
                    r.get("TargetMode", "").lower() == "external"
                    or re.match(r"^(?:[a-z]+:|//)", r.get("Target", "").strip(), re.I)
                    for r in root
                ):
                    raise ValueError("В шаблоне есть внешние ссылки.")
            if name == "[content_types].xml" and any(
                any(
                    word in n.get("ContentType", "").lower()
                    for word in ("macroenabled", "vbaproject", "activex")
                )
                for n in root
            ):
                raise ValueError("Выберите бланк без макросов.")
            if fmt == "xlsx":
                for node in root.iter():
                    tag = xml.QName(node).localname if isinstance(node.tag, str) else ""
                    if (
                        not allow_collapsed
                        and tag in {"row", "col"}
                        and node.get("hidden") in {"1", "true"}
                    ):
                        raise ValueError("В бланке есть скрытые строки или столбцы.")
                    if tag == "sheet" and node.get("state", "visible") != "visible":
                        raise ValueError("В шаблоне есть скрытый лист.")
                    if tag in {
                        "f",
                        "formula",
                        "formula1",
                        "formula2",
                        "definedName",
                        "calculatedColumnFormula",
                        "totalsRowFormula",
                    }:
                        expr = (node.text or "").upper()
                        if (
                            re.search(
                                r"\||\[|\]|://|\{\{|(?:WEBSERVICE|HYPERLINK|RTD|INDIRECT|CALL|REGISTER|EXEC|IMPORTXML|IMAGE|DDE|STOCKHISTORY)\s*\(",
                                expr,
                            )
                            or node.get("function") == "1"
                            or node.get("xlm") == "1"
                        ):
                            raise ValueError(
                                "Проверьте формулы. Внешние и динамические ссылки запрещены."
                            )
            elif name.startswith("word/"):
                for node in root.iter():
                    if node.tag in {W + "ins", W + "del", W + "vanish", W + "altChunk"}:
                        raise ValueError("Удалите скрытый текст и исправления из шаблона.")
                    if node.tag in {W + "instrText", W + "fldSimple"}:
                        code = node.get(W + "instr") or node.text or ""
                        if not re.match(r"^\s*(PAGE|NUMPAGES|SECTIONPAGES)\b", code, re.I):
                            raise ValueError("Шаблон содержит неподдерживаемое поле Word.")


def display(key, value):
    if value is None:
        return "Недостаточно информации"
    if key not in NUMBERS:
        return value
    n = Decimal(value)
    if key == "percent":
        n *= 100
    return f"{n:,.2f}".replace(",", "\u00a0").replace(".", ",") + (" %" if key == "percent" else "")


def replace_text(nodes, values, used):
    text = "".join(t.text or "" for t in nodes)
    # Offsets refer to the unmodified runs. Replace from the right, retaining run styles.
    for match in reversed(list(MARK.finditer(text))):
        key = match[1]
        if key not in SLOTS:
            raise ValueError("Неизвестная метка бланка. Проверьте перечень полей.")
        used.add(key)
        start, end = match.span()
        pos = 0
        for t in nodes:
            value = t.text or ""
            stop = pos + len(value)
            if pos < end and stop > start:
                insert = display(key, values[key]) if pos <= start else ""
                t.text = value[: max(0, start - pos)] + insert + value[max(0, end - pos) :]
                t.set(SPACE, "preserve")
            pos = stop


def fill_sheet(root, shared, values, used):
    for cell in root.iter(X + "c"):
        value = cell.find(X + "v")
        if cell.find(X + "f") is not None:
            if value is not None:
                cell.remove(value)
            continue
        if cell.get("t") == "s" and value is not None:
            text = shared[int(value.text)]
        elif cell.get("t") == "inlineStr":
            text = "".join(n.text or "" for n in cell.iter(X + "t"))
        elif cell.get("t") == "str" and value is not None:
            text = value.text or ""
        else:
            continue
        if not MARK.search(text):
            continue
        if any(m[1] in NUMBERS for m in MARK.finditer(text)) and not MARK.fullmatch(text):
            raise ValueError("В Excel поместите каждую числовую метку в отдельную ячейку.")
        for child in list(cell):
            if child.tag in {X + "is", X + "v"}:
                cell.remove(child)
        match = MARK.fullmatch(text)
        if match and match[1] in NUMBERS:
            key = match[1]
            used.add(key)
            cell.set("t", "n")
            if values[key] is not None:
                xml.SubElement(cell, X + "v").text = str(Decimal(values[key]))
        else:
            cell.set("t", "inlineStr")
            node = xml.SubElement(xml.SubElement(cell, X + "is"), X + "t")
            node.text = text
            replace_text([node], values, used)


def fill(data, fmt, values):
    validate_archive(data, fmt)
    output = BytesIO()
    used = set()
    with ZipFile(BytesIO(data)) as src, ZipFile(output, "w", ZIP_DEFLATED) as dst:
        shared = []
        if "xl/sharedStrings.xml" in src.namelist():
            strings = parse(src.read("xl/sharedStrings.xml"))
            shared = ["".join(n.text or "" for n in item.iter(X + "t")) for item in strings]
        for path in src.namelist():
            raw = src.read(path)
            if fmt == "docx" and re.fullmatch(r"word/(document|header\d+|footer\d+)\.xml", path):
                root = parse(raw)
                for p in root.iter(W + "p"):
                    nodes = [n for n in p.iter(W + "t") if next(n.iterancestors(W + "p")) is p]
                    replace_text(nodes, values, used)
                raw = serialize(root)
            if fmt == "xlsx" and re.fullmatch(r"xl/worksheets/[^/]+\.xml", path):
                root = parse(raw)
                fill_sheet(root, shared, values, used)
                raw = serialize(root)
            if path == "xl/workbook.xml":
                root = parse(raw)
                calc = root.find(X + "calcPr")
                if calc is None:
                    calc = xml.SubElement(root, X + "calcPr")
                calc.attrib.update(
                    {"fullCalcOnLoad": "1", "forceFullCalc": "1", "calcMode": "auto"}
                )
                raw = serialize(root)
            dst.writestr(path, raw)
    if not {"project", "period", "actual"} <= used:
        raise ValueError("Для квартальной формы нужны метки {{project}}, {{period}} и {{actual}}.")
    return output.getvalue()
