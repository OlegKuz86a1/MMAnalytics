"""Evidence-backed narrative suggestions for the private document room."""

import hashlib
import os
import re
from pathlib import Path
from types import SimpleNamespace

import httpx

from ..pitchdeck import reader
from ..pitchdeck.llm import LocalTextClient
from ..privacy.classification import Classifier
from .form_prompts import HINTS, PROMPTS, QUESTIONS, VERSION

LOCAL = "http://127.0.0.1:8090/v1"
LIMIT = 21000
HIDDEN = "[СКРЫТО]"
NAMES = re.compile(
    r"\b(?:[А-ЯЁ][а-яё-]{1,35}\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.|[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+|[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){1,2}\b)"
)
CONTACT = re.compile(
    r"(?i)https?://\S+|www\.\S+|\S+@\S+|(?:\+?\d[ ()\-]*){10,}|"
    r"\b(?:телефон|адрес|счёт|паспорт|подпись)\s*:[^\n]+"
)
INVALID = re.compile(
    r"(?i)https?://|www\.|[\[\]@{}]|(?:^|\s)(?:источник|страница|слайд)\s*[:№\d]|__MMA_FIELD_"
)


def redact(text, classifier):
    for span in sorted(classifier.classify(text).spans, key=lambda a: a.start, reverse=True):
        text = text[: span.start] + HIDDEN + text[span.end :]
    return NAMES.sub(HIDDEN, CONTACT.sub(HIDDEN, text))


def fragments(doc):
    from ..pitchdeck.documents import locator

    rows = []
    for p in doc["pages"]:
        raw = p["text"]
        place = locator(doc["name"], p["number"], raw)
        if doc["name"].lower().endswith((".xlsx", ".docx")):
            raw = raw.partition("\n")[2]
        if p.get("ocr"):
            place += " · распознано со скана"
        rows.extend(split_text(raw, place, p["number"]))
    return rows


def split_text(raw, place, number):
    rows = []
    raw = " ".join(raw.split())
    while raw:
        end = len(raw)
        if end > 760:
            end = raw.rfind(". ", 350, 760) + 1 or raw.rfind(" ", 350, 760)
            if end <= 0:
                end = 760
        text = raw[:end].strip()
        if len(text) >= 35:
            rows.append(dict(place=place, quote=text, page=number))
        raw = raw[end:].strip()
    return rows


def pending(state):
    return [
        f
        for f in state["fields"]
        if f["action"] == "fill"
        and f["kind"] == "text"
        and f["key"] in QUESTIONS
        and not (f["choice"] or f["options"])
    ]


def batch_for(state, fields):
    """Round-robin across files, rank fragments by the form's questions, never by file name."""
    classifier = Classifier(company_terms=[state["project"]])
    questions = " ".join(QUESTIONS[f["key"]] for f in fields).lower()
    tokens = {w[:5] for w in re.findall(r"[а-яё]{5,}", questions)}
    hints = set(" ".join(HINTS.get(f["key"], "") for f in fields).split())

    def score(row):
        lower = row["quote"].lower()
        return sum(w in lower for w in tokens) + 3 * sum(w in lower for w in hints)

    budget = min(LIMIT, 6500 + 2400 * len(fields))
    sources = []
    seen = set()
    for doc in state["files"]:
        rows = []
        ext = Path(doc["name"]).suffix.lower()[1:]
        if not any(f["source"] in ("any", ext) for f in fields):
            continue
        for row in state["cache"][doc["id"]].get("fragments", []):
            quote = redact(row["quote"], classifier)
            if quote in seen or len(quote.replace(HIDDEN, "").strip()) < 35:
                continue
            seen.add(quote)
            rows.append(dict(row, quote=quote, file_id=doc["id"], ext=ext))
        for row in state.get("vision", {}).get("rows", []):
            if row["file_id"] != doc["id"] or row["kind"] not in ("chart", "table"):
                continue
            quote = redact(row["quote"], classifier)
            if quote in seen or HIDDEN in quote or not score(row):
                continue
            seen.add(quote)
            rows.append(dict(row, quote=quote, ext=ext))
        rows.sort(key=score, reverse=True)
        if rows:
            sources.append(rows)
    batch = []
    size = 0
    count = sum(map(len, sources))
    for j in range(max(map(len, sources), default=0)):
        for rows in sources:
            if j < len(rows) and size + len(rows[j]["quote"]) <= budget and len(batch) < 130:
                batch.append(rows[j])
                size += len(rows[j]["quote"])
    return batch, count


