"""Reproducible calculations. No arithmetic delegated to the language model."""

import hashlib
import logging
import re
from decimal import Decimal
from statistics import median

import pdfplumber

from .company_memo import accounts, amount
from .discovery import flatten
from .finance_tables import _center
from .layout import _lines


def metric(label, value, reference, context, sources, topic):
    return dict(
        label=label, value=value, reference=reference, context=context, sources=sources, topic=topic
    )


def display(n):
    return f"{n:,.2f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")


def filing(y, check):
    return dict(url=y.get("url") or check.get("registry"), place=str(y["year"]))


def annual(check):
    facts = accounts(check)
    if not facts:
        return []
    current = facts[-1]
    result = []
    if current["revenue"] != "Нет данных" and current["sources"]:
        period = current["year"]
        result.append(
            metric(
                f"Выручка правообладателя за {period} год" if check.get("product_owner")
                else f"Выручка компании за {period} год",
                current["revenue"],
                "Изменение за год " + current["change"]
                if current["change"] != "Нет базы"
                else "Нет базы за предыдущий год",
                "Чистая прибыль за тот же год составляет "
                + current["profit"]
                + ". Показатели относятся ко всему юрлицу."
                if current["profit"] != "Нет данных"
                else "Данных о финансовом результате за этот год нет.",
                current["sources"],
                "finance",
            )
        )
    return result


def growth_pair(words):
    axes = [
        line
        for line in _lines(words)
        if len(line) >= 3 and all(re.fullmatch("20[0-9]{2}", w["text"]) for w in line)
    ]
    if len(axes) != 1:
        return None
    years = axes[0]
    gaps = [_center(y) - _center(x) for x, y in zip(years, years[1:])]
    if min(gaps) < 10 or max(gaps) > 1.2 * min(gaps):
        return None
    if any(int(b["text"]) != int(a["text"]) + 1 for a, b in zip(years, years[1:])):
        return None
    labels = [w for w in words if "%" in w["text"]]
    if len(labels) != len(years) - 1:
        return None
    values = {}
    for w in labels:
        if w["top"] >= years[0]["top"] or not re.fullmatch(
            r"[+−-]?\d{1,4}(?:[.,]\d+)?%", w["text"]
        ):
            return None
        index = min(range(len(years)), key=lambda i: abs(_center(years[i]) - _center(w)))
        if (
            not index
            or index in values
            or abs(_center(years[index]) - _center(w)) > median(gaps) * 0.40
        ):
            return None
        values[index] = w["text"]
    return int(years[-1]["text"]), values[len(years) - 1]


def forecast(words, check, src):
    match = growth_pair(words)
    if not match:
        return None
    year, label = match
    values = {
        int(y["year"]): y
        for y in check.get("years") or []
        if y.get("year") and y.get("revenue") is not None
    }
    if not {year, year - 1} <= values.keys():
        return None
    base, current = values[year - 1], values[year]
    if base["revenue"] <= 0 or not base.get("url") or not current.get("url"):
        return None
    actual = Decimal(str(current["revenue"]))
    prior = Decimal(str(base["revenue"]))
    rate = Decimal(label[:-1].replace(",", ".").replace("−", "-"))
    projected = prior * (1 + rate / 100)
    if projected <= 0:
        return None
    change = (actual / prior - 1) * 100
    return metric(
        f"Прогноз выручки на {year} год",
        f"{label} на графике",
        f"Изменение по отчётности {display(change)} %",
        f"Если база совпадает, {amount(prior)} × {display(1 + rate / 100)} = {amount(projected)}. "
        f"Выручка юрлица составила {amount(actual)}. "
        "Сверьте состав бизнеса и подпись последней точки графика.",
        [src, filing(base, check), filing(current, check)],
        "finance",
    )


