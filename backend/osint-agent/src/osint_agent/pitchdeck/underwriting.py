"""Independent, local underwriting pass. Read evidence, never a prior memo or review."""

import asyncio
import json
import logging
import re
from pathlib import Path

from ..editorial import for_reader
from . import company_memo as cm
from . import review_parallel
from .discovery import INT, STRING, fields, flatten
from .investment_sections import grounded, pack, query
from .llm import LocalTextClient
from .project_form import fingerprint
from .reader import passages

log = logging.getLogger(__name__)
RULES = json.loads(
    Path(__file__).with_name("methodology").joinpath("underwriting.json").read_text()
)
SIGNALS = ("none", "concern", "basic", "positive")
SCHEMA = fields(
    fact=STRING,
    effect=STRING,
    gap=STRING,
    ask=STRING,
    refs={"type": "array", "items": INT, "maxItems": 3},
    signal={"type": "string", "enum": list(SIGNALS)},
)
IDS = {"type": "array", "items": INT}
AUDIT = fields(accepted=IDS, contradicted=IDS)
VERSION = "evaluation-1"
GROUPS = (
    ("team", "product", "solution"),
    ("market", "business", "finance"),
    ("problem", "traction", "deal"),
)


def corpus(docs):
    chunks = []
    for doc in docs:
        parts = list(passages(doc))
        budget = 28000 // len(docs)
        # Keep the conclusion and tables of long files represented.
        used = set()
        for part in [*parts[-2:], *parts]:
            text = flatten(re.sub(r"[\x00-\x08\x0b-\x1f]", " ", part["quote"]))
            if not text or len(text) > budget or text in used:
                continue
            used.add(text)
            chunks.append(dict(part, quote=text))
            budget -= len(text)
    return dict(enumerate(sorted(chunks, key=lambda x: (x["file"], x["part"])), 1))


def scrub(row):
    # The model sometimes repeats a source number inside prose. It must not
    # become a metric or replace the actual citation, which we resolve ourselves.
    x = dict(row)
    for k in ("fact", "effect", "gap", "ask"):
        value = x.get(k)
        if isinstance(value, str):
            value = re.sub(
                r"\s*[\[(](?:фр\.?|фрагмент\w*|источник\w*|слайд\w*)\s*№?\s*\d+(?:\s*[,;–-]\s*\d+)*[\])]",
                "",
                value,
                flags=re.I,
            )
            x[k] = value.strip().replace("; ", ". ")
            x[k] = re.sub(r"(?<=\. )([а-яё])", lambda m: m[1].upper(), x[k])
    return x


def normalized(text):
    return re.sub(r"(?<=\d)[–—](?=\d)", "-", text.replace("−", "-").replace("ё", "е")).replace(
        "₽", "руб"
    )


def validates_names(text, quote):
    # Conservative guard against a patronymic turning into a fourth founder.
    units = re.findall(r"\b(?:[А-ЯЁ][а-яё]{2,}(?:ов|ев|ёв|ин|их|ский|вич|вна)|[А-ЯЁ]{3,})\b", text)
    lower = set(re.findall(r"\w+", normalized(quote.lower())))
    return all(normalized(word.lower()) in lower for word in units)


