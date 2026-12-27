"""Private, read-only reconciliation. Match periods and units before comparing money."""

import re
from collections import defaultdict
from decimal import Decimal
from io import BytesIO
from itertools import pairwise
from pathlib import Path

import openpyxl
import pdfplumber

from ..pitchdeck import documents

RULE = "finance-3"
METRICS = {
    "revenue": ("Выручка", "выручка|выручка от продаж|revenue"),
    "ebitda": ("EBITDA", "ebitda"),
    "profit": ("Чистая прибыль", "чистая прибыль|чистая прибыль (убыток)|net income"),
    "gross": ("Валовая прибыль", "валовая прибыль|валовая прибыль (убыток)"),
    "assets": ("Активы", "итого активы|итого активов|активы баланса|активы всего"),
    "inventory": ("Запасы", "запасы"),
    "cash": ("Денежные средства", "денежные средства|денежные средства и денежные эквиваленты"),
    "debtors": ("Дебиторская задолженность", "дебиторская задолженность"),
    "payables": ("Кредиторская задолженность", "кредиторская задолженность"),
    "equity": ("Капитал", "итого капитал|капитал и резервы|капитал и нераспределенная прибыль"),
}
LABELS = {s: k for k, (_, variants) in METRICS.items() for s in variants.split("|")}
POINT = {"assets", "cash", "inventory", "payables", "debtors", "equity"}
CODES = {
    "2110": "revenue",
    "2400": "profit",
    "2100": "gross",
    "1600": "assets",
    "1210": "inventory",
    "1250": "cash",
    "1520": "payables",
    "1300": "equity",
}
UNIT = r"(?<![а-яa-z])(?:(?:тыс|млн|млрд)\.?\s*)?(?:руб(?:лей|ля)?\b|р\b|₽)\.?"
NUM = r"[-−]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?"
MONEY = re.compile(rf"({NUM})\s*({UNIT})", re.I)
MONTHS = [
    "январ",
    "феврал",
    "март",
    "апрел",
    "мая",
    "июн",
    "июл",
    "август",
    "сентябр",
    "октябр",
    "ноябр",
    "декабр",
]
KINDS = {
    "actual": "Факт",
    "forecast": "Прогноз",
    "estimate": "Оценка",
    "budget": "Модель без отметки о статусе",
}
ROLES = {
    "statement": "Бухгалтерская отчётность",
    "model": "Финансовая модель",
    "deck": "Презентация",
}


def clean(s):
    return " ".join(str(s or "").lower().replace("ё", "е").split()).strip(" :")


def num(raw):
    return Decimal(
        re.sub(r"\s", "", str(raw))
        .replace(",", ".")
        .replace("−", "-")
        .replace("(", "-")
        .replace(")", "")
    )


def scale(s):
    return next(
        (m for w, m in (("млрд", 10**9), ("млн", 10**6), ("тыс", 1000)) if w in clean(s)), 1
    )


def kind(s):
    s = clean(s)
    if re.search(r"ожид|оцен|предварит|приблиз|^\d{4}о$", s):
        return "estimate"
    if re.search(r"план|прогноз|forecast|^\d{4}[пpe]$", s):
        return "forecast"
    if re.search(r"факт|actual|^\d{4}ф$", s):
        return "actual"
    return "budget"


def period(key, year, month=12, day=None):
    if key in POINT:
        if day is None and month != 12:
            return None
        return f"{day or 31:02}.{month:02}.{year}"
    if month == 12:
        return str(year)
    return f"{month} мес. {year}"


def amount(raw, unit):
    v = num(raw)
    precision = Decimal(10) ** min(0, v.as_tuple().exponent)
    return v * scale(unit), precision * scale(unit)


def add(items, metric, when, status, value, step, role, place, quote, **extra):
    if not when or not value.is_finite() or abs(value) > 10**16:
        return
    items.append(
        dict(
            metric=metric,
            period=when,
            status=status,
            rubles=str(value.quantize(Decimal("0.01"))),
            step=str(step),
            role=role,
            place=place,
            quote=quote[:340],
            **extra,
        )
    )


