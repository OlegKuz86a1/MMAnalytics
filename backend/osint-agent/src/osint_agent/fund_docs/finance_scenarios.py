"""Reproduce the fund cash flows separately from the company's operating forecast."""

import math
import re
import subprocess
from collections import Counter, defaultdict
from datetime import date
from itertools import pairwise

from openpyxl.utils import range_boundaries

from . import calc_bridge
from . import reconcile as rec


def numeric(v):
    return type(v) in (float, int) and math.isfinite(v)


def recalculate(data, cached, cite):
    """Compare only native numeric results, with no substitution into the source model."""
    try:
        results = calc_bridge.evaluate(data, cached)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "unavailable"}
    counts = Counter()
    examples = []
    for key, (old, kind, formula) in cached.items():
        new = results[key]
        if new == "error":
            status = "repeat" if kind == "e" else "new_error"
        elif not numeric(new):
            status = new
        elif kind == "e":
            status = "resolved"
        elif old is None:
            status = "fresh"
        elif math.isclose(new, old, rel_tol=1e-9, abs_tol=1e-7):
            status = "match"
        else:
            status = "changed"
        counts[status] += 1
        if status in ("changed", "new_error", "resolved", "fresh", "repeat", "unsupported"):
            examples.append((status, key, old, new))
    priority = ["new_error", "changed", "resolved", "repeat", "fresh", "unsupported"]
    samples = []
    by_type = Counter()
    for status, key, old, new in sorted(examples, key=lambda x: priority.index(x[0])):
        if by_type[status] >= 20:
            continue
        by_type[status] += 1
        samples.append(dict(status=status, old=old, new=new, ref=cite(*key)))
    return dict(status="done", counts=dict(counts), samples=samples)


def xirr(events):
    """One sign change only. Solve dated NPV=0, ACT/365, no external calculator."""
    events = [(d, v) for d, v in events if v != 0]
    if len(events) < 2 or events[0][1] >= 0 or events[-1][1] <= 0:
        return None
    if any(a[0] >= b[0] or a[1] > 0 > b[1] for a, b in pairwise(events)):
        return None
    base = events[0][0]

    def pv(rate):
        return math.fsum(v / (1 + rate) ** ((d - base).days / 365) for d, v in events)

    lo, hi = -0.99, 1000.0
    try:
        if not (pv(lo) >= 0 >= pv(hi)):
            return None
        for _ in range(90):
            mid = (lo + hi) / 2
            if pv(mid) > 0:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2
    except (OverflowError, ZeroDivisionError):
        return None


def recovery(flows, lengths):
    """Months to the final negative-to-nonnegative crossing. Linear within period."""
    total = 0.0
    elapsed = 0
    point = None
    for v, n in zip(flows, lengths, strict=True):
        if total < 0 <= total + v:
            point = elapsed + n * (-total) / v
        total += v
        elapsed += n
    return point if total >= 0 else None


def run_cases(periods, rate):
    cases = []
    shocks = [("base", 0, 0)]
    if all(p["sales"] is not None and p["cash_cost"] is not None for p in periods):
        shocks.extend([("sales", 0.10, 0), ("cost", 0, 0.10), ("both", 0.10, 0.10)])
    for name, sales, cost in shocks:
        flows = [
            p["flow"] - sales * (p["sales"] or 0) - cost * (p["cash_cost"] or 0) for p in periods
        ]
        pv = [v / (1 + rate) ** p["time"] for v, p in zip(flows, periods, strict=True)]
        months = [p["months"] for p in periods]
        running = 0
        minimum = 0
        details = []
        for v, d in zip(flows, pv, strict=True):
            running += v
            minimum = min(minimum, running)
            details.append(dict(flow=round(v, 2), discounted=round(d, 2)))
        cases.append(
            dict(
                code=name,
                sales=sales,
                cost=cost,
                present=round(math.fsum(pv), 2),
                deficit=round(-minimum, 2),
                simple=recovery(flows, months),
                payback=recovery(pv, months),
                details=details,
            )
        )
    return cases


