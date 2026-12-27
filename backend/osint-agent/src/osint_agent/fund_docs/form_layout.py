"""Compile a reviewed Office layout to an inert field map. No execution of Office code."""

import re
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as xml
from openpyxl.utils import column_index_from_string, get_column_letter

from ..pitchdeck import documents
from . import form_excel, quarter
from . import form_fields as ff
from .office_templates import MAX_TEMPLATE, SPACE, W, X, parse, serialize, validate_archive

R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
TOKEN = re.compile(r"^__MMA_FIELD_(\d+)__$")
BRACKET = re.compile(r"^(?:\[(.*)\]|\{\{(.+?)\}\})[. ]*$", re.S)
DOC = re.compile(r"word/(document|header\d+|footer\d+)\.xml")
SHEET = re.compile(r"xl/worksheets/[^/]+\.xml")
UNSAFE = "Остались неподтверждённые данные. Приложите исходный пустой бланк."
TITLE = re.compile(
    r"^(?:квартальный отч[её]т|резюме проекта|отч[её]т|данные|финансовая модель|"
    r"показатель|значение|параметр|описание|единица|план|факт|№|"
    r"итого|итоги|лист\s*\d+|sheet\s*\d+|report|data|форма|карточка проекта)$",
    re.I,
)


def drop(node):
    node.getparent().remove(node)


def archive(parts):
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        for path, data in parts.items():
            z.writestr(path, data)
    return out.getvalue()


def package(data, fmt):
    if fmt not in ("docx", "xlsx") or not 0 < len(data) <= MAX_TEMPLATE:
        raise ValueError("Выберите DOCX или XLSX до 5 МБ.")
    with TemporaryDirectory() as folder:
        path = Path(folder) / ("sample." + fmt)
        path.write_bytes(data)
        documents.inspect_file(path)
    with ZipFile(BytesIO(data)) as z:
        if len(set(z.namelist())) != len(z.namelist()):
            raise ValueError("Повторяющиеся части архива.")
        return {name: z.read(name) for name in z.namelist()}


def scrub(parts, fmt, strict, warnings):
    # Remove stale metadata and printer binaries. Preserve page setup and print areas.
    ext = any(k.startswith("xl/externalLinks/") for k in parts)
    if ext:
        warnings.append("Внешняя книга отключена. Связанный график останется без внешних данных.")
    if any(k.startswith("xl/printerSettings/") for k in parts):
        warnings.append("Убраны параметры конкретного принтера. Разметка страниц сохранена.")
    if any(name.startswith("customXml/") for name in parts):
        for name, raw in parts.items():
            if re.fullmatch(r"customXml/item[0-9]+\.xml", name):
                node = parse(raw)
                if xml.QName(node).localname != "Sources" or len(node) or (node.text or "").strip():
                    raise ValueError("Для формы со связанными данными нужен чистый бланк.")
    for name in list(parts):
        if (
            name.startswith(("xl/externalLinks/", "xl/printerSettings/", "customXml/"))
            or name == "docProps/thumbnail.jpeg"
        ):
            del parts[name]
            continue
        if strict and (
            "media/" in name
            or name.startswith(("customXml/", "xl/drawings/", "xl/charts/"))
            or name.endswith("custom.xml")
        ):
            raise ValueError(
                "Для образца с изображениями, подписями или вложениями нужен пустой бланк."
            )
        if name.startswith("docProps/") and name.endswith(".xml"):
            root = parse(parts[name])
            for child in list(root):
                root.remove(child)
            parts[name] = serialize(root)
        elif name.endswith(".rels") or name == "[Content_Types].xml":
            root = parse(parts[name])
            for child in list(root):
                kind = child.get("Type", "").split("/")[-1]
                if (
                    kind in ("printerSettings", "externalLink", "thumbnail", "customXml")
                    or child.get("PartName", "").startswith(
                        ("/xl/externalLinks/", "/xl/printerSettings/", "/customXml/")
                    )
                    or "printerSettings" in child.get("ContentType", "")
                ):
                    root.remove(child)
            parts[name] = serialize(root)
        elif name.startswith("xl/charts/chart") and name.endswith(".xml"):
            root = parse(parts[name])
            for ref in list(root.findall(".//{*}f")):
                if "[" in (ref.text or ""):
                    parent = ref.getparent()
                    tag = xml.QName(parent).localname
                    if tag not in ("numRef", "strRef"):
                        raise ValueError("Нужен график без внешней ссылки.")
                    ns = "{" + xml.QName(parent).namespace + "}"
                    parent.clear()
                    parent.tag = ns + tag.replace("Ref", "Lit")
                    xml.SubElement(parent, ns + "ptCount", val="0")
            for node in root.xpath('//*[local-name()="numCache" or local-name()="strCache"]'):
                drop(node)
            parts[name] = serialize(root)
        elif name == "xl/workbook.xml":
            root = parse(parts[name])
            for e in root.findall(X + "externalReferences"):
                drop(e)
            for e in root.findall(".//" + X + "definedName"):
                if e.get("name") in {"CIQWBGuid", "IQ_NAMES_REVISION_DATE_"}:
                    drop(e)
                elif strict and '"' in (e.text or ""):
                    raise ValueError(UNSAFE)
            calc = root.find(X + "calcPr")
            if calc is None:
                calc = xml.SubElement(root, X + "calcPr")
            calc.attrib.update({"fullCalcOnLoad": "1", "forceFullCalc": "1", "calcMode": "auto"})
            parts[name] = serialize(root)
        elif name.startswith("word/") and name.endswith(".xml") and not DOC.fullmatch(name):
            root = parse(parts[name])
            if any(n.text and n.text.strip() for n in root.iter(W + "t")):
                raise ValueError(UNSAFE)
    # Strict validation also inspects formulas and hidden text. Hidden rows of a blank
    # financial model are disclosed in the static review, not silently unhidden.
    validate_archive(archive(parts), fmt, allow_collapsed=not strict)