def year(s):
    match = re.fullmatch(r"(20\d\d)(?:\s*(?:г\.?|[фпpe]|план|прогноз|факт|ожид\.?))?", clean(s))
    return match[1] if match else None


def month(s):
    return next((i for i, m in enumerate(MONTHS, 1) if s.startswith(m)), None)


def dates(text, point):
    if point:
        matches = re.findall(r"на\s+(\d{1,2})\s+([а-я]+)\s+(20\d\d)", text)
        return [period("assets", y, month(m), int(day)) for day, m, y in matches if month(m)]
    matches = re.findall(r"за\s+январ[ья]\s*[-–—]\s*([а-я]+)\s+(20\d\d)", text)
    if matches:
        return [period("revenue", y, month(m)) for m, y in matches if month(m)]
    return re.findall(r"за\s+(20\d\d)\s*г", text)


def statement(page, text, n, items):
    """Use column positions. A blank or a dash must never shift neighbouring years."""
    header = clean(text).partition("наименование показателя")[2]
    if not header or "единица измерения" not in clean(text):
        return False
    unit = re.search(r"единица измерения[\s:]+(?:в\s+)?(" + UNIT + ")", clean(text))
    if not unit:
        return False
    words = page.extract_words()
    code = next((w for w in words if clean(w["text"]) == "код"), None)
    if not code:
        return False
    top = code["top"]
    columns = [
        w
        for w in words
        if w["x0"] > code["x1"]
        and abs(w["top"] - top) < 30
        and re.fullmatch("20[0-9]{2}", w["text"])
    ]
    columns.sort(key=lambda w: w["x0"])
    point = "1600" in header and "баланс" in header
    periods = []
    for j, c in enumerate(columns):
        left = (columns[j - 1]["x0"] + c["x0"]) / 2 if j else code["x1"]
        right = (columns[j + 1]["x0"] + c["x0"]) / 2 if j + 1 < len(columns) else page.width
        chunk = " ".join(
            v["text"]
            for v in words
            if abs(v["top"] - top) < 17 and left < (v["x0"] + v["x1"]) / 2 <= right
        )
        periods += dates(clean(chunk), point)
    if (
        not periods
        or len(periods) != len(columns)
        or any(t[-4:] != w["text"] for t, w in zip(periods, columns))
    ):
        return False
    before = len(items)
    for w in words:
        line = w["text"]
        metric = CODES.get(line)
        if not metric or (metric in POINT) != point or abs(w["x0"] - code["x0"]) > 18:
            continue
        row = [v for v in words if abs(v["top"] - w["top"]) < 3]
        label = " ".join(v["text"] for v in row if v["x0"] < w["x0"])
        if not label or (line == "1600" and "баланс" not in clean(label)):
            continue
        ends = [
            (a["x0"] + b["x0"]) / 2 + 0.29 * (b["x0"] - a["x0"])
            for a, b in zip(columns, columns[1:])
        ]
        for j, t in enumerate(periods):
            lower = ends[j - 1] if j else w["x1"]
            upper = ends[j] if j < len(ends) else page.width
            raw = " ".join(v["text"] for v in row if lower < (v["x0"] + v["x1"]) / 2 <= upper)
            if not re.fullmatch(rf"(?:{NUM}|\({NUM}\))", raw):
                continue
            add(
                items,
                metric,
                t,
                "actual",
                *amount(raw, unit[1]),
                "statement",
                f"стр. {n}, строка {line}",
                f"{label} · {t} · {raw} {unit[1]}",
                page=n,
            )
    return len(items) > before


