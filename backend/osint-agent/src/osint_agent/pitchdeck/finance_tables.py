"""Conservative annual series in PDF grids and directly labelled single-series charts.

No OCR, inference from bar heights or assignment of status by calendar year.
Each coordinate grid has its own scope, including the source file and page.
"""

import logging
import re
from decimal import Decimal
from pathlib import Path

import pdfplumber

from .layout import _lines

log = logging.getLogger(__name__)
_YEAR = re.compile(
    r"((?:19|20)\d{2})(?:\s*г\.?)?\s*(?:\(?((?:факт|план|прогноз|п|ф)|с\s*\d\d?\.\d\d)\)?)?",
    re.I,
)
_NUMBER = r"[-−+]?(?:\d{1,15}|\d{1,3}(?: \d{3}){1,4})(?:[,.]\d{1,3})?"
_MONEY = r"(?:(?:млн|млрд|тыс)\.?\s*)?(?:руб\.?|₽|RUB)"
_AMOUNT = re.compile(rf"({_NUMBER})\s*({_MONEY})", re.I)
_TAG = re.compile(r"(факт|план|прогноз)(?:\s*[:–—]\s*|\s+)(.+)", re.I)
_METRIC = {
    "выручка": "revenue",
    "выручка итого": "revenue",
    "итого выручка": "revenue",
    "расходы": "expenses",
    "расходы итого": "expenses",
    "итого расходы": "expenses",
    "ebitda": "ebitda",
    "чистая прибыль": "profit",
}
_SCALES = {"млрд": 10**9, "млн": 10**6, "тыс": 1000}
_UNITS = {1: "₽", 1000: "тыс. ₽", 10**6: "млн ₽", 10**9: "млрд ₽"}


def _flat(value):
    return " ".join((value or "").split())


def _scale(unit):
    if not re.fullmatch(_MONEY, unit, re.I):
        return None
    return next((scale for name, scale in _SCALES.items() if unit.lower().startswith(name)), 1)


def _decimal(value):
    if not re.fullmatch(_NUMBER, value):
        return None
    return Decimal(value.replace(" ", "").replace(",", ".").replace("−", "-"))


def _status(text):
    if re.search(r"\b(?:план\w*|прогноз\w*|сценари\w*|п)\b", text, re.I) and not re.search(
        r"\bфакт\w*\b", text, re.I
    ):
        return "forecast"
    if re.fullmatch(r"ф|факт|фактическ(?:ая|ие) (?:данные|выручка|показатели)", text, re.I):
        return "reported"
    return "assumption"


def _periods(row):
    """Require one contiguous annual header. Never treat a date range as a year."""
    cells = [_YEAR.fullmatch(_flat(v)) for v in row]
    start = next((i for i, m in enumerate(cells) if m), None)
    if not start or len(cells) - start < 2 or not all(cells[start:]):
        return None
    years = [m[1] for m in cells[start:]]
    if any(int(b) <= int(a) for a, b in zip(years, years[1:])):
        return None
    return start, cells[start:]


def _values(cell, default):
    """Two lines in a single cell may give both the plan and an explicit actual."""
    values = {}
    lines = (cell or "").strip().splitlines()
    for line in lines:
        raw = _flat(line)
        tag = _TAG.fullmatch(raw)
        status = _status(tag[1]) if tag else default
        raw = tag[2] if tag else raw
        amount = _decimal(raw)
        if amount is None or status in values:
            return {}
        values[status] = (amount, raw)
    return values


def _verified_total(rows, start):
    """Infer a missing scale only for a total matching every column of the same grid."""
    if len(rows) < 3 or start < 2:
        return None
    units = {_scale(_flat(row[start - 1])) for row in rows[1:-1]}
    if len(units) != 1 or None in units:
        return None
    for col in range(start, len(rows[0])):
        raw = [_flat(r[col]) for r in rows[1:-1]]
        values = [_decimal(t) for t in raw if t not in {"-", "–", "—"}]
        if not values or None in values or sum(values) != _decimal(_flat(rows[-1][col])):
            return None
    return units.pop()


def _label(rows, row, start):
    label = _flat(" ".join(v or "" for v in row[:start]))
    name = label.lower().strip(" ,.")
    if re.fullmatch(r"(?:кол-во|количество|объ[её]м продаж)\b[^\d%]{0,70}[, ]+(?:шт|ед)", name):
        return "units", 1, label
    marker = re.search(rf"(?:,|\s)\s*({_MONEY})$", name, re.I)
    metric = _METRIC.get(name[: marker.start()].rstrip(" ,") if marker else name)
    if metric and marker:
        return metric, _scale(marker[1]), label
    heading = _flat(" ".join(v or "" for v in rows[0][:start])).lower()
    if metric and "итого" in name and row is rows[-1] and _METRIC.get(heading) == metric:
        scale = _verified_total(rows, start)
        if scale:
            return metric, scale, label + " · " + _flat(rows[1][start - 1])
    return None


def _fact(file, page, metric, scale, status, scope, period, amount, raw, quote):
    unit = "шт." if metric == "units" else _UNITS[scale]
    return dict(
        metric=metric,
        currency="count" if metric == "units" else "RUB",
        amount=amount * scale,
        value=raw + " " + unit,
        scope=scope,
        status=status,
        period=period,
        sources=[dict(file=file, part=page, place=f"Стр. {page}", quote=quote)],
    )