def chart(doc, path, check):
    targets = [
        p
        for p in doc["pages"]
        if not p.get("ocr")
        and re.search("выручк", p["text"], re.I)
        and re.search("прогноз", p["text"], re.I)
        and p["text"].count("%") >= 2
        and not re.search("марж|прибыл|рентабель|затрат|расход|EBITDA", p["text"], re.I)
    ]
    prices = [
        p
        for p in doc["pages"]
        if not p.get("ocr")
        and re.search(r"конкурент|аналог", p["text"], re.I)
        and re.search(r"стоимость|цена", p["text"], re.I)
    ]
    if not (targets or prices) or not path or path.suffix.lower() != ".pdf" or not path.is_file():
        return []
    if hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha"]:
        return []
    result = []
    try:
        with pdfplumber.open(path) as pdf:
            for p in targets[:4] + prices[:4]:
                n = p["number"]
                page = pdf.pages[n - 1]
                if len(page.chars) > 12000:
                    continue
                src = dict(
                    file=doc["name"],
                    part=n,
                    place=f"График на стр. {n}",
                    quote=flatten(p["text"])[:650],
                )
                if p in targets:
                    if (check.get("product_owner") or check.get("maker")
                            or check.get("official_role") == "service"):
                        continue
                    if item := forecast(page.extract_words(), check, src):
                        result.append(item)
                else:
                    src["place"] = f"Таблица на стр. {n}"
                    if item := price_range(page.extract_words(), check.get("company") or "", src):
                        result.append(item)
    except Exception as exc:
        logging.getLogger(__name__).warning("forecast_parse_failed %s", type(exc).__name__)
    return result


NUM = r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{1,12})"


def market_check(page, src):
    # Recompute a count × price only when the unit occurs on both lines.
    rows = [flatten(s) for s in page.splitlines() if s.strip()]

    def one(pattern):
        hits = [m for t in rows if (m := re.search(pattern, t, re.I))]
        return hits[0] if len(hits) == 1 else None

    count = one(
        r"(?:^|[^\d.,])"
        + NUM
        + r" (стади|этап|процедур|постав|объект|установ|измерен|заказ|операци|исследован)"
        r"\w*.*(?:ежегодно|в год)"
    )
    if not count:
        return []
    price = one(
        r"(?:стоимость|цена|тариф).{0,55}?(?:одн\w*|1|за) "
        + count[2]
        + r"\w*\s*[-–—:=]*\s*"
        + NUM
        + r" (?:руб|₽)"
    )
    size = one(r"(?:объ[её]м рынка|рынок).{0,32}?[-–—:=] +" + NUM + r" млн\.? (?:руб|₽)")
    if not price or not size:
        return []
    n, p, m = (int("".join(x[1].split())) for x in (count, price, size))
    if n * p != m * 1000000 or m <= 0:
        return []
    out = [
        metric(
            "Расчёт рынка снизу",
            f"{display(m)} млн ₽ в год",
            f"{display(n)} × {amount(p)}",
            "Это расчёт команды при продаже услуги на каждую единицу работ. "
            "Нужно проверить число доступных заказов и цену по заключённым договорам.",
            [src],
            "market",
        )
    ]
    out[0]["calculation"] = "volume"
    share = one(
        r"(?:планируемая|целевая) доля.{0,14}?(\d{1,3}) ?%[ (]+" + NUM + r" млн\.? (?:руб|₽)"
    )
    if (
        share
        and 0 < int(share[1]) <= 100
        and int(share[1]) * m == 100 * int(share[2].replace(" ", ""))
    ):
        tasks = Decimal(n) * int(share[1]) / 100
        out.append(
            metric(
                "Цель команды",
                share[1] + " % рынка",
                f"{share[2]} млн ₽ в год",
                f"При той же цене потребуется оплатить {display(tasks)} единиц работ за год. "
                "Сверьте цель с производственными возможностями и подписанными заказами.",
                [src],
                "traction",
            )
        )
    return out