def validate(x, pool):
    if not isinstance(x, dict) or x.get("signal") not in SIGNALS:
        return False
    ids = x.get("refs")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 3
        or any(type(i) is not int or i not in pool for i in ids)
    ):
        return False
    text = [x.get(k) for k in ("fact", "effect", "gap", "ask")]
    if any(
        not isinstance(t, str) or len(t) < 5 or len(t) > 490 or "[" in t or "://" in t for t in text
    ):
        return False
    if len(text[0]) > 310 or len(text[1]) > 250 or len(text[2]) > 200 or len(text[3]) > 225:
        return False
    refs = [dict(pool[i], quote=normalized(pool[i]["quote"])) for i in ids]
    quote = " ".join(p["quote"] for p in refs)
    if not validates_names(" ".join(text[:2]), quote):
        return False
    if re.search(
        r"(?i)\b(?:получил[аи]? оплату|оплачен\w* заказ\w*|оплатил\w*|подписал\w* договор\w*)\b",
        text[0],
    ) and not re.search(r"(?i)\b(?:оплачен\w*|оплатил\w*|подписа\w*)\b", quote):
        return False
    if re.search(
        r"\b(?:два|двое|три|трое|четыре|пять|шесть)\s+(?:руководител|директор|сотрудник|основател|человек)",
        text[0],
        re.I,
    ):
        return False
    return grounded(
        [normalized(t) for t in (x["fact"], x["effect"], x["gap"] + " " + x["ask"])], refs
    )


def admissible(k, x, pool):
    if not validate(x, pool):
        return False
    quote = " ".join(pool[i]["quote"] for i in x["refs"])
    if (
        k == "finance"
        and re.search(
            r"(?:определя|составля|зада|показыва)\w* (?:\w+ )?марж|марж\w* .{0,14}\d",
            x["effect"] + " " + x["fact"],
            re.I,
        )
        and not re.search("марж|валов.{1,4} прибыл", quote, re.I)
    ):
        return False
    if (
        k == "product"
        and ("планир" in quote.lower() or "будут" in quote.lower())
        and re.search(r"\d", x["fact"])
    ):
        return False
    if "без внешних подрядчиков" in x["effect"] and "подряд" not in quote.lower():
        return False
    if k == "deal" and not re.search("подписа|заключ[её]н", quote, re.I):
        if re.search(
            r"предоставляет|предоставил|договорил|заключил|обязуется|состоял|"
            r"вед[её]тся|действующ\w+ партн",
            x["fact"],
            re.I,
        ):
            return False
    if k == "traction" and re.search(
        r"подтвержда\w+ (?:работоспособность|внедрение|применение|успе[хш])", x["effect"], re.I
    ):
        return False
    if (
        k == "product"
        and "%" in x["fact"]
        and not any("испытан" in pool[i]["quote"].lower() for i in x["refs"])
    ):
        return False
    if k == "solution" and re.search("стоимость|тыс|дешевле", x["fact"], re.I):
        return False
    return True


async def recover(client, key, pool):
    # Re-open the originals. Do not retry the same ungrounded draft.
    payload = pack({i: v["quote"] for i, v in pool.items()})
    raw = await query(
        client,
        for_reader(RULES["single"]) + "\n" + RULES["topics"][key] + "\n" + payload,
        SCHEMA,
        510,
    )
    x = scrub(raw)
    if not admissible(key, x, pool):
        return {}
    block = pack({1: [RULES["topics"][key], x, [pool[i]["quote"] for i in x["refs"]]]})
    verdict = await query(client, RULES["singleAudit"] + "\n" + block, AUDIT, 90)
    if verdict.get("accepted") != [1] or verdict.get("contradicted"):
        return {}
    return {key: x}


async def select(client, pool):
    task = {k: cm.CHAPTERS[k][0] for k in RULES["topics"]}
    payload = pack({i: x["quote"] for i, x in pool.items()})
    result = await query(
        client,
        RULES["select"] + pack(task) + "\n" + payload,
        fields(**dict.fromkeys(task, IDS)),
        440,
    )
    return {k: [i for i in result[k] if type(i) is int and i in pool][:3] for k in task}


async def batch(client, topics, pool, plan, retry=False):
    ask = for_reader(RULES["write"]) + ("\n" + RULES["retry"] if retry else "")
    task = {k: [RULES["topics"][k], plan.get(k) or list(pool)] for k in topics}
    payload = {i: v["quote"] for i, v in pool.items() if any(i in task[k][1] for k in topics)}
    response = await query(
        client,
        ask + "\nТемы " + pack(task) + "\nФрагменты " + pack(payload),
        fields(**dict.fromkeys(topics, SCHEMA)),
        1600,
    )
    return {
        k: scrub(x)
        for k, x in response.items()
        if k in topics and admissible(k, scrub(x), pool) and set(x["refs"]) <= set(task[k][1])
    }


