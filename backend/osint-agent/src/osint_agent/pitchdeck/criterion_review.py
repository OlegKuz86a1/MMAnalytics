"""Recheck the question, not just the occurrence of a number anywhere on a slide."""

import json
import os
import re
from pathlib import Path

from . import review_contracts, review_parallel
from . import underwriting as u
from .checkpoints import checkpoint
from .discovery import INT, STRING, fields, flatten
from .project_form import fingerprint

RULES = json.loads(
    Path(__file__).with_name("methodology").joinpath("evidence_review.json").read_text()
)
ANSWER = {"type": "string", "enum": ["yes", "partial", "reject"]}
QUOTES = fields(
    items={
        "type": "array",
        "maxItems": 10,
        "items": fields(code=STRING, source=INT, quote=STRING),
    }
)


def clean(text):
    return flatten(re.sub(r"[\x00-\x08\x0b-\x1f]", " ", text))


def evidence(key, answer, primary, ch):
    if not isinstance(answer, dict):
        return
    idx = answer.get("source")
    q = answer.get("quote")
    if type(idx) is not int or idx not in primary or not isinstance(q, str):
        return
    text = primary[idx]
    q = clean(q)
    # Whitespace aside, display only the source itself. Never repair OCR numbers here.
    hit = (
        re.search(r"(?<!\w)" + re.escape(q) + r"(?!\w)", text, re.I)
        if 24 <= len(q) <= 275
        else None
    )
    if (
        not hit
        or not re.search(r"[А-Яа-яё]{4,}", q)
        or re.search(r"\d\s+\d\s+\d\s+\d|[✔✓]|[•➢]{2}", q)
    ):
        return
    q = hit.group()
    if (
        not adequate_quote(key, q)
        or ch.disc.BAD.search(q)
        or not ch.validate(
            dict(text=q, refs=[idx]), {idx: dict(kind="deck", text=q, status="declared")}
        )
    ):
        return
    return dict(source=idx, quote=q)


def answers_question(code, text):
    if code == "deal.c3" and re.search(
        r"дол[яиею][^.!?\n]{0,55}\bрынк|рыночн\w*\s+дол|дол[яиею]\s+продаж", text, re.I
    ):
        return False
    if any(not re.search(p, text, re.I) for p in RULES["meaning"].get(code, [])):
        return False
    if re.search(
        r"\b(?:не (?:раскрыт|показан|привед[её]н|указан|определ[её]н|рассчитываем)"
        r"|нет данных|неизвестн|отсутству)",
        text,
        re.I,
    ) and not re.search(r"\d", text):
        return False
    if code == "traction.c3" and re.search(
        r"по договорам не подтверж|не подтверждены|оплат\w* нет|не доказыва", text, re.I
    ):
        return False
    if code.startswith("finance.") and re.search(
        "не выручка|показатели актива|не финансов", text, re.I
    ):
        return False
    return not code.startswith("finance.") or bool(
        re.search(
            r"руб|выруч|млрд|млн|₽|€|\$|инвест|прибыл|доход|затрат|расход|финанс|капитал|марж|кредит|долг|плат[её]ж|денеж|деньг|средств|денег",
            text,
            re.I,
        )
    )


def wide_batch():
    # Keep the original question order and group size unless explicitly benchmarking.
    return os.getenv("MMA_REVIEW_BATCH", "6") == "10"


async def audit(client, batch, label):
    judged = {}
    rule = RULES["assess" if label == "implications" else "audit"]
    # Bound input size as well as item count. Never accept partially keyed replies.
    limit = 10 if wide_batch() else 6
    from . import report_schedule

    if report_schedule.products():
        limit = 14
    pending = list(batch)
    groups = []
    while pending:
        group = {}
        while pending and len(group) < limit:
            key = pending[0]
            if group and len(u.pack({**group, key: batch[key]})) > 15000:
                break
            group[key] = batch[pending.pop(0)]
        groups.append(group)
    for result in await review_parallel.ordered(groups, lambda g: _assess(client, g, label, rule)):
        judged.update(result)
    return judged


