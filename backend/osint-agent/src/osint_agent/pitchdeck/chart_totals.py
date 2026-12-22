"""Verify chart arithmetic independently of a slide's reading order or model output."""

import re
from collections import defaultdict
from statistics import median

from .finance_tables import _center

# Require a printed total in a short explicit caption. Never infer payment from shipment.
CAPTION = re.compile(
    r"(?i)\b(отгрузки|поставки|продажи|выпуск|производство)\b[^!?;]{0,112}?"
    r"(20\d\d)(?:\s*[-–—]\s*(20\d\d))?\s*(?:гг?\.?|год[ауы]?)?\s*[-–—:=]\s*"
    r"(\d{1,3}(?: \d{3})+|\d{1,10})\s*(тн|тонн|т|шт|единиц|ед)\b"
)


def parts(page, total):
    """Single-colour columns with distinct text labels and a common baseline."""
    if len(page.rects) > 600 or len(page.chars) > 15000:
        return
    groups = defaultdict(list)
    for r in page.rects:
        if r.get("fill") and 4 <= r["width"] <= page.width * 0.27 and r["height"] >= 4:
            groups[(round(r["bottom"]), str(r.get("non_stroking_color")))].append(r)
    words = page.extract_words()
    choices = []
    for bars in groups.values():
        if not 2 <= len(bars) <= 20:
            continue
        if max(x["width"] for x in bars) - min(x["width"] for x in bars) > 1:
            continue
        amounts = {}
        scales = []
        for bar in sorted(bars, key=_center):
            labels = [
                w
                for w in words
                if 0 < w["top"] - bar["bottom"] < 16
                and abs(_center(w) - _center(bar)) < bar["width"] * 0.48
                and re.search("[а-яёa-z]", w["text"], re.I)
            ]
            numbers = [
                w
                for w in words
                if 0 <= bar["top"] - w["bottom"] < 12
                and abs(_center(w) - _center(bar)) < bar["width"] * 0.28
                and re.fullmatch(r"[1-9]\d{0,9}", w["text"])
            ]
            if len(labels) != 1 or len(numbers) != 1:
                break
            n = int(numbers[0]["text"])
            amounts[labels[0]["text"]] = n
            scales.append(bar["height"] / n)
        if len(amounts) != len(bars) or sum(amounts.values()) != total:
            continue
        scale = median(scales)
        if all(abs(s / scale - 1) <= 0.05 for s in scales):
            choices.append(amounts)
    if len(choices) == 1:
        return choices[0]


def check(path, doc):
    import pdfplumber

    if not path.is_file() or path.suffix.lower() != ".pdf":
        return []
    candidates = []
    for page in doc["pages"][:100]:
        captions = list(CAPTION.finditer(" ".join(page["text"].split())[:10000]))
        if len(captions) == 1:
            candidates.append((page["number"], captions[0]))
    if not candidates:
        return []
    results = []
    with pdfplumber.open(str(path)) as deck:
        for index, match in candidates[:8]:
            if not 1 <= index <= len(deck.pages):
                continue
            label, start, end, value, unit = match.groups()
            total = int(value.replace(" ", ""))
            if not total or (end and end < start):
                continue
            breakdown = parts(deck.pages[index - 1], total)
            if breakdown:
                results.append(
                    dict(
                        label=label.title(),
                        period=start + ("–" + end if end else ""),
                        unit=unit,
                        total=total,
                        parts=breakdown,
                        source=dict(
                            file=doc["name"], part=index, place=f"Слайд {index}", quote=match[0]
                        ),
                    )
                )
    return results


def restates_breakdown(row, totals):
    """Use one verified breakdown, not a second model-generated reading of the same bars."""
    text = row.get("text") or ""
    if not re.search(
        r"(?i:разби[вт]|разбил|распредел[её]н)|по (?:\d+|[а-яё]+) "
        r"(?:[А-ЯЁ]{3,}|подраздел|позици|столбц|категори)",
        text,
    ):
        return False
    pages = {(s.get("file"), s.get("part")) for s in row.get("sources") or []}
    for chart in totals:
        ref = chart["source"]
        if (ref["file"], ref["part"]) not in pages:
            continue
        if re.search(r"(?<!\d)" + r"\s*".join(str(chart["total"])) + r"(?!\d)", text):
            return True
    return False


def describe(row):
    n = len(row["parts"])
    values = " + ".join(f"{x:,}".replace(",", " ") for x in row["parts"].values())
    total = f"{row['total']:,}".replace(",", " ")
    unit = "т" if row["unit"] in ("тн", "тонн") else row["unit"]
    text = f"Число позиций на графике — {n}. Сумма совпадает с итогом на слайде. "
    if n <= 6:
        text += (
            ", ".join(
                k + " — " + f"{v:,} {unit}".replace(",", " ") for k, v in row["parts"].items()
            )
            + ". "
        )
    text += f"{values} = {total} {unit}. "
    if n >= 4:
        top = sorted(row["parts"], key=row["parts"].get, reverse=True)[:2]
        share = sum(row["parts"][k] for k in top) * 100 / row["total"]
        text += (
            "На две крупнейшие позиции приходится "
            + f"{share:.1f}".replace(".", ",")
            + " % объёма на графике. "
        )
    return dict(
        title=row["label"] + " по данным проекта за " + row["period"],
        text=text + "Для сверки оплаты нужны документы покупателя.",
        sources=[row["source"]],
    )
