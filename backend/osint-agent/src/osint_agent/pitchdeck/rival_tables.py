"""Read the actual cells of a comparison slide. Never zip the PDF's running text."""

from __future__ import annotations

import hashlib
import logging
import re
from collections import defaultdict

import pdfplumber

from .deck_rivals import HEADING
from .discovery import flatten
from .intro import name_key
from .layout import _lines

log = logging.getLogger(__name__)


def clean(text):
    return flatten(re.sub(r"(?<=\S)[-‐]\s*\n\s*(?=\S)", "-", text or ""))


def rectangles(page):
    """PowerPoint often paints the cells separately, without a shared grid of lines."""
    boxes = page.rects
    if not 9 <= len(boxes) <= 460:
        return
    words = page.extract_words()
    bands = defaultdict(list)
    for box in boxes:
        if 14 <= box["width"] < page.width * 0.6 and 7 <= box["height"] < page.height * 0.35:
            bands[round((box["top"] + box["bottom"]) / 6)].append(box)
    groups = []
    for _, band in sorted(bands.items()):
        if not 3 <= len(band) <= 15:
            continue
        band.sort(key=lambda b: b["x0"])
        if any(a["x1"] > b["x0"] + 1 for a, b in zip(band, band[1:])):
            continue
        if (
            not groups
            or len(groups[-1][0]) != len(band)
            or any(
                abs(a["x0"] - b["x0"]) > 4 or abs(a["x1"] - b["x1"]) > 4
                for a, b in zip(groups[-1][0], band)
            )
        ):
            groups.append([])
        groups[-1].append(band)
    for group in groups:
        if len(group) < 3:
            continue
        table = []
        for band in group:
            row = []
            for box in band:
                cells = [
                    w
                    for w in words
                    if box["x0"] <= (w["x0"] + w["x1"]) / 2 < box["x1"]
                    and box["top"] <= (w["top"] + w["bottom"]) / 2 < box["bottom"]
                ]
                row.append(
                    clean("\n".join(" ".join(w["text"] for w in line) for line in _lines(cells)))
                )
            table.append(row)
        yield table


def brand(s):
    return re.sub(r"^(ооо|зао|оао|ао|пао|ип|гк|нпо) ", "", name_key(s.split(",")[0]))


def comparison(grid, own, peers):
    if not 3 <= len(grid) <= 32 or not 3 <= len(grid[0]) <= 15:
        return
    if any(len(row) != len(grid[0]) for row in grid):
        return
    head = [clean(x) for x in grid[0][1:]]
    keys = [brand(x) for x in head]
    if not all(keys) or len(set(keys)) != len(keys) or any(len(x) > 96 for x in head):
        return
    own_ids = [i for i, k in enumerate(keys) if k in own]
    if len(own_ids) > 1:
        return
    matched = [i for i, k in enumerate(keys) if k in peers and i not in own_ids]
    if not own_ids and len(matched) < 2:
        return
    if not matched and not re.search(
        "параметр|характеристик|критери|parameter|feature", grid[0][0] or "", re.I
    ):
        return
    parts = []
    for row in grid[1:]:
        label = clean(row[0])
        values = [clean(x) for x in row[1:]]
        if (
            not label
            or len(label) > 110
            or len([v for v in values if v]) < 2
            or any(len(v) > 120 for v in values)
        ):
            continue
        if any(label == old["label"] for old in parts):
            return
        parts.append(dict(label=label, values=values))
    if len(parts) < 2:
        return
    return dict(names=head, own=own_ids[0] if own_ids else None, features=parts[:10])


def extract(doc, path, report, check):
    if not path or path.suffix.lower() != ".pdf" or not path.is_file():
        return []
    found = []
    peers = report.get("deck_rivals") or []
    own = {
        brand((check or {}).get("company") or ""),
        brand(
            re.sub(
                r"^\d+[. _-]+",
                "",
                path.stem if path.name == doc["name"] else doc["name"].rsplit(".", 1)[0],
            )
        ),
    }
    own.discard("")
    targets = [
        p["number"]
        for p in doc["pages"]
        if not p.get("ocr")
        and (
            HEADING.search(p["text"][:450])
            or any(r["file"] == doc["name"] and r["part"] == p["number"] for r in peers)
        )
    ]
    if not targets:
        return []
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha"]:
            return []
        with pdfplumber.open(path, pages=targets[:6]) as pdf:
            for page in pdf.pages:
                n = page.page_number
                if len(page.chars) > 15000 or len(page.edges) > 2500:
                    continue
                names = {
                    brand(x["name"]) for x in peers if x["file"] == doc["name"] and x["part"] == n
                }

                def read(tables):
                    for cells in tables:
                        if not cells or len(cells) > 32:
                            continue
                        for grid in (cells, list(zip(*cells, strict=True))):
                            if parsed := comparison(grid, own, names):
                                return parsed

                table = read(rectangles(page)) or read(t.extract() for t in page.find_tables())
                if table:
                    table["sources"] = [
                        dict(file=doc["name"], part=n, place=f"Таблица на стр. {n}")
                    ]
                    found.append(table)
                page.close()
    except Exception as exc:
        log.warning("comparison_grid_failed %s", type(exc).__name__)
    return found