def phrase(node, ns=W):
    return "".join(n.text or "" for n in node.iter(ns + "t")).strip()


def put_word(node, value):
    texts = list(node.iter(W + "t"))
    if not texts:
        p = node if node.tag == W + "p" else node.find(W + "p")
        if p is None:
            raise ValueError("Неподдерживаемая ячейка Word.")
        r = p.find(W + "r")
        if r is None:
            r = xml.SubElement(p, W + "r")
        texts = [xml.SubElement(r, W + "t")]
    for item in texts:
        item.text = ""
    texts[0].text = value
    texts[0].set(SPACE, "preserve")


def put_excel(c, value, number=False):
    for n in list(c):
        if n.tag in (X + "v", X + "is"):
            c.remove(n)
    if value is None or value == "":
        c.attrib.pop("t", None)
        return
    if number:
        c.set("t", "n")
        xml.SubElement(c, X + "v").text = value
    else:
        c.set("t", "inlineStr")
        t = xml.SubElement(xml.SubElement(c, X + "is"), X + "t")
        t.text = value
        t.set(SPACE, "preserve")


def sheets(parts):
    root = parse(parts["xl/workbook.xml"])
    rel = {
        n.get("Id"): n.get("Target").lstrip("/") for n in parse(parts["xl/_rels/workbook.xml.rels"])
    }
    result = {}
    for s in root.findall(".//" + X + "sheet"):
        target = rel[s.get(R + "id")]
        result[target if target.startswith("xl/") else "xl/" + target] = s.get("name")
    if set(result) != {k for k in parts if SHEET.fullmatch(k)}:
        raise ValueError("Проверьте структуру листов.")
    return result


def fieldname(value):
    m = BRACKET.fullmatch(value)
    return (m[1] or m[2] or "").strip() if m else ""


