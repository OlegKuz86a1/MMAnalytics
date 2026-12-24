"""A short investment reading of the documents. Preserve the underlying fund form."""

import asyncio
import json
import logging
import re
from pathlib import Path

from ..editorial import writers
from . import documents as d
from .discovery import INT, STRING, rows
from .llm import LocalTextClient
from .project_form import fingerprint
from .reader import ACCEPT, passages, verified_text

log = logging.getLogger(__name__)
PROMPTS = json.loads(
    Path(__file__).with_name("methodology").joinpath("investment.json").read_text()
)
ORIGINAL_PROMPTS = PROMPTS
PROMPTS = writers(ORIGINAL_PROMPTS, "write", "retry")
KINDS = ("thesis", "strength", "weakness", "question")
SCHEMA = rows(
    kind={"type": "string", "enum": list(KINDS)},
    title=STRING,
    text=STRING,
    refs={"type": "array", "items": INT, "minItems": 1, "maxItems": 3},
)
SCHEMA["properties"]["items"]["maxItems"] = 7


def evidence(docs):
    # Per-file limits prevent a large first attachment crowding out other files.
    sources = []
    for doc in docs:
        remaining = 27000 // len(docs)
        for ref in passages(doc):
            if not ref["quote"] or len(ref["quote"]) > remaining:
                continue
            remaining -= len(ref["quote"])
            sources.append(ref)
    return sources


def _key(report, docs, *, archived=False):
    return fingerprint(
        [
            ORIGINAL_PROMPTS if archived else PROMPTS,
            SCHEMA,
            report["revision"],
            report.get("methodology"),
            [(doc["name"], doc["sha"]) for doc in docs],
            evidence(docs),
        ]
    )


def _path(folder, report, docs):
    return folder / ("investment-" + _key(report, docs) + ".json")


def candidates(raw, sources):
    valid = []
    for row in raw.get("items", [])[:7]:
        if not isinstance(row, dict) or row.get("kind") not in KINDS:
            continue
        indexes = row.get("refs")
        if (
            not isinstance(indexes, list)
            or not 1 <= len(indexes) <= 3
            or any(type(i) is not int or not 1 <= i <= len(sources) for i in indexes)
        ):
            continue
        refs = [sources[i - 1] for i in dict.fromkeys(indexes)]
        title, text = row.get("title"), row.get("text")
        if not (
            isinstance(title, str)
            and isinstance(text, str)
            and 2 <= len(title) <= 85
            and 12 <= len(text) <= 410
        ):
            continue
        if not verified_text(title + " " + text, " ".join(r["quote"] for r in refs)):
            continue
        valid.append(dict(kind=row["kind"], title=title, text=text, sources=refs))
    return valid


async def generate(client, sources, missing=()):
    inputs = {i: s["quote"] for i, s in enumerate(sources, 1)}
    task = PROMPTS["write"] if not missing else PROMPTS["retry"] + ", ".join(missing) + "\n"
    raw = await client.chat_json(
        task + json.dumps(inputs, ensure_ascii=False), schema=SCHEMA, max_tokens=1700
    )
    drafts = candidates(raw, sources)
    if not drafts:
        return []
    checks = {
        i: [row["kind"], row["title"], row["text"], [s["quote"] for s in row["sources"]]]
        for i, row in enumerate(drafts, 1)
    }
    verdict = await client.chat_json(
        PROMPTS["judge"] + json.dumps(checks, ensure_ascii=False), schema=ACCEPT, max_tokens=180
    )
    accepted = {i for i in verdict["accepted"] if type(i) is int}
    return [
        row
        for i, row in enumerate(drafts, 1)
        if i in accepted and (not missing or row["kind"] in missing)
    ]


GUARD = Path(__file__).with_name("methodology").joinpath("sentence_check.txt").read_text()
CHECK = rows(
    id=INT,
    status={"type": "string", "enum": ["supported", "hypothesis", "unsupported"]},
    quote=STRING,
)


def checked_path(folder, report, docs, *, archived=False):
    binding = _key(report, docs, archived=archived)
    return folder / (
        "checked-" + fingerprint([binding, GUARD, CHECK, "premise-v3"]) + ".json"
    )