def deck(lines, n, items, ext="pdf"):
    date = None
    prefix = "стр." if ext == "pdf" else "слайд"
    for line in lines:
        s = clean(line).lstrip("•▪\uf0a7 –-")
        if m := re.search(r"баланс\w*\s+на\s+(\d\d\.\d\d\.20\d\d)", s):
            date = (m[1], kind(s))
            continue
        if not (a := MONEY.search(s)):
            continue
        head = s[: a.start()].rstrip(" –—:=")
        y = re.fullmatch(
            r"(.+?)\s*\(?((?:20\d\d)(?:\s*(?:г\.?|[фпpe]|план|факт|прогноз|ожид\.?))?)\)?", head
        )
        metric = LABELS.get(y[1].strip() if y else head)
        if not metric:
            continue
        if y:
            t = period(metric, y[2][:4])
            status = kind(y[2])
        elif metric in POINT and date:
            t, status = date
        else:
            continue
        add(
            items,
            metric,
            t,
            status,
            *amount(a[1], a[2]),
            "deck",
            f"{prefix} {n}",
            line.strip(),
            page=n,
        )


def graph(rows, items):
    for r in rows:
        if r["kind"] != "chart":
            continue
        m = re.fullmatch(
            r"прогноз · (.+?), (" + UNIT + r"), (20\d\d) — (" + NUM + ")", clean(r["quote"])
        )
        if m and (key := LABELS.get(m[1])) and key not in POINT:
            add(
                items,
                key,
                m[3],
                "forecast",
                *amount(m[4], m[2]),
                "deck",
                r["place"],
                r["quote"],
                page=r["page"],
                visual=True,
            )


def labelled_bars(page, n, items):
    """Read a single labelled forecast series when no prior vision reading exists."""
    words = page.extract_words()
    if not 4 <= len(words) <= 1200:
        return
    axes = [w for w in words if re.fullmatch("20[0-9]{2}", w["text"])]
    if not 3 <= len(axes) <= 20:
        return
    axes.sort(key=lambda w: w["x0"])
    if any(
        abs(a["top"] - b["top"]) > 3 or int(b["text"]) != int(a["text"]) + 1
        for a, b in pairwise(axes)
    ):
        return
    centers = [(a["x0"] + a["x1"]) / 2 for a in axes]
    gaps = [b - a for a, b in pairwise(centers)]
    if min(gaps) < 20 or max(gaps) > 1.2 * min(gaps):
        return
    band = [
        w
        for w in words
        if centers[0] - min(gaps) * 0.6 < w["x0"] < centers[-1] + min(gaps) * 0.5
        and w["bottom"] < axes[0]["top"]
    ]
    headers = []
    for w in band:
        if clean(w["text"]).rstrip(",") not in LABELS:
            continue
        line = " ".join(x["text"] for x in band if abs(x["top"] - w["top"]) < 3)
        m = re.fullmatch(r"(.+?)\s*[,(/]\s*(" + UNIT + r")\)?", clean(line))
        if m and m[1] in LABELS:
            headers.append((w["top"], LABELS[m[1]], m[2]))
    if len(headers) != 1:
        return
    top, key, unit = headers[0]
    if key in POINT:
        return
    for axis, center in zip(axes, centers, strict=True):
        bucket = [
            w
            for w in band
            if w["top"] > top + 5 and abs((w["x0"] + w["x1"]) / 2 - center) < min(gaps) * 0.43
        ]
        if not bucket or max(w["top"] for w in bucket) - min(w["top"] for w in bucket) > 3:
            continue
        if abs((bucket[0]["x0"] + bucket[-1]["x1"]) / 2 - center) > min(gaps) * 0.13:
            continue
        value = " ".join(w["text"] for w in bucket)
        if re.fullmatch(NUM, value):
            add(
                items,
                key,
                axis["text"],
                "forecast",
                *amount(value, unit),
                "deck",
                f"стр. {n}, график",
                f"Прогноз · {METRICS[key][0]}, {unit}, {axis['text']} — {value}",
                page=n,
                visual=True,
            )