async def _assess(client, group, label, rule, *, recovery=False):
    tokens = 440 if wide_batch() else 320

    from . import report_schedule

    content = group
    if report_schedule.products() and all(
        isinstance(v.get("sources"), list) and all(isinstance(s, str) for s in v["sources"])
        for v in group.values()
    ):
        bank = {}
        indices = {k: dict(v, sources=[bank.setdefault(s, len(bank) + 1) for s in v["sources"]])
                   for k, v in group.items()}
        content = dict(rows=indices, evidence={n: s for s, n in bank.items()})
        rule += "\nПроверяй только выдержки из evidence с номерами в sources каждой строки."

    async def verify():
        response = await u.safe(
            u.query,
            client,
            rule + "\n" + u.pack(content),
            fields(**dict.fromkeys(group, ANSWER)),
            tokens,
        )
        return review_contracts.criteria(response, group)

    name = "evidence." + label + ("_retry." if recovery else ".") + fingerprint(list(group))[:16]
    result = await checkpoint(
        name,
        [rule, group, ANSWER, tokens],
        verify,
        usable=lambda x: bool(review_contracts.criteria(x, group)),
        reusable=True,
    )
    votes = review_contracts.criteria(result, group)
    if votes:
        return votes
    from . import report_schedule

    if report_schedule.stable() and label == "criteria":
        if recovery:
            return {}
        # The response was invalid as a whole. Never accept isolated keys from it.
        items = list(group.items())
        width = max(1, (len(items) + 1) // 2)
        recovered = {}
        for offset in range(0, len(items), width):
            subset = dict(items[offset:offset + width])
            recovered.update(await _assess(client, subset, label, rule, recovery=True))
        return recovered if recovered.keys() == group.keys() else {}
    if len(group) <= 6:
        return {}
    items = list(group.items())
    mid = len(items) // 2
    left = await _assess(client, dict(items[:mid]), label, rule)
    return left | await _assess(client, dict(items[mid:]), label, rule)


def question(ch, code):
    key, field = code.split(".")
    return [
        ch.u.cm.CHAPTERS[key][0],
        ch.questions(key)[field],
        ch.TOPICS[key]["evidence_needed"][int(field[1:])],
    ]


def submitted(ch, items, rows):
    ready = {}
    for code, entry in items.items():
        if not re.fullmatch(r"\w+\.c\d+", code):
            continue
        ready[code] = dict(
            question=question(ch, code),
            statement=entry["text"],
            sources=[ch.quote(rows[i]) for i in entry["refs"]],
        )
    return ready


def survey_rows(rows):
    # A standalone percentage must be followed by a full answer before the next percentage.
    result = {}
    for row in rows:
        if row["kind"] != "deck" or not re.search(
            r"\b(?:опрос|анкет|респондент)", row["text"], re.I
        ):
            continue
        chunks = re.split(r"(?m)^[ \t]*(?=\d{1,3}(?:[.,]\d+)?\s*%[ \t]*$)", row["text"])
        if len(chunks) < 3:
            continue
        for raw in chunks[1:]:
            q = clean(raw)
            if not re.fullmatch(
                r"(?:100|\d{1,2})(?:[.,]\d+)?\s*% [А-ЯЁа-яё][^\d%]{28,215}", q
            ) or q.endswith(("-", ":", ",")):
                continue
            result[len(result) + 1] = dict(source=row["id"], quote=q)
    return dict(list(result.items())[:24])


async def poll_findings(client, rows):
    """Report a survey separately. It is not a measurement of annual losses or sales."""
    options = survey_rows(rows)
    if not options:
        return []
    docs = {
        x["id"]: x["text"]
        for x in rows
        if x["kind"] == "deck" and any(s["source"] == x["id"] for s in options.values())
    }
    budget = {}
    for i, txt in docs.items():
        if len(txt) + sum(map(len, budget.values())) <= 13500:
            budget[i] = txt
    options = {n: r for n, r in options.items() if r["source"] in budget}
    if not options:
        return []
    payload = dict(options=options, original=budget)

    async def verify():
        return await u.safe(
            u.query,
            client,
            RULES["poll"] + "\n" + u.pack(payload),
            fields(ids={"type": "array", "maxItems": 2, "items": INT}),
            140,
        )

    result = await checkpoint(
        "evidence.survey_labels", [RULES["poll"], payload], verify, usable=bool
    )
    return [
        options[i] for i in (result or {}).get("ids", [])[:2] if type(i) is int and i in options
    ]


def expose_poll(items, rows, audit):
    from . import chapter_research as ch

    refs = {r["id"]: r["sources"][0] for r in rows if r["kind"] == "deck"}
    allowed = list(survey_rows(rows).values())
    shown = []
    for item in audit.get("poll", []):
        if item not in allowed or item in shown or ch.disc.BAD.search(item["quote"]):
            continue
        if any(item["quote"] in entry["text"] for entry in items.values()):
            continue
        shown.append(item)
    if not shown:
        return
    parts = []
    sources = []
    for row in shown:
        part, statement = row["quote"].split("%", 1)
        parts.append(f"{part} % · {statement.strip().rstrip('.')}.")
        sources.append(dict(refs[row["source"]], quote=row["quote"]))
    text = (
        " ".join(parts) + " Опрос описывает трудности пользователей."
        " Для оценки спроса нужны сведения о выборке и оплаченных заказах."
    )
    items["problem.survey"] = dict(
        title="Что отметили участники опроса",
        status="По материалам проекта",
        text=text,
        refs=[s["source"] for s in shown],
        sources=sources,
    )


async def survey(client, rows, missing):
    options = survey_rows(rows)
    criteria = {k: missing[k] for k in ("problem.c1", "problem.c2", "product.c5") if k in missing}
    if not options or not criteria:
        return []

    async def select():
        return await u.safe(
            u.query,
            client,
            RULES["survey"] + "\n" + u.pack(dict(questions=criteria, options=options)),
            fields(**dict.fromkeys(criteria, INT)),
            180,
        )

    selected = await checkpoint(
        "evidence.survey", [RULES["survey"], options, criteria], select, usable=bool
    )
    return [
        dict(options[i], code=code)
        for code, i in (selected or {}).items()
        if code in criteria and type(i) is int and i in options
    ]


def adequate_quote(key, q):
    if re.search(
        r"(?:\b(?:в связи|которые|который|заказчиками|потребителями|для|при|из|на|или|и)|[,;:])$",
        q,
        re.I,
    ):
        return False
    if key == "product.c6" and not re.search(
        r"\d|лиценз|правооблад|обладател|принадлеж|защит|собственн", q, re.I
    ):
        return False
    if key == "traction.c0" and not re.search(
        r"\b(?:ООО|АО|ПАО)\b|«[^»]+»|\b[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё]{2,}\b.+\b(?:месторождени|завод)", q
    ):
        return False
    if (
        key in {"solution.c1", "market.c6"}
        and len(q.split()) > 16
        and not re.search(
            r"аналог|сравн|вместо|замен|конкурент|стоимост|разрешени|дальност|точност", q, re.I
        )
    ):
        return False
    return True


def passages(deck):
    """Build a bounded catalogue of literal passages, retaining page and source order."""
    result = {}
    seen = set()
    for idx, text in deck.items():
        parts = re.split(r"(?<=[.!?;])\s+(?=[А-ЯЁA-Z0-9])|\s+(?=[•▪➢])", text)
        for pos, part in enumerate(parts):
            excerpt = part
            if len(excerpt) < 60 and pos + 1 < len(parts):
                excerpt += " " + parts[pos + 1]
            if 24 <= len(excerpt) <= 275 and excerpt not in seen and excerpt in text:
                seen.add(excerpt)
                result[len(result) + 1] = dict(source=idx, quote=excerpt)
    return result


async def select_passages(client, questions, catalogue, order, group):
    if not questions or not catalogue:
        return {}
    options = {}
    size = 0
    rank = {key: n for n, key in enumerate(order)}
    for number, item in sorted(catalogue.items(), key=lambda x: rank[x[1]["source"]]):
        if size + len(item["quote"]) > 14000:
            break
        options[number] = item["quote"]
        size += len(item["quote"])
    rule = RULES["select_passage"]
    payload = dict(questions=questions, passages=options)
    schema = fields(**dict.fromkeys(questions, INT))

    def valid(raw):
        return (
            isinstance(raw, dict) and raw.keys() == questions.keys()
            and all(type(v) is int and (v == 0 or v in options) for v in raw.values())
        )

    async def choose():
        return await u.safe(u.query, client, rule + "\n" + u.pack(payload), schema, 540)

    picked = await checkpoint(
        "evidence.passages." + group, [rule, payload, schema], choose, usable=valid
    )
    if not valid(picked):
        return {}
    return {k: catalogue[n] if n else None for k, n in picked.items()}


async def fill_gaps(client, groups, deck, current, proposed, replacements, lookup):
    """Never borrow a prior report or let a selector certify its own choice."""
    from . import chapter_research as ch

    catalogue = passages(deck)

    async def collect(job):
        group, missing = job
        pending = {k: v for k, v in missing.items() if k not in proposed}
        ranked = sorted(deck, key=lambda i: -sum(ch.terms(k, deck[i]) for k in group))
        selected = await select_passages(client, pending, catalogue, ranked, group[0])
        return pending, selected

    for pending, selected in await review_parallel.ordered(groups, collect):
        for code, question_data in pending.items():
            if code not in selected:
                lookup.setdefault(code, "no_selection" if catalogue else "no_passages")
                continue
            if not selected[code]:
                lookup.setdefault(code, "no_proposal")
                continue
            row = evidence(code, selected[code], deck, ch)
            if not row or not answers_question(code, row["quote"]):
                lookup[code] = "invalid_passage"
                continue
            if row["quote"] == clean(current.get(code, {}).get("statement", "")):
                lookup[code] = "same_rejected_draft"
                continue
            # One source can answer two questions. Each pair gets an independent vote.
            proposed[code] = row
            replacements[code] = dict(
                question=question_data, statement=row["quote"], sources=[deck[row["source"]]]
            )
            lookup[code] = "passage"


async def run(client, data, studies, rows, progress):
    from . import chapter_research as ch
    from . import report_schedule

    indexed = {r["id"]: r for r in rows}
    deck = {i: clean(r["text"]) for i, r in indexed.items() if r["kind"] == "deck"}
    if not deck:
        return
    progress("Проверяем смысл ответов, суммы и периоды по первичным источникам")
    original = ch.extract(data, studies, rows)
    current = submitted(ch, original, indexed)
    restored = {}
    if report_schedule.ledger():
        from . import fact_ledger

        restored = fact_ledger.recover(data, rows, current)
    excluded = {c for c, row in current.items() if not answers_question(c, row["statement"])}
    eligible = {c: row for c, row in current.items() if not wide_batch() or c not in excluded}
    decisions = await audit(client, eligible, "criteria")
    decisions.update(dict.fromkeys(excluded, "reject"))
    decisions.update(dict.fromkeys(restored, "yes"))
    if set(current) - decisions.keys():
        raise ValueError("Incomplete criterion verification")
    continuity = report_schedule.continuity()
    lookup = {}
    replacements = {}
    proposed = {}
    seen = set()
    groups = [
        ("deal", "market", "finance"),
        ("problem", "solution", "product"),
        ("traction", "business", "team"),
    ]

    async def candidates(group):
        missing = {
            k + "." + c: question(ch, k + "." + c)
            for k in group
            if k in studies["chapters"]
            for c in ch.questions(k)
            if c.startswith("c")
            and decisions.get(k + "." + c, "reject") == "reject"
            and k + "." + c not in ch.calculated_checks(data)
        }
        if continuity and (data.get("recipient") or {}).get("state") != "named":
            missing.pop("deal.c0", None)
        if not missing:
            return {}, {}, [], []
        progress("Ищем пропущенные факты в документах · " + u.cm.CHAPTERS[group[0]][0])
        ranked = sorted(deck, key=lambda i: -sum(ch.terms(k, deck[i]) for k in group))
        pool = {}
        for i in ranked:
            excerpt = deck[i][:1800]
            if len(excerpt) + sum(map(len, pool.values())) <= 20900:
                pool[i] = excerpt
        payload = dict(questions=missing, sources=pool)

        schema = QUOTES
        if report_schedule.focused() and pool:
            schema = fields(items=dict(
                type="array", maxItems=min(10, len(missing)),
                items=fields(code=dict(STRING, enum=list(missing)),
                             source=dict(INT, enum=list(pool)), quote=STRING),
            ))

        async def locate(payload=payload, schema=schema):
            return await u.safe(
                u.query, client, RULES["locate"] + "\n" + u.pack(payload), schema, 1460
            )

        extra = await checkpoint(
            "evidence.locate." + group[0],
            [RULES["locate"], payload, schema, 1460],
            locate,
            usable=review_contracts.located,
            reusable=True,
        )
        direct = await survey(client, rows, missing)
        return missing, pool, direct, extra["items"] if review_contracts.located(extra) else []

    # Collect concurrently, then resolve repeated quotations in the original topic order.
    gathered = await review_parallel.ordered(groups, candidates)
    for missing, pool, direct, extra in gathered:
        for obj in [*direct, *extra]:
            code = obj.get("code") if isinstance(obj, dict) else None
            if code == "market.c1" and re.search(
                r"доступн\w+ рын|\bSAM\b", str(obj.get("quote")), re.I
            ):
                code = "market.c2"
            if not isinstance(code, str) or code not in missing or code in proposed:
                continue
            row = evidence(code, obj, pool, ch)
            if not row or not answers_question(code, row["quote"]):
                lookup[code] = "invalid_quote" if not row else "off_topic"
                continue
            if row["quote"] in seen and not continuity:
                continue
            seen.add(row["quote"])
            if obj in direct:
                row["survey"] = True
            proposed[code] = row
            replacements[code] = dict(
                question=missing[code],
                statement=row["quote"],
                sources=[deck[row["source"]]],
            )
    if continuity:
        lookup.update(dict.fromkeys(proposed, "quote"))
        pending = [(g, result[0]) for g, result in zip(groups, gathered, strict=True)]
        if report_schedule.stable():
            # Only retry quotes which failed verbatim matching. Never override a veto.
            pending = [
                (group, {k: v for k, v in candidates.items() if lookup.get(k) == "invalid_quote"})
                for group, candidates in pending
            ]
        await fill_gaps(client, pending, deck, current, proposed, replacements, lookup)
    approved = await audit(client, replacements, "quotes")
    studies["verification"] = dict(
        policy=fingerprint(RULES),
        **({"carried": restored, "pinned": True} if report_schedule.ledger() else {}),
        decisions=decisions,
        candidates=proposed,
        accepted=approved,
        **({"lookup": lookup} if continuity else {}),
        poll=await poll_findings(client, rows),
    )


def apply(items, rows, audit):
    from . import chapter_research as ch

    if not audit:
        return
    deck = {r["id"]: clean(r["text"]) for r in rows if r["kind"] == "deck"}
    refs = {r["id"]: r["sources"][0] for r in rows if r["kind"] == "deck"}
    for code, item in audit.get("carried", {}).items():
        if code not in items and audit["decisions"].get(code) == "yes":
            items[code] = item
    for code in list(items):
        if not re.fullmatch(r"\w+\.c\d+", code):
            continue
        decision = audit["decisions"].get(code)
        if decision not in ("yes", "partial") or not answers_question(code, items[code]["text"]):
            del items[code]
        elif decision == "partial":
            items[code]["status"] = "Частично · " + items[code]["status"].lower()
    for code, raw in audit["candidates"].items():
        if code in items or audit["accepted"].get(code) not in ("yes", "partial"):
            continue
        row = evidence(code, raw, deck, ch)
        if not row or not answers_question(code, row["quote"]):
            continue
        idx = row["source"]
        key, field = code.split(".")
        flag = "Частично · " if audit["accepted"][code] == "partial" else ""
        items[code] = dict(
            title=ch.questions(key)[field],
            refs=[idx],
            sources=[dict(refs[idx], quote=row["quote"])],
            text=("По опросу из презентации. " if raw.get("survey") else "")
            + "«"
            + row["quote"].rstrip(".")
            + "».",
            status="Частично · по материалам проекта" if flag else "Заявление команды",
        )


async def insights(client, studies, rows, data):
    """Derive a decision consequence only from the verified passage, never an old conclusion."""
    from . import chapter_research as ch

    indexed = {r["id"]: r for r in rows}
    answers = ch.extract(data, studies, rows)
    blocks = {}
    for key in ch.TOPICS:
        evidence_rows = {}
        for code, a in answers.items():
            if not code.startswith(key + ".c") or not a["refs"]:
                continue
            for i in a["refs"]:
                src = indexed[i]
                if src["kind"] == "deck":
                    exact = next(
                        (
                            x
                            for x in a["sources"]
                            if x.get("file") == src["sources"][0]["file"]
                            and x.get("part") == src["sources"][0]["part"]
                        ),
                        None,
                    )
                    # A chart or an OCR observation can point to a page without
                    # containing a verbatim excerpt. Do not invent a quotation.
                    snippet = clean((exact or {}).get("quote") or "")
                    if snippet and snippet in clean(src["text"]):
                        evidence_rows[i] = dict(src, text=snippet[:1200], sources=[exact])
        if evidence_rows and (
            key + ".position" not in answers
            or key + ".p0" not in answers
            or any(
                c.startswith(key + ".") and c in answers
                for c in studies["verification"]["candidates"]
            )
        ):
            blocks[key] = dict(list(evidence_rows.items())[:3])
    selected = {}

    async def write_group(n):
        part = list(blocks)[n : n + 3]
        group = {
            k: dict(task=ch.TOPICS[k]["task"], sources={i: r["text"] for i, r in blocks[k].items()})
            for k in part
        }

        async def write(group=group, part=part):
            return await u.safe(
                u.query,
                client,
                RULES["route"] + "\n" + u.pack(group),
                fields(**dict.fromkeys(part, ch.ENTRY)),
                960,
            )

        draft = await checkpoint(
            "evidence.insights." + str(n),
            [group, RULES["route"], ch.ENTRY, 960],
            write,
            usable=lambda v, part=part: (
                isinstance(v, dict)
                and v.keys() == set(part)
                and all(review_contracts.references(v[k], blocks[k]) for k in part)
            ),
            reusable=True,
        )
        return part, draft

    for part, draft in await review_parallel.ordered(range(0, len(blocks), 3), write_group):
        for k in part:
            line = ch.validate((draft or {}).get(k), blocks[k])
            if not line or len(line["text"]) > 450:
                continue
            selected[k] = dict(line, sources=[blocks[k][i]["sources"][0] for i in line["refs"]])
    candidates = {
        k: dict(
            question=ch.TOPICS[k]["task"],
            statement=x["text"],
            sources=[e["quote"] for e in x["sources"]],
        )
        for k, x in selected.items()
    }
    checks = await audit(client, candidates, "implications")
    studies["verification"]["insights"] = {
        k: x for k, x in selected.items() if checks.get(k) == "yes"
    }


def expose(items, rows, audit):
    from . import chapter_research as ch

    indexed = {x["id"]: x for x in rows if x["kind"] == "deck"}
    expose_poll(items, rows, audit)
    for k, item in audit.get("insights", {}).items():
        if k not in ch.TOPICS or len(item["refs"]) != len(item["sources"]):
            continue
        pool = {}
        for i, s in zip(item["refs"], item["sources"], strict=True):
            orig = indexed.get(i)
            if not orig or not s.get("quote") or clean(s["quote"]) not in clean(orig["text"]):
                break
            if any(s.get(j) != orig["sources"][0].get(j) for j in ("file", "part")):
                break
            pool[i] = dict(kind="deck", text=clean(s["quote"]), status="declared")
        # Sources were attached by this module, not returned in the model's strict draft.
        draft = dict(text=item.get("text"), refs=item["refs"])
        if len(pool) == len(item["refs"]) and ch.validate(draft, pool):
            items[k + ".insight"] = dict(
                draft,
                sources=item["sources"],
                title="Значение для сделки",
                status="Вывод по материалам проекта",
            )