async def screen(client, accepted):
    # Keep whole sentences only. A rejection of the leading premise drops its dependent claims.
    batch = {}
    parts = {}
    excerpts = {}
    references = {}
    for i, row in enumerate(accepted):
        if row["kind"] not in ("thesis", "strength"):
            continue
        indexes = []
        for ref in row["sources"]:
            quote = " ".join(ref["quote"].split())
            excerpts.setdefault(quote, len(excerpts) + 1)
            indexes.append(excerpts[quote])
            references[excerpts[quote]] = ref
        for sentence in re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", row["text"]):
            n = len(batch) + 1
            batch[n] = dict(sentence=sentence, refs=indexes)
            parts.setdefault(i, []).append(n)
    if not batch:
        return accepted
    data = dict(sentences=batch, sources={v: k for k, v in excerpts.items()})
    reply = await client.chat_json(
        GUARD + json.dumps(data, ensure_ascii=False), schema=CHECK, max_tokens=1200
    )
    verdicts = {}
    for item in reply["items"]:
        idx = item.get("id")
        if type(idx) is not int or idx not in batch:
            continue
        if idx in verdicts:
            verdicts[idx] = False
            continue
        cite = _flat(item.get("quote", ""))
        verdicts[idx] = None
        if item.get("status") == "hypothesis":
            verdicts[idx] = "hypothesis"
        elif item.get("status") == "supported" and 12 <= len(cite) <= 180:
            # The reviewer can find a literal quote on a different cited page.
            # Only repair the reference when the quote has a unique exact match.
            matches = [k for k, raw in data["sources"].items() if cite in _flat(raw)]
            local = [k for k in matches if k in batch[idx]["refs"]]
            if local or len(matches) == 1:
                verdicts[idx] = references[(local or matches)[0]]
    final = []
    for i, row in enumerate(accepted):
        if i not in parts:
            final.append(row)
            continue
        premise, *others = parts[i]
        ref = verdicts.get(premise)
        if not isinstance(ref, dict):
            continue
        # One verified premise plus a conditional implication per card.
        implication = next((ix for ix in others if verdicts.get(ix) == "hypothesis"), None)
        text = batch[premise]["sentence"]
        refs = [ref]
        if implication:
            text += " " + batch[implication]["sentence"]
            refs.extend(s for s in row["sources"] if s not in refs)
        final.append(dict(row, text=text, sources=refs))
    return final


async def prepare_fallback(folder, report, docs, client, verification):
    """Keep the original summary for standalone reports and analyst edits.

    On the automatic path the verified cards replace every summary field in
    the published memo. Keep investment_sections and its conflict audit live.
    """
    from . import agent_review, investment_case

    if report.get("final_audit") and investment_case.valid(
        agent_review.scope(report, verification)
    ):
        return
    await prepare(folder, report, docs, client)


async def prepare(folder, report, docs, client):
    """Only the existing loopback Qwen client may receive the original excerpts."""
    if not isinstance(client, LocalTextClient) or report.get("comparison"):
        return
    try:
        path = _path(folder, report, docs)
        final = checked_path(folder, report, docs)
        sources = evidence(docs)
        if final.exists() or not sources:
            return
        accepted = d.load(path, None)
        if accepted is None:
            accepted = await asyncio.wait_for(generate(client, sources), 90)
            missing = [
                k for k in ("thesis", "weakness") if not any(r["kind"] == k for r in accepted)
            ]
            if missing:
                accepted += await asyncio.wait_for(generate(client, sources, missing), 48)
            if accepted and folder.exists():
                d.store(path, accepted)
        if accepted and folder.exists():
            approved = await asyncio.wait_for(screen(client, accepted), 55)
            if approved and folder.exists():
                d.store(final, approved)
    except Exception as exc:
        # A failed optional model pass must not prevent viewing or exporting the report.
        log.warning("investment_summary_failed %s", type(exc).__name__)


def _ref(obj):
    return {k: obj[k] for k in ("place", "file", "quote", "part", "url", "ocr") if k in obj}


def _row(title, text, sources=(), **extra):
    return dict(title=title, text=text, sources=[_ref(s) for s in sources], **extra)


# Order for the first page. Unreviewed extractions stay in the document appendix.
METRICS = {
    "revenue": "Выручка",
    "net_profit": "Чистая прибыль",
    "investment_ask": "Запрос инвестиций",
    "market_tam": "Весь рынок (TAM)",
    "market_sam": "Доступный рынок (SAM)",
    "market_som": "Достижимый рынок (SOM)",
    "market_size": "Оценка рынка",
    "customers": "Заказчики",
    "signed_contracts": "Подписанные договоры",
    "headcount": "Команда",
    "customer_share": "Доля клиента",
    "growth_rate": "Темп роста",
    "gmv": "Оборот",
    "valuation": "Оценка компании",
    "investment_raised": "Привлечено",
}
SCOPE = {
    "forecast": "Прогноз",
    "target": "Цель",
    "fact": "По данным авторов",
    "unknown": "Статус не указан",
}