class Layout:
    def __init__(self, mode):
        self.strict = mode == "filled"
        self.fields = {}
        self.constants = []
        self.warnings = []
        self.count = 0
        self.formulas = 0

    def constant(self, txt):
        if not txt:
            return
        if self.strict and not TITLE.fullmatch(txt) and ff.key(txt) not in ff.LABELS:
            raise ValueError(UNSAFE)
        if txt not in self.constants:
            self.constants.append(txt)

    def slot(self, label, at, repeat=False):
        k = ff.key(label)
        if not k or len(self.fields) > 180:
            raise ValueError("Проверьте названия или количество полей.")
        if self.strict and k not in ff.LABELS:
            raise ValueError(UNSAFE)
        item = self.fields.setdefault(
            k,
            dict(
                id=str(len(self.fields)),
                key=k,
                label=ff.human(k, label),
                kind=ff.kind(k),
                required=k == "project",
                source="any",
                places=[],
                repeat=repeat,
            ),
        )
        item["places"].append(at)
        self.count += 1
        return "__MMA_FIELD_" + item["id"] + "__"

    def word(self, root, name):
        heading = ""
        table = 0
        container = root.find(W + "body") if name == "word/document.xml" else root
        if container is None:
            raise ValueError(UNSAFE)
        continuation = False
        for index, node in enumerate(list(container), 1):
            txt = phrase(node)
            if "__MMA_FIELD_" in txt:
                raise ValueError(UNSAFE)
            if node.tag == W + "p":
                if not txt:
                    continue
                if continuation:
                    continuation = not txt.endswith("]")
                    # This paragraph belongs to the prompt, not to the result.
                    # Never drop a section, a bookmark, a picture or a manual page break.
                    if all(child.tag in {W + "pPr", W + "r"} for child in node) and not any(
                        n.tag
                        in {
                            W + t
                            for t in (
                                "sectPr",
                                "br",
                                "drawing",
                                "object",
                                "pict",
                                "fldChar",
                                "footnoteReference",
                                "endnoteReference",
                            )
                        }
                        for n in node.iter()
                    ):
                        drop(node)
                    else:
                        put_word(node, "")
                    continue
                hint = fieldname(txt)
                if txt.startswith("[") and "]" not in txt and heading:
                    hint = heading
                    continuation = True
                place = f"Абзац {index}" if name == "word/document.xml" else f"Колонтитул {index}"
                colon = re.fullmatch(r"([^:\n]{1,90}):\s*(.*)", txt, re.S)
                if hint:
                    label = hint if ff.key(hint) in ff.LABELS else heading or hint
                    if not ff.key(label):
                        continue
                    put_word(node, self.slot(label, place))
                elif BRACKET.fullmatch(txt):
                    put_word(node, "")
                elif colon and (
                    ff.key(colon[1]) in ff.LABELS or (not self.strict and fieldname(colon[2]))
                ):
                    put_word(node, colon[1] + ": " + self.slot(colon[1], place))
                elif ff.key(txt) == "staff":
                    put_word(node, txt + ": " + self.slot(txt, place))
                else:
                    self.constant(txt)
                    if re.match(r"^\d+[.)]\s", txt) or txt.isupper() or ff.key(txt) in ff.LABELS:
                        heading = ff.trim(txt)
                continue
            if continuation:
                raise ValueError("Проверьте границы многострочной подсказки.")
            if node.tag == W + "sdt" and txt.isdigit() and "footer" in name:
                continue
            if node.tag != W + "tbl":
                if txt:
                    raise ValueError(UNSAFE)
                continue
            table += 1
            rows = node.findall(W + "tr")
            for n, row in enumerate(rows, 1):
                cells = row.findall(W + "tc")
                at = f"Таблица {table}, строка {n}"
                if len(cells) == 1 and heading and len(rows) == 1:
                    put_word(cells[0], self.slot(heading, at))
                elif len(cells) == 2:
                    left, right = map(phrase, cells)
                    if (
                        not left
                        or ff.norm(left)
                        in ("критерий", "показатель", "параметр", "поле", "наименование")
                        or (
                            right
                            and not self.strict
                            and not BRACKET.fullmatch(right)
                            and ff.key(left) not in ff.LABELS
                        )
                    ):
                        for c in cells:
                            self.constant(phrase(c))
                    else:
                        label = left if not self.strict or ff.key(left) in ff.LABELS else ""
                        put_word(cells[1], self.slot(label, at, repeat=True))
                else:
                    for m, c in enumerate(cells, 1):
                        val = phrase(c)
                        if fieldname(val):
                            put_word(c, self.slot(fieldname(val), at + f", столбец {m}"))
                        elif n > 1 and not val and len(rows) == 2:
                            cols = rows[0].findall(W + "tc")
                            if len(cols) == len(cells) and ff.key(phrase(cols[m - 1])):
                                put_word(
                                    c, self.slot(phrase(cols[m - 1]), at + f", столбец {m}", True)
                                )
                        else:
                            self.constant(val)
        if continuation:
            raise ValueError("Незакрытая подсказка в квадратных скобках.")
        if self.strict and any(n.text for n in root.iter(W + "delText")):
            raise ValueError(UNSAFE)

    def matrix_row(self, row, data, title, columns):
        """Recognize only explicit labelled annual blocks in a blank form."""

        def number(cell):
            return column_index_from_string(re.match("[A-Z]+", cell.get("r"))[0])

        if self.strict or not data or not data[0][1]:
            return False
        label = data[0][1]
        if ff.norm(label) in {"показатель", "наименование показателя", "статья"}:
            columns.clear()
            for cell, text in data[1:]:
                period = form_excel.period(text or "")
                if period and period[0] and period[1]:
                    columns[number(cell)] = period
            if columns:
                for _, text in data:
                    if text:
                        self.constant(text)
                return True
            return False
        if not columns:
            return False
        units = next((v for c, v in data[1:] if v and number(c) < min(columns)), "")
        k, unit = form_excel.metric(label, units)
        match = re.fullmatch(quarter.UNIT + r"\.?", unit, re.I)
        if not match or k not in {
            "actual",
            "plan",
            "revenue_unspecified",
            "gross_profit",
            "net_profit",
            "ebitda",
        }:
            if len(data) == 1:
                columns.clear()
            return False
        scale = quarter.SCALE[(match[1] or "").lower().rstrip(".")]
        for cell, txt in data:
            if number(cell) in columns and txt:
                raise ValueError(
                    f"{title}!{cell.get('r')}. В годовой таблице нужно очистить исходные числа."
                )
            if txt:
                self.constant(txt)
        for col, (year, role) in columns.items():
            name = form_excel.revenue(k, role)
            if not name:
                continue
            pos = get_column_letter(col) + row.get("r")
            target = row.find(f"{X}c[@r='{pos}']")
            if target is not None and target.find(X + "f") is not None:
                continue
            if target is None:
                target = xml.Element(X + "c", r=pos)
                after = next((c for c in row.iter(X + "c") if number(c) > col), None)
                if after is None:
                    row.append(target)
                else:
                    after.addprevious(target)
            caption = f"{label}, {year} {role} ({unit})"
            token = self.slot(caption, title + "!" + pos)
            self.fields[ff.key(caption)].update(
                key=name,
                kind="rub",
                year=year,
                scenario=form_excel.scenario(role),
                scale=scale,
                label=caption[:175],
            )
            put_excel(target, token)
        return True

    def sheet(self, root, title, shared):
        if self.strict:
            self.constant(title)
        if root.xpath('//*[@hidden="1" or @hidden="true"]'):
            self.warnings.append(f"{title}. Есть скрытые строки или столбцы. Проверьте константы.")
        for setup in root.iter(X + "pageSetup"):
            setup.attrib.pop(R + "id", None)
        for link in root.iter(X + "hyperlink"):
            if self.strict:
                raise ValueError(UNSAFE)
        for elem in root.iter():
            if isinstance(elem.tag, str) and xml.QName(elem).localname in (
                "oddHeader",
                "oddFooter",
                "evenHeader",
                "evenFooter",
                "firstHeader",
                "firstFooter",
            ):
                if elem.text:
                    self.constant(elem.text)
        columns = {}
        for row in root.iter(X + "row"):
            data = []
            for c in row.iter(X + "c"):
                f = c.find(X + "f")
                v = c.find(X + "v")
                if f is not None:
                    self.formulas += 1
                    if self.strict and re.search(r'"[^"]+"', f.text or ""):
                        raise ValueError(UNSAFE)
                    if v is not None:
                        c.remove(v)
                    data.append((c, None))
                    continue
                if c.get("t") == "s":
                    value = shared[int(v.text)]
                elif c.get("t") == "inlineStr":
                    value = phrase(c, X)
                else:
                    value = v.text if v is not None else ""
                if value:
                    if "__MMA_FIELD_" in value:
                        raise ValueError(UNSAFE)
                    data.append((c, value.strip()))
            if not data:
                columns.clear()
                continue
            if row.get("hidden") not in {"1", "true"} and self.matrix_row(
                row, data, title, columns
            ):
                continue

            def mark(cell, label):
                put_excel(cell, self.slot(label, title + "!" + cell.get("r")))

            if (
                len(data) == 2
                and data[0][1]
                and data[1][1] is not None
                and (ff.key(data[0][1]) in ff.LABELS or self.strict or fieldname(data[1][1]))
                and (
                    ff.key(data[0][1]) == "tax"
                    and re.fullmatch(r"[0-9.,]+", data[1][1])
                    or column_index_from_string(re.match("[A-Z]+", data[0][0].get("r"))[0]) == 1
                )
                and ff.norm(data[0][1]) not in ("показатель", "параметр", "поле")
            ):
                self.constant(data[0][1])
                mark(data[1][0], data[0][1])
                continue
            if (
                len(data) == 3
                and data[0][1]
                and ff.key(data[0][1]) == "tax"
                and data[1][1] == "%"
                and data[2][1] is not None
            ):
                self.constant(data[0][1])
                mark(data[2][0], data[0][1])
                continue
            for cell, txt in data:
                if not txt:
                    continue
                label = fieldname(txt)
                if label:
                    mark(cell, label)
                elif len(data) == 1 and ff.key(txt) in ff.LABELS:
                    # For a label/value row, fill the adjacent cell. A standalone
                    # project heading spanning a merged region is itself the slot.
                    ref = cell.get("r")
                    col = column_index_from_string(re.match("[A-Z]+", ref)[0])
                    merged = any(
                        m.get("ref", "").startswith(ref + ":") for m in root.iter(X + "mergeCell")
                    )
                    if (merged or col > 1) and ff.key(txt) in ("project", "goal", "updated"):
                        mark(cell, txt)
                    elif col == 1 and not merged:
                        pos = get_column_letter(col + 1) + row.get("r")
                        target = row.find(f"{X}c[@r='{pos}']")
                        if target is None:
                            target = xml.Element(X + "c", r=pos)
                            cell.addnext(target)
                        self.constant(txt)
                        mark(target, txt)
                    else:
                        self.constant(txt)
                else:
                    self.constant(txt)