async def judge(client, sections, pool):
    check = {
        i: [RULES["topics"][k], x, [pool[j]["quote"] for j in x["refs"]]]
        for i, (k, x) in enumerate(sections.items(), 1)
    }
    if not check:
        return {}
    review = await query(client, RULES["audit"] + "\n" + pack(check), AUDIT, 360)
    accepted = {i for i in review["accepted"] if type(i) is int} - set(review["contradicted"])
    return {k: x for i, (k, x) in enumerate(sections.items(), 1) if i in accepted}


async def safe(fn, *args):
    try:
        return await fn(*args)
    except Exception as exc:
        log.warning("underwriting_%s_failed: %s", fn.__name__, type(exc).__name__)
        return {}


async def from_excerpt(client, key, pool):
    """Last attempt with a single passage. Do not have the model assign source numbers."""
    schema = fields(fact=STRING, effect=STRING, gap=STRING, ask=STRING)
    for i, src in list(pool.items())[:2]:
        request = (
            for_reader(RULES["plain"]) + "\n" + RULES["topics"][key] + "\n" + pack(src["quote"])
        )
        x = scrub(await query(client, request, schema, 360))
        x.update(refs=[i], signal="none" if key == "deal" else "basic")
        if admissible(key, x, pool):
            passed = await judge(client, {key: x}, pool)
            if passed:
                return passed
    return {}


async def polish(client, approved, pool):
    """An editor cannot change evidence, questions or ratings. Re-audit every revision."""
    task = {k: [x["fact"], x["effect"]] for k, x in approved.items()}
    props = fields(**dict.fromkeys(task, fields(fact=STRING, effect=STRING)))
    changes = await query(client, for_reader(RULES["polish"]) + "\n" + pack(task), props, 1750)
    candidates = {}
    for k, x in approved.items():
        proposal = changes.get(k) or {}
        if not isinstance(proposal, dict):
            continue
        row = scrub(dict(x, fact=proposal.get("fact"), effect=proposal.get("effect")))
        old = " ".join(task[k])
        if not admissible(k, row, pool):
            continue
        new = row["fact"] + " " + row["effect"]
        if not grounded([normalized(new)], [dict(quote=normalized(old))]):
            continue
        candidates[k] = row
    return await judge(client, candidates, pool)


async def write(client, docs, progress):
    if not isinstance(client, LocalTextClient) or not docs:
        return {}
    pool = corpus(docs)
    if not pool:
        return {}
    progress("Нахожу основания для каждого раздела")
    plan = await safe(select, client, pool)
    pending = list(RULES["topics"])
    approved = {}
    for attempt in range(2):
        groups = GROUPS if not attempt else [pending[j : j + 3] for j in range(0, len(pending), 3)]
        drafts = {}

        async def prepare(group, attempt=attempt):
            progress("Проверяю разделы. " + ", ".join(cm.CHAPTERS[k][0].lower() for k in group))
            return await safe(
                batch, client, group, pool, plan if not attempt else {}, bool(attempt)
            )

        for draft in await review_parallel.ordered(groups, prepare):
            drafts.update(draft)
        progress("Сверяю выводы с первоисточниками")
        if drafts:
            from . import report_schedule

            if report_schedule.unified():
                # Already sourced sections still participate in the final conflict check.
                changed = {k: v for k, v in drafts.items() if k not in approved}
                if changed:
                    approved.update(await safe(judge, client, changed, pool))
            else:
                approved = await safe(judge, client, {**approved, **drafts}, pool)
        pending = [k for k in RULES["topics"] if k not in approved]
        if not pending:
            break

    async def restore(k):
        progress("Повторная сверка. " + cm.CHAPTERS[k][0])
        focused = {i: pool[i] for i in plan.get(k, [])}
        retry = await safe(recover, client, k, focused or pool)
        if not retry and focused and len(focused) != len(pool):
            retry = await safe(recover, client, k, pool)
        if not retry and focused:
            retry = await safe(from_excerpt, client, k, focused)
        return retry

    for retry in await review_parallel.ordered(pending, restore):
        approved.update(retry)
    if approved:
        progress("Проверяю формулировки и согласованность выводов")
        approved.update(await safe(polish, client, approved, pool))
    if len(approved) > 1:
        # Recovered paragraphs must also be consistent with adjacent topics.
        batch_data = pack(
            {i: [k, x["fact"], x["effect"]] for i, (k, x) in enumerate(approved.items(), 1)}
        )
        review = await safe(query, client, RULES["cross"] + "\n" + batch_data, AUDIT, 200)
        conflicts = review.get("contradicted", [])
        if conflicts:
            approved = {k: x for i, (k, x) in enumerate(approved.items(), 1) if i not in conflicts}
    for x in approved.values():
        x["sources"] = [pool[i] for i in dict.fromkeys(x.pop("refs"))]
    return approved


