"""Column periods and units. Treat a year, half-year and quarter as different observations."""

import re
from decimal import Decimal

from . import quarter

YEAR = r"(?:19|20)\d{2}|2100"
ANNUAL = re.compile(
    rf"(?:(факт|план|прогноз)\s+)?({YEAR})(?:\s+г(?:од)?)?(?:\s+(факт|план|прогноз))?"
)
PERIOD = re.compile(
    rf"(?:[ivx1-4]+ (?:кв|квартал|полугодие) (?:{YEAR})|"
    rf"(?:{YEAR}) [ivx1-4]+ (?:кв|квартал|полугодие)|(?:{YEAR}) q[1-4])"
)
MONEY = re.compile(rf"^(.*?)\s*[,(/]?\s*({quarter.UNIT}\.?)\)?$", re.I)
LABELS = {"показатель", "наименование показателя", "статья", "параметр", "ед изм", "единица"}


def period(text):
    from .form_fields import norm

    text = norm(text)
    if m := re.fullmatch(rf"({YEAR})\s*([фп])", text):
        return int(m[1]), "факт" if m[2] == "ф" else "план"
    if m := ANNUAL.fullmatch(text):
        return int(m[2]), m[1] or m[3] or ""
    if PERIOD.fullmatch(text):
        return None, ""
    return None


def metric(label, unit=""):
    from .form_fields import key, norm

    if m := MONEY.fullmatch(label):
        label, unit = m[1].strip(" ,("), m[2]
    k = key(label)
    if norm(label) in {"выручка", "выручка от продаж"}:
        k = "revenue_unspecified"
    return k, unit


def revenue(k, scenario):
    if k not in {"actual", "plan", "revenue_unspecified"}:
        return k
    mode = {"факт": "actual", "план": "plan", "прогноз": "plan"}.get(scenario)
    if k == "revenue_unspecified":
        return mode
    return k if not mode or mode == k else None


class Grid:
    """Track only the headers of the current block within one worksheet."""

    def __init__(self, caption_unit=""):
        self.caption_unit = caption_unit
        self.headers = {}
        self.roles = {}

    def scan(self, cells):
        from .form_fields import LABELS as FIELD_LABELS
        from .form_fields import kind, norm

        if not cells:
            return []
        idx, label = cells[0]
        if len(cells) == 1:
            return []
        dates = {i: (v, period(v)) for i, v in cells if period(v)}
        roles = {i: norm(v) for i, v in cells if norm(v) in ("прогноз", "план", "факт")}
        header = norm(label) in LABELS or idx in dates or idx in roles
        if header and dates:
            self.headers = dates
            if not self.roles.keys() & self.headers.keys() or norm(label) in LABELS:
                self.roles = {}
            return []
        if header and roles:
            self.roles = roles
            if not self.roles.keys() & self.headers.keys():
                self.headers = {}
            return []
        if header:
            self.headers = {}
            self.roles = {}
            return []
        if len(cells) < 2:
            return []
        unit = self.caption_unit
        if len(cells) > 2 and (
            re.fullmatch(quarter.UNIT + r"\.?", cells[1][1], re.I)
            or norm(cells[1][1]) in {"дата", "чел", "человек", "шт"}
            or cells[1][1] == "%"
        ):
            unit = cells[1][1]
            cells = [cells[0], *cells[2:]]
        k, unit = metric(label, unit)
        if k in {"actual", "plan"} and norm(label) in {"план", "факт"}:
            return []
        if k not in FIELD_LABELS and k != "revenue_unspecified":
            return []
        result = []
        for i, raw in cells[1:]:
            title, (year, role) = self.headers.get(i, ("", (None, "")))
            scenario = self.roles.get(i, role)
            if role and scenario and role != scenario:
                continue
            name = revenue(k, scenario)
            if name is None or name in {"project", "period"}:
                continue
            typ = kind(name)
            if typ == "text" and len(cells) > 2:
                continue
            if not title and len(cells) > 2 and not scenario and typ != "percent":
                continue
            if typ == "percent" and not raw.endswith("%"):
                continue
            if typ == "rub":
                if raw.startswith("(") and raw.endswith(")"):
                    raw = "-" + raw[1:-1].strip()
                if re.fullmatch(quarter.AMOUNT, raw) and re.fullmatch(
                    quarter.UNIT + r"\.?", unit, re.I
                ):
                    raw += " " + unit
                elif not re.fullmatch(rf"{quarter.AMOUNT}\s*{quarter.UNIT}\.?", raw, re.I):
                    continue
            if typ == "text" and name == "updated":
                if not re.fullmatch(
                    r"(?:\d{4}-\d\d-\d\d|\d\d[./]\d\d[./]\d{4})(?: 00:00:00)?", raw
                ):
                    continue
                raw = raw.removesuffix(" 00:00:00")
            stamp = " ".join(
                x for x in (title, scenario if scenario not in norm(title) else "") if x
            )
            result.append((i, name, raw, stamp, year))
        return result


def display(cell):
    if type(cell.value) in (float, int) and "%" in (cell.number_format or ""):
        return f"{Decimal(str(cell.value)) * 100:f} %"
    return str(cell.value).strip()


def scenario(stamp):
    from .form_fields import norm

    words = norm(stamp).split()
    if "факт" in words:
        return "факт"
    if "план" in words or "прогноз" in words:
        return "план"
    return ""


def word_tables(data):
    """Use units only from the same table's immediately preceding explicit caption."""
    from io import BytesIO

    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    doc = Document(BytesIO(data))
    grids = {}
    for n, table in enumerate(doc.tables, 1):
        grids[f"Таблица {n}, строка"] = Grid()
        previous = table._tbl.getprevious()
        if previous is None or previous.tag != qn("w:p"):
            continue
        caption = Paragraph(previous, doc).text.strip()
        if len(caption) > 170 or not re.search(
            r"отч[её]т|показател|выручк|баланс|прибыл", caption, re.I
        ):
            continue
        unit = re.search(rf"(?:,|\()\s*({quarter.UNIT}\.?)\)?$", caption, re.I)
        if unit and len(re.findall(quarter.UNIT, caption, re.I)) == 1:
            grids[f"Таблица {n}, строка"] = Grid(unit[1])
    return grids
