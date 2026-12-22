"""Read labelled PDF bars and embedded tables. Never estimate values from pixel height."""

import re
from collections import Counter
from statistics import median

from .finance_tables import _center
from .layout import _lines

YEAR = re.compile(r"20\d{2}")
NUM = re.compile(r"\d+(?:[.,]\d+)?")
DATE = re.compile(r"\b(?:0?[1-9]|[12]\d|3[01])[./](?:0?[1-9]|1[012])[./](20\d{2})\b")


def document_year(pages):
    years = Counter()
    for page in pages:
        dates = set(DATE.findall(page["text"]))
        if len(dates) == 1:
            years.update(dates)
    ranked = years.most_common()
    if (
        ranked
        and ranked[0][1] >= max(2, len(pages) * 0.5)
        and (len(ranked) == 1 or ranked[0][1] > ranked[1][1])
    ):
        return int(ranked[0][0])


def legend(mark, marks, words):
    x = mark["x1"]
    y = (mark["top"] + mark["bottom"]) / 2
    end = min(
        (r["x0"] for r in marks if r["x0"] > x and abs(r["top"] - mark["top"]) < 3), default=x + 235
    )
    line = sorted(
        [w for w in words if x - 1 <= w["x0"] < end and abs((w["top"] + w["bottom"]) / 2 - y) < 5],
        key=_center,
    )
    terms = []
    for w in line:
        if w["x0"] - x > 14:
            break
        terms.append(w["text"])
        x = w["x1"]
    return " ".join(terms).strip()


def series(page):
    """Match printed labels, year centres, legend swatches and bar geometry in each plot."""
    words = page.extract_words()
    if len(words) > 2800 or len(page.rects) > 1700:
        return []
    rects = [r for r in page.rects if r.get("fill") and r["width"] >= 3 and r["height"] > 0]

    def color(r):
        return str(r.get("non_stroking_color"))

    marks = [r for r in rects if 3 <= r["height"] <= 9 and r["width"] <= 37]
    numbers = [w for w in words if NUM.fullmatch(w["text"])]
    output = []
    for line in _lines([w for w in words if YEAR.fullmatch(w["text"])]):
        if not 3 <= len(line) <= 20:
            continue
        years = [int(w["text"]) for w in line]
        if any(b != a + 1 for a, b in zip(years, years[1:])):
            continue
        gap = median([_center(b) - _center(a) for a, b in zip(line, line[1:])])
        if gap < 12 or any(
            abs(_center(b) - _center(a) - gap) > gap * 0.12 for a, b in zip(line, line[1:])
        ):
            continue
        y = line[0]["top"]
        lo, hi = _center(line[0]) - gap * 0.5, _center(line[-1]) + gap * 0.5
        keys = {}
        for mark in marks:
            if lo <= mark["x0"] <= hi and 5 < mark["top"] - y < 63:
                label = legend(mark, marks, words)
                if label and not NUM.fullmatch(label):
                    keys.setdefault(color(mark), set()).add(label)
        for shade, labels in keys.items():
            if len(labels) != 1:
                continue
            label = next(iter(labels))
            points = {}
            ratios = []
            for yr, word in zip(years, line):
                bars = [
                    r
                    for r in rects
                    if color(r) == shade
                    and r["width"] < gap * 0.96
                    and abs(_center(r) - _center(word)) < gap * 0.45
                    and 1 < y - r["bottom"] < 18
                ]
                if len(bars) != 1:
                    continue
                bar = bars[0]
                candidates = [
                    w
                    for w in numbers
                    if abs(_center(w) - _center(bar)) < max(2.4, min(8.5, bar["width"] * 0.68))
                    and (
                        -7 <= bar["top"] - w["bottom"] <= 13
                        or bar["top"] <= w["top"] < bar["bottom"]
                        and w["bottom"] <= bar["bottom"] + 2
                    )
                ]
                if len(candidates) != 1:
                    continue
                val = candidates[0]["text"].replace(",", ".")
                if float(val) <= 0:
                    continue
                points[str(yr)] = val
                ratios.append((bar["height"], float(val)))
            if len(points) < 3:
                continue
            scale = median(h / v for h, v in ratios)
            if any(abs(h - scale * v) > max(0.9, h * 0.045) for h, v in ratios):
                continue
            output.append(dict(label=label, values=points))
    return output


def rows_for_table(page):
    if len(page.edges) > 900 or len(page.chars) > 12000:
        return []
    out = []
    for table in page.find_tables()[:4]:
        rows = table.extract()
        if len(rows) < 2 or len(rows[0]) < 2 or len(rows) > 70:
            continue
        clean = [" | ".join(" ".join((cell or "").split()) for cell in row) for row in rows]
        if re.search(r"\d", " ".join(clean)) and any(re.search("[а-яa-z]", s, re.I) for s in clean):
            out.append("\n".join(clean)[:1800])
    return out


def chart_data(path, doc, images):
    import pdfplumber

    out = dict(year=document_year(doc["pages"]), charts=[], protocols=[], tables=[], schedule=[])
    if not path or not path.is_file() or path.suffix.lower() != ".pdf":
        return out
    with pdfplumber.open(str(path)) as pdf:
        for i, page in enumerate(pdf.pages[: min(100, len(doc["pages"]))]):
            p = doc["pages"][i]
            ref = dict(file=doc["name"], part=p["number"], place=f"Слайд {p['number']}")
            text = p["text"]
            if len(text) < 18000 and len(YEAR.findall(text)) >= 3:
                try:
                    for item in series(page):
                        units = {
                            s.lower().replace(" ", "")
                            for s in re.findall(
                                r"\b(?:тыс\.?|млн|млрд)\s*(?:тн|тонн|т|руб|долл|шт)\b", text, re.I
                            )
                        }
                        unit = next(iter(units)) if len(units) == 1 else ""
                        out["charts"].append(
                            dict(
                                **item, source=ref, unit=unit, heading=" ".join(text.split())[:180]
                            )
                        )
                except (ValueError, TypeError, ArithmeticError):
                    pass
            if re.search(
                "таблиц|финанс|затраты|расходы|отчет|отчёт|прогноз|план|показател|испытан",
                text,
                re.I,
            ):
                try:
                    for raw in rows_for_table(page):
                        out["tables"].append(dict(source=ref, text=raw))
                except (ValueError, TypeError, ArithmeticError):
                    pass
            for raw in images.get(str(p["number"]), {}).get("text", []):
                info = scan_table(raw, ref)
                if info:
                    out["protocols"].append(info)
                elif len(set(YEAR.findall(raw))) >= 3 and re.search(
                    r"продаж|объем|объём|результат|прогноз|выручк", raw, re.I
                ):
                    out["schedule"].append(dict(source=dict(ref, ocr=True), text=raw[:1300]))
            page.close()
    return out


def scan_table(text, ref):
    match = re.search(
        r"протокол\s+испытаний\s*№\s*([\d/-]{3,30})\s+от\s+(\d{1,2}\s+[а-я]+\s+20\d\d)", text, re.I
    )
    if not match:
        return
    settings = set(re.findall(r"(\d{1,3})\s*час\w*\s+при\s+(\d{1,3})\s*°[CС]", text, re.I))
    return dict(
        number=match[1],
        date=match[2],
        settings=list(next(iter(settings))) if len(settings) == 1 else [],
        source=dict(ref, ocr=True, quote=match[0]),
        text=text[:1800],
    )