def _grid(rows, title, source, file, page):
    parsed = _periods(rows[0])
    if not parsed:
        return
    start, headers = parsed
    default = _status(title)
    series = []
    for row in rows[1:]:
        # Refuse stacked subsections, which may have their own date axis or scenario.
        if _periods(row) or (not any(row[start:]) and any(row[:start])):
            return
        desc = _label(rows, row, start)
        if desc:
            series.append((row, desc))
    money_scales = {s for _, (m, s, _) in series if m != "units"}
    for row, desc in series:
        metric, scale, label = desc
        for offset, header in enumerate(headers):
            cell = row[start + offset]
            tag = header[2] or ""
            partial = tag.lower().startswith("с")
            base = _status(tag) if tag and not partial else default
            for status, (amount, raw) in _values(cell, base).items():
                if metric == "units" and (amount < 0 or amount != amount.to_integral_value()):
                    continue
                scope = title
                if metric == "units":
                    scope += " · " + label
                elif len(money_scales) == 1:
                    scope += " · " + _UNITS[scale]
                if partial:
                    # Do not compare a partial first year with later complete years.
                    scope += " · с " + tag[1:].strip()
                if status == "assumption":
                    scope += " · статус не указан"
                quote = f"{title} · {label} · {header[0]} · {_flat(cell)}"
                yield _fact(
                    file, page, metric, scale, status, scope + source, header[1], amount, raw, quote
                )


def _center(word):
    return (word["x0"] + word["x1"]) / 2


def _title(words, box, floor):
    # The last two heading lines above this grid, never cells from a preceding table.
    left, top, right, _ = box
    before = [
        w
        for w in words
        if floor <= w["top"] and w["bottom"] <= top + 1 and left - 12 <= _center(w) <= right + 12
    ]
    lines = []
    for row in reversed(_lines(before)[-2:]):
        text = _flat(" ".join(w["text"] for w in row)).rstrip(":")
        if not text or len(text) > 90 or re.search(r"\d\s+\d", text):
            break
        lines.append(text)
    return " · ".join(reversed(lines)) or "Таблица"


def _chart(words, file, page):
    """Only printed RUB amounts centred on distinct year labels; reject extra series."""
    labels = [w for w in words if w["text"].lower() == "выручка"]
    if len(labels) != 1:
        return []
    label = labels[0]
    axes = [
        row
        for row in _lines(words)
        if len(row) >= 3 and all(re.fullmatch(r"20\d\d", w["text"]) for w in row)
    ]
    if len(axes) != 1:
        return []
    axis = axes[0]
    if any(int(b["text"]) <= int(a["text"]) for a, b in zip(axis, axis[1:])):
        return []
    gap = min(_center(b) - _center(a) for a, b in zip(axis, axis[1:]))
    if label["x1"] >= _center(axis[0]) or label["top"] >= axis[0]["top"]:
        return []
    # Spare labels, percentages, prices without units or uncertain alignment veto the chart.
    grouped = [[] for _ in axis]
    for w in words:
        if w is label or not label["top"] - 3.5 <= w["top"] < axis[0]["top"] - 3.5:
            continue
        i = min(range(len(axis)), key=lambda i: abs(_center(axis[i]) - _center(w)))
        grouped[i].append(w)
    result = []
    units = set()
    for year, group in zip(axis, grouped):
        lines = _lines(group)
        if len(lines) != 1:
            return []
        line = lines[0]
        if abs((line[0]["x0"] + line[-1]["x1"]) / 2 - _center(year)) > gap * 0.08:
            return []
        text = _flat(" ".join(w["text"] for w in line))
        match = _AMOUNT.fullmatch(text)
        if not match:
            return []
        scale = _scale(match[2])
        units.add(scale)
        scope = f"Выручка · {_UNITS[scale]} · статус не указан · {file}, стр. {page}"
        result.append(
            _fact(
                file,
                page,
                "revenue",
                scale,
                "assumption",
                scope,
                year["text"],
                _decimal(match[1]),
                match[1],
                f"Выручка · {year['text']} · {text}",
            )
        )
    return result if len(units) == 1 else []


def _page(p, file, n):
    # Avoid an unbounded line-intersection search on detailed vector drawings.
    if len(p.edges) > 2000 or len(p.chars) > 30000:
        return []
    words = p.extract_words()
    tables = sorted(p.find_tables(), key=lambda t: (t.bbox[1], t.bbox[0]))
    if not tables:
        return _chart(words, file, n)
    out = []
    for i, table in enumerate(tables, 1):
        if len(table.rows) < 2:
            continue
        left, top, right, _ = table.bbox
        floor = 0
        for earlier in tables[: i - 1]:
            x0, _, x1, bottom = earlier.bbox
            if bottom <= top and x0 < right and left < x1:
                floor = max(floor, bottom)
        title = _title(words, table.bbox, floor)
        source = f" · {file}, стр. {n}" + (f", табл. {i}" if len(tables) > 1 else "")
        out.extend(_grid(table.extract(), title, source, file, n))
    return out


def extract_tables(path: Path, doc: dict) -> list[dict]:
    """The caller binds path to the project's original file before parsing."""
    if path.suffix.lower() != ".pdf":
        return []
    targets = {
        p["number"]
        for p in doc["pages"]
        if not p.get("ocr")
        and len(set(re.findall(r"(?:19|20)\d{2}", p["text"]))) >= 2
        and re.search(
            r"выручка|расходы|прибыль|ebitda|кол-во|количество|объ[её]м продаж", p["text"], re.I
        )
    }
    if not targets:
        return []
    result = []
    try:
        with pdfplumber.open(path) as pdf:
            for n in sorted(targets):
                if not 1 <= n <= len(pdf.pages):
                    continue
                p = pdf.pages[n - 1]
                try:
                    result.extend(_page(p, doc["name"], n))
                except Exception as exc:
                    log.warning("finance_grid_page_failed %s", type(exc).__name__)
                finally:
                    p.close()
    except Exception as exc:
        log.warning("finance_pdf_failed %s", type(exc).__name__)
    return result
