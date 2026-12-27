"""Keep stored Excel results separate from a read-only, isolated Calc pass."""

import re
from collections import Counter, defaultdict
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import openpyxl

from ..editorial import for_reader
from . import finance_scenarios
from . import reconcile as rec

VERSION = "audit-7"
# Review thresholds, not a sector benchmark or a valuation.
GROWTH = Decimal("0.5")
MARGIN = Decimal("0.4")
LOWER = Decimal("0.2")
CENT = Decimal("0.01")
MAX_CELLS = 500000
MAX_SAMPLES = 60
LABELS = {
    "assets": ("итого активы", "итого активов", "всего активов", "total assets"),
    "liabilities": (
        "итого капитал и обязательства",
        "итого пассивы",
        "итого пассивов",
        "итого обязательства и капитал",
        "total liabilities and equity",
    ),
    "cash": (
        "денежные средства",
        "денежные средства и денежные эквиваленты",
        "cash and cash equivalents",
    ),
    "net": ("чистая прибыль", "чистая прибыль (убыток)", "net income"),
    "begin": (
        "денежные средства на начало периода",
        "остаток денежных средств на начало периода",
        "начальный остаток денежных средств",
        "opening cash",
    ),
    "end": (
        "денежные средства на конец периода",
        "остаток денежных средств на конец периода",
        "конечный остаток денежных средств",
        "closing cash",
    ),
    "flow": ("чистый денежный поток", "чистое изменение денежных средств", "net cash flow"),
    "operating": ("операционный денежный поток", "денежный поток от операционной деятельности"),
    "investing": ("инвестиционный денежный поток", "денежный поток от инвестиционной деятельности"),
    "financing": ("финансовый денежный поток", "денежный поток от финансовой деятельности"),
    "ebt": ("ebt", "прибыль до налогообложения"),
    "tax": ("налог на прибыль", "расход по налогу на прибыль"),
}
ALIASES = {s: k for k, variants in LABELS.items() for s in variants}
TESTS = {
    "balance": ("Активы равны сумме капитала и обязательств", ("bs.assets", "bs.liabilities")),
    "closing": ("Остаток денег в балансе и отчёте о движении денег", ("bs.cash", "cf.end")),
    "income": ("Чистая прибыль в отчётах о прибыли и движении денег", ("pl.net", "cf.net")),
    "roll": (
        "Остаток на конец равен начальному остатку плюс чистый поток",
        ("cf.end", "cf.begin", "cf.flow"),
    ),
    "flows": (
        "Чистый поток равен сумме трёх видов денежных потоков",
        ("cf.flow", "cf.operating", "cf.investing", "cf.financing"),
    ),
}


def entry(items, index, sheet, cell, quote, **extra):
    items.append(
        dict(
            file=index,
            sheet=sheet,
            cell=cell,
            place=f"{sheet}!{cell}",
            quote=quote,
            role="model",
            audit_only=True,
            **extra,
        )
    )
    return len(items) - 1


