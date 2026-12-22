"""Comparable periods, units and scopes. Attribution travels with the calculation."""

import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from . import dated_findings as dated
from . import discovery as d
from .intro import name_key

PRICE = re.compile(
    r"(?P<currency>[$€₽])\s*(?P<value>\d{1,3}(?: \d{3})+|\d+)\s*/\s*(?P<unit>[а-яёa-z]{1,9})"
    r"\s*[-–—,]?\s*на\s*(?P=currency)\s*(?P<difference>\d{1,3}(?: \d{3})+|\d+)"
    r"\s*/\s*(?P=unit)\s+(?P<side>выше|ниже|дороже|дешевле)\b",
    re.I,
)


def number(n):
    return f"{n:,}".replace(",", " ")


def pct(n):
    return f"{n:.1f}".replace(".", ",") + " %"


def premium(text):
    matches = list(PRICE.finditer(d.flatten(text)))
    if len(matches) != 1:
        return
    m = matches[0]
    value, diff = [int(m[k].replace(" ", "")) for k in ("value", "difference")]
    high = m["side"].lower() in {"выше", "дороже"}
    base = value - diff if high else value + diff
    if min(value, diff, base) <= 0:
        return
    unit = m["currency"] + "/" + m["unit"]
    symbol = "−" if high else "+"
    explanation = "Надбавка к ориентиру" if high else "Скидка к ориентиру"
    return (
        f"Цена из презентации — {number(value)} {unit}. "
        f"Из указанной разницы следует ориентир {number(value)} {symbol} {number(diff)} = "
        f"{number(base)} {unit}. "
        f"{explanation} — {pct(100 * diff / base)}. "
        "Это расчёт по заявлению команды. Для проверки нужны предложения на одинаковую "
        "партию и дату."
        + (
            f" Покупка оправдает надбавку при экономии не менее {number(diff)} {unit} за срок "
            "эксплуатации с учётом перехода."
            if high
            else ""
        )
    )


def implied(field):
    groups = defaultdict(list)
    for chart in field.get("charts", []):
        ref = chart["source"]
        if chart.get("region") and chart.get("year") and chart.get("unit") in dated.TONS:
            groups[ref["file"], ref["part"], chart["region"], chart["year"]].append(chart)
    for (_, _, region, when), group in groups.items():
        numerator = [
            c
            for c in group
            if "продаж" in c["label"].lower()
            and field.get("brand")
            and name_key(field["brand"]) in name_key(c["label"]).split()
        ]
        denominator = [c for c in group if re.search(r"\bрынк", c["label"], re.I)]
        if len(numerator) != 1 or len(denominator) != 1:
            continue
        sales, market = numerator[0], denominator[0]
        if sales == market or sales["unit"] != market["unit"]:
            continue
        if type(when) is not int:
            continue
        years = {
            y
            for y in set(sales["values"]) & set(market["values"])
            if re.fullmatch(r"[12]\d{3}", str(y))
        }
        past = max((x for x in years if int(x) < when), default=None)
        future = max((x for x in years if int(x) > when), default=None)
        if not past or not future:
            continue
        try:
            a, b, c, e = (
                Decimal(row["values"][yr]) for yr in (past, future) for row in (sales, market)
            )
        except (InvalidOperation, TypeError):
            continue
        if not all(x.is_finite() for x in (a, b, c, e)) or not 0 < a <= b or not 0 < c <= e:
            continue
        return dict(
            title="Какую долю предполагает план",
            text=(
                f"При одинаковых границах рынка и продаж в {region} доля за {past} год по "
                "графику — "
                f"{a} / {b} = {pct(100 * a / b)}. План на {future} год подразумевал {c} / {e} "
                f"= {pct(100 * c / e)}. "
                "Оба объёма указаны в тысячах тонн. Исполнение плана нужно проверить по "
                "фактическим отгрузкам и размеру рынка."
            ),
            sources=[sales["source"]]
            if market["source"] == sales["source"]
            else [sales["source"], market["source"]],
            status="Сценарий по графику",
            checks={
                "1": (
                    f"На графике авторы сравнивают рынок и свои продажи в {region}. Оба "
                    "показателя даны в тысячах тонн."
                ),
                "2": (
                    f"За {past} год авторы указывают {b} тыс. т. На {future} год они "
                    f"прогнозировали {e} тыс. т."
                ),
                "4": (
                    f"Для доли {pct(100 * c / e)} при таком размере рынка требовалось продать "
                    f"{c} тыс. т. Исполнение плана нужно сверить."
                ),
            },
        )


def earnings(check):
    years = {
        int(x["year"]): x
        for x in check.get("years", [])
        if str(x.get("year", "")).isdigit() and d.source_url(x.get("url") or "")
    }
    if not years:
        return
    year = max(years)
    if year - 1 not in years:
        return
    a, b = years[year - 1], years[year]
    if any(
        not isinstance(x.get(key), (int, float))
        for x in (a, b)
        for key in ("net_profit", "revenue")
    ):
        return
    if min(a["net_profit"], a["revenue"], b["revenue"]) <= 0:
        return
    change = 100 * (b["net_profit"] / a["net_profit"] - 1)
    sales = 100 * (b["revenue"] / a["revenue"] - 1)
    if abs(change - sales) < 5 or not change or not sales:
        return
    effect = "снижения" if change < 0 else "роста"
    return dict(
        title="Почему важно разделить результаты компании и продукта",
        text=(
            f"За {year} год выручка юрлица {'снизилась' if sales < 0 else 'выросла'} на "
            f"{pct(abs(sales))}, "
            f"чистая прибыль {'снизилась' if change < 0 else 'выросла'} на {pct(abs(change))}. "
            f"Причину {effect} прибыли нельзя установить по двум строкам отчётности. "
            "Для оценки продукта нужны его валовая прибыль, объём продаж и доля разовых расходов."
        ),
        sources=[dated.source(a), dated.source(b)],
        status="Расчёт по отчётности",
    )