def table_totals(page, n, items):
    """Use the lone total of a labelled series, never an arbitrary product line."""
    if len(page.edges) > 2400:
        return
    for table in page.extract_tables():
        if len(table) < 2 or len(table[0]) < 3:
            continue
        header = table[0]
        m = re.fullmatch(r"(.+?)\s*[,(/]\s*(" + UNIT + r")\)?", clean(header[0]))
        if not m or m[1] not in LABELS:
            continue
        key = LABELS[m[1]]
        periods = [year(v) for v in header[1:]]
        if not all(periods) or len(set(periods)) != len(periods):
            continue
        totals = [row for row in table[1:] if clean(row[0]) in ("итого", "всего")]
        if len(totals) != 1 or len(totals[0]) != len(header):
            continue
        for label, y, cell in zip(header[1:], periods, totals[0][1:], strict=True):
            raw = clean(cell)
            if not re.fullmatch(NUM, raw):
                continue
            add(
                items,
                key,
                period(key, y),
                kind(label),
                *amount(raw, m[2]),
                "deck",
                f"стр. {n}, итог таблицы",
                f"{header[0]}, {label} · {totals[0][0]} · {raw}",
                page=n,
            )


def pdf(data, rows, notes):
    items = []
    identities = set()
    with (
        documents.PDF_LOCK,
        documents.pdfium.PdfDocument(data) as doc,
        pdfplumber.open(BytesIO(data)) as book,
    ):
        if len(book.pages) > 100:
            raise ValueError("pages")
        for n, page in enumerate(book.pages, 1):
            raw = doc[n - 1]
            try:
                tp = raw.get_textpage()
                try:
                    text = tp.get_text_bounded()
                finally:
                    tp.close()
            finally:
                raw.close()
            if "наименование показателя" in clean(text) and "код" in clean(text):
                if not statement(page, text, n, items):
                    notes.append(f"Стр. {n}. Не удалось сопоставить строки отчётности с периодами.")
                identities.update(re.findall(r"\bИНН\s+(\d{10})\b", text, re.I))
            else:
                deck(text.splitlines(), n, items)
                if re.search(r"\b(?:итого|всего)\b", text, re.I) and re.search(UNIT, text, re.I):
                    table_totals(page, n, items)
                if re.match(r"(?:\d+\s+)?прогноз (выручки|прибыли|ebitda)", clean(text)):
                    labelled_bars(page, n, items)
            page.close()
    prior = []
    graph(rows, prior)
    for proposal in prior:
        matched = [
            item
            for item in items
            if all(item[k] == proposal[k] for k in ("metric", "period", "page"))
        ]
        if not matched:
            items.append(proposal)
        elif any(item["rubles"] != proposal["rubles"] for item in matched):
            notes.append(
                f"Стр. {proposal['page']}. Два чтения графика дали разные суммы. Проверьте подписи."
            )
            items = [item for item in items if item not in matched]
    return items, identities


def ppt(data):
    from pptx import Presentation

    out = []
    for n, slide in enumerate(Presentation(BytesIO(data)).slides, 1):
        if n > 100:
            raise ValueError("pages")
        lines = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines.extend(shape.text.splitlines())
            if shape.has_table:
                lines.extend(" ".join(c.text for c in r.cells) for r in shape.table.rows)
        deck(lines, n, out, "pptx")
    return out, set()


def sheet_period(value):
    s = clean(value)
    if y := year(s):
        return y, 12
    if m := re.fullmatch(r"(3|6|9)\s*мес\.?\s*(20\d\d)", s):
        return m[2], int(m[1])
    return None