def _flat(value):
    return " ".join(value.casefold().replace("—", " ").replace("–", " ").split())


def metrics(result, doc):

    from .reader import numbers

    pages = {s["number"]: s["text"] for s in doc["pages"]}
    found = {}
    for fact in result.get("facts", []):
        key = fact.get("metric")
        page = fact.get("slide")
        if (
            key not in METRICS
            or page not in pages
            or fact.get("verdict") != "correct"
            or fact.get("needs_review", True)
            or not fact.get("value_in_text")
        ):
            continue
        text = _flat(pages[page])
        quote = _flat(fact.get("quote", ""))
        value = (fact["value_raw"] + " " + fact.get("unit_raw", "")).strip()
        period = fact.get("period_raw", "")
        if (
            not quote
            or quote not in text
            or not numbers(value)
            or not numbers(value) <= numbers(text)
        ):
            continue
        if period and _flat(period) not in text:
            continue
        tag = key.removeprefix("market_")
        amount = re.escape(_flat(value))
        if tag in {"tam", "sam", "som"}:
            # The amount must be adjacent to its own heading, not just anywhere on the slide.
            if not re.search(
                rf"(?<![\d.,]){amount}[ .:]*{tag}\b|\b{tag}[ .:]*{amount}(?!\d)", text
            ):
                continue
        elif _flat(value) not in quote:
            continue
        status = fact.get("status")
        context = SCOPE.get(status, "Статус не указан")
        if period:
            context += " · " + period
        if tag in {"tam", "sam", "som"} and status == "unknown":
            context = "Оценка авторов"
        if key in {"customers", "headcount"}:
            context += ". Уточните, относится ли число к продукту или ко всей компании."
        src = dict(file=doc["name"], part=page, place=f"Стр. {page}", quote=fact["quote"])
        found.setdefault(key, dict(label=METRICS[key], value=value, context=context, sources=[src]))
    return [found[key] for key in METRICS if key in found][:6]


def cover_date(doc):

    if not doc["pages"]:
        return ""
    # Only an isolated cover date. Roadmap, copyright and forecast years do not date the deck.
    for line in doc["pages"][0]["text"].splitlines():
        if re.fullmatch(
            r"(?:январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|октябрь|ноябрь|декабрь)\s+20\d\d(?:\s*г\.?)?",
            line.strip(),
            re.I,
        ):
            return line.strip()
    return ""


