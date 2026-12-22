"""Dated observations for the investor, projected identically in all report formats."""

import re
from collections import defaultdict
from decimal import Decimal

from . import discovery
from .intro import name_key

SCALE = {"тыс": 1000, "млн": 10**6, "млрд": 10**9}
MONEY = re.compile(
    r"(?:прогноз\s+|план\s+)?(выручка|выручки|чистая прибыль|чистой прибыли)"
    r"[, ]+\s*(тыс|млн|млрд)\.?\s*руб\.?",
    re.I,
)
TONS = {"тыс.тн", "тыстн", "тыс.тонн", "тыстонн", "тыс.т", "тыст"}


def pct(x):
    return f"{x:.1f}".replace(".", ",") + " %"


def source(a):
    return dict(place=f"Отчётность за {a['year']} год", url=a["url"])


def actual(chart, check, end):
    """Match only an entire entity's exact line, period, denomination and taxpayer ID."""
    inn = (check.get("profile") or {}).get("inn")
    if not inn or chart.get("scope_ids") != [inn] or chart.get("collective"):
        return
    label = MONEY.fullmatch(chart["label"].strip())
    if not label:
        return
    year = next((x for x in check.get("years", []) if str(x.get("year")) == end), None)
    if not year or not discovery.source_url(year.get("url") or ""):
        return
    value = year.get("net_profit" if "прибыл" in label[1].lower() else "revenue")
    if value is None:
        return
    plan = Decimal(chart["values"][end]) * SCALE[label[2].lower()]
    if plan <= 0:
        return
    delta = (Decimal(str(value)) / plan - 1) * 100
    return (
        f"По отчётности за {end} год — {value:,.0f} ₽. ".replace(",", " ")
        + f"Отклонение от плана {delta:+.1f} %.".replace(".", ",", 1),
        source(year),
    )


def bars(field, check):
    by_page = defaultdict(list)
    for row in field["charts"]:
        by_page[(row["source"]["file"], row["source"]["part"])].append(row)
    for rows in by_page.values():
        for row in rows:
            yr = row.get("year")
            v = row["values"]
            end = max(v)
            if not yr or int(end) <= yr:
                continue
            base = max((y for y in v if int(y) < yr), default=None)
            label = row["label"]
            unit = " тыс. т" if row.get("unit") in TONS else ""
            if (not unit and not MONEY.fullmatch(label)) or len(label) > 150:
                continue
            if unit and re.search(r"%|руб|шт\b|валют|долл", label, re.I):
                continue
            title = re.sub(r"(?i),?\s*тыс\.?\s*(тн|тонн|т)\.?$", "", label)
            if field.get("brand") and name_key(title) == name_key(field["brand"]):
                # A brand in a legend alone does not establish a measure or a territory.
                continue
            if row.get("region") and row["region"] not in title:
                title += f" в {row['region']}"

            def amount(year, values=v, unit=unit):
                return values[year].replace(".", ",") + unit

            ref = f"{base} год · {amount(base)}" if base else f"Презентация {yr} года"
            sources = [row["source"]]
            market = bool(re.search(r"рын[а-яё]*", title, re.I))
            text = (
                f"Оценка из презентации {yr} года. Нужны данные рынка за {end} год."
                if market
                else f"План {yr} года. Исполнение требует проверки."
            )
            if result := actual(row, check, end):
                text, extra = result
                sources.append(extra)
            elif unit and "продаж" in title.lower():
                text = f"План {yr} года. Для проверки нужны отгрузки за {end} год в тоннах."
            yield dict(
                label=title,
                value=f"{'Прогноз' if market else 'План'} на {end} год · {amount(end)}",
                reference=ref,
                context=text,
                sources=sources,
            )


def margin(check):
    years = {
        int(r["year"]): r
        for r in check.get("years") or []
        if r.get("year") and discovery.source_url(r.get("url") or "")
    }
    if not years:
        return
    yr = max(years)
    if yr - 1 not in years:
        return
    a, b = years[yr - 1], years[yr]
    if any((row.get("revenue") or 0) <= 0 or row.get("net_profit") is None for row in (a, b)):
        return
    x, y = [100 * r["net_profit"] / r["revenue"] for r in (a, b)]
    context = "Доля чистой прибыли в выручке юрлица."
    if abs(y - x) >= 0.1:
        verb = "снизилась" if y < x else "выросла"
        context = (
            f"Доля чистой прибыли в выручке {verb} на {abs(y - x):.1f}".replace(".", ",")
            + " процентного пункта. Расчёт по юрлицу в целом."
        )
    return dict(
        label="Чистая рентабельность юрлица",
        value=f"{yr} год · {pct(y)}",
        reference=f"{yr - 1} год · {pct(x)}",
        context=context,
        sources=[source(a), source(b)],
    )