def short_label(text):
    if re.search(r"расстояние между точками.+,\s*м$", text, re.I):
        return "Шаг, м"
    if re.fullmatch("количество каналов", text, re.I):
        return "Каналы"
    if re.search(r"стоимость.+\(один канал\)", text, re.I):
        return "Цена за канал"
    if re.search("описание прибора", text, re.I):
        return "Прибор"
    # A lower-case Cyrillic "с" would turn a temperature unit into seconds.
    if re.search(r"температур.*[,]\s*[°º]?[СC]$", text, re.I):
        return text.rsplit(",", 1)[0].capitalize() + ", °C"
    return text.capitalize() if text.isupper() and not re.search("[A-Z]", text) else text


def takeaways(t):
    """Only compare like-for-like cells. A range is not its lower bound."""
    from decimal import Decimal

    if t["own"] is None:
        return []
    names = [
        (s.get("publisher") or x.split(",")[0])
        for x, s in zip(t["names"], t["vendors"], strict=True)
    ]
    i = t["own"]

    def peers(cond):
        return ", ".join(name for n, name in enumerate(names) if n != i and cond(n))

    out = []
    for f in t["features"]:
        label = short_label(f["label"])
        raw = f["values"]
        if label == "Каналы" and all(re.fullmatch(r"до \d{1,4}", v, re.I) for v in raw):
            ties = peers(lambda n: raw[i] == raw[n])
            if ties:
                out.append(f"{names[i]} и {ties} поддерживают {raw[i]} каналов по данным проекта.")
        if label == "Шаг, м" and re.fullmatch(r"\d+(?:[.,]\d+)?(?: \([^)]+опци[яи]\))?", raw[i]):
            points = [x for x in raw if re.fullmatch(r"\d+(?:[.,]\d+)?", x)]
            step = raw[i].split()[0]
            larger = [
                x
                for x in dict.fromkeys(points)
                if Decimal(x.replace(",", ".")) > Decimal(step.replace(",", "."))
                and raw.count(x) >= 2
            ]
            if larger:
                v = larger[0]
                smaller = peers(
                    lambda n: (
                        n != i
                        and raw[n] in points
                        and Decimal(raw[n].replace(",", ".")) < Decimal(step.replace(",", "."))
                    )
                )
                out.append(
                    f"Шаг измерений у {names[i]} составляет {step.replace('.', ',')} м. "
                    f"У {peers(lambda n: raw[n] == v)} он равен {v} м. "
                    + (f"Меньший шаг предлагает {smaller}. " if smaller else "")
                    + "Более частые замеры сами по себе не доказывают точность прибора."
                )
        if label == "Цена за канал" and re.fullmatch(r"\d+(?: \d{3})*[-–]\d+(?: \d{3})*", raw[i]):
            a, b = map(int, re.split("[-–]", raw[i].replace(" ", "")))
            hits = peers(
                lambda n: (
                    bool(re.fullmatch(r"\d+(?: \d{3})*", raw[n]))
                    and a <= int(raw[n].replace(" ", "")) <= b
                )
            )
            if hits:
                out.append(
                    f"Цена за канал у {hits} попадает в диапазон проекта. Для выбора "
                    "нужны предложения на одинаковую комплектацию."
                )
    return out


def display(t):
    def priority(f):
        return short_label(f["label"]) not in (
            "Прибор",
            "Каналы",
            "Шаг, м",
            "Цена за канал",
        ) and not re.search("модель|продукт|цена|стоимость|model|price", f["label"], re.I)

    features = sorted(t["features"], key=priority)
    order = sorted(range(len(t["names"])), key=lambda i: i != t["own"])
    blocks = []
    for start in range(0, len(features), 4):
        fields = features[start : start + 4]
        rows = []
        for i in order:
            vendor = t["vendors"][i]
            name = t["names"][i]
            if vendor.get("publisher"):
                name = vendor["publisher"] + name[len(name.split(",")[0]) :]
            rows.append(
                dict(
                    name=name,
                    own=i == t["own"],
                    values=[x["values"][i] for x in fields],
                    sources=vendor.get("sources", []) if not start else [],
                )
            )
        blocks.append(
            dict(columns=["Участник"] + [short_label(x["label"]) for x in fields], rows=rows)
        )
    note = (
        "Условия и характеристики приведены по презентации. Ссылки на "
        "поставщиков позволяют проверить предложения."
    )
    for f in features:
        if re.search("цена|стоимость|price", f["label"], re.I) and not re.search(
            r"руб|₽|€|USD|\$|EUR|RUB|тенге|юан", " ".join([f["label"], *f["values"]]), re.I
        ):
            note += " В строке цены валюта не указана."
            break
    return dict(blocks=blocks, sources=t["sources"], note=note, insights=takeaways(t))