def scan_formulas(data, book, index, items, cache):
    """Sparse traversal includes shared formulas and cells outside the summary windows."""
    counts = Counter()
    refs = defaultdict(list)
    global_names = {k.casefold(): v.attr_text or "" for k, v in book.defined_names.items()}
    sheets = {s.casefold() for s in book.sheetnames}
    expressions = {}
    with ZipFile(BytesIO(data)) as archive:
        for ws in book.worksheets:
            names = global_names | {
                k.casefold(): v.attr_text or "" for k, v in ws.defined_names.items()
            }
            with archive.open(ws._worksheet_path) as xml:
                for _, node in ET.iterparse(xml, events=("end",)):
                    if node.tag.endswith("}row"):
                        node.clear()
                    if not node.tag.endswith("}c"):
                        continue
                    counts["cells"] += 1
                    if counts["cells"] > MAX_CELLS:
                        raise ValueError("limit")
                    f = node.find("{*}f")
                    cached = node.findtext("{*}v", "")
                    err = cached if node.get("t") == "e" else ""
                    if f is None and not err:
                        continue
                    formula = re.sub(r'"(?:[^"]|"")*"', '""', f.text or "") if f is not None else ""
                    if f is not None:
                        counts["formulas"] += 1
                        if node.get("r"):
                            kind = node.get("t", "n")
                            num = float(cached) if kind == "n" and cached else None
                            cache[(ws.title, node.get("r"))] = (num, kind, formula[:1024])
                    definition = names.get(formula.removeprefix("=").casefold(), "")
                    formula = definition or formula
                    external = re.search(r"\[\d+\][^!]*!", formula)
                    missing = any(
                        (a or b).replace("''", "'").casefold() not in sheets
                        for a, b in re.findall(
                            r"(?:'((?:[^']|'')+)'|([\w.]+))!\$?[A-Za-z]{1,3}\$?\d+", formula
                        )
                        if ":" not in a and "[" not in a
                    )
                    problem = None
                    if "#REF!" in formula.upper() or (missing and not external):
                        problem = "broken"
                    elif err:
                        problem = "error"
                    elif not cached and f is not None and node.get("t") != "str":
                        problem = "uncached"
                    if external:
                        counts["external"] += 1
                    if problem:
                        counts[problem] += 1
                    for typ in ([problem] if problem else []) + (["external"] if external else []):
                        if len(refs[typ]) >= MAX_SAMPLES:
                            continue
                        info = {
                            "broken": "Неверная ссылка в формуле или имени Excel",
                            "error": "Ошибка в сохранённом результате",
                            "uncached": "Нет сохранённого результата формулы",
                            "external": "Ссылка на другую книгу. Внешний файл не запрашивался.",
                        }[typ]
                        if definition:
                            info += " (именованный диапазон)"
                        if err:
                            info += " " + err[:24]
                        loc = node.get("r")
                        if loc:
                            if typ in ("broken", "error") and len(formula) < 4096:
                                expressions[len(items)] = formula
                            refs[typ].append(entry(items, index, ws.title, loc, info, issue=typ))
    # Connect cached errors only to referenced errors. Never evaluate formulas.
    for i, expression in expressions.items():
        if items[i]["issue"] != "error":
            continue
        links = []
        for match in re.finditer(
            r"(?<![!\w.:])([A-Z]{1,3}[1-9]\d{0,6}(?::[A-Z]{1,3}[1-9]\d{0,6})?)(?![\w.(])",
            expression.replace("$", "").upper(),
        ):
            x, y, u, v = openpyxl.utils.range_boundaries(match[1])
            for j in expressions:
                if i == j or items[j]["sheet"] != items[i]["sheet"]:
                    continue
                row, col = openpyxl.utils.coordinate_to_tuple(items[j]["cell"])
                if x <= col <= u and y <= row <= v and j not in links:
                    links.append(j)
        items[i]["dependencies"] = links[:10]
    return dict(file=index, totals=dict(counts), samples=dict(refs))


def reporting_period(value):
    s = rec.clean(value)
    if y := rec.year(s):
        return y
    if m := re.fullmatch(r"q([1-4])['’ -]?(20\d\d)", s):
        return f"{m[2]} Q{m[1]}"
    if m := re.fullmatch(r"([1-4])\s*кв\.?\s*(20\d\d)", s):
        return f"{m[2]} Q{m[1]}"
    return None


