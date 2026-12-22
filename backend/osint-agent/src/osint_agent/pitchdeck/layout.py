"""Reconcile sales columns using the original PDF coordinates, without guessing OCR values."""

from __future__ import annotations

import re
from decimal import Decimal
from statistics import median

import pdfplumber

from .models import FlagKind, RedFlag, Severity

_HEADING = re.compile(
    r"подписан\w* (?:контракт|договор)\w*|заключ[её]н\w* (?:договор|контракт)\w*|"
    r"согласование (?:решени|договор|контракт)\w*|на согласовании|переговоры",
    re.I,
)
_MONEY = re.compile(
    r"(?<![\d.,-])(~|≈)?\s*(\d+(?:[,.]\d+)?)\s*(млн|млрд|тыс)\.?\s*(?:руб\w*|р|₽)\.?(?!\w)", re.I
)


def _lines(words):
    rows = []
    for w in sorted(words, key=lambda x: x["top"]):
        if not rows or w["top"] - rows[-1][0]["top"] > 3.5:
            rows.append([])
        rows[-1].append(w)
    return [sorted(row, key=lambda w: w["x0"]) for row in rows]


def _header(row):
    text = " ".join(w["text"] for w in row)
    cols = []
    for m in _HEADING.finditer(text):
        start = text[: m.start()].count(" ")
        end = start + m[0].count(" ")
        if end < len(row):
            cols.append(((row[start]["x0"] + row[end]["x1"]) / 2, m[0]))
    return cols


def _amount(raw):
    return Decimal(raw.replace(",", "."))


def _fmt(raw):
    return format(raw.normalize(), "f").replace(".", ",")


def sales_columns(words, number):
    lines = _lines(words)
    for index, row in enumerate(lines):
        cols = _header(row)
        if len(cols) < 2:
            continue
        checks = []
        for j, (center, title) in enumerate(cols):
            left = (cols[j - 1][0] + center) / 2 if j else 0
            right = (cols[j + 1][0] + center) / 2 if j + 1 < len(cols) else float("inf")
            entries = []
            pending = []
            for line in lines[index + 1 :]:
                cells = [w for w in line if left <= (w["x0"] + w["x1"]) / 2 < right]
                text = " ".join(w["text"] for w in cells)
                m = _MONEY.search(text)
                if not cells:
                    continue
                if (
                    not m
                    and re.search(r"[а-яa-z]", text, re.I)
                    and not re.search(r"млн|тыс|млрд", text, re.I)
                ):
                    if (
                        entries
                        and 0 < cells[0]["top"] - entries[-1]["y"] < 10
                        and text[0].islower()
                    ):
                        entries[-1]["name"] += " " + text
                    else:
                        pending.append((cells[0]["top"], text))
                    continue
                if not m or text[m.end() :].strip() or len(_MONEY.findall(text)) > 1:
                    continue
                name = text[: m.start()].strip()
                close = [part for y, part in pending if abs(cells[0]["top"] - y) <= 12]
                pending = []
                if close:
                    name = " ".join([*close, name]).strip()
                if not name or name.lower() in {"итого", "итого:", "всего", "всего:"}:
                    if len(entries) < 3 or len({e["scale"] for e in entries} | {m[3].lower()}) != 1:
                        break
                    if any(e["approx"] for e in entries):
                        break
                    # A separate total must come beneath aligned numeric rows.
                    ends = [e["end"] for e in entries]
                    if any(abs(x - median(ends)) > 12 for x in ends):
                        break
                    if not name and cells[-1]["x1"] >= median(ends) - 8:
                        continue
                    total = sum(_amount(e["value"]) for e in entries)
                    stated = _amount(m[2])
                    checks.append(
                        dict(
                            slide=number,
                            title=title,
                            unit=m[3].lower() + " ₽",
                            stated=m[2],
                            approx=bool(m[1]),
                            calculated=_fmt(total),
                            difference=_fmt(abs(total - stated)),
                            rows=[dict(name=e["name"], value=e["value"]) for e in entries],
                        )
                    )
                    break
                if not re.search(r"[а-яa-z]", name, re.I) or len(name) > 85:
                    continue
                entries.append(
                    dict(
                        name=name,
                        value=m[2],
                        scale=m[3].lower(),
                        approx=bool(m[1]),
                        y=cells[0]["top"],
                        end=cells[-1]["x1"],
                    )
                )
        return checks
    return []


def read_columns(path, slides):
    targets = [s for s in slides if not s.ocr_used and len(_HEADING.findall(s.text)) >= 2]
    if path.suffix.lower() != ".pdf" or not targets:
        return [], []
    results, notes = [], []
    try:
        with pdfplumber.open(path) as pdf:
            for slide in targets:
                page = pdf.pages[slide.number - 1]
                results.extend(sales_columns(page.extract_words(), slide.number))
                page.close()
    except Exception:
        notes.append("Не удалось восстановить колонки PDF. Сверьте таблицы вручную.")
    return results, notes


def column_flags(checks):
    return [
        RedFlag(
            rule="column_total",
            kind=FlagKind.numeric,
            severity=Severity.medium,
            title="Сумма строк расходится с итогом",
            detail=(
                f"«{c['title']}». Сумма {len(c['rows'])} строк — {c['calculated']} {c['unit']}. "
                f"В презентации указано {c['stated']} {c['unit']}. Разница — {c['difference']} {c['unit']}. "
                "Уточните состав сделок и сверьте строки с оригиналом."
            ),
            slides=[c["slide"]],
        )
        for c in checks
        if not c["approx"] and _amount(c["difference"]) > 0
    ]