def compile_form(data, fmt, mode="blank"):
    layout = Layout(mode)
    parts = package(data, fmt)
    scrub(parts, fmt, layout.strict, layout.warnings)
    if fmt == "docx":
        for name in sorted(parts):
            if DOC.fullmatch(name):
                root = parse(parts[name])
                layout.word(root, name)
                parts[name] = serialize(root)
    else:
        shared = []
        path = "xl/sharedStrings.xml"
        if path in parts:
            strings = parse(parts[path])
            shared = [phrase(item, X) for item in strings]
        used = set()
        titles = sheets(parts)
        for name, title in titles.items():
            root = parse(parts[name])
            layout.sheet(root, title, shared)
            used.update(int(c.findtext(X + "v")) for c in root.iter(X + "c") if c.get("t") == "s")
            parts[name] = serialize(root)
        if shared:
            for i, item in enumerate(strings):
                if i not in used:
                    item.clear()
            parts[path] = serialize(strings)
    if not layout.fields:
        raise ValueError("Поля не найдены. Проверьте подписи и пустые ячейки.")
    if len(layout.constants) > 2500:
        raise ValueError("Слишком много постоянных данных. Проверьте бланк.")
    return archive(parts), dict(
        fields=list(layout.fields.values()),
        constants=layout.constants,
        warnings=layout.warnings,
        count=layout.count,
        formulas=layout.formulas,
        sheets=list(titles.values()) if fmt == "xlsx" else [],
    )


