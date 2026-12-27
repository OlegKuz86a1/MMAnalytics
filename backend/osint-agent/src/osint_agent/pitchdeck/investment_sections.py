"""Independent, document-only investment analyses. No external model or external search."""

import asyncio
import json
import logging
import re
from itertools import combinations
from pathlib import Path

from ..editorial import writers
from . import documents as d
from .discovery import INT, STRING, fields
from .investment import evidence
from .llm import LocalLLMError, LocalTextClient
from .project_form import fingerprint
from .reader import ACCEPT, verified_text

log = logging.getLogger(__name__)
RULES = json.loads((Path(__file__).parent / "methodology/investment_sections.json").read_text())
ORIGINAL_RULES = RULES
RULES = writers(ORIGINAL_RULES, "instructions", "edit", "explain")
TOPICS = RULES["sections"]
STATES = ("ready", "limited", "missing")
SECTION = fields(
    refs={"type": "array", "items": INT, "maxItems": 3},
    status={"type": "string", "enum": list(STATES)},
    evidence=STRING,
    conclusion=STRING,
    question=STRING,
)
CLASS = {"type": "string", "enum": ["ok", "conflict", "boundary", "gap"]}
EXPLAIN = fields(status=CLASS, text=STRING, action=STRING)
VERSION = "sections-v1"


def pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def key(docs, *, archived=False):
    return fingerprint(
        [
            VERSION,
            "qwen4",
            ORIGINAL_RULES if archived else RULES,
            SECTION,
            ACCEPT,
            CLASS,
            EXPLAIN,
            [(doc["name"], doc["sha"]) for doc in docs],
            evidence(docs),
        ]
    )


def cache_file(folder, docs, *, archived=False):
    return folder / ("analysis-" + key(docs, archived=archived) + ".json")


def base(topic, state):
    return dict(
        id=topic["id"],
        title=topic["title"],
        status=state,
        evidence="",
        conclusion="",
        question="",
        sources=[],
    )


# Match amount, magnitude and currency together. Seeing each somewhere is insufficient.
_UNIT = re.compile(
    r"(?<![\d.,])([−-]?\d+(?:[.,]\d+)?)\s*"
    r"(?:(млрд|миллиард\w*|млн|миллион\w*|тыс\w*)\b\.?\s*)?"
    r"(руб\w*\b|₽|€|евро\b|eur\b|доллар\w*\b|\$|usd\b|%)?",
    re.I,
)


def numeric_text(value):
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\b)", "", value)
    return re.sub(r"(?<=\d)\s*процент\w*\b", "%", text, flags=re.I)


def quantities(value):
    for amount, scale, unit in _UNIT.findall(numeric_text(value).lower()):
        if not (scale or unit):
            continue
        if scale.startswith("милли"):
            scale = "млрд" if scale.startswith("миллиард") else "млн"
        if unit.startswith("руб"):
            unit = "₽"
        elif unit.startswith("доллар") or unit == "usd":
            unit = "$"
        elif unit in ("евро", "eur"):
            unit = "€"
        yield (
            amount.replace(",", ".").replace("−", "-"),
            scale[:4] if not scale.startswith("тыс") else "тыс",
            unit,
        )


def grounded(row, refs):
    quote = "\n".join(s["quote"] for s in refs)
    available = {q for ref in refs for q in quantities(ref["quote"])}
    for value in row:
        if not isinstance(value, str) or len(value.strip()) < 8:
            return False
        if not verified_text(numeric_text(value), numeric_text(quote)):
            return False
        for amount, scale, unit in quantities(value):
            if not any(
                (a, m) == (amount, scale) and (not unit or unit == u) for a, m, u in available
            ):
                return False
    return True