HEADINGS = ("lead", "advantage", "advantage2", "limitation", "limitation2", "upside", "downside")
CARD = fields(title=STRING, text=STRING, refs={"type": "array", "items": INT, "maxItems": 3})


def context(sections, metrics, check, report):
    pool = []

    def add(text, sources):
        if text and sources:
            pool.append(dict(text=text, sources=sources))

    reg = check.get("registry_record") or {}
    if reg.get("status") and reg.get("url"):
        add(
            f"Статус юрлица {check.get('company')}. {reg['status']}",
            [dict(url=reg["url"], place="Чеко")],
        )
    role = report.get("recipient") or {}
    add(role.get("text"), role.get("sources"))
    for m in metrics:
        add(" ".join([m["label"], m["value"], m["reference"], m["context"]]), m["sources"])
    for k in RULES["topics"]:
        if k in sections:
            x = sections[k]
            add("По материалам проекта. " + x["fact"] + " " + x["effect"], x["sources"])
    if item := cm.demand(report):
        add(item["text"], item["sources"])
    return dict(enumerate(pool, 1))


def references(rows):
    out = []
    for row in rows:
        for ref in row["sources"]:
            if ref not in out:
                out.append(ref)
    return out


async def draft_cards(client, pool, headings, instruction):
    if not pool or not isinstance(client, LocalTextClient):
        return {}
    payload = pack({i: x["text"] for i, x in pool.items()})
    raw = await query(
        client,
        for_reader(RULES[instruction]) + "\n" + payload,
        fields(**dict.fromkeys(headings, CARD)),
        1700,
    )
    drafts = {}
    checks = {}
    for k in headings:
        x = raw[k]
        ids = x["refs"]
        if not 1 <= len(ids) <= 3 or any(type(i) is not int or i not in pool for i in ids):
            continue
        rows = [pool[i] for i in ids]
        text = scrub(dict(fact=x["text"]))["fact"]
        title = "" if k == "lead" else x["title"]
        if not re.search("[А-Яа-яЁё]", title):
            title = {"upside": "Условие продолжения", "downside": "Причина отложить решение"}.get(
                k, ""
            )
        body = normalized((title + " " + text).strip())
        refs = [dict(quote=normalized(r["text"])) for r in rows]
        if len(text) < 12 or len(title) > 90 or "[" in body or not grounded([body], refs):
            continue
        if re.search(
            "проект закрывается|невозможно инвестировать|вложение невозможно|гарантирует доход",
            body,
            re.I,
        ):
            continue
        if re.search("после смены|после перехода прав|процент[а-я]* (?:роста|падения)", body, re.I):
            continue
        if re.search(
            r"закрывает (?:этот )?разрыв|обеспечивает успех|совместимост", body, re.I
        ) and not any(
            re.search("сопоставимость|совместимость|успех|закрывает", r["quote"], re.I)
            for r in refs
        ):
            continue
        if not validates_names(body, " ".join(r["quote"] for r in refs)):
            continue
        drafts[k] = dict(title=title, text=text, sources=references(rows))
        checks[len(drafts)] = dict(text=body, evidence=refs)
    if not drafts:
        return {}
    review = await query(client, RULES["screen"] + "\n" + pack(checks), AUDIT, 300)
    yes = {i for i in review["accepted"] if type(i) is int} - set(review["contradicted"])
    return {k: x for i, (k, x) in enumerate(drafts.items(), 1) if i in yes}