def render(data, fmt, fields, values):
    by_id = {f["id"]: f for f in fields}

    def show(idx, raw, excel=False):
        kind = by_id[idx]["kind"]
        if not raw:
            return ""
        if kind == "text":
            return raw
        n = Decimal(ff.numeric(raw, kind))
        if excel:
            return str(n / 100 if kind == "percent" else n / by_id[idx].get("scale", 1))
        val = format(n, "f").replace(".", ",")
        return val + {"rub": " руб.", "percent": " %", "number": ""}[kind]

    with ZipFile(BytesIO(data)) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    for name in parts:
        if fmt == "docx" and DOC.fullmatch(name):
            root = parse(parts[name])
            for row in list(root.iter(W + "tr")):
                markers = re.findall(r"__MMA_FIELD_(\d+)__", phrase(row))
                repeats = [i for i in markers if by_id[i].get("action") == "repeat"]
                if not repeats:
                    # Keep a short conclusion and its citation together on the same page.
                    if len(markers) == 1 and len(row.findall(W + "tc")) == 1:
                        idx = markers[0]
                        field = by_id[idx]
                        cited = any(
                            o.get("model") and o["id"] == field.get("choice")
                            for o in field.get("options", [])
                        )
                        if cited and len(values[idx]) <= 700:
                            pr = row.find(W + "trPr")
                            if pr is None:
                                pr = xml.Element(W + "trPr")
                                row.insert(0, pr)
                            if pr.find(W + "cantSplit") is None:
                                height = pr.find(W + "trHeight")
                                pr.insert(
                                    pr.index(height) if height is not None else len(pr),
                                    xml.Element(W + "cantSplit"),
                                )
                    continue
                lines = {idx: values[idx].splitlines() or [""] for idx in repeats}
                if len({len(v) for v in lines.values()}) != 1:
                    raise ValueError("Проверьте длину повторяемых строк.")
                for j in range(len(next(iter(lines.values())))):
                    copy = deepcopy(row)
                    for n in copy.iter(W + "t"):
                        if n.text:
                            for idx in repeats:
                                if n.text == f"__MMA_FIELD_{idx}__":
                                    n.text = show(idx, lines[idx][j])
                    row.addprevious(copy)
                drop(row)
            for n in root.iter(W + "t"):
                if n.text and "__MMA_FIELD_" in n.text:
                    n.text = re.sub(
                        r"__MMA_FIELD_(\d+)__", lambda m: show(m[1], values[m[1]]), n.text
                    )
            parts[name] = serialize(root)
        elif fmt == "xlsx" and SHEET.fullmatch(name):
            root = parse(parts[name])
            for n in root.iter(X + "is"):
                m = TOKEN.fullmatch(phrase(n, X))
                if m:
                    put_excel(
                        n.getparent(), show(m[1], values[m[1]], True), by_id[m[1]]["kind"] != "text"
                    )
            parts[name] = serialize(root)
    return archive(parts)