def schedule(ws, errors):
    """Use a unique statement, unit, period and row. Do not mix alternative scenarios."""
    rows = list(ws.iter_rows(max_row=200, max_col=64))
    for row in rows:
        if not any(
            re.search(r"срок окупаемости|payback period", rec.clean(c.value)) for c in row[:10]
        ):
            continue
        for c in row:
            if c.value and getattr(c, "coordinate", None) in errors:
                ref = errors[c.coordinate]
                ref["impact"] = "payback"
                ref["quote"] = "Срок окупаемости. " + ref["quote"]
    heading = " ".join(rec.clean(c.value) for row in rows[:6] for c in row[:6])
    alias = rec.clean(ws.title)
    if (
        alias in ("cfs", "cf", "оддс", "ддс", "cash flow")
        or "отчет о движении денежных средств" in heading
    ):
        block = "cf"
    elif alias in ("bs", "баланс", "balance sheet") or "бухгалтерский баланс" in heading:
        block = "bs"
    elif alias in ("pl", "p&l", "опиу", "офр", "опу") or re.search(
        "отчет о (прибылях|финансовых результатах)", heading
    ):
        block = "pl"
    else:
        return {}
    found = defaultdict(list)
    for n, row in enumerate(rows):
        label = next((c for c in row[:10] if rec.clean(c.value) in ALIASES), None)
        if not label:
            continue
        units = {rec.scale(c.value) for c in row[:10] if re.fullmatch(rec.UNIT, rec.clean(c.value))}
        if len(units) != 1:
            continue
        header = next(
            (
                h
                for h in range(n - 1, -1, -1)
                if any(reporting_period(c.value) for c in rows[h][label.column :])
                and any(
                    rec.clean(c.value)
                    in ("ед. изм.", "ед.изм.", "ед.", "единица измерения", "период", "год")
                    for c in rows[h][:10]
                )
            ),
            None,
        )
        if header is None:
            continue
        key = block + "." + ALIASES[rec.clean(label.value)]
        for col, c in enumerate(row):
            t = reporting_period(rows[header][col].value)
            if not t or type(c.value) not in (int, float) or "%" in c.number_format:
                continue
            scaled = re.search(r"[0#](,+)(?=[^0#]*$)", c.number_format.split(";")[0])
            multiplier = next(iter(units)) / (Decimal(1000) ** (len(scaled[1]) if scaled else 0))
            value = rec.num(c.value) * multiplier
            status = rec.kind(rows[header][col].value)
            if status == "budget" and header:
                status = rec.kind(rows[header - 1][col].value)
            found[(t, status, key)].append((ws.title, c.coordinate, str(label.value), value))
    return {k: v[0] for k, v in found.items() if len(v) == 1}


def tie_out(book, index, items, skip):
    found = defaultdict(dict)
    seen = set()
    for ws in book.worksheets:
        if ws.sheet_state != "visible" or ws.title in skip:
            continue
        errors = {
            r["cell"]: r
            for r in items
            if r["sheet"] == ws.title
            and r["file"] == index
            and r.get("issue") in ("error", "broken")
        }
        for (t, status, key), data in schedule(ws, errors).items():
            uid = t, status, key
            if uid in seen:
                found[(t, status)].pop(key, None)
            else:
                found[(t, status)][key] = data
            seen.add(uid)
    result = []
    for rule, (title, require) in TESTS.items():
        checks = []
        for (t, status), row in sorted(found.items()):
            if not all(k in row for k in require):
                continue
            cells = [row[k] for k in require]
            left = cells[0][-1]
            right = sum(c[-1] for c in cells[1:])
            delta = abs(left - right)
            # Ignore binary round-off. Flag small gaps separately from significant ones.
            level = (
                "ok"
                if delta < CENT
                else "small"
                if delta < max(1, max(abs(left), abs(right)) * Decimal("0.0001"))
                else "gap"
            )
            refs = []
            for sheet, cell, name, value in cells:
                amount = str(value.quantize(CENT))
                refs.append(
                    entry(items, index, sheet, cell, f"{name}, {t}, {amount} ₽", rubles=amount)
                )
            checks.append(
                dict(period=t, status=status, level=level, refs=refs, gap=str(delta.quantize(CENT)))
            )
        result.append(dict(file=index, rule=rule, title=title, checks=checks))
    return result