def parse(topic, raw, sources):
    if not isinstance(raw, dict) or raw.get("status") not in STATES:
        return None
    ids = raw.get("refs")
    if (
        not isinstance(ids, list)
        or len(ids) > 3
        or any(type(n) is not int or not 1 <= n <= len(sources) for n in ids)
    ):
        return None
    q = raw.get("question")
    if not isinstance(q, str) or not 8 <= len(q) <= 360:
        return None
    if raw["status"] == "missing":
        if ids or raw.get("evidence") or raw.get("conclusion") or not verified_text(q, ""):
            return None
        return dict(base(topic, "missing"), question=q)
    refs = [sources[i - 1] for i in dict.fromkeys(ids)]
    proof, opinion = raw.get("evidence"), raw.get("conclusion")
    if not refs or not grounded([proof, opinion, q], refs):
        return None
    state = raw["status"]
    if topic["id"] == "finance" and (
        not re.search(r"\b(?:19|20)\d{2}\b", proof)
        or not any(unit in ("₽", "$", "€") for _, _, unit in quantities(proof))
    ):
        state = "limited"
    return dict(base(topic, state), evidence=proof, conclusion=opinion, question=q, sources=refs)


async def query(client, prompt, schema, limit):
    if isinstance(client, LocalTextClient) and isinstance(
        getattr(client, "_slots", None), asyncio.Semaphore
    ):
        return await client.chat_json(
            prompt, schema=schema, max_tokens=limit, execution_timeout=80
        )
    return await asyncio.wait_for(
        client.chat_json(prompt, schema=schema, max_tokens=limit), timeout=80
    )


def excerpt_data(entries):
    sources = {}
    data = {}
    for i, entry in entries.items():
        indexes = [sources.setdefault(s["quote"], len(sources) + 1) for s in entry["sources"]]
        data[i] = {k: v for k, v in entry.items() if k not in ("id", "sources")} | dict(
            refs=indexes
        )
    return dict(rows=data, sources={v: k for k, v in sources.items()})


async def audit(client, entries):
    payload = excerpt_data(entries)
    reply = await query(client, RULES["audit"] + pack(payload), ACCEPT, 180)
    return {i for i in reply["accepted"] if type(i) is int and i in entries}


async def select(client, sources):
    # Route document excerpts only. Never pass another section's conclusions to the writer.
    prompts = {i: t["prompt"] for i, t in enumerate(TOPICS, 1)}
    excerpts = {i: s["quote"] for i, s in enumerate(sources, 1)}
    ids = {"type": "array", "maxItems": 3, "items": INT}
    schema = fields(**{str(i): ids for i in prompts})
    try:
        raw = await query(
            client, RULES["select"] + pack(dict(topics=prompts, sources=excerpts)), schema, 380
        )
    except Exception as exc:
        log.warning("section_routing_failed %s", type(exc).__name__)
        raw = {}
    result = {}
    for i in prompts:
        selected = raw.get(str(i), [])
        if (
            isinstance(selected, list)
            and 1 <= len(selected) <= 3
            and all(type(n) is int and n in excerpts for n in selected)
        ):
            result[i] = [sources[n - 1] for n in dict.fromkeys(selected)]
        else:
            result[i] = sources
    return result


async def revise(client, topic, row):
    # The editor sees only references selected by this topic, never another topic's draft.
    sources = row["sources"]
    inputs = dict(
        sources={i: r["quote"] for i, r in enumerate(sources, 1)},
        draft={k: row[k] for k in ("evidence", "conclusion", "question")},
    )
    prompt = RULES["edit"] + pack(inputs) + "\n" + topic["review"]
    try:
        revised = await query(client, prompt, SECTION, 510)
        candidate = parse(topic, revised, sources)
    except Exception as exc:
        log.warning("section_edit_failed %s", type(exc).__name__)
        return row
    if candidate and candidate["status"] != "missing":
        return candidate
    return row


def align_passages(refs, sources):
    """The corpus folds whitespace. Resolve to original text on the same page only."""
    from .discovery import flatten

    def identity(row):
        return row["file"], row["part"], row["place"], flatten(row["quote"])

    index = {identity(s): s for s in sources}
    if not all(identity(s) in index for s in refs):
        return []
    return [index[identity(s)] for s in refs]


