"""One quarterly revenue metric. Extract explicitly labelled amounts only."""

import re
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from ..pitchdeck import documents
from .mfti_report import deviation

AMOUNT = r"[+-]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[,.]\d+)?"
UNIT = r"(тыс\.?|млн\.?|млрд\.?)?\s*(?:руб(?:\.|лей|ля|ль)?|₽|RUB)"
SCALE = {"": 1, "тыс": 1000, "млн": 10**6, "млрд": 10**9}
LINE = re.compile(
    rf"^(?:(план|факт)\s+)?выручк[аи](?: за квартал)?"
    rf"(?:\s+(план|факт|составила))?\s*[:=—-]?\s*({AMOUNT})\s*{UNIT}[.]?$",
    re.I,
)
FIELDS = ("plan", "actual")


def text(value):
    return "" if value is None else str(value).strip()


def amount(raw, unit):
    if not re.fullmatch(AMOUNT, raw) or len(raw) > 30:
        raise ValueError("Проверьте числовое значение в рублях.")
    number = (
        Decimal("".join(raw.split()).replace(",", ".")) * SCALE[(unit or "").lower().rstrip(".")]
    )
    if abs(number) >= 10**13 or number != number.quantize(Decimal("0.01")):
        raise ValueError("Укажите сумму до 13 целых знаков с точностью до копейки.")
    return format(number.quantize(Decimal("0.01")), "f")


def excel(data, warnings):
    args = dict(read_only=True, keep_links=False)
    results = load_workbook(BytesIO(data), data_only=True, **args)
    formulas = load_workbook(BytesIO(data), data_only=False, **args)
    try:
        for ws, expr in zip(results, formulas, strict=True):
            ws.reset_dimensions()
            expr.reset_dimensions()
            for n, (row, original) in enumerate(zip(ws.rows, expr.rows, strict=True), 1):
                for i, c in enumerate(original):
                    if c.data_type == "f" and row[i].value is None and len(warnings) < 16:
                        warnings.append(
                            f"{ws.title} · {c.coordinate}. Нет итога. Пересчитайте и сохраните."
                        )
                yield (
                    ws.title,
                    n,
                    [
                        f"{Decimal(str(c.value)) * 100:f} %"
                        if isinstance(c.value, (float, int))
                        and not isinstance(c.value, bool)
                        and "%" in (c.number_format or "")
                        else text(c.value)
                        if c.data_type != "e"
                        else ""
                        for c in row
                    ],
                )
    finally:
        results.close()
        formulas.close()


def rows(file, doc, warnings):
    ext = Path(file["name"]).suffix.lower()
    if ext == ".xlsx":
        yield from excel(file["data"], warnings)
    elif ext == ".docx":
        word = Document(BytesIO(file["data"]))
        for n, p in enumerate(word.paragraphs, 1):
            yield "Абзац", n, [p.text.strip()]
        for t, table in enumerate(word.tables, 1):
            for n, row in enumerate(table.rows, 1):
                yield f"Таблица {t}, строка", n, [c.text.strip() for c in row.cells]
    else:
        for page in doc["pages"]:
            for line in page["text"].splitlines():
                yield "Страница" if ext == ".pdf" else "Слайд", page["number"], [line.strip()]