def signals(state):
    """Ratios only compare like-for-like annual series and never assert a forecast is false."""
    items = state["items"]
    out = []

    def add(code, when, ratio, refs):
        out.append(
            dict(
                code=code,
                period=when,
                percent=str((ratio * 100).quantize(Decimal("0.1"))),
                refs=refs,
            )
        )

    # A higher alternative is a scenario risk, not proof it will be missed.
    for g in state["groups"]:
        if g["metric"] != "revenue" or g["result"] != "versions":
            continue
        a, b = g["pair"]
        high, low = (Decimal(items[i]["rubles"]) for i in [a, b])
        if low > 0 and (high - low) / low >= LOWER:
            add("range", g["period"], (high - low) / low, [a, b])
    model = defaultdict(dict)
    for i, r in enumerate(items):
        if r.get("role") != "model" or r.get("metric") not in {"revenue", "ebitda"}:
            continue
        if not re.fullmatch(r"20\d\d", r["period"]):
            continue
        key = (r["file"], r["sheet"])
        model[key].setdefault((r["metric"], int(r["period"])), []).append(i)
    for data in model.values():
        for (metric, y), ids in sorted(data.items()):
            if metric != "revenue" or len(ids) != 1:
                continue
            i = ids[0]
            current = Decimal(items[i]["rubles"])
            if current <= 0 or items[i]["status"] != "forecast":
                continue
            for other, year, limit, code in (
                ("revenue", y - 1, GROWTH, "growth"),
                ("ebitda", y, MARGIN, "margin"),
            ):
                prev = data.get((other, year), [])
                if len(prev) != 1:
                    continue
                j = prev[0]
                base = Decimal(items[j]["rubles"])
                if base <= 0:
                    continue
                if code == "margin" and items[j]["status"] != "forecast":
                    continue
                ratio = current / base - 1 if code == "growth" else base / current
                if ratio >= limit:
                    add(code, str(y), ratio, [i, j])
    return out


def calculate(state, files):
    items = []
    books = []
    checks = []
    warnings = []
    for idx, data in files:
        if Path(state["files"][idx]["name"]).suffix.lower() != ".xlsx":
            continue
        skip = {
            state["items"][i]["sheet"] for i in state["alerts"] if state["items"][i]["file"] == idx
        }
        start = len(items)
        try:
            book = openpyxl.load_workbook(
                BytesIO(data), read_only=True, data_only=True, keep_links=False
            )
            try:
                if len(book.worksheets) > 50:
                    raise ValueError("limit")
                cache = {}
                stats = scan_formulas(data, book, idx, items, cache)
                results = tie_out(book, idx, items, skip)

                extra = len(items)
                try:
                    stats["deep"] = finance_scenarios.analyze(
                        book, data, idx, cache, items, skip, entry, reporting_period
                    )
                except Exception:
                    del items[extra:]
                    stats["deep"] = {"status": "failed"}
            finally:
                book.close()
        except Exception:
            del items[start:]
            warnings.append(idx)
            continue
        books.append(stats)
        checks.extend(results)
    return dict(
        version=VERSION,
        books=books,
        checks=checks,
        signals=signals(state),
        refs=items,
        warnings=warnings,
    )


def money(value):
    return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " ₽"