async def shared_entries(client, docs, sources):
    """Reuse only audited observations with an exact passage in this source set."""
    from . import report_schedule, underwriting

    if not report_schedule.sharing(client, docs):
        return {}
    draft = await report_schedule.document_findings(client, docs, lambda _: None)
    projected = {}
    for i, topic in enumerate(TOPICS, 1):
        key = topic["id"]
        x = draft.get(key)
        if not x or underwriting.weak_relation(key, x) or x["signal"] == "none":
            continue
        refs = x.get("sources") or []
        if report_schedule.compact():
            refs = align_passages(refs, sources)
        if not refs or not all(s in sources for s in refs):
            continue
        raw = dict(
            evidence=x["fact"], conclusion=x["effect"], question=x["ask"],
            status="limited", refs=[sources.index(s) + 1 for s in refs],
        )
        row = parse(topic, raw, sources)
        if row:
            projected[i] = row
    if not projected:
        return {}
    accepted = await audit(client, projected)
    return {i: projected[i] for i in accepted}


async def sections(folder, docs, client, progress):
    sources = evidence(docs)

    scoped = fingerprint(
        [
            VERSION,
            "qwen4",
            [(doc["name"], doc["sha"]) for doc in docs],
            sources,
            SECTION,
            ACCEPT,
            RULES["instructions"],
            RULES["format"],
            RULES["select"],
            RULES["edit"],
            RULES["audit"],
            RULES["retry"],
        ]
    )
    files = {
        i: folder / ("section-" + fingerprint([scoped, topic]) + ".json")
        for i, topic in enumerate(TOPICS, 1)
    }
    approved = {i: d.load(path, None) for i, path in files.items() if path.exists()}
    if not approved:
        try:
            approved.update(await shared_entries(client, docs, sources))
        except (ValueError, KeyError, TypeError, asyncio.TimeoutError, LocalLLMError):
            log.warning("shared_section_review_unavailable")
    retry = set(files) - approved.keys()
    if retry:
        progress("Подбираю выдержки для каждого раздела")
        selected = await select(client, sources)
    for attempt in range(2):
        pending = {}
        failures = 0
        for i in sorted(retry):
            if not folder.exists() or failures >= 2:
                break
            topic = TOPICS[i - 1]
            action = "Уточняю" if attempt else "Анализирую"
            progress(f"{action} раздел {i} из {len(TOPICS)} · {topic['title']}")
            pool = sources if attempt else selected[i]
            inputs = pack({n: s["quote"] for n, s in enumerate(pool, 1)})
            prompt = RULES["instructions"] + inputs + RULES["format"] + topic["prompt"] + "\n"
            if attempt:
                prompt += RULES["retry"]
            try:
                raw = await query(client, prompt, SECTION, 680)
                row = parse(topic, raw, pool)
                if row and (attempt or row["status"] != "missing" or pool == sources):
                    pending[i] = await revise(client, topic, row) if row["sources"] else row
                failures = 0
            except Exception as exc:
                log.warning("section_failed %s %s", topic["id"], type(exc).__name__)
                failures += 1
                approved[i] = base(topic, "unavailable")
        if pending and folder.exists():
            progress("Сверяю основания разделов с исходными документами")
            try:
                accepted = await audit(client, pending)
            except Exception as exc:
                log.warning("section_audit_failed %s", type(exc).__name__)
                for i in pending:
                    approved[i] = base(TOPICS[i - 1], "unavailable")
                break
            for i in accepted:
                approved[i] = pending[i]
                if folder.exists():
                    d.store(files[i], approved[i])
        retry = set(files) - approved.keys()
        if not retry or failures >= 2:
            break
    return [
        approved.get(i, base(topic, "review" if i in retry and failures < 2 else "unavailable"))
        for i, topic in enumerate(TOPICS, 1)
    ]


def pair_item(row, left, right, initial):
    # No escalation from an uncertain judgement to an outright contradiction.
    state = row.get("status")
    if state not in CLASS["enum"] or (state == "conflict" and initial != state):
        return None
    if state == "ok":
        return {}
    refs = list(left["sources"])
    refs.extend(s for s in right["sources"] if s not in refs)
    text, action = row.get("text"), row.get("action")
    if not grounded([text, action], refs):
        return None
    return dict(
        left=left["id"], right=right["id"], status=state, text=text, action=action, sources=refs
    )