async def synthesis(client, pool):
    cards = await safe(draft_cards, client, pool, HEADINGS, "synthesis")
    missing = [k for k in HEADINGS if k not in cards]
    if missing:
        cards.update(await safe(draft_cards, client, pool, missing, "revise"))
    return cards


def binding(report):
    check = report.get("company_check") or {}
    intel = report.get("intelligence") or {}
    return fingerprint(
        [
            report.get("revision"),
            report.get("recipient"),
            report.get("files"),
            check.get("company"),
            check.get("profile"),
            check.get("registry_record"),
            check.get("years"),
            check.get("registry"),
            intel.get("supply"),
            intel.get("commercial"),
            report.get("eis_summary"),
        ]
    )


def weak_relation(key, x):
    """Do not link a headcount to an institution appearing elsewhere in a slide."""
    text = x["fact"] + " " + x["effect"]
    if key == "team" and re.search(
        r"университет|институт[ае]? |академи|(?:штат|работа\w+ в) [А-ЯЁA-Z]", text
    ):
        return True
    if key == "finance" and re.search(
        r"уже прода[её]т|доходы поступают|получает выручку", text, re.I
    ):
        return not any(
            re.search(r"оплатил|выручка за|реализова.{0,20}руб", s["quote"], re.I)
            for s in x["sources"]
        )
    return False


def revisit(k, x):
    if not x:
        return True
    if x["signal"] == "concern":
        return False
    if weak_relation(k, x):
        return True
    if k == "market":
        return not re.search(r"\d", x["fact"])
    if k == "business":
        return not re.search("прода|цен[ауеы]|тариф|стоимост|оплат|платит|лиценз", x["fact"], re.I)
    if k == "team":
        return not re.search(r"\d|директор|разработчик|инженер", x["fact"], re.I)
    if k == "product":
        return bool(re.search("или оста.тся|или только описан", x["effect"], re.I))
    return False


async def anchored(client, key, src, rule):
    request = for_reader(RULES["extract"]) + "\n" + rule["task"] + "\n" + pack(src["quote"])
    row = await query(
        client, request, fields(fact=STRING, effect=STRING, gap=STRING, ask=STRING), 370
    )
    x = scrub(dict(row, signal="basic", refs=[1], sources=[src]))
    if (
        not admissible(key, x, {1: src})
        or weak_relation(key, x)
        or (key == "business" and revisit(key, x))
    ):
        return {}
    x.pop("refs")
    response = await query(
        client, RULES["anchorAudit"] + "\n" + pack({1: [rule["task"], x]}), AUDIT, 90
    )
    if response.get("accepted") == [1] and not response.get("contradicted"):
        return x
    return {}


async def finish(client, sections, metrics, check, data, progress, docs=()):
    progress("Сверяю роли, компании и источники дохода")
    verified = {k: x for k, x in sections.items() if not weak_relation(k, x)}
    pool = corpus(docs)
    for k, rule in RULES["anchors"].items():
        if not revisit(k, sections.get(k)):
            continue
        matched = [v for v in pool.values() if re.search(rule["match"], v["quote"], re.I)]
        matched.sort(key=lambda v: re.search(rule["match"], v["quote"], re.I).start())
        for src in matched[:2]:
            result = await safe(anchored, client, k, src, rule)
            if result:
                verified[k] = result
                break
    if not verified:
        return None
    progress("Проверяю инвестиционную позицию и сценарии")
    pool = context(verified, metrics, check or {}, data)
    cards = await safe(synthesis, client, pool)
    return dict(
        model=client.model,
        method=VERSION,
        sections=verified,
        metrics=metrics,
        cards=cards,
        input_hash=binding(data),
        policy=fingerprint([for_reader(RULES["write"]), RULES, SCHEMA, CARD, AUDIT]),
    )


