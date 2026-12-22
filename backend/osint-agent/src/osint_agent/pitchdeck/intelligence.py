"""Build a reproducible market snapshot from scoped public evidence and the original PDF."""

import json
import logging
import re
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pdfplumber

from ..research import deep
from .layout import _lines
from .project_form import fingerprint

LIBRARY = json.loads(Path(__file__).with_name("industry_sources.json").read_text("utf8"))
VERSION = fingerprint(["market-1", LIBRARY])
AXES = ("product", "buyers", "region", "business")
NAMES = ("продукт", "покупатели", "география", "бизнес-модель")
YEAR = re.compile(r"\b20\d\d\b")
QUANTITY = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(млрд|млн|тыс|%|billion|million|тысяч[аи]?|шт\b|единиц|руб|₽)", re.I
)


def domain(url):
    try:
        p = urlsplit(url or "")
        if p.scheme in ("https", "http") and p.hostname and not p.username and not p.password:
            return p.hostname.removeprefix("www.")
    except ValueError:
        pass
    return ""


def reference(url, label=""):
    return {"url": url, "place": label or domain(url)}


def sector(profile):
    # A short label such as «эвакуация» is ambiguous without the second language.
    for entry in LIBRARY["sectors"]:
        if all((profile.get(k) or "").strip().casefold() in entry[k] for k in ("ru", "en")):
            return entry
    return {}


def number(n, digits=2):
    return f"{n:,.{digits}f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")


def measure(m):
    unit, value = m["unit"], m["value"]
    prefix = "Более " if m.get("lower") else ""
    joiner = "" if unit == "%" else " "
    title = prefix + number(value) + joiner + unit
    forecast = ""
    if m.get("forecast") and value > 0 and m["end"] > m["period"]:
        span = m["end"] - m["period"]
        ratio = m["forecast"] / value
        growth = number((ratio - 1) * 100, 1)
        rate = number((ratio ** (1 / span) - 1) * 100)
        forecast = (
            f"Прогноз на {m['end']} год — {number(m['forecast'])} {unit}. "
            f"Расчёт по прогнозу за весь период — {growth}%, в среднем за год — {rate}%."
        )
    return dict(
        title=title,
        label=m["label"],
        context=f"{m['kind']} · {m['period']}",
        note=m["note"],
        forecast=forecast,
        sources=[reference(m["url"], m["source"])],
    )


def public_metrics(rows, known=()):
    """Group repeated figures for display only. Never average across sources or units."""
    seen = set()
    for row in rows:
        quote = " ".join((row.get("quote") or "").split())
        url = row.get("url")
        if not quote or not domain(url) or url in known:
            continue
        years = tuple(YEAR.findall(quote))
        matches = QUANTITY.findall(quote)
        if not years or not matches:
            continue
        # Keep distinct territories, periods, forecast types and dimensions separate.
        forecast = bool(
            re.search(r"прогноз|ожида|к 20\d\d|forecast|projected|to reach|by 20\d\d", quote, re.I)
        )
        region = re.search(r"росси\w*|\bрф\b|миров\w*|global|worldwide", quote, re.I)
        area = (
            ("Россия" if region.group().lower().startswith(("росси", "рф")) else "Мир")
            if region
            else ""
        )
        key = (
            area or domain(url),
            forecast,
            years,
            tuple((n.replace(",", "."), unit.casefold()) for n, unit in matches),
            tuple(re.findall(r"руб|долл|евро|USD|₽|\$|€", quote, re.I)),
            quote.casefold(),
        )
        if key in seen:
            continue
        seen.add(key)
        yield dict(
            title="Фрагмент прогноза" if forecast else "Показатель из источника",
            context=area,
            label=quote,
            note="Проверьте границы рынка, период и методику.",
            sources=[reference(url)],
        )


def profiles(entry, subject):
    """Match evidence about offers, never a hand-written list of company pairs."""
    offers = entry.get("offers", [])
    for a in offers:
        if domain(a["url"]) != subject:
            continue
        for b in offers:
            if not domain(b["url"]) or domain(b["url"]) == subject:
                continue
            if a["product"] != b["product"] or a["feature"] != b["feature"]:
                continue
            values = {k: a[k] for k in AXES if a.get(k) and a[k] == b[k]}
            sources = []
            for x in (a, b):
                sources.append(reference(x["url"], x["name"]))
                if x.get("more"):
                    sources.append(reference(x["more"], x["name"] + " · подробнее"))
            yield dict(
                name=b["name"],
                domain=domain(b["url"]),
                values=values,
                detail=f"{a['name']} — {a['example']}. {b['name']} — {b['example']}. "
                f"Общий признак — {a['feature']}.",
                sources=sources,
                basis="Сравнение отраслевых источников",
            )