def unit(row):
    units = {rec.scale(x.value) for x in row[:10] if re.fullmatch(rec.UNIT, rec.clean(x.value))}
    return units.pop() if len(units) == 1 else None


def label(row, pattern):
    return any(re.fullmatch(pattern, rec.clean(c.value)) for c in row[:10])


def unique(rows, pattern):
    matches = [row for row in rows if label(row, pattern)]
    return matches[0] if len(matches) == 1 else None


def rate_cell(rows):
    for pat in [r"wacc|средневзвешенная стоимость капитала", r"ставка дисконтирования"]:
        line = unique(rows, pat)
        if line:
            candidates = [c for c in line if numeric(c.value)]
            if len(candidates) == 1 and 0 <= candidates[0].value <= 1:
                return candidates[0]
    return None


def period_start(text):
    if re.fullmatch(r"20\d\d", text):
        return int(text) * 12, 12
    return int(text[:4]) * 12 + (int(text[-1]) - 1) * 3, 3


def projection(rows, cite, year, issues):
    rate = rate_cell(rows)
    fcff = [
        (n, row)
        for n, row in enumerate(rows)
        if label(
            row,
            r"(?:свободный денежный поток(?: фирмы| компании)?|fcff|free cash flow to firm)"
            r"(?:\s*\(.*\))?",
        )
        and unit(row)
    ]
    if rate is None or len(fcff) != 1:
        return None
    n, flow = fcff[0]
    scale = unit(flow)
    periods = []
    for no in range(n - 1, -1, -1):
        header = rows[no]
        labels = [(j, year(c.value)) for j, c in enumerate(header) if year(c.value)]
        if len(labels) < 2:
            continue
        for j, t in labels:
            status = rec.kind(header[j].value)
            if status == "budget" and no:
                status = rec.kind(rows[no - 1][j].value)
            if status == "forecast":
                periods.append((j, t, *period_start(t)))
        break
    if len(periods) < 2 or any(
        a[2] + a[3] != b[2] or a[0] + 1 != b[0] for a, b in pairwise(periods)
    ):
        return None
    sales = unique(rows, r"выручка|выручка от продаж|revenue")
    ebitda = unique(rows, "ebitda")
    time = unique(rows, "период дисконтирования|discount period")
    components = [
        unique(rows, pat)
        for pat in (
            r"ebit\s*[-–]\s*tax|nopat",
            r"амортизация ос и нма|амортизация",
            r"капитальные затраты|capex",
            r"изменение в оборотном капитале|изменение оборотного капитала",
        )
    ]

    def money(row, j):
        if row and unit(row) and numeric(row[j].value) and "%" not in row[j].number_format:
            return unit(row) * row[j].value
        return None

    if any(money(flow, j) is None for j, *_ in periods):
        return None
    data = []
    for j, t, start, length in periods:
        amount = money(flow, j)
        rev, earn = money(sales, j), money(ebitda, j)
        refs = [cite(header[j]), cite(flow[j])]
        if rev is not None and earn is not None and rev >= 0 and rev >= earn:
            expenses = rev - earn
            refs.extend([cite(sales[j]), cite(ebitda[j])])
        else:
            rev = expenses = None
        months = start - periods[0][2]
        when = (months + length) / 12
        if time:
            when = time[j].value
            if not numeric(when) or not months / 12 <= when <= (months + length) / 12:
                return None
            refs.append(cite(time[j]))
        amounts = [money(r, j) for r in components]
        if None not in amounts and all(unit(r) == scale for r in components):
            delta = amount - sum(amounts)
            if abs(delta) > 0.01 and amounts[2] <= 0:
                issues.append(
                    dict(
                        code="components",
                        period=t,
                        gap=round(delta, 2),
                        refs=[cite(flow[j])] + [cite(r[j]) for r in components],
                    )
                )
        data.append(
            dict(
                period=t,
                months=length,
                time=when,
                flow=amount,
                sales=rev,
                cash_cost=expenses,
                refs=refs,
            )
        )
    # Do not silently include terminal value or infer an investor's initial outlay.
    sensitivity = [
        dict(rate=r, present=round(math.fsum(p["flow"] / (1 + r) ** p["time"] for p in data), 2))
        for r in (rate.value - 0.05, rate.value, rate.value + 0.05)
        if r >= 0
    ]
    return dict(
        sensitivity=sensitivity,
        rate=rate.value,
        rate_ref=cite(rate),
        periods=data,
        cases=run_cases(data, rate.value),
        timing="source" if time else "end",
    )


