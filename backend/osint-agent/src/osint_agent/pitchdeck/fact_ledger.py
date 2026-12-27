"""Private, source-bound continuity for one project. Never import another project's memo."""

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar

from .project_form import fingerprint

_previous = ContextVar("prior_published_facts", default=None)


def edition(data):
    from . import chapter_research, criterion_review, publication

    return fingerprint([
        "facts-v1", os.getenv("MMA_QWEN_REVISION", ""), data["revision"],
        chapter_research.POLICY, criterion_review.RULES, publication.RULE,
        data.get("recipient"), data.get("methodology"),
    ])


@contextmanager
def history(folder, previous):
    token = _previous.set((folder.name, previous.get("final_audit") or {}))
    try:
        yield
    finally:
        _previous.reset(token)


def source_id(row):
    return fingerprint([row["kind"], row["status"], row["text"], row["sources"]])


def certified(study, code):
    review = study.get("verification") or {}
    decision = review.get("decisions", {}).get(code)
    if decision is None:
        decision = review.get("accepted", {}).get(code)
    cross = study.get("cross")
    return bool(
        decision == "yes" and cross and code not in cross.get("conflicts", ())
        and re.fullmatch(r"[a-z]+\.c[0-9]+", code)
    )


def pinned(ch, data):
    """Only block a generic rewrite. Final veto and deterministic checks still apply."""
    from . import publication

    study = data.get("chapter_research") or {}
    result = set()
    for i, check in enumerate(ch["checks"], 1):
        code = f"{ch['id']}.c{i - 1}"
        approved = study.get("approved", {}).get(code)
        if not approved or not certified(study, code) or check.get("missing"):
            continue
        rendered = dict(approved)
        publication.clean(rendered)
        if check.get("sources") and all(
            check.get(k) == rendered.get(k) for k in ("text", "status", "sources")
        ):
            result.add(i)
    return result


def cited(refs, rows):
    """Match every visible quotation to a referenced file and slide, not just its number."""
    from .criterion_review import clean

    passages = [(s.get("file"), s.get("part"), clean(row["text"]))
                for row in rows for s in row["sources"]]
    for ref in refs:
        quote = clean(ref.get("quote") or "")
        if not quote or ref.get("url") or not ref.get("file") or not ref.get("part"):
            return False
        if not any(ref["file"] == name and ref["part"] == part and quote in text
                   for name, part, text in passages):
            return False
    return bool(refs)


def publish(data, visible, rows, report_hash):
    from . import publication

    active = _previous.get()
    if (not active or not data.get("revision")
            or not (data.get("chapter_research") or {}).get("approved")):
        return {}
    study = data["chapter_research"]
    deck = {r["id"]: r for r in rows if r["kind"] == "deck" and r["sources"]}
    facts = {}
    for chapter in visible["chapters"]:
        for n, check in enumerate(chapter["checks"]):
            code = f"{chapter['id']}.c{n}"
            item = study["approved"].get(code)
            if not item or check.get("missing") or not certified(study, code):
                continue
            rendered = dict(item)
            publication.clean(rendered)
            if any(rendered.get(k) != check.get(k) for k in ("text", "status", "sources")):
                continue
            refs = item.get("refs", [])
            if not refs or not all(i in deck for i in refs):
                continue
            if not cited(item.get("sources") or [], (deck[i] for i in refs)):
                continue
            facts[code] = dict(item=item, bindings=[source_id(deck[i]) for i in refs])
    payload = dict(project=active[0], edition=edition(data), facts=facts, report=report_hash)
    return dict(payload, checksum=fingerprint(payload))


def recover(data, rows, current):
    """Only restore omissions. Changes, conflicts or an explicit competing draft take priority."""
    from . import chapter_research as chapters
    from . import criterion_review

    active = _previous.get()
    if not active or not data.get("revision"):
        return {}
    project, audit = active
    record = dict(audit.get("ledger") or {})
    checksum = record.pop("checksum", None)
    if (not record or record.get("project") != project
            or record.get("edition") != edition(data)
            or record.get("report") != audit.get("published")
            or checksum != fingerprint(record)):
        return {}
    deck = {source_id(r): r for r in rows if r["kind"] == "deck" and r["sources"]}
    restored = {}
    for code, saved in record["facts"].items():
        if code in current or code == "deal.c0" or code in chapters.calculated_checks(data):
            continue
        selected = [deck.get(key) for key in saved["bindings"]]
        if not selected or not all(selected):
            continue
        # Bind to raw bytes above. Use the same whitespace treatment as the
        # first review here so a PDF line break cannot invalidate a literal quote.
        clean = criterion_review.clean
        pool = {r["id"]: dict(r, text=clean(r["text"])) for r in selected}
        item = dict(saved["item"], refs=list(pool))
        refs = item.get("sources") or []
        if not refs or not criterion_review.answers_question(code, item["text"]):
            continue
        if not cited(refs, pool.values()):
            continue
        if item.get("status") == "Заявление команды" and len(refs) == len(pool) == 1:
            # The original quote reviewer evaluated the exact excerpt, without
            # display punctuation or neighbouring rows from a slide table.
            quote = refs[0]["quote"]
            rendered = "«" + quote.rstrip(".") + "»."
            if item["text"] not in (rendered, "По опросу из презентации. " + rendered):
                continue
            idx = next(iter(pool))
            valid = criterion_review.evidence(
                code, dict(source=idx, quote=quote), {idx: pool[idx]["text"]}, chapters
            )
        else:
            valid = chapters.validate(dict(text=item["text"], refs=item["refs"]), pool)
        if valid:
            restored[code] = item
    return restored