async def cross_check(client, entries):
    eligible = {
        i: r
        for i, r in enumerate(entries, 1)
        if r["status"] in ("limited", "ready") and r["sources"]
    }
    pairs = {f"{i}-{j}": (i, j) for i, j in combinations(eligible, 2)}
    total = len(entries) * (len(entries) - 1) // 2
    checks = {}
    try:
        if pairs:
            data = excerpt_data(eligible)
            data["pairs"] = list(pairs)
            verdict = await query(
                client, RULES["pairs"] + pack(data), fields(**dict.fromkeys(pairs, CLASS)), 980
            )
            focus = {}
            for p, (i, j) in pairs.items():
                target = eligible[i]["id"] + "-" + eligible[j]["id"]
                if target in RULES["focus"]:
                    focus[p] = RULES["focus"][target]
            checks = {p: {} for p in pairs if verdict.get(p) == "ok" and p not in focus}
            flags = {p: verdict[p] for p in pairs if verdict.get(p) in CLASS["enum"][1:]}
            flags.update({p: "ok" for p in focus if verdict.get(p) == "ok"})
            # Review material links even when the broad pass found no discrepancies.
            from . import report_schedule, review_parallel

            async def explain(start):
                batch = list(flags)[start : start + 3]
                indexes = sorted({n for p in batch for n in pairs[p]})
                packet = excerpt_data({i: eligible[i] for i in indexes})
                packet["pairs"] = {p: flags[p] for p in batch}
                packet["focus"] = {p: focus[p] for p in batch if p in focus}
                schema = fields(**dict.fromkeys(batch, EXPLAIN))
                try:
                    reply = await query(
                        client, RULES["explain"] + pack(packet) + RULES["pair_format"], schema, 1250
                    )
                except Exception as exc:
                    log.warning("section_explanation_failed %s", type(exc).__name__)
                    return {}
                results = {}
                for p in batch:
                    if not isinstance(reply.get(p), dict):
                        continue
                    i, j = pairs[p]
                    finding = pair_item(reply[p], eligible[i], eligible[j], flags[p])
                    if finding is not None:
                        results[p] = finding
                return results

            offsets = range(0, len(flags), 3)
            if report_schedule.compact():
                for group in await review_parallel.ordered(offsets, explain):
                    checks.update(group)
            else:
                for start in offsets:
                    checks.update(await explain(start))
    except Exception as exc:
        log.warning("section_cross_failed %s", type(exc).__name__)
    state = "unavailable" if not checks else "complete" if len(checks) == total else "partial"
    items = [r for r in checks.values() if r]
    items.sort(key=lambda r: CLASS["enum"].index(r["status"]))
    return dict(status=state, checked=len(checks), eligible=len(pairs), items=items)


def benchmark_path(folder, docs, analysis):
    return folder / ("benchmark-" + fingerprint([key(docs), analysis]) + ".json")


def read(folder, docs, *, archived=False):
    data = d.load(cache_file(folder, docs, archived=archived), None)
    if not data or archived:
        return data
    # Curated comparison is display-only, isolated from prompts, documents and other projects.
    review = d.load(benchmark_path(folder, docs, data), None)
    if review:
        data["benchmark"] = review
    return data


async def prepare(folder, report, docs, client, progress):
    if not isinstance(client, LocalTextClient) or report.get("comparison") or not folder.exists():
        return
    try:
        if not evidence(docs):
            return
        path = cache_file(folder, docs)
        previous = d.load(path, None)
        if (
            previous
            and previous["cross"]["checked"] == previous["cross"].get("eligible")
            and all(s["status"] in STATES for s in previous["sections"])
        ):
            return
        entries = await sections(folder, docs, client, progress)
        if not folder.exists():
            return
        progress("Сопоставляю выводы между разделами")
        cross = await cross_check(client, entries)
        method = (
            "Каждый раздел подготовлен отдельно по выдержкам из документов. "
            "Выводы отражают сведения на дату материалов. Внешняя проверка приведена отдельно."
        )
        if any(s["status"] == "missing" for s in entries):
            method += " Разделы без сведений не участвуют в сверке."
        result = dict(model=client.model, method=method, sections=entries, cross=cross)
        if folder.exists() and (not previous or previous["cross"]["checked"] <= cross["checked"]):
            d.store(path, result)
    except Exception as exc:
        log.warning("analysis_failed %s", type(exc).__name__)
