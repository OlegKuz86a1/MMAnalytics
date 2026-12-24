"""Generate review tasks offline. All inferred spans are drafts, even with valid checksums."""

import hashlib
import os
import re
import sys
from collections import Counter
from pathlib import Path

from osint_agent.connectors.egrul import validate_inn
from osint_agent.pitchdeck.entities import extract_entities, valid_ogrn
from osint_agent.pitchdeck.intro import LEGAL
from osint_agent.pitchdeck.models import Slide

from prepare import read, save

LABELS = [
    "организация",
    "бренд",
    "продукт",
    "человек",
    "должность",
    "город",
    "домен",
    "ИНН",
    "ОГРН",
]
ROLES = [
    "не указана",
    "заявитель",
    "получатель инвестиций",
    "разработчик",
    "правообладатель",
    "группа компаний",
    "участник группы",
    "клиент",
    "партнёр",
    "конкурент",
    "инвестор",
    "прошлый работодатель",
    "руководитель",
    "основатель",
    "сотрудник",
    "другая",
]
JOB = re.compile(
    r"\b(?:(?:(?:генеральный|исполнительный|управляющий|коммерческий|технический|финансовый) )?директор(?: по (?:развитию|продажам|маркетингу))?|CEO|CTO|CIO|COO|CFO|руководитель (?:проекта|НИОКР)|основатель|сооснователь)\b",
    re.IGNORECASE,
)
DOMAIN = re.compile(
    r"(?<![\w.-])(?:www\.)?([a-z0-9][a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:ru|com|net|org|io|рф|tech|ai|su|co|kz|by))(?![\w-])",
    re.IGNORECASE,
)
IGNORE = {
    "gmail.com",
    "yandex.ru",
    "ya.ru",
    "mail.ru",
    "bk.ru",
    "inbox.ru",
    "icloud.com",
    "outlook.com",
}
TEAM = re.compile(
    "команд|основател|руководител|директор|\\bCEO\\b|\\bteam\\b", re.IGNORECASE
)
CONTACT = re.compile(
    "контакт|спасибо за внимание|связаться|контакты|thank you|contact", re.IGNORECASE
)
OTHER = re.compile(
    "сравнени|клиент|заказчик|партн[её]р|конкурент|аналог", re.IGNORECASE
)


def join_words(words):
    text = ""
    pos = []
    prev = None
    for word, box, line in words:
        if prev is not None:
            text += " " if prev == line else "\n"
        pos.append((len(text), len(text) + len(word), box))
        text += word
        prev = line
    return text, pos


def enclosing(pos, start, end):
    boxes = [box for a, b, box in pos if a < end and b > start]
    if not boxes:
        return None
    x, y, r, b = zip(*boxes)
    if min(x) >= max(r) or min(y) >= max(b):
        return None
    return [min(x), min(y), max(r), max(b)]


def suggest(text, pos, page):
    out = []

    def add(a, b, label, method):
        if a < 0 or b <= a or any(a < v["end"] and b > v["start"] for v in out):
            return
        out.append(
            {
                "start": a,
                "end": b,
                "text": text[a:b],
                "label": label,
                "role": ROLES[0],
                "pair": "",
                "box": enclosing(pos, a, b),
                "method": method,
            }
        )

    for m in LEGAL.finditer(text):
        add(*m.span(), "организация", "название")
    for m in re.finditer(r"(?<!\d)\d{10,13}(?!\d)", text):
        if len(m[0]) == 13 and valid_ogrn(m[0]):
            add(*m.span(), "ОГРН", "контрольные цифры")
        if (
            len(m[0]) in (10, 12)
            and re.search(
                "ИНН(?:/КПП)?[ №:]*$",
                text[max(0, m.start() - 15) : m.start()],
                re.IGNORECASE,
            )
            and validate_inn(m[0])
        ):
            add(*m.span(), "ИНН", "контрольные цифры")
    for m in DOMAIN.finditer(text):
        if m[1].lower() not in IGNORE:
            add(*m.span(1), "домен", "адрес")
    for m in JOB.finditer(text):
        add(*m.span(), "должность", "должность")
    for m in re.finditer(r"\bг\.\s*([А-ЯЁ][а-яё]{2,}(?:-[А-ЯЁ][а-яё]+)*)", text):
        add(*m.span(1), "город", "адрес")
    if len(text) < 16000:
        for e in extract_entities([Slide(number=page, text=text)]):
            if e.kind not in ("organization", "person"):
                continue
            pattern = r"\s+".join(map(re.escape, e.text.split()))
            for m in re.finditer(r"(?<!\w)" + pattern + r"(?!\w)", text):
                add(
                    *m.span(),
                    "организация" if e.kind == "organization" else "человек",
                    "MMA",
                )
    return sorted(out, key=lambda v: v["start"])