def findings(state, audit):
    """Only derived numbers and fixed vocabulary enter the local model."""
    rows = []

    def add(code, title, fact, refs=(), original=()):
        rows.append(
            dict(code=code, title=title, fact=fact, refs=list(refs), original=list(original))
        )

    for book in audit["books"]:
        for section in book.get("deep", {}).get("sections", []):
            for issue in section["issues"]:
                if issue["code"] == "exit":
                    add(
                        "exit",
                        "Дата выхода фонда",
                        f"В подписи указан конец {issue['year']} года. "
                        f"В графике последняя выплата стоит на {issue['date']}. "
                        "Дата получения денег может отличаться от даты сделки.",
                        issue["refs"],
                    )
                elif issue["code"] == "blank":
                    add(
                        "blank",
                        "База для изменения ставки",
                        "В нескольких формулах расчёта ставки есть ссылка на пустую ячейку. "
                        "На этом же листе указана ставка для денежных потоков.",
                        issue["refs"],
                    )
        samples = book["samples"]
        errors = samples.get("broken", []) + samples.get("error", [])
        impact = [i for i in errors if audit["refs"][i].get("impact") == "payback"]
        if impact:
            chain = impact[:1]
            while len(chain) < 4:
                next_ref = next(
                    (
                        ref
                        for ref in audit["refs"][chain[-1]].get("dependencies", [])
                        if ref not in chain
                    ),
                    None,
                )
                if next_ref is None:
                    break
                chain.append(next_ref)
            add(
                "payback",
                "Срок окупаемости",
                (
                    "Срок окупаемости не рассчитан. Формулы ведут к повреждённой ссылке."
                    if len(chain) > 1 and audit["refs"][chain[-1]]["issue"] == "broken"
                    else "В строке срока окупаемости Excel возвращает ошибку."
                ),
                chain,
            )
        elif errors:
            add(
                "formula",
                "Ошибки Excel",
                "В книге есть ошибки в ссылках или результатах. Проверяем влияние на итоги.",
                errors[:3],
            )
        if samples.get("external"):
            add(
                "external",
                "Связи с другими книгами",
                "Формулы ссылаются на другую книгу. Актуальность сумм неизвестна.",
                samples["external"][:3],
            )
        if samples.get("uncached"):
            add(
                "cache",
                "Результаты формул",
                "У части формул нет сохранённого результата. Эти суммы пропущены.",
                samples["uncached"][:3],
            )
    for group in audit["checks"]:
        gaps = [r for r in group["checks"] if r["level"] != "ok"]
        if gaps:
            row = max(gaps, key=lambda x: Decimal(x["gap"]))
            label = {
                "closing": "Остатки денег в балансе и отчёте о движении денег",
                "balance": "Активы и пассивы",
                "roll": "Изменение денег за период",
                "flows": "Состав денежного потока",
                "income": "Чистая прибыль в двух формах",
            }[group["rule"]]
            kind = {
                "actual": "факт",
                "forecast": "прогноз",
                "estimate": "оценка",
                "budget": "статус не указан",
            }[row["status"]]
            scale = "Небольшое расхождение" if row["level"] == "small" else "Расхождение"
            add(
                "small" if row["level"] == "small" else "tie",
                label,
                f"{row['period']}, {kind}. {scale} на {money(row['gap'])}.",
                row["refs"],
            )
    for kind in ("conflict", "internal"):
        groups = [
            g
            for g in state["groups"]
            if g["result"] == kind
            and g["metric"] in rec.METRICS
            and re.fullmatch(r"20\d\d", g["period"])
        ]
        if groups:
            group = max(groups, key=lambda g: Decimal(g["gap"]))
            name = rec.METRICS[group["metric"]][0]
            place = "в одном файле" if kind == "internal" else "в разных документах"
            add(
                kind,
                "Разные суммы " + place,
                f"{name} за {group['period']} год. Разница {money(group['gap'])}.",
                original=group["pair"],
            )
    for code, title in [
        ("range", "Версии выручки"),
        ("growth", "Рост выручки"),
        ("margin", "Рентабельность по EBITDA"),
    ]:
        candidates = [
            q
            for q in audit["signals"]
            if q["code"] == code and re.fullmatch(r"20\d\d", q["period"])
        ]
        if not candidates:
            continue
        row = max(
            candidates,
            key=lambda x: (
                Decimal(state["items"][x["refs"][0]]["rubles"])
                - Decimal(state["items"][x["refs"][1]]["rubles"])
                if code == "range"
                else Decimal(x["percent"])
            ),
        )
        values = [Decimal(state["items"][i]["rubles"]) for i in row["refs"]]
        amounts = [money(v) for v in values]
        pct = row["percent"].replace(".", ",") + " %"
        fact = {
            "range": (
                f"В одной версии {amounts[0]}, в другой {amounts[1]}. "
                f"Разница {money(abs(values[0] - values[1]))} "
                f"({pct} от меньшей суммы)."
            ),
            "growth": f"В модели выручка растёт на {pct} к предыдущему году.",
            "margin": f"В прогнозе отношение EBITDA к выручке достигает {pct}.",
        }[code]
        add(code, title, row["period"] + " год. " + fact, original=row["refs"])
    priority = [
        "payback",
        "formula",
        "conflict",
        "tie",
        "range",
        "blank",
        "exit",
        "internal",
        "growth",
        "margin",
        "small",
        "cache",
        "external",
    ]
    return sorted(rows, key=lambda x: priority.index(x["code"]))