def grounded_text(text, quote):
    """Keep the original acronym when a parenthetical expansion was invented."""

    def clean(m):
        words = re.findall(r"[а-яёa-z]{4,}", m[2].lower())
        if words and not all(w[:5] in quote.lower() for w in words):
            return m[1]
        return m[0]

    return re.sub(r"\b([А-ЯЁA-Z]{2,})\s+\(([^()]{3,130})\)", clean, text)


def supported(text, quote):
    # A new direction alongside the old one is not evidence that it replaces it.
    if re.search(r"\bвместо\b", text, re.I) and not re.search(r"\bвместо\b", quote, re.I):
        return False
    if grounded_text(text, quote) != text:
        return False
    if INVALID.search(text) or not reader.verified_text(text, quote) or NAMES.search(text):
        return False
    if any(
        w.lower() not in quote.lower()
        for w in re.findall(
            r"\b(?:[A-Za-z][A-Za-z0-9-]+|[А-ЯЁ]{2,}|(?<!^)(?<!\. )[А-ЯЁ][а-яё]{2,})\b", text
        )
    ):
        return False
    words = set(re.findall(r"[а-яёa-z]{5,}", text.lower()))
    if not words or sum(w[:5] in quote.lower() for w in words) < len(words) * 0.45:
        return False
    # Preserve the unit beside each figure, even if both units occur elsewhere.
    pairs = r"(\d+(?:[.,]\d+)?)\s*(млн|млрд|тыс|руб|%|кг|мм|мкм|шт|₽|€|\$)"

    def units(s):
        return set(re.findall(pairs, s.lower().replace(",", ".")))

    return units(text) <= units(quote)


async def propose(client, state, fields):
    batch, total = batch_for(state, fields)
    if not batch:
        return {}, 0, total
    questions = {f["id"]: QUESTIONS[f["key"]] for f in fields}
    allowed = {f["id"]: f["source"] for f in fields}
    # The model only sees redacted excerpts and opaque indices. Restore locations server-side.
    inputs = [dict(r, place="") for r in batch]
    rows = await reader.accepted(
        client,
        "Ответь на каждый вопрос, для которого есть факты. При расхождениях покажи версии.",
        inputs,
        questions,
        policy=SimpleNamespace(prompts=PROMPTS),
        _split=False,
    )
    options = {}
    seen = set()
    for field, r in rows:
        text = grounded_text(r["text"], r["quote"])
        if (
            allowed[field] not in ("any", r["ext"])
            or not supported(text, r["quote"])
            or text in seen
        ):
            continue
        seen.add(text)
        src = next(b for b in batch if b["quote"] == r["quote"])
        if src.get("visual"):
            if "прогноз" in src["quote"].lower() and "прогноз" not in text.lower():
                continue
            if re.search(r"\b(подтвержден|доказан|проверен)", text, re.I):
                continue
            if src.get("aligned") and len(src["value"]) < 12:
                continue
        tag = hashlib.sha256(repr((field, src["file_id"], src["page"], text)).encode()).hexdigest()[
            :24
        ]
        options.setdefault(field, []).append(
            dict(
                id=tag,
                file_id=src["file_id"],
                place=src["place"],
                page=src["page"],
                quote=src["quote"],
                value=text,
                check=True,
                model="qwen4",
                policy=VERSION,
                **({"visual": True} if src.get("visual") else {}),
            )
        )
    return options, len(batch), total


def client():
    root = os.getenv("MMA_DOCUMENTS_D1_ROOT")
    socket = Path(root) / "qwen.sock" if root else None
    if socket and socket.is_socket():
        transport = httpx.AsyncHTTPTransport(uds=str(socket), trust_env=False)
        local = LocalTextClient(LOCAL, "qwen4", transport=transport)
        local._client.timeout = httpx.Timeout(540, connect=6)
        return local
    return LocalTextClient(LOCAL, "qwen4")
