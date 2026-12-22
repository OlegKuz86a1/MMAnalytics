"""Local-only context from the uploaded file and checks on names in its legends."""

import asyncio
import re

from . import chart_evidence, deck_images, team_search
from .deck_rivals import HEADING
from .intro import name_key

LEGEND = re.compile(
    r"(?im)^\s*([\w.-]{3,37}(?:[ \t]+[\w.-]{3,37}){1,6})[ \t]+(?:другие|прочие|others?)\s*$"
)
ROLE = re.compile(
    r"(?m)^\s*([А-ЯЁ][а-яё-]{1,34}(?:\s+[А-ЯЁ][а-яё-]{1,34}){1,2})\s*,?\s+"
    r"(?i:генеральный директор|гендиректор|CEO)\b"
)


def peers(docs, existing, brand):
    found = {}
    own = name_key(brand)
    seen = {}
    for doc in docs:
        for page in doc["pages"]:
            text = page["text"]
            n = page["number"]
            seen[(doc["name"], n)] = text
            if not own or not HEADING.search(text):
                continue
            for match in LEGEND.finditer(text):
                tokens = match[1].split()
                if own not in map(name_key, tokens):
                    continue
                for item in tokens:
                    k = name_key(item)
                    if k and k != own and item[0].isupper() and item.isalpha():
                        found.setdefault(
                            k, dict(name=item, file=doc["name"], part=n, place=f"Слайд {n}")
                        )
    for row in existing:
        k = name_key(row["name"])
        if not k or k == own:
            continue
        text = seen.get((row.get("file"), row.get("part")), "")
        if own and (
            k.startswith(own + " ")
            or re.search(
                r"(?<!\w)" + re.escape(own) + r"[ \t]+" + re.escape(row["name"]) + r"(?!\w)",
                text,
                re.I,
            )
        ):
            continue
        found.setdefault(k, row)
    return list(found.values())[:12]


def scan(path, doc, primary):
    images = deck_images.read(path.parent) if primary and path else {}
    out = chart_evidence.chart_data(path, doc, images)
    for chart in out["charts"]:
        page = next(p for p in doc["pages"] if p["number"] == chart["source"]["part"])
        text = " ".join(page["text"].split())
        chart["scope_ids"] = sorted(set(re.findall(r"(?i)\bИНН\s*[:№]?\s*(\d{10})\b", text)))
        chart["collective"] = bool(re.search(r"(?i)\b(гк|группа компаний|консолидир)", text))
        region = re.findall(r"(?i)\bрын\w*\s+(?:[а-яa-z-]+\s+){0,4}в (России|США|РФ)\b", text)
        if region and len(set(region)) == 1:
            chart["region"] = region[0]
    out["directors"] = []
    for page in doc["pages"]:
        if not re.search(r"команд|руководств|management|team", page["text"], re.I):
            continue
        for match in ROLE.finditer(page["text"]):
            n = page["number"]
            out["directors"].append(
                dict(
                    name=" ".join(match[1].split()),
                    source=dict(
                        file=doc["name"], part=n, place=f"Слайд {n}", quote=match[0].strip()
                    ),
                )
            )
    if primary:
        out["brand"] = team_search.brand_hint(dict(slides=doc["pages"], _images=images))
    return out


async def read(docs, paths):
    from . import discovery

    out = dict(charts=[], tables=[], schedule=[], protocols=[], directors=[], skipped=0)
    for i, (doc, path) in enumerate(zip(docs, paths)):
        if not doc.get("pages") or not path or path.suffix.lower() != ".pdf":
            continue
        item = await discovery.limited(
            asyncio.to_thread, scan, path, doc, i == 0, seconds=125 if i == 0 else 20
        )
        if not item:
            out["skipped"] += 1
            continue
        if not i:
            out.update(year=item.get("year"), brand=item.get("brand"))
        for key in ("charts", "tables", "protocols", "schedule", "directors"):
            out[key].extend(dict(row, year=item.get("year")) for row in item[key][:12])
    return out


def evidence(review):
    for row in review.get("charts", []):
        values = " · ".join(f"{year} — {v}" for year, v in row["values"].items())
        label = row["label"]
        info = f"Презентация {row.get('year') or ''}. Значения графика «{label}»"
        if row.get("unit"):
            info += " (" + row["unit"] + ")"
        if row.get("year") and int(max(row["values"])) > row["year"]:
            info += ". После даты презентации дан план"
        yield info + ". " + values, row["source"]
    for row in review.get("protocols", []):
        text = f"Скан в презентации. Протокол испытаний № {row['number']} от {row['date']}."
        if row["settings"]:
            h, t = row["settings"]
            text += f" Условия испытания по распознанному тексту — {h} ч при {t} °C."
        yield text, row["source"]
    for row in review.get("tables", []):
        yield "Таблица из презентации. " + row["text"], row["source"]
    for row in review.get("schedule", []):
        yield "Изображение плана. Распознанный текст требует сверки. " + row["text"], row["source"]