def excel(data, notes, project="", alerts=None):
    # Read bounded windows, including on sheets with an inflated used range.
    book = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False)
    out = []
    try:
        visible = [s for s in book if s.sheet_state == "visible"]
        if len(visible) > 50:
            raise ValueError("sheets")
        for ws in visible:
            rows = list(ws.iter_rows(max_row=200, max_col=64))
            foreign = False
            for line in rows[:8]:
                for cell in line[:12]:
                    hit = re.fullmatch(r'проект\s*[:№]?\s*["«]([^"»]+)["»]', clean(cell.value))
                    if hit and project and clean(hit[1]) != clean(project):
                        foreign = True
                        if alerts is not None:
                            alerts.append(
                                dict(
                                    place=f"{ws.title}!{cell.coordinate}",
                                    sheet=ws.title,
                                    cell=cell.coordinate,
                                    quote=str(cell.value)[:130],
                                )
                            )
            if foreign:
                continue
            summary = (
                clean(ws.title)
                + " "
                + " ".join(clean(c.value) for row in rows[:9] for c in row[:6])
            )
            if re.search(
                r"оборотный капитал|дисконтированн|движении денежных|предпосылки"
                r"|сценарии|чувствительность",
                summary,
            ):
                continue
            for idx, row in enumerate(rows):
                label = next((c for c in row if c.value and clean(c.value) in LABELS), None)
                if label is None:
                    continue
                if any(c.value for c in row[: label.column - 1]):
                    continue
                key = LABELS[clean(label.value)]
                for h in range(idx - 1, max(-1, idx - 61), -1):
                    cols = {
                        j: p
                        for j, c in enumerate(rows[h])
                        if j >= label.column and (p := sheet_period(c.value))
                    }
                    if cols and (
                        len(cols) >= 2
                        or h == idx - 1
                        or (h and any(kind(rows[h - 1][j].value) != "budget" for j in cols))
                    ):
                        break
                else:
                    continue
                units = [
                    clean(c.value) for c in row[: min(cols)] if re.fullmatch(UNIT, clean(c.value))
                ]
                if not units:
                    units = [
                        m[0] for c in rows[h][: min(cols)] if (m := re.search(UNIT, clean(c.value)))
                    ]
                if not units:
                    # Only inherit an unambiguous unit from a dedicated unit column.
                    for j, c in enumerate(rows[h][: min(cols)]):
                        if re.fullmatch(r"ед\.?\s*изм\.?|единица измерения", clean(c.value)):
                            units = [
                                clean(r[j].value)
                                for r in rows[h + 1 : h + 16]
                                if re.fullmatch(UNIT, clean(r[j].value))
                            ]
                if not units or len(set(map(scale, units))) != 1:
                    continue
                unit = units[0]
                for j, (y, months) in cols.items():
                    cell = row[j]
                    if type(cell.value) not in (int, float):
                        continue
                    status = kind(rows[h][j].value)
                    if status == "budget" and h:
                        status = kind(rows[h - 1][j].value)
                    if status == "budget" and not re.search(
                        r"бдр|бюджет доходов|графики|показатели из|финансовая модель"
                        r"|план продаж|бизнес.план",
                        summary,
                    ):
                        continue
                    t = period(key, y, months)
                    fmt = cell.number_format.split(";")[0]
                    if "%" in fmt or re.search(r"[$€£]", fmt):
                        continue
                    divider = re.search(r"[0#](,+)(?=[^0#]*$)", fmt)
                    divisor = 1000 ** len(divider[1]) if divider else 1
                    value = num(cell.value) * scale(unit) / divisor
                    if not t:
                        continue
                    shown = (
                        f"{num(cell.value) / divisor:,.6f}".rstrip("0")
                        .rstrip(".")
                        .replace(",", " ")
                        .replace(".", ",")
                    )
                    quote = f"{label.value} · {t} · {shown} {unit}"
                    add(
                        out,
                        key,
                        t,
                        status,
                        value,
                        Decimal("0.01"),
                        "model",
                        f"{ws.title}!{cell.coordinate}",
                        quote,
                        sheet=ws.title,
                        cell=cell.coordinate,
                        header=rows[h][j].coordinate,
                        label_cell=label.coordinate,
                    )
        if not out:
            notes.append(
                "Нет сумм с периодом и единицами. Проверьте сохранённые результаты формул."
            )
    finally:
        book.close()
    return out, set()