def stated_metrics(page, src):
    # A range asserted for a submarket is not a forecast of the project's sales.
    text = flatten(page)
    bands = list(
        re.finditer(
            r"(?:оценка|объ[её]м) (?:целевого|потенциального|доступного) рынка "
            r"([а-яёa-z ,()\-]{3,88}?) (?:составляет|[=:–—-]) "
            r"((?:до )?(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?) "
            r"(?:млн|млрд)\.? (?:руб|₽))",
            text,
            re.I,
        )
    )
    result = []
    if len(bands) == 1:
        m = bands[0]
        if 0 < Decimal(m[3].replace(",", ".")) < Decimal(m[4].replace(",", ".")):
            result.append(
                metric(
                    "Оценка сегмента",
                    m[2],
                    m[1].capitalize(),
                    "Оценка авторов. Сверьте год, число покупателей и долю доступных заказов.",
                    [dict(src, quote=m[0])],
                    "market",
                )
            )
    # Read a contiguous breakdown with one named, percentage-valued category per line.
    lines = [flatten(s) for s in page.splitlines() if s.strip()]
    titles = [
        i
        for i, t in enumerate(lines)
        if re.fullmatch(
            r"(?:структура (?:доходов|выручки|продаж)|потоки (?:поступления )?доход[а-я]*)[:.]?",
            t,
            re.I,
        )
    ]
    if len(titles) != 1:
        return result
    values = {}
    header = titles[0]
    for line in lines[header + 1 :]:
        hit = re.fullmatch(r"([^\d%]{4,104}) (\d{1,2}) ?%", line)
        if not hit or hit[1] in values:
            return result
        values[hit[1]] = int(hit[2])
    if len(values) >= 3 and 99 <= sum(values.values()) <= 101:
        top = sorted(values, key=values.get, reverse=True)[:2]
        a, b = top
        ref = dict(src, quote=" ".join(lines[header:]))
        result.append(
            metric(
                "Два крупнейших направления",
                f"{values[a] + values[b]} %",
                f"{values[a]} % + {values[b]} %",
                f"{a} и {b[0].lower() + b[1:]}. Доли указала команда. "
                "Сверьте период и суммы с продажами по направлениям.",
                [ref],
                "finance",
            )
        )
    return result


def calculate(docs, path, check):
    rows = annual(check)
    if docs:
        rows += chart(docs[0], path, check)
    for doc in docs:
        for page in doc["pages"]:
            if page.get("ocr") or len(page["text"]) > 9000:
                continue
            n = page["number"]
            src = dict(
                file=doc["name"], part=n, place=f"Стр. {n}", quote=flatten(page["text"])[:700]
            )
            rows += market_check(page["text"], src)
            rows += stated_metrics(page["text"], src)
    return rows[:6]


def price_range(words, company, src):
    """Align the company's own heading and a range printed on two lines.
    Never attribute adjacent vendor columns or invent a currency for a bare number."""
    name = [x for x in re.findall(r"[а-яёa-z0-9]+", company.lower()) if len(x) >= 5]
    headers = [w for w in words if w["text"].lower().strip('«»,."') in name]
    label = [w for w in words if w["text"].lower() in {"стоимость", "цена"}]
    if len(headers) != 1 or len(label) != 1 or headers[0]["top"] >= label[0]["top"]:
        return None
    h = headers[0]
    cells = [
        w
        for w in words
        if abs(w["top"] - label[0]["top"]) <= 1.5 * (w["bottom"] - w["top"])
        and abs(_center(h) - _center(w)) < max(38, h["x1"] - h["x0"]) * 0.65
    ]
    rows = _lines(cells)
    if len(rows) != 2:
        return None
    values = []
    for line in rows:
        if abs((line[0]["x0"] + line[-1]["x1"]) / 2 - _center(h)) > 9:
            return None
        values.append(" ".join(w["text"] for w in line))
    match = re.fullmatch(NUM + r"\s*[−–—-]\s*" + NUM, " ".join(values))
    if not match or int(match[1].replace(" ", "")) >= int(match[2].replace(" ", "")):
        return None
    return metric(
        "Цена по таблице команды",
        match[1] + "–" + match[2],
        h["text"],
        "Диапазон в колонке компании. Сверьте валюту, единицу поставки, комплектацию "
        "и срок действия цен в предложениях поставщиков.",
        [src],
        "business",
    )