def calculations(data):
    out = {}
    if result := implied(data.get("field_review") or {}):
        out["market"] = result
    if result := earnings(data.get("company_check") or {}):
        out["finance"] = result
    for entry in (data.get("claim_check") or {}).get("items", []):
        source = next((x for x in entry.get("refs", []) if x.get("file") and x.get("quote")), None)
        if source and (text := premium(source["quote"])):
            out["business"] = dict(
                title="Цена относительно альтернативы",
                text=text,
                sources=[source],
                status="Расчёт по заявлению команды",
            )
            break
    return out


# Parse adjacent series only if both samples and percentages are explicitly
# labelled. The difference is descriptive; the study design is not inferred.
GROUP = re.compile(
    r"(?P<metric>[А-ЯЁ][а-яё -]{5,58}?)\s+на\s+(?P<n>[1-9]\d{0,6})\s+"
    r"(?P<object>[а-яёА-ЯЁ-]{4,26})\s+(?P<group>(?:без|с|после|до)\s+[^—–,.%\n]{2,57}?)\s*"
    r"[–—-]\s*(?P<value>\d{1,3}(?:[.,]\d{1,2})?)\s*%"
)


def paired_sample(docs):
    for doc in docs[:5]:
        for page in doc["pages"][:90]:
            text = d.flatten(page["text"])
            hits = list(GROUP.finditer(text))
            if len(hits) != 2:
                continue
            a, b = hits
            if (
                a["object"] != b["object"]
                or a["metric"] != b["metric"]
                or a["group"] == b["group"]
                or b.start() - a.end() > 110
                or any(float(x["value"].replace(",", ".")) > 100 for x in hits)
            ):
                continue
            start = max(0, a.start() - 415)
            ref = dict(
                file=doc["name"],
                part=page["number"],
                place=f"Слайд {page['number']}",
                quote=text[start : b.end()],
            )
            regions = []
            for x in hits:
                matches = re.findall(
                    r"\b" + x["n"] + r"\s+\w+\s+(от\s+[а-яё]{3,18})\s*[-–—]",
                    text[start : a.start()],
                    re.I,
                )
                if len(matches) == 1:
                    regions.append(matches[0])
            limit = "Для оценки причин нужны условия сравнения групп и длительность наблюдения."
            if len(set(regions)) == 2:
                limit = (
                    f"Первую группу разместили {regions[0]}, вторую — {regions[1]}. "
                    "Места установки различались. Нельзя приписать всю разницу продукту без "
                    "сравнения в одинаковых условиях."
                )
            return dict(
                title="Что измеряли в двух группах",
                text=(
                    f"{a['metric']} на {a['n']} {a['object']} {a['group']} — {a['value']} %, "
                    f"на {b['n']} {b['object']} {b['group']} — {b['value']} %. {limit}"
                ),
                sources=[ref],
                status="Сравнение по данным проекта",
                checks={
                    "3": (
                        f"Авторы сравнили две группы по показателю «{a['metric'].lower()}». {limit}"
                    )
                },
            )


def funding(docs):
    for doc in docs[:4]:
        for page in doc["pages"][:80]:
            lines = [d.flatten(t) for t in page["text"].splitlines() if t.strip()]
            if not lines or not re.fullmatch(
                r"(?:цели привлечения инвестиций|расходование инвестиций|на что нужны "
                r"инвестиции|использование средств раунда)[: ]*",
                lines[0],
                re.I,
            ):
                continue
            body = d.flatten(
                " ".join(
                    t
                    for t in lines[1:]
                    if not re.search(r"\d\d[./]\d\d[./]\d{4}", t) and not t.isdecimal()
                )
            )
            if (
                not 30 <= len(body) <= 390
                or d.BAD.search(body)
                or any(t in body for t in ("@", "://"))
            ):
                continue
            if re.search(r"руб|млн|₽|%|млрд|доллар|тыс\.|[$€]", body, re.I):
                continue
            points = re.split(
                r"\s+(?=Внедрение |Разработка |Закупка |Завершение |Расширение |Открытие |"
                r"Увеличение |Выход |Запуск |Наём )",
                body,
            )
            if not 2 <= len(points) <= 6:
                continue
            quote = ". ".join(p.rstrip(" .•–-") for p in points).rstrip(".") + "."
            ref = dict(
                file=doc["name"],
                part=page["number"],
                place=f"Слайд {page['number']}",
                quote=d.flatten(page["text"]),
            )
            return dict(
                title="На что команда планирует направить деньги",
                text=quote
                + (
                    " Для первого транша нужны смета по направлениям, срок и результат, "
                    "который можно принять по документам."
                ),
                status="Цели из презентации",
                sources=[ref],
                checks={
                    "2": (
                        "На этом слайде указаны направления расходов. Для проверки суммы "
                        "нужен бюджет по каждому направлению."
                    )
                },
            )