def group(items):
    by_key = defaultdict(list)
    for i, r in enumerate(items):
        if r.get("excluded"):
            continue
        by_key[r["metric"], r["period"]].append(i)
    results = []
    for (metric, t), ids in by_key.items():
        by_kind = defaultdict(list)
        for i in ids:
            by_kind[items[i]["status"]].append(i)
        # Estimates and projections are different versions, never reported actuals.
        if "forecast" in by_kind and "estimate" in by_kind:
            by_kind["forecast"].extend(by_kind.pop("estimate"))
        # A model column without fact/plan metadata cannot certify a reported actual.
        if "budget" in by_kind and "actual" not in by_kind and len(by_kind) == 2:
            key = next(k for k in by_kind if k != "budget")
            by_kind[key].extend(by_kind.pop("budget"))
        for status, refs in by_kind.items():
            refs.sort(
                key=lambda i: (
                    items[i]["role"] == "model",
                    items[i]["status"] == "budget",
                    items[i]["place"],
                )
            )
            files = {items[i]["file"] for i in refs}
            external = len(files) > 1
            r = dict(
                title=METRICS[metric][0],
                metric=metric,
                period=t,
                status=status,
                refs=refs,
                external=external,
            )
            if len(refs) == 1:
                r["result"] = "single"
            else:

                def value(i):
                    return Decimal(items[i]["rubles"])

                def half(i):
                    return Decimal(items[i]["step"]) / 2

                lo = max(refs, key=lambda i: value(i) - half(i))
                hi = min(refs, key=lambda i: value(i) + half(i))
                if value(lo) - half(lo) > value(hi) + half(hi):
                    r.update(
                        result=(
                            "internal"
                            if items[lo]["file"] == items[hi]["file"]
                            else "conflict"
                            if status == "actual"
                            else "versions"
                        ),
                        gap=str(value(lo) - value(hi)),
                        pair=[lo, hi],
                    )
                else:
                    r["result"] = "match" if external else "repeat"
            results.append(r)
    return results


def compare(inputs, project):
    items = []
    notes = []
    alerts = []
    counts = []
    owners = set()
    for i, (ref, data, visual) in enumerate(inputs):
        warnings = []
        foreign = []
        ext = Path(ref["name"]).suffix.lower()
        try:
            if ext == ".pdf":
                found, ids = pdf(data, visual, warnings)
            elif ext == ".xlsx":
                found, ids = excel(data, warnings, project, foreign)
            elif ext == ".pptx":
                found, ids = ppt(data)
            else:
                raise ValueError("format")
        except Exception:
            found, ids = [], set()
            warnings.append("Не удалось прочитать файл. Проверьте формат и ограничения.")
        if not found and not warnings:
            warnings.append("Нет сумм с однозначным периодом, показателем и единицей измерения.")
        owners.update(ids)
        if len(found) > 1500:
            warnings.append("Слишком много показателей. Выберите сокращённую версию файла.")
            found = []
        for f in foreign:
            alerts.append(len(items))
            items.append(dict(f, file=i, role="model", excluded=True))
        items.extend(dict(r, file=i) for r in found)
        counts.append(len(found))
        notes.extend(dict(file=i, text=s) for s in warnings)
    if len(owners) > 1:
        raise ValueError("В отчётности разные ИНН. Для сверки выберите одно юрлицо.")
    return dict(counts=counts, notes=notes, alerts=alerts, items=items, groups=group(items))


def cell_text(data, hit):
    wb = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        cell = wb[hit["sheet"]][hit["cell"]]
        lines = [hit["place"], hit["quote"]]
        if "header" in hit:
            lines += [
                "Подпись строки " + hit["label_cell"] + ", заголовок периода " + hit["header"],
                "Сохранённое значение в рублях  " + hit["rubles"],
            ]
        if cell.data_type == "f":
            formula = getattr(cell.value, "text", cell.value)
            if hasattr(cell.value, "r1"):
                lines += ["Таблица подстановки Excel. Исходная ячейка " + str(cell.value.r1)]
            elif isinstance(formula, str) and not any(x in formula for x in ("[", "://", '"')):
                lines += ["Формула  " + formula[:450]]
            lines += ["Показано исходное значение. Результат пересчёта смотрите в аудите."]
        return "\n\n".join(lines)
    finally:
        wb.close()