def matched(row, subject):
    fit = row.get("fit") or {}
    candidate = domain(row.get("url"))
    if not candidate or candidate == subject or not fit.get("reviewed"):
        return
    axes = fit.get("axes") or {}
    values = {}
    sources = []
    for key in AXES:
        axis = axes.get(key) or {}
        left, right = axis.get("subject") or {}, axis.get("candidate") or {}
        if axis.get("state") == "different":
            return
        if axis.get("state") != "match" or not left.get("value"):
            continue
        if not all(
            x.get("quote") and domain(x.get("url")) == host
            for x, host in ((left, subject), (right, candidate))
        ):
            continue
        values[key] = left["value"]
        for x in (left, right):
            ref = reference(x["url"])
            if ref not in sources:
                sources.append(ref)
    if "product" not in values or "buyers" not in values:
        return
    safe = fit.get("audited") and not fit.get("indexed_subject") and fit.get("kind") == "direct"
    return dict(
        name=row.get("label") or candidate,
        domain=candidate,
        values=values,
        detail=axes["product"]["candidate"]["quote"],
        sources=sources,
        basis="Автоматическая сверка сайтов",
        needs_review=not safe,
    )


def rivals(v, entry):
    subject = domain("https://" + (v["profile"].get("domain") or ""))
    if not subject or v.get("from_cache"):
        return []
    found = {}
    for x in v.get("competitor", []):
        item = matched(x, subject)
        if item:
            found[item["domain"]] = item
    for item in profiles(entry, subject):
        found_fit = next(
            (
                x.get("fit") or {}
                for x in v.get("competitor", [])
                if domain(x.get("url")) == item["domain"]
            ),
            {},
        )
        if any(
            a.get("state") == "different"
            or a.get("reason") in ("review", "duplicate", "facilities")
            for a in found_fit.get("axes", {}).values()
        ):
            item["needs_review"] = True
        found[item["domain"]] = item
    for item in found.values():
        unknown = [label for k, label in zip(AXES, NAMES, strict=True) if k not in item["values"]]
        item["probable"] = not unknown and not item.get("needs_review")
        item["gap"] = (
            "Не совпали или не подтверждены — " + ", ".join(unknown) + "."
            if unknown
            else (
                "Требуется повторная проверка источников."
                if item.get("needs_review")
                else "Совпали четыре признака."
            )
        )
    return sorted(found.values(), key=lambda x: (not x["probable"], -len(x["values"])))


def quantity_table(words):
    """Read only a named volume column. Reject ambiguous layouts or truncated rows."""
    lines = _lines(words)
    for i, line in enumerate(lines):
        headers = [w["text"].lower() for w in line]
        if "количество" not in headers or "штук" not in headers:
            continue
        j = headers.index("количество")
        if (
            j == 0
            or headers[j - 1] not in ("название", "поставщик", "бренд", "компания")
            or headers[j + 1 : j + 3] not in (["штук", "объем"], ["штук", "объём"])
        ):
            continue
        first, start, end = (line[n]["x0"] - 3 for n in (j - 1, j, j + 2))
        rows = {}
        for cells in lines[i + 1 :]:
            label = " ".join(w["text"] for w in cells if first <= w["x0"] < start)
            digits = " ".join(w["text"] for w in cells if start <= w["x0"] < end)
            if not label and not digits:
                continue
            if label.startswith(("www.", "http")):
                break
            if (
                not re.fullmatch(r"\d{1,3}(?: \d{3})+|\d+", digits)
                or not re.search("[а-яa-z]", label, re.I)
                or label in rows
                or re.match("итого|всего|прочие", label, re.I)
                or len(digits) > 18
            ):
                return {}
            rows[label] = int(digits.replace(" ", ""))
        if len(rows) >= 4 and sum(rows.values()):
            return rows
    return {}