def investors(rows, cite, formulas, issues):
    out = []
    for n, row in enumerate(rows):
        title = next(
            (
                rec.clean(c.value)
                for c in row[:10]
                if re.search(
                    r"fcf для инвестора|поток (?:для )?(?:инвестора|фонда)|investor cash flow",
                    rec.clean(c.value),
                )
            ),
            None,
        )
        if not title or not unit(row):
            continue
        header = next(
            (h for h in reversed(rows[:n]) if sum(isinstance(c.value, date) for c in h) >= 2), None
        )
        if not header:
            continue
        # The first dated block is primary. A separate range may contain supporting data.
        columns = []
        for col, c in enumerate(header):
            if isinstance(c.value, date):
                if columns and col != columns[-1] + 1:
                    break
                columns.append(col)
        if any(
            (row[j].value is not None and not numeric(row[j].value))
            or (row[j].value is None and getattr(row[j], "coordinate", "") in formulas)
            for j in columns
        ):
            continue
        events = [(header[j].value, row[j].value * unit(row)) for j in columns if row[j].value]
        if (
            len(events) < 2
            or not (events[0][1] < 0 < events[-1][1])
            or any(a[0] >= b[0] for a, b in pairwise(events))
        ):
            continue
        dates = [(d.strftime("%d.%m.%Y"), v) for d, v in events]
        paid = -sum(v for d, v in events if v < 0)
        returned = sum(v for d, v in events if v > 0)
        irr = xirr(events)
        cumulative = 0
        pay = None
        for d, v in events:
            if cumulative < 0 <= cumulative + v:
                pay = d
            cumulative += v
        if cumulative < 0:
            pay = None
        refs = [[cite(header[j]), cite(row[j])] for j in columns if row[j].value]
        variant = (
            "revenue"
            if "ev/revenue" in title
            else "ebitda"
            if "ev/ebitda" in title
            else "dividends"
            if "дивиденд" in title
            else "cash"
        )
        item = dict(
            code=variant,
            events=dates,
            refs=refs,
            paid=paid,
            returned=returned,
            multiple=returned / paid,
            irr=irr,
            pay=pay.strftime("%d.%m.%Y") if pay else None,
            days=(pay - events[0][0]).days if pay else None,
        )
        for loc, expr in formulas.items():
            m = re.fullmatch(
                r"(?:_xlfn\.)?XIRR\(([A-Z]+\d+:[A-Z]+\d+),([A-Z]+\d+:[A-Z]+\d+)\)",
                expr.replace("$", "").replace(" ", ""),
                re.I,
            )
            if not m:
                continue
            x, y, u, v = range_boundaries(m[1])
            dx, dy, du, dv = range_boundaries(m[2])
            if not (
                y == v == n + 1
                and dy == dv == header[columns[0]].row
                and x == dx == columns[0] + 1
                and du == u
                and columns[-1] + 1 <= u <= len(row)
            ):
                continue
            if any(row[j].value is not None for j in range(columns[-1] + 1, u)):
                continue
            x, y, *_ = range_boundaries(loc)
            if y > len(rows) or x > len(row):
                continue
            src = rows[y - 1][x - 1]
            if numeric(src.value):
                item.update(stated=src.value, irr_ref=cite(src))
                if irr is not None and abs(irr - src.value) > 0.0001:
                    issues.append(dict(code="irr", refs=[cite(src)] + [p[1] for p in refs]))
                break
        for c in header[:10]:
            m = re.search(r"выход\w* в конце (20\d\d) год", rec.clean(c.value))
            if m and int(m[1]) != events[-1][0].year:
                key = [cite(c), refs[-1][0]]
                if not any(i["refs"] == key for i in issues):
                    issues.append(dict(code="exit", year=m[1], date=dates[-1][0], refs=key))
        out.append(item)
    return out