def compose(report, result, docs, folder, *, archived=False):
    """Derive the reading from the current snapshot, never reuse another deck or a stale note."""
    from datetime import date

    from . import investment_sections

    policy = json.loads(
        Path(__file__).with_name("methodology").joinpath("brief_topics.json").read_text()
    )
    fields = {f["id"]: f for section in report["sections"] for f in section["fields"]}
    if not docs or not fields:
        return None
    doc = docs[0]
    edited = any(f.get("note") for f in fields.values())
    material = {
        (doc["name"], page["number"]): _flat(page["text"]) for doc in docs for page in doc["pages"]
    }

    def answer(keys, exclude=()):
        for key in keys:
            f = fields.get(key, {})
            if f.get("note"):
                continue
            for a in f.get("answers", []):
                if a.get("public") or a.get("url") or not a.get("quote") or not a.get("text"):
                    continue
                if (a.get("file"), a.get("part"), a["quote"]) in exclude:
                    continue
                page = material.get((a.get("file"), a.get("part")), "")
                if _flat(a["quote"]) in page and verified_text(a["text"], a["quote"]):
                    return a
        return None

    # Hide claims tied to corrected passages. Do not lose unrelated figures on every edit.
    amended = {
        (a.get("file"), a.get("part"))
        for f in fields.values()
        if f.get("note")
        for a in f.get("answers", [])
        if a.get("file") and a.get("part")
    }

    def current(row):
        return not any((ref.get("file"), ref.get("part")) in amended for ref in row["sources"])

    path = checked_path(folder, report, docs, archived=archived)
    rows = [r for r in d.load(path, []) if current(r)]
    if edited:
        # A note on a previously empty field can resolve a gap with no original page.
        rows = [r for r in rows if r["kind"] not in ("weakness", "question")]

    def group(kind):
        return [r for r in rows if r["kind"] == kind]

    topics = []
    used = set()
    for title, keys in policy["topics"].items():
        if a := answer(keys, used):
            used.add((a["file"], a["part"], a["quote"]))
            topics.append(_row(title, a["text"], [a]))
    name = answer(["name"])
    title = name["text"] if name and len(name["text"]) < 100 else Path(report["name"]).stem
    date_label = cover_date(doc)
    risks = []
    for item in (report.get("claim_check") or {}).get("items", []):
        if item.get("status") == "conflict" and item.get("refs"):
            risks.append(
                _row(
                    "Расхождение в данных",
                    " ".join(filter(None, [item.get("claim"), item["reason"]])),
                    item["refs"],
                    action=item.get("question") or "Запросите первичный документ.",
                    level="high",
                )
            )
    if date_label and date.today().year - int(re.search(r"20\d\d", date_label)[0]) >= 2:
        first = dict(file=doc["name"], part=1, place="Стр. 1", quote=date_label)
        risks.append(
            _row(
                "Дата основного документа",
                f"На обложке указано «{date_label}». Данные на эту дату могут быть устаревшими.",
                [first],
                action="Сверьте текущий продукт, продажи и планы с последними документами.",
                level="medium",
            )
        )
    gaps = []
    for check in policy["checks"]:
        if any(
            fields.get(k, {}).get("answers") or fields.get(k, {}).get("note") for k in check["keys"]
        ):
            continue
        a = answer(check["evidence"])
        gaps.append(
            _row(
                check["title"],
                check["why"],
                [a] if a else [],
                action=check["ask"],
                level="medium",
                field=check["keys"][0],
            )
        )
    thesis = next(iter(group("thesis")), None)
    if not thesis:
        a = answer(["description", "product", "pain"])
        thesis = _row(
            "По документам",
            a["text"] if a else "Пока нет описания продукта с проверяемой ссылкой.",
            [a] if a else [],
        )
    strengths = group("strength")
    weaknesses = group("weakness")
    if not strengths:
        for label, keys in [
            ("Практическая проверка", ["tests", "near", "pilot"]),
            ("Опыт команды", ["engineering", "management", "team"]),
        ]:
            if a := answer(keys):
                strengths.append(_row(label, a["text"], [a]))
    questions = group("question")
    if not weaknesses:
        weaknesses = [_row(g["title"], g["text"], g["sources"], field=g["field"]) for g in gaps[:2]]
        questions.extend(_row(g["title"], g["action"], field=g["field"]) for g in gaps[:2])
        risks.extend(gaps[2:])
    else:
        risks.extend(gaps)
    if not questions:
        questions = [
            _row(
                "Проверка оснований",
                "Какие результаты из материалов можно подтвердить актами и данными заказчика?",
            )
        ]
    decision = "Сверить основания и обсудить условия"
    if gaps:
        decision = "Запросить недостающие документы"
    if any(r["level"] == "high" for r in risks):
        decision = "Сначала устранить расхождения"
    if not topics and not rows:
        decision = "Уточнить исходные данные"
    method = (
        "Анализ Qwen4 по документам. Модель повторно сверила выводы с выдержками."
        if rows
        else "Сводка по материалам проекта."
    )
    if edited:
        method += " Отчёт учитывает уточнения аналитика."
        for f in fields.values():
            if f.get("note"):
                topics.append(
                    _row(
                        "Уточнение аналитика · " + f.get("question", f["id"]),
                        f["note"],
                        field=f["id"],
                    )
                )

    analysis = investment_sections.read(folder, docs, archived=archived)
    if analysis and edited:
        analysis["method"] += " Правки аналитика приведены отдельно."
        analysis.pop("benchmark", None)
        if any(not current(s) for s in analysis["sections"]):
            # A correction to a cited passage invalidates related conclusions and comparisons.
            analysis = None
            method += " Аналитик уточнил один из источников."
    if analysis and any(i["status"] == "conflict" for i in analysis["cross"]["items"]):
        decision = "Сначала устранить расхождения"
    reading = dict(
        analysis=analysis,
        title=title,
        decision=decision,
        thesis=thesis["text"],
        sources=thesis["sources"],
        metrics=[r for r in metrics(result, doc) if current(r)],
        strengths=strengths,
        weaknesses=weaknesses,
        risks=risks,
        questions=questions,
        topics=topics,
        method=method,
        cover=date_label,
        model="qwen4" if rows else "",
        basis=len(docs),
    )
    if (
        report.get("underwriting")
        or (analysis and analysis.get("sections"))
        or (not edited and len(fields) >= 20)
    ):
        from .company_memo import assemble

        reading["memo"] = assemble(dict(report, investment=reading), answer)
    return reading