def local_sample(folder, rec):
    nums = [
        s["number"]
        for s in rec["result"]["slides"]
        if re.search(r"количество\s+штук", s.get("text") or "", re.I)
    ]
    if not nums or not (folder / "deck.pdf").is_file():
        return
    try:
        with pdfplumber.open(folder / "deck.pdf", pages=nums[:6]) as pdf:
            for page in pdf.pages:
                rows = quantity_table(page.extract_words())
                if not rows:
                    continue
                total = sum(rows.values())
                largest = sorted(rows, key=rows.get, reverse=True)[:3]
                top = sum(rows[k] for k in largest)
                return dict(
                    title=f"{number(total)} шт.",
                    label="Поставщики в презентации",
                    context=f"Заявление проекта · строк в таблице — {len(rows)}",
                    note=f"{', '.join(largest)} вместе дают {number(top)} из {number(total)} шт. "
                    f"Это {number(100 * top / total, 1)}% выборки. "
                    "Начните сравнение с этих поставщиков. Для доли рынка нужны период и охват.",
                    breakdown=[f"{label} — {number(n)}" for label, n in rows.items()],
                    sources=[
                        dict(
                            file=rec["filename"],
                            part=page.page_number,
                            place=f"Страница {page.page_number}",
                        )
                    ],
                )
    except Exception as exc:
        logging.getLogger(__name__).warning("market_table_failed: %s", type(exc).__name__)


def same_estimate(text, m):
    """Match a syndicated estimate by region, amount, unit and year, not publication count."""
    if not isinstance(m["period"], int) or str(m["period"]) not in YEAR.findall(text):
        return False
    value = re.escape(str(m["value"])).replace(r"\.", r"[.,]")
    return (
        m["kind"] == "Оценка рынка"
        and m["unit"] == "млрд руб."
        and deep.market_region({"quote": text}) == "RU"
        and bool(re.search(rf"(?<![\d.,]){value}\s+млрд\s+руб", text, re.I))
    )


def normalized_rows(v):
    """Remove title-only pages and redundant search hits already linked in the snapshot."""
    entry = sector(v.get("profile") or {})
    observed = set()
    for row in v.get("market", []) + v.get("library", []):
        text = row.get("quote") or ""
        if not text or not domain(row.get("url")):
            continue
        if entry and not QUANTITY.search(text):
            continue
        if any(
            same_estimate(text, m) and row["url"] != m["url"] for m in entry.get("measures", [])
        ):
            continue
        key = " ".join(text.lower().split())
        if key in observed:
            continue
        observed.add(key)
        yield row


def measured(rows, profile, known):
    """Only dated, unambiguous statistics for the active product. No currency conversion."""
    items = []
    remaining = []
    for row in rows:
        quote = row["quote"]
        if row["url"] in known:
            continue
        production = re.fullmatch(r"(.+?) · (20\d\d) год · (\d+(?:\.\d+)?) Тысяча рублей", quote)
        if production and domain(row["url"]) == "rosstat.gov.ru":
            if production[1].casefold() == profile["ru"].casefold():
                items.append(
                    dict(
                        title=number(float(production[3]) / 1000, 3) + " млн руб.",
                        context="Россия · выпуск за " + production[2] + " год",
                        label=production[1],
                        sources=[reference(row["url"], "Росстат · таблица выпуска")],
                        note="Стоимость выпуска не показывает долю импорта и продажи. "
                        "Для расчёта нужны данные внешней торговли и изменение запасов.",
                        breakdown=[
                            production[3] + " тыс. руб. ÷ 1 000, округлено до тысячной млн руб."
                        ],
                    )
                )
                continue
        if (
            deep.money_claim(dict(kind="market", date=None, quote=quote), date.today().year)
            and re.search(r"\b(?:market|рынок|рынка|рынке)\b", quote, re.I)
            and not re.search(
                r"by 20\d\d|to reach|достигнет|к 20\d\d|свыше|более|over |exceed", quote, re.I
            )
        ):
            value = deep.AMOUNT.search(quote)[0].strip()
            area = "Россия" if deep.market_region(row) == "RU" else "Мир"
            items.append(
                dict(
                    title=value,
                    label=profile["ru"],
                    context=f"{area} · {YEAR.search(quote)[0]} · оценка из поиска",
                    note="Проверьте, включает ли оценка весь рынок или только отдельный продукт.",
                    breakdown=[quote],
                    sources=[reference(row["url"])],
                )
            )
        else:
            remaining.append(row)
    return items, remaining