def prepare(out):
    manifest = read(out / "manifest.json")
    slides = []
    seen = set()
    counts = Counter()
    for doc in sorted(
        manifest,
        key=lambda d: (
            {"regression": 0, "validation": 1, "train": 2}[d["split"]],
            d["id"],
        ),
    ):
        doc_slides = []
        raw = read(out / "raw" / doc["id"] / "slides.json")
        for item in raw:
            page = item["page"]
            words = item["words"]
            use_ocr = (
                not words or item["sparse"] and len(item["ocr"]) > len(words) * 1.5
            ) and bool(item["ocr"])
            text, pos = join_words(item["ocr"] if use_ocr else words)
            hints = suggest(text, pos, page)
            counts.update(h["label"] for h in hints)
            page_id = f"{doc['id']}-{page:03}"
            image_hash = item["img_sha"]
            duplicate = image_hash in seen
            seen.add(image_hash)
            doc_slides.append(
                {
                    "id": page_id,
                    "doc": doc["id"],
                    "page": page,
                    "image": item["image"],
                    "img_sha": image_hash,
                    "duplicate": duplicate,
                    "method": "OCR" if use_ocr else "PDF",
                    "stage": "",
                    "text": text,
                    "spans": hints,
                    "reviewed": False,
                }
            )
        last_page = len(raw)
        selections = [
            ("Обложка", lambda p: 100 if p["page"] == 1 else 0),
            (
                "Реквизиты",
                lambda p: (
                    sum(
                        {"ИНН": 12, "ОГРН": 12, "организация": 1}.get(e["label"], 0)
                        for e in p["spans"]
                    )
                    + 6 * bool(LEGAL.search(p["text"]))
                ),
            ),
            (
                "Команда",
                lambda p: (
                    4 * bool(TEAM.search(p["text"]))
                    + sum(e["label"] in ("человек", "должность") for e in p["spans"])
                ),
            ),
            (
                "Контакты",
                lambda p, last=last_page: (
                    4 * bool(CONTACT.search(p["text"]))
                    + 3 * bool(DOMAIN.search(p["text"]))
                    + (p["page"] == last)
                ),
            ),
            ("Другие компании", lambda p: 5 * bool(OTHER.search(p["text"]))),
        ]
        for stage, score in selections:
            choices = [
                p
                for p in doc_slides
                if not p["stage"] and not p["duplicate"] and score(p) > 0
            ]
            if choices:
                max(choices, key=score)["stage"] = stage
        slides.extend(doc_slides)
        print(len(slides), flush=True)
    identity = hashlib.sha256(
        str([(p["id"], p["img_sha"], p["text"]) for p in slides]).encode()
    ).hexdigest()
    data = {
        "version": 1,
        "corpus": identity,
        "docs": manifest,
        "slides": slides,
        "labels": LABELS,
        "roles": ROLES,
    }
    save(out / "drafts.json", data)
    print("suggestions", counts)
    print(
        "stages",
        Counter(p["stage"] for p in slides),
        "source",
        Counter(p["method"] for p in slides),
    )


if __name__ == "__main__":
    os.umask(0o077)
    prepare(Path(sys.argv[1]))