def opinion_request(rows):
    props = {}
    lines = []
    for i, row in enumerate(rows):
        key = "point" + str(i)
        lines.append(key + " " + row["title"] + ". " + row["fact"])
        props[key] = {
            "type": "object",
            "properties": {k: {"type": "string"} for k in ("impact", "question")},
            "required": ["impact", "question"],
            "additionalProperties": False,
        }
    prompt = """Вы финансовый аналитик фонда. Пишите по-русски кратко, простыми словами.
Для каждого пункта укажите impact (как этот пункт влияет на конкретный расчёт,
одно короткое предложение) и question (какие документы или допущения запросить у команды).
Не начинайте ответы одинаково. Не пишите «Перед использованием». Не пересказывайте факт.
Объясните смысл проверки. Например, покажите, от чего зависит выбор рабочего сценария.
Вопрос должен дополнять пояснение. Запросите конкретные строки, сроки или расчёты.
Вопрос сформулируйте с вопросительным знаком. Пишите конкретно и кратко.
Нет данных об отрасли, аналогах и средних значениях. Сравнение с ними запрещено.
Не оценивайте привлекательность проекта, доверие к расчётам и возможность инвестировать.
Не повторяйте сам факт. Исключите все числа, даты, имена, ссылки, файлы и адреса ячеек.
Используйте только данные своего пункта. Причины неизвестны. Не выдумывайте причину.
Не утверждайте, что прогноз завышен, занижен или недостижим.
Разные версии прогнозов могут отражать разные сценарии. Спросите, какую версию утвердили.
Для роста спросите об объёмах и ценах, для рентабельности о затратах.
Для ошибок в формулах спросите о результате пересчёта и восстановленных ссылках.
Для небольшой разницы укажите, как сверить значения до округления.
Для расхождений внутри книги попросите сверить исходные строки показателя.
Разница значений сама по себе не доказывает ошибку в данных или формуле.
Не делайте выводов о модели в целом. Используйте названия форм только из условия.
Ответьте строго по схеме JSON.\n""" + "\n".join(lines)
    return for_reader(prompt), {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def validate_note(item, fact):
    if not isinstance(item, dict) or set(item) != {"impact", "question"}:
        raise ValueError("schema")
    for value in item.values():
        # A question may repeat the exact year of its own evidence, never another number.
        if isinstance(value, str):
            for year in re.findall(r"\b20\d\d\b", fact):
                value = re.sub(rf"\b{year}(?=\s+год(?:у|а)?\b)", "", value)

        if (
            not isinstance(value, str)
            or not 10 <= len(value) <= 450
            or re.search(
                r"\d|https?|[@<>]|завышен|занижен|недостижим|плат[её]жн\w* баланс|всей модели",
                value,
                re.I,
            )
        ):
            raise ValueError("unverified")
    if re.search(
        r"отрасл|рынк|инвестиц|невозможн|доверие|средн[ие]|аналог|конкурент|"
        r"(?:указыва\w* на|подтвержда\w*|доказыва\w*) ошибк",
        item["impact"],
        re.I,
    ):
        raise ValueError("unsupported")
    if not item["question"].strip().endswith("?") and not re.search(
        r"сверьте|укажите|проверьте|покажите|просьба|предоставьте|уточните",
        item["question"],
        re.I,
    ):
        raise ValueError("question")
    return item


async def opinion(client, rows, saved=None):
    if not (await client.health())["model_installed"]:
        raise ValueError("unavailable")
    accepted = list(saved or [None] * len(rows))
    for attempt in range(2):
        missing = [i for i, note in enumerate(accepted) if note is None]
        if not missing:
            break
        prompt, schema = opinion_request([rows[i] for i in missing])
        if attempt:
            prompt += "\nУточнение. Для impact дайте только конкретное действие для сверки. "
            prompt += "Не делайте внешних сравнений. Для question задайте прямой вопрос без цифр."
        try:
            result = await client.chat_json(prompt, schema=schema, max_tokens=1600)
        except Exception:
            if not any(accepted):
                raise
            break
        for key, i in zip(schema["required"], missing, strict=True):
            try:
                accepted[i] = validate_note(result.get(key), rows[i]["fact"])
            except ValueError:
                continue
    if not any(accepted):
        raise ValueError("unverified")
    return accepted
