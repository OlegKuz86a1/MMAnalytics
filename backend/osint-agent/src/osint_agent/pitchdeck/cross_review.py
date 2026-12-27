"""Five independent checks. Do not mix an outside signal with a verified project outcome."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from ..editorial import for_reader
from . import review_contracts, review_parallel
from . import underwriting as u
from .checkpoints import checkpoint
from .discovery import INT, STRING, fields, flatten
from .project_form import fingerprint

RULES = json.loads(
    Path(__file__).with_name("methodology").joinpath("cross_review.json").read_text()
)
TOPICS = RULES["topics"]
PICK = fields(deck=INT, other=INT, risk=STRING, query=STRING)
DRAFT = fields(text=STRING, refs={"type": "array", "items": INT, "maxItems": 2})
CHECK = fields(
    result={"type": "string", "enum": ["supported", "conflict", "unclear"]}, reason=STRING
)
MATCH = fields(project=STRING, publication=STRING, text=STRING)
SCOPE = fields(
    absence=STRING,
    proof=STRING,
    result={"type": "string", "enum": ["ok", "absence", "consequence", "attribution"]},
    fragment=STRING,
)
LOGIC = fields(result=SCOPE["properties"]["result"], fragment=STRING)
DRAFT_VERSION = fingerprint(
    [
        {k: v for k, v in RULES.items() if k not in {"scope", "logic"}},
        for_reader(""),
        PICK,
        DRAFT,
        CHECK,
        MATCH,
    ]
)
VERSION = fingerprint(
    [DRAFT_VERSION, "periods-and-rates-v1", RULES["scope"], SCOPE, RULES["logic"], LOGIC]
)
LIMIT = 850
REVIEW_SECONDS = 220


def view(row):
    return dict(kind=row["kind"], status=row["status"], text=flatten(row["text"])[:LIMIT])


def display(rows):
    return {r["id"]: view(r) for r in rows}


def analyst(tools):
    """Deterministic topic retrieval. Include independent records, without implying they match."""
    pools = {}
    for key, topic in TOPICS.items():
        local = tools.search("analyst", "deck", topic["query"], 4)
        if not local:
            continue
        ext = tools.search("analyst", topic["extra"], limit=4) if topic["extra"] else []
        if key == "competitors":
            ext.sort(key=lambda r: r["status"] not in ("direct", "likely"))
        pools[key] = [x["id"] for x in local + ext[:3]]
    return pools


async def ask(client, stage, items, shape, *, retry=False, split=False):
    if not items:
        return {}
    rule = RULES[stage] + (" " + RULES["retry"] if retry else "")
    task = (
        items
        if stage == "scope"
        else {k: dict(question=TOPICS[k]["rule"], **items[k]) for k in items}
    )
    prompt = (
        (for_reader(rule) if stage in {"writer", "compare"} else rule)
        + "\n"
        + RULES["common"]
        + "\n"
        + u.pack(task)
    )
    if len(prompt) > 12500 and len(items) > 1:
        half = len(items) // 2
        groups = list(items.items())

        # Do not multiply concurrency for recursive splits.
        async def partition(group):
            return await ask(client, stage, dict(group), shape, retry=retry, split=True)

        if split:
            first = await partition(groups[:half])
            return first | await partition(groups[half:])
        first, second = await review_parallel.ordered([groups[:half], groups[half:]], partition)
        return first | second
    schema = fields(**dict.fromkeys(items, shape))

    async def generate():
        return await u.safe(u.query, client, prompt, schema, 1350)

    if stage in {"writer", "compare", "critic"}:
        # Keep independent vetoes live, including checks of previously generated text.
        group = fingerprint([list(items), retry])[:16]
        result = await checkpoint(
            f"cross.{stage}.{group}",
            [prompt, schema, 1350, VERSION],
            generate,
            usable=lambda x: review_contracts.validated_batch(stage, x, items),
            reusable=True,
        )
    else:
        result = await generate()
    if not isinstance(result, dict):
        return {}
    return {
        k: x
        for k, x in result.items()
        if k in items and review_contracts.validated_batch(stage, {k: x}, [k])
    }


async def critique(client, research, pools):
    tools = research.tools
    plans = await ask(
        client,
        "critic",
        {k: dict(evidence=display(tools.read("critic", ids))) for k, ids in pools.items()},
        PICK,
    )
    tasks = {}
    for k, ids in pools.items():
        issue = plans.get(k)
        if not issue:
            continue
        selected = issue.get("deck")
        other = issue.get("other")
        candidates = {r["id"]: r for r in tools.read("critic", ids)}
        if (
            type(selected) is not int
            or selected not in candidates
            or candidates[selected]["kind"] != "deck"
        ):
            continue
        more = research.follow_up(str(issue.get("query", ""))[:180])
        # New passages can challenge a claim, but must never become unlisted support.
        pair = [selected]
        if type(other) is int and other in candidates and other != selected:
            pair.append(other)
        elif more:
            alternative = next((x for x in more if x not in pair), None)
            if alternative:
                pair.append(alternative)
        extras = [i for i in dict.fromkeys(more + ids) if i not in pair][:3]
        tasks[k] = dict(pair=pair, extra=extras, risk=str(issue.get("risk", ""))[:200])
    return tasks, plans


def checked(tools, key, row, allowed):
    ids = row.get("refs")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 2
        or any(type(n) is not int or n not in allowed for n in ids)
        or len(set(ids)) != len(ids)
    ):
        return None
    rows = tools.read("verifier", ids)
    kinds = {r["kind"] for r in rows}
    if "deck" not in kinds or kinds - {"deck", TOPICS[key]["extra"]}:
        return None
    text = row.get("text")
    if (
        not isinstance(text, str)
        or not 40 <= len(text) <= 460
        or re.search(r"https?://|www\.|[\[\]<>@]", text, re.I)
    ):
        return None
    refs = [dict(quote=u.normalized(view(r)["text"])) for r in rows]
    if not u.grounded([u.normalized(text)], refs) or not u.validates_names(
        text, " ".join(r["quote"] for r in refs)
    ):
        return None
    if key == "scenarios" and not re.search(r"\bесли\b|при условии", text, re.I):
        return None
    if key == "competitors" and re.search(
        r"(?:прям\w+|единственн\w+)\s+конкурент|нет конкурентов|аналогов нет", text, re.I
    ):
        return None
    if re.search(
        r"гарантиру\w* (доход|прибыл|возврат)|доказано превосходство|гарантированн\w+ доход",
        text,
        re.I,
    ):
        return None
    sources = u.references(rows)
    if not sources or not any(s.get("file") and s.get("part") for s in sources):
        return None
    if len(kinds) > 1 and not any(s.get("url") for s in sources):
        return None
    return dict(
        text=text, refs=ids, sources=sources, basis="compared" if len(kinds) > 1 else "documents"
    )


def narrow_tasks(tools, tasks):
    """Use the original slide and one outside passage. Never substitute a different project."""
    pairs = {}
    for key in ("market", "competitors"):
        if key not in tasks:
            continue
        entry = tasks[key]
        main = tools.read("analyst", entry["pair"])
        slide = main[0]
        if slide["kind"] != "deck":
            continue
        kind = TOPICS[key]["extra"]
        candidates = tools.search("analyst", kind, limit=24)
        if not candidates:
            continue

        # Prefer the critic's original source. Otherwise rank by shared product terms.
        def words(text):
            return {s[:7] for s in re.findall(r"[^\W\d_]{4,}", text.casefold())}

        terms = words(slide["text"])
        outside = max(
            candidates,
            key=lambda row: (
                row["id"] in entry["pair"],
                len(terms & words(row["text"])),
                row["status"] in ("likely", "direct"),
            ),
        )
        ids = [slide["id"], outside["id"]]
        more = [i for i in dict.fromkeys(entry["pair"] + entry["extra"]) if i not in ids]
        pairs[key] = dict(entry, pair=ids, extra=more[:3])
    return pairs


async def paired_drafts(client, tools, pairs):
    # The model cannot assign citations. Each extract must appear in its own record.
    inputs = {}
    for key, task in pairs.items():
        slide, other = tools.read("writer", task["pair"])
        inputs[key] = dict(project=view(slide)["text"], publication=view(other)["text"])
    raw = await ask(client, "compare", inputs, MATCH)
    drafts = {}
    for k, item in raw.items():
        spans = [item.get(field) for field in ("project", "publication")]
        if not all(
            isinstance(quote, str)
            and 12 <= len(flatten(quote)) <= 250
            and flatten(quote) in inputs[k][field]
            for quote, field in zip(spans, ("project", "publication"), strict=True)
        ):
            continue
        text = item.get("text")
        if not isinstance(text, str) or re.search(r"\d", text):
            continue
        drafts[k] = dict(text=text, refs=pairs[k]["pair"], extracts=spans)
    return drafts


async def write_and_verify(client, tools, tasks, previous=None, paired=False):
    batch = {}
    for key, task in tasks.items():
        batch[key] = dict(evidence=display(tools.read("writer", task["pair"])), risk=task["risk"])
        if previous:
            batch[key]["reason"] = previous[key]["reason"]
    drafts = (
        await paired_drafts(client, tools, tasks)
        if paired
        else await ask(client, "writer", batch, DRAFT, retry=bool(previous))
    )
    valid = {}
    checks = {}
    audit = {}
    for key, task in tasks.items():
        line = checked(tools, key, drafts.get(key, {}), task["pair"])
        if not line:
            audit[key] = dict(
                result="invalid" if key in drafts or paired else "unavailable",
                reason="Сверь ссылки, числа и условия с выбранными строками.",
            )
            continue
        valid[key] = line
        context = display(tools.read("verifier", task["extra"])) if task["extra"] else {}
        checks[key] = dict(
            text=line["text"], evidence=display(tools.read("verifier", line["refs"])), other=context
        )
    verdicts = await ask(client, "verifier", checks, CHECK)
    for k in checks:
        verdict = verdicts.get(k, {})
        result = review_contracts.verdict(verdict, reason=True)
        reason = verdict.get("reason")
        if (
            result not in ("supported", "conflict", "unclear")
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            result = "unavailable"
        audit[k] = dict(result=result, reason=str(reason or "")[:250])
    accepted = {k: x for k, x in valid.items() if audit[k]["result"] == "supported"}
    return accepted, dict(drafts=drafts, audit=audit)


def publication_issue(key, text, rows):
    """Stop when a financial figure can refer to several metrics or periods on a chart."""
    if key not in {"market", "scenarios", "competitors", "technology"}:
        return ""
    if len(re.findall(r"\d\s*(?:%|процент\w*)", text, re.I)) > 1:
        return "multiple_rates"
    if re.search(
        r"\d\s*(?:трлн|миллиард\w*|миллион\w*|млрд|млн|тыс|руб\w*|usd)\b|[₽€$]\s*\d|\d\s*[₽€$]",
        text,
        re.I,
    ):
        years = r"(?<!\d)(?:19|20)\d{2}(?!\d)"
        if not re.search(years, text) and any(
            len(set(re.findall(years, view(r)["text"]))) > 1 for r in rows
        ):
            return "missing_period"
    return ""


def screen(lines, audit, tools):
    """Apply the same conservative publication rules to frozen tests and live findings."""
    reasons = {}
    for key, line in list(lines.items()):
        issue = publication_issue(key, line["text"], tools.read("verifier", line["refs"]))
        if issue:
            reasons[key] = issue
            audit["outcomes"][key] = "ambiguous"
            del lines[key]
    audit["withheld"] = reasons
    return lines, audit


async def check_scope(client, tools, lines, audit):
    """The last pass may veto, never repair, expand or generate a conclusion."""
    items = {
        k: dict(statement=line["text"], sources=display(tools.read("verifier", line["refs"])))
        for k, line in lines.items()
    }
    if not items:
        return lines, audit

    async def judgments():
        from . import report_schedule

        if report_schedule.stable() and report_schedule.slots() > 1:
            return await report_schedule.joined(
                ask(client, "logic", items, LOGIC), ask(client, "scope", items, SCOPE)
            )
        logic = await ask(client, "logic", items, LOGIC)
        scope = await ask(client, "scope", items, SCOPE)
        return logic, scope

    try:
        logic, replies = await asyncio.wait_for(judgments(), timeout=42)
    except (TimeoutError, asyncio.TimeoutError):
        logic, replies = {}, {}
    audit["logic"] = logic
    audit["scope"] = replies
    for key in items:
        row = replies.get(key, {})
        decision = logic.get(key, {})
        absence, proof = row.get("absence"), row.get("proof")
        if decision.get("result") != "ok" or decision.get("fragment") != "":
            row = decision
        elif (
            isinstance(absence, str)
            and absence.strip()
            and (
                not isinstance(proof, str)
                or len(flatten(proof)) < 12
                or not any(flatten(proof) in s["text"] for s in items[key]["sources"].values())
            )
        ):
            row = dict(result="absence", fragment=absence)
        elif (
            row.get("result") == "ok"
            and row.get("fragment") == ""
            and isinstance(absence, str)
            and isinstance(proof, str)
        ):
            if (not absence and not proof) or (absence and absence in lines[key]["text"] and proof):
                continue
        fragment = row.get("fragment")
        reason = row.get("result")
        if (
            reason in ("absence", "consequence", "attribution")
            and isinstance(fragment, str)
            and len(fragment) >= 5
            and fragment in lines[key]["text"]
        ):
            audit["withheld"][key] = reason
            audit["outcomes"][key] = "overstatement"
        else:
            audit["outcomes"][key] = "unavailable"
        del lines[key]
    return lines, audit


async def review(client, research, progress):
    deadline = asyncio.get_running_loop().time() + REVIEW_SECONDS - 45
    progress("Ищу основания для проверки рынка, конкурентов, технологии, команды и условий сделки")
    pools = analyst(research.tools)
    tasks, issues = await critique(client, research, pools)
    progress("Сверяю выводы с материалами проекта и внешними источниками")
    lines, first = await write_and_verify(client, research.tools, tasks)
    first["selected"] = dict(tasks)
    attempts = [first]
    again = {
        k: v
        for k, v in tasks.items()
        if k not in lines and first["audit"][k]["result"] != "conflict"
    }
    if again:
        progress("Повторно проверяю спорные формулировки")
        pairs = narrow_tasks(research.tools, again)
        single = {k: v for k, v in again.items() if k not in pairs}
        last = dict(drafts={}, audit={})
        for group, paired in ((single, False), (pairs, True)):
            if not group:
                continue
            try:
                accepted, packet = await asyncio.wait_for(
                    write_and_verify(client, research.tools, group, first["audit"], paired),
                    timeout=deadline - asyncio.get_running_loop().time(),
                )
            except (TimeoutError, asyncio.TimeoutError):
                for k in group:
                    last["audit"][k] = dict(
                        result="unavailable", reason="Истёк срок повторной проверки."
                    )
                continue
            tasks.update(group)
            lines.update(accepted)
            for k in ("drafts", "audit"):
                last[k].update(packet[k])
        attempts.append(last)
    outcomes = {}
    for k in TOPICS:
        if k in lines:
            outcomes[k] = lines[k]["basis"]
        elif k not in pools:
            outcomes[k] = "missing"
        elif k not in issues:
            outcomes[k] = "unavailable"
        elif k not in tasks:
            outcomes[k] = "unselected"
        else:
            outcomes[k] = next(
                a["audit"][k]["result"] for a in reversed(attempts) if k in a["audit"]
            )
    audit = dict(outcomes=outcomes, issues=issues, tasks=tasks, attempts=attempts, policy=VERSION)
    screen(lines, audit, research.tools)
    return await check_scope(client, research.tools, lines, audit)