def rate_checks(rows, cite, formulas, issues, blank):
    rate = rate_cell(rows)
    if rate is None:
        return
    for row in rows:
        if not label(row, r"ставка дисконтирования|discount rate"):
            continue
        missing = defaultdict(list)
        for c in row:
            expr = formulas.get(getattr(c, "coordinate", ""), "")
            m = re.fullmatch(r"\$([A-Z]+)\$(\d+)\+\$?[A-Z]+\$?\d+", expr)
            if m and 0 < int(m[2]) <= len(rows):
                x, y, *_ = range_boundaries(m[1] + m[2])
                if (
                    x <= len(row)
                    and rows[y - 1][x - 1].value is None
                    and m[1] + m[2] not in formulas
                ):
                    missing[m[1] + m[2]].append(c)
        rates = [c for c in row if numeric(c.value) and c.coordinate in formulas]
        if len(rates) >= 3 and len({c.value for c in rates}) >= 3:
            at = rates[0].row
            for other in rows[at : at + 4]:
                if not label(other, r".*(?:pre-money|оценка компании|enterprise value).*"):
                    continue
                values = [other[c.column - 1] for c in rates]
                if all(numeric(c.value) for c in values) and len({c.value for c in values}) == 1:
                    issues.append(
                        dict(
                            code="flat",
                            refs=[cite(c) for c in (rates[0], values[0], rates[-1], values[-1])],
                        )
                    )
        for address, cells in missing.items():
            if len(cells) >= 2:
                issues.append(
                    dict(
                        code="blank",
                        refs=[blank(address), cite(rate)] + [cite(c) for c in cells[:8]],
                    )
                )


def analyze(book, data, index, cache, items, skip, entry, year):
    refs = {}

    def ref(sheet, cell):
        key = sheet, cell
        if key not in refs:
            old, kind, _ = cache.get(key, (None, None, None))
            quote = "Исходная ячейка"
            if old is not None:
                quote += f". Значение в книге {old:.12g}"
            elif kind == "e":
                quote += ". В книге сохранена ошибка."
            refs[key] = entry(items, index, sheet, cell, quote)
        return refs[key]

    recalculated = recalculate(data, cache, ref)
    results = []
    for sheet in book.worksheets:
        if sheet.sheet_state != "visible" or sheet.title in skip:
            continue
        rows = list(sheet.iter_rows(max_row=200, max_col=64))
        if not any(
            label(
                row,
                r".*fcff.*|.*для инвестора.*|.*поток (?:инвестора|фонда).*|"
                r"investor cash flow|free cash flow to firm|свободный денежный поток.*",
            )
            for row in rows
        ):
            continue
        formulas = {loc: v[2] for (name, loc), v in cache.items() if name == sheet.title}

        def cite(c, name=sheet.title):
            key = name, c.coordinate
            if key not in refs:
                val = c.value
                if isinstance(val, date):
                    val = val.strftime("%d.%m.%Y")
                refs[key] = entry(
                    items, index, name, c.coordinate, "Значение в книге  " + str(val)[:140]
                )
            return refs[key]

        issues = []
        projection_data = projection(rows, cite, year, issues)
        fund = investors(rows, cite, formulas, issues)
        rate_checks(
            rows,
            cite,
            formulas,
            issues,
            lambda cell, name=sheet.title: entry(items, index, name, cell, "Пустая ячейка"),
        )
        if issues or fund or projection_data:
            results.append(
                dict(sheet=sheet.title, issues=issues, fund=fund, projection=projection_data)
            )
    return dict(calc=recalculated, sections=results)