def director(data, field, check):
    inn = (check.get("profile") or {}).get("inn")
    now = [
        x
        for x in (data.get("officers") or {}).get(inn, [])
        if re.search("генеральн|руководитель|^директор$", x["role"], re.I)
    ]
    if not now or len(now) != 1 or len(field["directors"]) != 1 or not check.get("registry"):
        return
    then = field["directors"][0]
    if not then.get("year"):
        return
    old = set(name_key(then["name"]).split())
    new = set(name_key(now[0]["name"]).split())
    if old <= new or new <= old:
        return
    return dict(
        title="Кто руководит компанией",
        text=(
            f"В презентации {then['year']} года {then['name']} указан как генеральный директор. "
            f"В реестре руководителем {check['company']} указан {now[0]['name']}. "
            "Уточните, кто сейчас отвечает за проект и вправе подписать соглашение."
        ),
        sources=[then["source"], dict(url=check["registry"], place="Чеко")],
    )


def competitor_notes(studies, chapter):
    active = {row["domain"]: row for row in chapter.get("alternatives", [])}
    for row in (studies.get("peers") or {}).get("named", []):
        ref = row["candidate"]
        name = ref["name"]
        sources = [ref]
        hits = row["matched"]
        best = next(
            (
                x
                for x in hits
                if x["domain"] in active
                and active[x["domain"]]["pairs"]["product"][1]["url"] == x["source"]["url"]
            ),
            None,
        )
        if offer := row.get("offering"):
            sources.append(offer["source"])
            text = offer["text"].rstrip(".") + ". "
            text += (
                "Совпадения и различия приведены в сравнении поставщиков."
                if best and best["source"]["url"] == offer["source"]["url"]
                else "Для оценки взаимозаменяемости нужны требования заказчика и условия поставки."
            )
        elif best:
            peer = active[best["domain"]]
            sources.append(best["source"])
            text = (
                f"Команда сравнивает продукт с {name}. В материалах {best['domain']} есть "
                "упоминание этого названия. Оценка предложения ниже относится к продукту "
                f"«{peer['name']}»."
            )
        elif hits:
            sources.append(hits[0]["source"])
            title = discovery.flatten(hits[0]["source"].get("place") or "")
            domain = hits[0]["domain"]
            caption = f" «{title}»" if 5 < len(title) < 100 and title != domain else ""
            text = (
                f"Марка из презентации упоминается в материале{caption} на {domain}. "
                "Для прямого сравнения нужны характеристики изделия и условия поставки "
                "одному типу покупателей."
            )
        else:
            text = (
                f"В презентации указан {name}. Публичные материалы из выборки не позволили "
                "сопоставить предложения. Уточните модель и условия поставки."
            )
        yield dict(title=name, text=text, sources=sources, deck_candidate=name)


def attach(data, memo, studies):
    field = data["field_review"]
    check = data.get("company_check") or {}
    chapters = {c["id"]: c for c in memo["chapters"]}
    metrics = list(bars(field, check))[:6]
    if row := margin(check):
        metrics.insert(0, row)
    memo["metrics"] = [*metrics, *memo["metrics"]]
    if "team" in chapters and (item := director(data, field, check)):
        chapters["team"]["lines"].insert(0, item)
    if "market" in chapters:
        market = chapters["market"]
        market["lines"].extend(competitor_notes(studies, market))
    if "product" in chapters:
        for record in field.get("protocols", [])[:2]:
            text = f"Протокол испытаний № {record['number']} от {record['date']} года. "
            if record["settings"]:
                hours, temp = record["settings"]
                text += f"На скане указаны условия испытания — {hours} ч при {temp} °C. "
            text += "Для проверки результата нужны полный протокол и критерии приёмки."
            chapters["product"]["lines"].append(
                dict(title="Что видно на скане испытаний", text=text, sources=[record["source"]])
            )