def extract(file, project, period):
    docs, _ = documents.prepare([], [(file["name"], file["data"])])
    doc = docs[0]
    warnings = []
    data = list(rows(file, doc, warnings))
    entries = []
    owners = set()
    periods = set()
    headers = {}
    for section, n, cells in data:
        if not any(cells):
            continue
        label = " ".join(c for c in cells if c)
        named = re.fullmatch(r"(?:проект|компания|организация)\s*[:—-]?\s+(.+)", label, re.I)
        if named:
            owners.add(named[1].casefold())
        periods.update(re.findall(r"(?<!\d)20\d\d-Q[1-4]\b", label.upper()))
        if re.match(r"^период\b", label, re.I) and not re.fullmatch(
            r"период\s*[:—-]?\s+20\d\d-Q[1-4]", label, re.I
        ):
            periods.add("?")

        def add(key, raw, unit, index=None):
            place = f"{section} {n}"
            if index is not None and file["name"].lower().endswith(".xlsx"):
                place = f"{section} · {get_column_letter(index + 1)}{n}"
            try:
                value = amount(raw, unit)
            except ValueError:
                warnings.append(f"{place} — проверьте сумму и единицу измерения.")
                return
            uid = sha256(f"{file['id']}:{place}:{key}:{value}:{label}".encode()).hexdigest()[:24]
            entries.append(
                dict(
                    id=uid,
                    field=key,
                    file_id=file["id"],
                    place=place,
                    quote=label[:500],
                    raw=raw,
                    value=value,
                    currency="RUB",
                    scale=SCALE[(unit or "").lower().rstrip(".")],
                    period=period,
                )
            )

        cols = [c.casefold().rstrip(".") for c in cells]
        if "показатель" in cols:
            headers[section] = {
                key: cols.index(key)
                for key in ("показатель", "единица", "ед", "ед. изм", "план", "факт")
                if cols.count(key) == 1
            }
            continue
        header = headers.get(section, {})
        if (
            "показатель" in header
            and max(header.values()) < len(cells)
            and cols[header["показатель"]] in ("выручка", "выручка за квартал")
        ):
            units = next(
                (cells[header[k]] for k in ("единица", "ед", "ед. изм") if k in header), ""
            )
            match = re.fullmatch(UNIT, units, re.I)
            if not match:
                warnings.append(f"{section} {n} — укажите единицу в рублях.")
                continue
            for key, field in [("план", "plan"), ("факт", "actual")]:
                if key in header and cells[header[key]]:
                    add(field, cells[header[key]], match[1], header[key])
        elif len(cells) == 1 and (m := LINE.fullmatch(label)):
            add("plan" if "план" in (m[1] or m[2] or "").lower() else "actual", m[3], m[4])
    if (owners and owners != {project.casefold()}) or (periods and periods != {period}):
        raise ValueError(
            "Компания или квартал в документе отличаются от выбранных. Проверьте проект и период."
        )
    if not owners or not periods:
        warnings.append("Проект или квартал не указан явно. Сверьте источник перед выбором суммы.")
        for item in entries:
            item["check"] = True
    if len(entries) > 200:
        raise ValueError("Больше 200 сумм выручки. Выберите один квартал и один проект.")
    if not entries:
        warnings.append("Нет однозначной строки квартальной выручки в рублях.")
    return dict(
        entries=entries,
        warnings=warnings[:20],
        parts=len(doc["pages"]),
        chars=sum(len(p["text"]) for p in doc["pages"]),
    )


def evaluate(state):
    values = {key: state[key] for key in ("project", "title", "period", "note")}
    issues = []
    for field in FIELDS:
        options = {e["id"]: e for e in state["entries"] if e["field"] == field}
        choice = state["selection"].get(field, "")
        conflict = len({e["value"] for e in options.values()}) > 1
        name = "Факт" if field == "actual" else "План"
        value = None
        if choice == "manual":
            if state["manual"].get(field):
                value = amount(state["manual"][field], "")
            else:
                issues.append(name + " — укажите сумму.")
        elif choice:
            if choice not in options:
                raise ValueError("Выбранное значение не относится к этой версии документа.")
            value = options[choice]["value"]
        elif options or field == "actual":
            issues.append(name + " — выберите источник или введите сумму.")
        if (
            choice
            and (conflict or choice == "manual" or options[choice].get("check"))
            and not state["reason"]
        ):
            issues.append("Объясните выбор данных.")
        values[field] = value
    diff = deviation(
        *[Decimal(values[k]) if values[k] is not None else None for k in ("actual", "plan")]
    )
    values.update(
        delta=str(diff["delta"]) if diff["delta"] is not None else None,
        percent=str(diff["percent"] / 100) if diff["percent"] is not None else None,
    )
    state.update(values=values, issues=list(dict.fromkeys(issues)), calculation=diff["note"])


def initialize(state, prior):
    state.update(
        note=prior["note"] if prior else "", manual={}, reason="", selection={}, changes=[]
    )
    for field in FIELDS:
        choices = [e for e in state["entries"] if e["field"] == field]
        if (
            choices
            and len({c["value"] for c in choices}) == 1
            and not any(c.get("check") for c in choices)
        ):
            state["selection"][field] = choices[0]["id"]
    if prior:
        for field in FIELDS:
            if prior["selection"].get(field) == "manual":
                state["selection"][field] = "manual"
                state["manual"][field] = prior["manual"].get(field, "")
        if state["files"] == prior["files"]:
            state.update(
                selection=prior["selection"], manual=prior["manual"], reason=prior["reason"]
            )
        state["previous"] = {k: prior["values"][k] for k in ("plan", "actual", "delta", "percent")}
    evaluate(state)