async def evaluate(client, docs, check, report, path, progress):
    from . import eis_summary, underwriting_math

    if not isinstance(client, LocalTextClient) or not docs or report.get("finance_only"):
        return None
    data = dict(report, company_check=check or {})
    if report.get("intelligence"):
        data["eis_summary"] = eis_summary.summarize(report["intelligence"], report.get("date"))
    metrics = await asyncio.to_thread(underwriting_math.calculate, docs, path, check or {})
    from . import report_schedule

    sections = await report_schedule.document_findings(client, docs, progress)
    if not sections:
        return None
    draft = await finish(client, sections, metrics, check, data, progress, docs)
    return await complete(client, draft, docs, progress, data)


def direct_evidence(key, rule, pool):
    """Quote contiguous fields and job titles without attributing names to roles."""
    hits = []
    roles = []
    for src in pool.values():
        text = src["quote"]
        for found in re.finditer(rule["pattern"], text, re.I):
            value = found[0].strip()
            if key == "traction" and not re.search(r"[а-яё]{3,} .*[а-яё]{3,}", value, re.I):
                continue
            hits.append((value, src))
        if key == "team" and re.search("команда|коллектив", text, re.I):
            labels = list(dict.fromkeys(re.findall(rule["role"], text, re.I)))
            if len(labels) >= 2:
                roles.append(("В проекте указаны должности " + ", ".join(labels[:5]), src))
    if not hits:
        hits = roles
    if len(hits) != 1:
        return None
    value, src = hits[0]
    return dict(
        signal="basic",
        sources=[src],
        fact=rule["title"] + ". " + value.rstrip(".") + ".",
        effect=rule["effect"],
        gap=rule["gap"],
        ask=rule["ask"],
        basis="quoted",
    )


async def complete(client, report, docs, progress, data):
    if not report:
        return None
    progress("Сверяю численность, цены и объём работ с документами")
    pool = corpus(docs)
    sections = report["sections"]
    quotes = {}
    for key, rule in RULES["measurements"].items():
        existing = sections.get(key)
        if not revisit(key, existing):
            continue
        row = direct_evidence(key, rule, pool)
        if row:
            quotes[key] = row
    sections.update(quotes)
    cards = report["cards"]
    missing = [k for k in HEADINGS if k not in cards]
    if missing:
        pool = context(sections, report["metrics"], data.get("company_check") or {}, data)
        additions = await safe(draft_cards, client, pool, missing, "revise")
        cards.update(additions)
    return seal(report, docs)


def seal(report, docs):
    # Rebuild quoted fields from originals, never from a generated paraphrase.
    pool = corpus(docs)
    for k, x in list(report["sections"].items()):
        if x.get("basis") == "quoted":
            ref = direct_evidence(k, RULES["measurements"][k], pool)
            if ref:
                report["sections"][k] = ref
            else:
                report["sections"].pop(k)
    for k, x in list(report["cards"].items()):
        # Do not let newly coined technical terms enter the executive summary.
        evidence = " ".join(src.get("quote", "") for src in x["sources"]).casefold()
        compounds = re.findall(r"\b[а-яё]{5,}[-‑][а-яё]{5,}\b", x["text"].lower())
        if any(term[:-2] not in evidence for term in compounds):
            report["cards"].pop(k)
    report["policy"] = fingerprint([for_reader(RULES["write"]), RULES, SCHEMA, CARD, AUDIT])
    return report