def compare_example(layout, example, fmt, meta):
    """Use only the clean baseline. Compare addresses without persisting example values."""
    source = package(example, fmt)
    with ZipFile(BytesIO(layout)) as a:
        clean = {k: a.read(k) for k in a.namelist()}
    matched = set()
    if fmt == "xlsx":
        if sheets(clean) != sheets(source):
            raise ValueError("Различаются листы образца и бланка.")

        def shared_texts(parts):
            path = "xl/sharedStrings.xml"
            return [phrase(s, X) for s in parse(parts[path])] if path in parts else []

        def labels(tree, shared):
            result = {}
            for c in tree.iter(X + "c"):
                if c.find(X + "f") is not None:
                    continue
                if c.get("t") == "s":
                    idx = c.findtext(X + "v", "")
                    if not idx.isdecimal() or int(idx) >= len(shared):
                        raise ValueError("Повреждена ссылка на подпись ячейки Excel.")
                    text = shared[int(idx)]
                elif c.get("t") == "inlineStr":
                    text = phrase(c, X)
                elif c.get("t") == "str":
                    text = c.findtext(X + "v", "").strip()
                else:
                    continue
                if text and not TOKEN.fullmatch(text):
                    result[c.get("r")] = text
            return result

        baseline, candidate = shared_texts(clean), shared_texts(source)
        for path in sheets(clean):
            root = parse(clean[path])
            other = parse(source[path])

            def formulas(tree):
                return [
                    (n.getparent().get("r"), n.text, dict(n.attrib)) for n in tree.iter(X + "f")
                ]

            if formulas(root) != formulas(other):
                raise ValueError("Формулы образца отличаются от бланка.")
            expected = labels(root, baseline)
            actual = labels(other, candidate)
            if any(actual.get(ref) != label for ref, label in expected.items()):
                raise ValueError("Различаются подписи ячеек. Проверьте версию формы Excel.")
            used = {c.get("r") for c in other.iter(X + "c") if c.findtext(X + "v") or phrase(c, X)}
            for n in root.iter(X + "is"):
                m = TOKEN.fullmatch(phrase(n, X))
                if m and n.getparent().get("r") in used:
                    matched.add(m[1])
    else:

        def blocks(tree):
            result = []
            for block in tree.find(W + "body"):
                if block.tag == W + "p":
                    result.append(("p", phrase(block)))
                if block.tag == W + "tbl":
                    for row in block.findall(W + "tr"):
                        cells = row.findall(W + "tc")
                        result.append((str(len(cells)), ""))
                        result.extend(("tc", phrase(cell)) for cell in cells)
            return result

        left = blocks(parse(clean["word/document.xml"]))
        right = blocks(parse(source["word/document.xml"]))
        if [a for a, _ in left] != [a for a, _ in right]:
            raise ValueError("Структура Word отличается от бланка.")
        for (_, a), (_, b) in zip(left, right, strict=True):
            if a != b and b:
                tokens = re.findall(r"__MMA_FIELD_(\d+)__", a)
                fixed = re.sub(r"__MMA_FIELD_\d+__", "", a).strip()
                if b != fixed:
                    matched.update(tokens)
            if a != b and "__MMA_FIELD_" not in a:
                raise ValueError("Различается постоянный текст. Проверьте версию формы.")
    if not matched:
        raise ValueError("Не удалось сопоставить образец с полями бланка.")
    meta["warnings"].append(
        f"В примере найдены данные для {len(matched)} полей. Значения из него не используются."
    )
    for field in meta["fields"]:
        field["example"] = field["id"] in matched