def in_scope(f, page, entry):
    """Choose the product before ranking figures by date, including multi-product decks."""
    statement = f["label"] + " " + f["quote"]
    # Require the claim itself to specify the product. A bare regional label can
    # inherit the subject only from the same slide, never from another page.
    generic = re.fullmatch(
        r"\s*(?:мировой рынок|глобальный рынок|global market)\s*[-—:]?\s*"
        r"[$₽\d.,\s]+(?:млн|млрд|million|billion)\.?\s*",
        f["quote"],
        re.I,
    )
    text = page.get("text", "") if generic else statement
    return any(
        deep.relevance(SimpleNamespace(ru=name, en=""), text) == 1
        for name in entry["ru"] + entry["en"]
    )


def contrasts(rec, entry):
    """Same currency and geography only. A scope mismatch is never a measured decline."""
    slides = {s["number"]: s for s in rec["result"]["slides"]}
    for m in entry.get("measures", []):
        if m["kind"] != "Оценка рынка":
            continue
        area = "RU" if m["label"].startswith("Россия") else "global"
        currency = "RUB" if "руб." in m["unit"] else "USD"
        candidates = []
        for f in rec["result"].get("facts", []):
            if (
                f.get("metric") != "market_size"
                or not f.get("value_in_text")
                or f.get("verdict") != "correct"
                or f.get("unit_kind") != currency
                or f.get("amount_high") is not None
                or not f.get("amount")
                or f.get("slide") not in slides
                or not f.get("quote")
                or not re.search(r"рын(?:ок|ка)|market", f.get("label", ""), re.I)
                or deep.market_region({"quote": f["label"]}) != area
                or not in_scope(f, slides[f["slide"]], entry)
            ):
                continue
            candidates.append(f)
        if not candidates:
            continue
        fact = max(candidates, key=lambda f: max(f.get("years") or [0]))
        period = ", ".join(str(y) for y in fact.get("years", [])) or "год не указан"
        note = (
            f"{fact['label']} — {fact['value_raw']} {fact.get('unit_raw', '')} ({period}). "
            f"Внешняя оценка за {m['period']} год — {number(m['value'])} {m['unit'].rstrip('.')}. "
        )
        details = [fact["quote"]]
        for other in rec["result"]["facts"]:
            if (
                other is not fact
                and other.get("metric") == "market_size"
                and other.get("slide") == fact["slide"]
                and fact.get("years")
                and other.get("years") == fact["years"]
                and other.get("unit_kind") == currency
                and other.get("verdict") == "correct"
                and other.get("value_in_text")
                and other.get("quote")
                and other.get("amount_high") is None
                and re.search(r"интеграц|с установкой|с монтажом", other["quote"], re.I)
                and deep.market_region({"quote": other["quote"]}) in (None, area)
                and re.search(r"только изделия|без монтаж|без интеграц", fact["quote"], re.I)
                and set(re.findall(r"\b\w{5}", other["quote"].lower()))
                & set(re.findall(r"\b\w{5}", fact["quote"].lower()))
                - {"рынка", "оцени", "объем", "объём"}
            ):
                note += f"Отдельно в документе указано — {other['quote']} "
                details.append(other["quote"])
                break
        if fact.get("needs_review"):
            note += "Сверьте распознанную сумму с изображением. "
        note += "Сначала сверьте период и состав рынка. По этим цифрам нельзя судить о динамике."
        yield dict(
            title="Сверка с презентацией",
            label=m["label"],
            context="Требуется проверка",
            note=note,
            breakdown=details,
            sources=[
                dict(file=rec["filename"], part=fact["slide"], place=f"Страница {fact['slide']}"),
                reference(m["url"], m["source"]),
            ],
        )


def snapshot(folder, rec):
    v = rec.get("verification") or {}
    profile = v.get("profile") or {}
    if not profile.get("ru") or v.get("from_cache"):
        return {}
    entry = sector(profile)
    metrics = [measure(m) for m in entry.get("measures", [])]
    known = {m["url"] for m in entry.get("measures", [])}
    parsed, remaining = measured(normalized_rows(v), profile, known)
    metrics.extend(parsed)
    metrics.extend(contrasts(rec, entry))
    auto = list(public_metrics(remaining))
    sample = local_sample(folder, rec)
    if sample:
        metrics.append(sample)
    return dict(
        topic=profile["ru"],
        metrics=metrics,
        additional=auto[:10],
        checked=LIBRARY["checked"] if entry else "",
        rivals=rivals(v, entry),
        check=entry.get("check", "Сверьте цены, спецификацию и условия покупки у поставщиков."),
    )
